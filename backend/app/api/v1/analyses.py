from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.errors import AppException
from app.db.session import get_db
from app.models.analysis_job import AICallLog, AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.goods import GoodsItem
from app.models.user import User
from app.schemas.analysis import (
    AnalysisCreateResponse,
    AnalysisDetailResponse,
    AnalysisPendingItem,
    AnalysisPendingListResponse,
    AnalysisStatsResponse,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    DuplicateGoodsInfo,
    ModelStatsItem,
    MonthlyQuotaResponse,
    is_error_retryable,
)
from app.services.analysis_service import (
    cancel_analysis_job,
    create_analysis_job,
    get_analysis_job_detail,
)
from app.services.rate_limit import (
    consume_analysis_rate_limit,
    get_openai_web_search_monthly_quota,
    get_vision_monthly_quota,
    refund_analysis_rate_limit,
)
from app.services.storage import StorageClient, get_storage_client
from app.worker.tasks import enqueue_analysis_task

router = APIRouter(prefix="/analyses", tags=["analyses"])


@router.post("", response_model=AnalysisCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create_analysis(
    image: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisCreateResponse:
    raw_bytes = image.file.read(settings.max_image_size_bytes + 1)
    return create_analysis_job(
        raw_bytes=raw_bytes,
        idempotency_key=idempotency_key,
        user_id=current_user.id,
        db=db,
        storage=storage,
        enqueue_fn=enqueue_analysis_task,
    )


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
        .limit(30)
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
        ).where(
            AnalysisJob.user_id == current_user.id,
            or_(AnalysisJob.error_code.is_(None), AnalysisJob.error_code != "IMAGE_CLEANUP"),
        )
    ).one()

    total_jobs = int(row[0] or 0)
    succeeded_count = int(row[1] or 0)
    failed_count = int(row[2] or 0)
    saved_count = int(row[3] or 0)

    # 과금 AI 호출 로그(성공 + 파싱실패 + Fencing 폐기 포함)를 우선 집계하고,
    # 레거시 데이터(ai_call_logs 미기록)만 있는 경우 analysis_jobs로 폴백한다.
    call_row = db.execute(
        select(
            func.count(AICallLog.id),
            func.avg(AICallLog.latency_ms),
            func.coalesce(func.sum(AICallLog.input_tokens), 0),
            func.coalesce(func.sum(AICallLog.output_tokens), 0),
            func.coalesce(func.sum(AICallLog.estimated_cost_usd), Decimal("0")),
        ).where(AICallLog.user_id == current_user.id)
    ).one()

    if int(call_row[0] or 0) > 0:
        avg_latency_ms = int(round(float(call_row[1]))) if call_row[1] is not None else None
        total_input_tokens = int(call_row[2] or 0)
        total_output_tokens = int(call_row[3] or 0)
        total_cost = Decimal(call_row[4] or 0).quantize(Decimal("0.000001"))

        model_rows = db.execute(
            select(
                AICallLog.model_name,
                func.count(AICallLog.id),
                func.avg(AICallLog.latency_ms),
                func.coalesce(func.sum(AICallLog.estimated_cost_usd), Decimal("0")),
            )
            .where(AICallLog.user_id == current_user.id)
            .group_by(AICallLog.model_name)
            .order_by(func.count(AICallLog.id).desc())
        ).all()
    else:
        avg_latency_ms = int(round(float(row[4]))) if row[4] is not None else None
        total_input_tokens = int(row[5] or 0)
        total_output_tokens = int(row[6] or 0)
        total_cost = Decimal(row[7] or 0).quantize(Decimal("0.000001"))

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

    finished = succeeded_count + failed_count
    success_rate = round((succeeded_count / finished) * 100.0, 1) if finished > 0 else None

    by_model = [
        ModelStatsItem(
            model_name=str(m_name),
            count=int(m_cnt),
            avg_latency_ms=int(round(float(m_lat))) if m_lat is not None else None,
            total_estimated_cost_usd=f"{Decimal(m_cost or 0).quantize(Decimal('0.000001')):.6f}",
        )
        for m_name, m_cnt, m_lat, m_cost in model_rows
    ]

    vision_quota_raw = get_vision_monthly_quota()
    vision_monthly_quota = (
        MonthlyQuotaResponse(**vision_quota_raw) if vision_quota_raw is not None else None
    )
    web_search_quota_raw = get_openai_web_search_monthly_quota()
    openai_web_search_monthly_quota = (
        MonthlyQuotaResponse(**web_search_quota_raw)
        if web_search_quota_raw is not None
        else None
    )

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
        vision_monthly_quota=vision_monthly_quota,
        openai_web_search_monthly_quota=openai_web_search_monthly_quota,
    )


@router.get("/{job_id}", response_model=AnalysisDetailResponse)
def get_analysis_detail(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisDetailResponse:
    return get_analysis_job_detail(
        job_id=job_id,
        user_id=current_user.id,
        db=db,
        storage=storage,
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
            quota_consumed_at=now,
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
    cancel_analysis_job(
        job_id=job_id,
        user_id=current_user.id,
        db=db,
        storage=storage,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
