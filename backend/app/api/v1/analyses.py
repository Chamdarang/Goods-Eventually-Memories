import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.errors import AppException
from app.db.session import get_db
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.goods import GoodsItem
from app.models.user import User
from app.schemas.analysis import (
    AnalysisCreateResponse,
    AnalysisDetailResponse,
    AnalysisErrorResponse,
    AnalysisPendingItem,
    AnalysisPendingListResponse,
    AnalysisStatsResponse,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    DuplicateGoodsInfo,
    ModelStatsItem,
    is_error_retryable,
    to_suggestion,
)
from app.services.image_validator import validate_uploaded_image
from app.services.rate_limit import consume_analysis_rate_limit, refund_analysis_rate_limit
from app.services.storage import StorageClient, get_storage_client
from app.worker.tasks import enqueue_analysis_task

router = APIRouter(prefix="/analyses", tags=["analyses"])


def _build_image_url(storage: StorageClient, job: AnalysisJob) -> str | None:
    if job.status == AnalysisJobStatus.EXPIRED.value:
        return None
    return storage.generate_presigned_get_url(job.image_key)


@router.post("", response_model=AnalysisCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create_analysis(
    image: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisCreateResponse:
    cleaned_key = idempotency_key.strip() if idempotency_key else None
    if cleaned_key == "":
        cleaned_key = None

    # 1. Idempotency-Key 중복 확인을 Rate Limit 차감보다 먼저 수행
    if cleaned_key is not None:
        existing = db.scalar(
            select(AnalysisJob).where(
                AnalysisJob.user_id == current_user.id,
                AnalysisJob.idempotency_key == cleaned_key,
            )
        )
        if existing is not None:
            return AnalysisCreateResponse(
                job_id=existing.id,
                status=existing.status,
                image_url=_build_image_url(storage, existing) or "",
                created_at=existing.created_at,
            )

    # 2. 제한 바이트(2MB + 1)까지만 읽어 메모리 DoS 방어 후 서버 검증
    raw_bytes = image.file.read(settings.max_image_size_bytes + 1)
    validated = validate_uploaded_image(raw_bytes)

    # 3. 신규 요청에 대해서만 Redis Rate Limit 검사 및 차감 (Fail-Closed 503)
    consume_analysis_rate_limit(current_user.id)

    # 4. S3 단일 경로 업로드
    job_id = uuid4()
    image_key = f"images/{current_user.id}/{job_id}.{validated.extension}"
    try:
        storage.upload_bytes(image_key, validated.data, validated.mime_type)
    except Exception:
        refund_analysis_rate_limit(current_user.id)
        raise AppException(
            status_code=503,
            code="STORAGE_UNAVAILABLE",
            message="이미지 저장소에 일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        )

    # 5. DB에 QUEUED 커밋 (커밋 전 실패·UNIQUE 충돌 시에만 자기 S3 객체 및 쿼터 보상)
    now = datetime.now(timezone.utc)
    image_sha256 = hashlib.sha256(validated.data).hexdigest()
    job = AnalysisJob(
        id=job_id,
        user_id=current_user.id,
        idempotency_key=cleaned_key,
        status=AnalysisJobStatus.QUEUED.value,
        image_key=image_key,
        image_mime_type=validated.mime_type,
        image_size_bytes=validated.size_bytes,
        image_sha256=image_sha256,
        queued_at=now,
        enqueued_at=None,
    )
    db.add(job)
    committed = False
    try:
        db.commit()
        committed = True
    except IntegrityError:
        db.rollback()
        _compensate_unregistered_upload(storage, image_key, current_user.id)
        if cleaned_key is not None:
            existing = db.scalar(
                select(AnalysisJob).where(
                    AnalysisJob.user_id == current_user.id,
                    AnalysisJob.idempotency_key == cleaned_key,
                )
            )
            if existing is not None:
                return AnalysisCreateResponse(
                    job_id=existing.id,
                    status=existing.status,
                    image_url=_build_image_url(storage, existing) or "",
                    created_at=existing.created_at,
                )
        raise
    except Exception:
        db.rollback()
        if not committed:
            _compensate_unregistered_upload(storage, image_key, current_user.id)
        raise

    # 커밋 완료 이후 refresh 실패는 절대 보상 삭제를 유발하지 않는다 (불변식 3)
    created_at = now
    try:
        db.refresh(job)
        created_at = job.created_at
    except Exception:
        pass

    # 6. Celery 발행 시도 (발행 예외 시 FAILED로 덮어쓰지 않고 QUEUED + enqueued_at=NULL 유지)
    try:
        enqueue_analysis_task(job.id)
        db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == job.id,
                AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                AnalysisJob.attempt_no == 0,
                AnalysisJob.enqueued_at.is_(None),
            )
            .values(enqueued_at=datetime.now(timezone.utc))
        )
        db.commit()
    except Exception:
        db.rollback()

    return AnalysisCreateResponse(
        job_id=job.id,
        status=AnalysisJobStatus.QUEUED.value,
        image_url=storage.generate_presigned_get_url(image_key),
        created_at=created_at,
    )


def _compensate_unregistered_upload(storage: StorageClient, image_key: str, user_id: UUID) -> None:
    try:
        storage.delete_object(image_key)
    except Exception:
        pass
    refund_analysis_rate_limit(user_id)


@router.post("/check-duplicate", response_model=DuplicateCheckResponse)
def check_duplicate_image(
    payload: DuplicateCheckRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> DuplicateCheckResponse:
    """업로드 전 동일한 이미지 해시(SHA-256)의 기존 컬렉션 굿즈 존재 여부를 사전 확인."""
    normalized_hash = payload.sha256.lower()
    existing = db.scalar(
        select(GoodsItem)
        .where(
            GoodsItem.user_id == current_user.id,
            GoodsItem.image_sha256 == normalized_hash,
        )
        .order_by(GoodsItem.created_at.desc())
        .limit(1)
    )
    if existing is None:
        return DuplicateCheckResponse(exists=False, goods=None)
    return DuplicateCheckResponse(
        exists=True,
        goods=DuplicateGoodsInfo(
            id=existing.id,
            name=existing.name,
            image_url=storage.generate_presigned_get_url(existing.image_key),
        ),
    )


@router.get("/pending", response_model=AnalysisPendingListResponse)
def list_pending_analyses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisPendingListResponse:
    now = datetime.now(timezone.utc)
    active_statuses = (
        AnalysisJobStatus.QUEUED.value,
        AnalysisJobStatus.PROCESSING.value,
        AnalysisJobStatus.SUCCEEDED.value,
        AnalysisJobStatus.FAILED.value,
    )
    jobs = db.scalars(
        select(AnalysisJob)
        .where(
            AnalysisJob.user_id == current_user.id,
            AnalysisJob.status.in_(active_statuses),
            or_(AnalysisJob.expires_at.is_(None), AnalysisJob.expires_at > now),
        )
        .order_by(AnalysisJob.created_at.desc(), AnalysisJob.id.desc())
        .limit(10)
    ).all()

    return AnalysisPendingListResponse(
        items=[
            AnalysisPendingItem(
                job_id=job.id,
                status=job.status,
                image_url=storage.generate_presigned_get_url(job.image_key),
                created_at=job.created_at,
                expires_at=job.expires_at,
            )
            for job in jobs
        ]
    )


@router.get("/stats", response_model=AnalysisStatsResponse)
def get_analysis_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnalysisStatsResponse:
    """내 분석 작업의 성공률, 평균 응답시간, 토큰·추정 비용 통계를 집계한다."""
    succeeded_expr = case((AnalysisJob.result_json.is_not(None), 1), else_=0)
    failed_expr = case(
        (
            (AnalysisJob.status == AnalysisJobStatus.FAILED.value)
            | (
                AnalysisJob.status.in_(
                    (AnalysisJobStatus.EXPIRING.value, AnalysisJobStatus.EXPIRED.value)
                )
                & AnalysisJob.result_json.is_(None)
                & AnalysisJob.error_code.is_not(None)
                & (AnalysisJob.error_code != "CANCELLED_BY_USER")
            ),
            1,
        ),
        else_=0,
    )
    saved_expr = case((AnalysisJob.status == AnalysisJobStatus.SAVED.value, 1), else_=0)

    row = db.execute(
        select(
            func.count(AnalysisJob.id),
            func.coalesce(func.sum(succeeded_expr), 0),
            func.coalesce(func.sum(failed_expr), 0),
            func.coalesce(func.sum(saved_expr), 0),
            func.avg(AnalysisJob.latency_ms),
            func.coalesce(func.sum(AnalysisJob.input_tokens), 0),
            func.coalesce(func.sum(AnalysisJob.output_tokens), 0),
            func.coalesce(func.sum(AnalysisJob.estimated_cost_usd), Decimal("0")),
        ).where(AnalysisJob.user_id == current_user.id)
    ).one()

    total_jobs = int(row[0] or 0)
    succeeded_count = int(row[1] or 0)
    failed_count = int(row[2] or 0)
    saved_count = int(row[3] or 0)
    avg_latency_ms = int(round(float(row[4]))) if row[4] is not None else None
    total_input_tokens = int(row[5] or 0)
    total_output_tokens = int(row[6] or 0)
    total_cost = Decimal(row[7] or 0).quantize(Decimal("0.000001"))

    finished = succeeded_count + failed_count
    success_rate = round((succeeded_count / finished) * 100.0, 1) if finished > 0 else None

    model_rows = db.execute(
        select(
            AnalysisJob.model_name,
            func.count(AnalysisJob.id),
            func.avg(AnalysisJob.latency_ms),
            func.coalesce(func.sum(AnalysisJob.estimated_cost_usd), Decimal("0")),
        )
        .where(
            AnalysisJob.user_id == current_user.id,
            AnalysisJob.model_name.is_not(None),
        )
        .group_by(AnalysisJob.model_name)
        .order_by(func.count(AnalysisJob.id).desc())
    ).all()

    by_model = [
        ModelStatsItem(
            model_name=str(m_name),
            count=int(m_cnt),
            avg_latency_ms=int(round(float(m_lat))) if m_lat is not None else None,
            total_estimated_cost_usd=f"{Decimal(m_cost or 0).quantize(Decimal('0.000001')):.6f}",
        )
        for m_name, m_cnt, m_lat, m_cost in model_rows
    ]

    return AnalysisStatsResponse(
        total_jobs=total_jobs,
        succeeded_count=succeeded_count,
        failed_count=failed_count,
        saved_count=saved_count,
        success_rate=success_rate,
        avg_latency_ms=avg_latency_ms,
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        total_estimated_cost_usd=f"{total_cost:.6f}",
        by_model=by_model,
    )


@router.get("/{job_id}", response_model=AnalysisDetailResponse)
def get_analysis_detail(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisDetailResponse:
    job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == current_user.id,
        )
    )
    if job is None:
        raise AppException(
            status_code=404,
            code="ANALYSIS_NOT_FOUND",
            message="분석 작업을 찾을 수 없습니다.",
        )

    suggestion = None
    if job.status in (AnalysisJobStatus.SUCCEEDED.value, AnalysisJobStatus.SAVED.value) and job.result_json:
        suggestion = to_suggestion(job.result_json)

    error_info = None
    if job.status == AnalysisJobStatus.FAILED.value:
        error_info = AnalysisErrorResponse(
            code=job.error_code or "ANALYSIS_FAILED",
            message=job.error_message or "분석에 실패했습니다.",
            retryable=is_error_retryable(job.error_code),
        )

    goods_item_id = None
    if job.status == AnalysisJobStatus.SAVED.value:
        goods_item_id = db.scalar(
            select(GoodsItem.id).where(
                GoodsItem.analysis_job_id == job.id,
                GoodsItem.user_id == current_user.id,
            )
        )

    return AnalysisDetailResponse(
        job_id=job.id,
        status=job.status,
        image_url=_build_image_url(storage, job),
        suggestion=suggestion,
        error=error_info,
        goods_item_id=goods_item_id,
        completed_at=job.completed_at,
        expires_at=job.expires_at,
        created_at=job.created_at,
    )


@router.post("/{job_id}/retry", response_model=AnalysisCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_analysis(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisCreateResponse:
    now = datetime.now(timezone.utc)
    job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == current_user.id,
        )
    )
    if job is None:
        raise AppException(
            status_code=404,
            code="ANALYSIS_NOT_FOUND",
            message="분석 작업을 찾을 수 없습니다.",
        )

    if job.status in (AnalysisJobStatus.EXPIRING.value, AnalysisJobStatus.EXPIRED.value) or (
        job.expires_at is not None and job.expires_at <= now
    ):
        raise AppException(
            status_code=410,
            code="ANALYSIS_EXPIRED",
            message="만료된 분석 작업은 재시도할 수 없습니다. 사진을 다시 업로드해 주세요.",
        )

    if job.status != AnalysisJobStatus.FAILED.value:
        raise AppException(
            status_code=409,
            code="ANALYSIS_NOT_RETRYABLE",
            message="실패 상태의 분석 작업만 재시도할 수 있습니다.",
        )

    if not is_error_retryable(job.error_code):
        raise AppException(
            status_code=400,
            code="ANALYSIS_NOT_RETRYABLE",
            message="이 오류는 재시도할 수 없습니다. 사진을 다시 촬영해 주세요.",
        )

    # 수동 재시도는 신규 요청과 동일하게 Rate Limit 차감 (Fail-Closed 503)
    consume_analysis_rate_limit(current_user.id)

    observed_attempt = job.attempt_no
    updated = db.execute(
        update(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == current_user.id,
            AnalysisJob.status == AnalysisJobStatus.FAILED.value,
            AnalysisJob.attempt_no == observed_attempt,
            or_(AnalysisJob.expires_at.is_(None), AnalysisJob.expires_at > now),
        )
        .values(
            status=AnalysisJobStatus.QUEUED.value,
            queued_at=now,
            next_retry_at=None,
            enqueued_at=None,
            retry_count=0,
            expires_at=None,
            error_code=None,
            error_message=None,
            completed_at=None,
            processing_started_at=None,
        )
    )
    db.commit()

    if updated.rowcount != 1:
        refund_analysis_rate_limit(current_user.id)
        raise AppException(
            status_code=409,
            code="ANALYSIS_STATE_CONFLICT",
            message="작업 상태가 변경되어 재시도할 수 없습니다.",
        )

    try:
        enqueue_analysis_task(job.id)
        db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == job.id,
                AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                AnalysisJob.attempt_no == observed_attempt,
                AnalysisJob.enqueued_at.is_(None),
            )
            .values(enqueued_at=datetime.now(timezone.utc))
        )
        db.commit()
    except Exception:
        db.rollback()

    db.refresh(job)
    return AnalysisCreateResponse(
        job_id=job.id,
        status=job.status,
        image_url=storage.generate_presigned_get_url(job.image_key),
        created_at=job.created_at,
    )


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_analysis(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> Response:
    """미저장 분석 작업을 취소(폐기)하고 EXPIRING 선점·커밋 후 S3 이미지를 정리한다."""
    job = db.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == current_user.id,
        )
        .with_for_update()
    )
    if job is None:
        raise AppException(
            status_code=404,
            code="ANALYSIS_NOT_FOUND",
            message="분석 작업을 찾을 수 없습니다.",
        )

    if job.status == AnalysisJobStatus.SAVED.value:
        raise AppException(
            status_code=409,
            code="ANALYSIS_ALREADY_SAVED",
            message="이미 컬렉션에 저장된 분석 작업은 취소할 수 없습니다.",
        )

    if job.status in (AnalysisJobStatus.EXPIRING.value, AnalysisJobStatus.EXPIRED.value):
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    image_key = job.image_key
    job.status = AnalysisJobStatus.EXPIRING.value
    job.expires_at = None
    if job.result_json is None:
        job.error_code = "CANCELLED_BY_USER"
        job.error_message = None
    db.commit()

    try:
        storage.delete_object(image_key)
    except Exception:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    db.execute(
        update(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
        )
        .values(status=AnalysisJobStatus.EXPIRED.value)
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
