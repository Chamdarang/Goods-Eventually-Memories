import hashlib
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.errors import AppException
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.goods import GoodsItem
from app.schemas.analysis import (
    AnalysisCreateResponse,
    AnalysisDetailResponse,
    AnalysisErrorResponse,
    is_error_retryable,
    to_suggestion,
)
from app.services.image_validator import validate_uploaded_image
from app.services.rate_limit import consume_analysis_rate_limit, refund_analysis_rate_limit
from app.services.storage import StorageClient
from app.worker.tasks import enqueue_analysis_task

logger = logging.getLogger(__name__)


def build_image_url(storage: StorageClient, job: AnalysisJob) -> str | None:
    if job.status == AnalysisJobStatus.EXPIRED.value:
        return None
    return storage.generate_presigned_get_url(job.image_key)


def _compensate_unregistered_upload(storage: StorageClient, image_key: str, user_id: UUID) -> None:
    try:
        storage.delete_object(image_key)
    except Exception:
        pass
    refund_analysis_rate_limit(user_id)


def create_analysis_job(
    *,
    raw_bytes: bytes,
    idempotency_key: str | None,
    user_id: UUID,
    db: Session,
    storage: StorageClient,
    enqueue_fn: Callable[[UUID], None] | None = None,
) -> AnalysisCreateResponse:
    """이미지 검증, 멱등성·Rate Limit 처리, S3 업로드, DB 커밋 및 큐 발행을 수행한다."""
    enqueue = enqueue_fn or enqueue_analysis_task
    cleaned_key = idempotency_key.strip() if idempotency_key else None
    if cleaned_key == "":
        cleaned_key = None

    # 1. Idempotency-Key 중복 확인을 Rate Limit 차감보다 먼저 수행
    if cleaned_key is not None:
        existing = db.scalar(
            select(AnalysisJob).where(
                AnalysisJob.user_id == user_id,
                AnalysisJob.idempotency_key == cleaned_key,
            )
        )
        if existing is not None:
            return AnalysisCreateResponse(
                job_id=existing.id,
                status=existing.status,
                image_url=build_image_url(storage, existing) or "",
                created_at=existing.created_at,
            )

    # 2. 서버 측 이미지 검증 (크기, 포맷, 실제 디코딩, 최대 해상도)
    validated = validate_uploaded_image(raw_bytes)

    # 3. 신규 요청에 대해서만 Redis Rate Limit 검사 및 차감 (Fail-Closed 503)
    consume_analysis_rate_limit(user_id)

    # S3 업로드 I/O 동안 읽기 트랜잭션(idle in transaction)으로 DB 커넥션을 점유하지 않도록 종료
    db.rollback()

    # 4. S3 단일 경로 업로드
    job_id = uuid4()
    image_key = f"images/{user_id}/{job_id}.{validated.extension}"
    try:
        storage.upload_bytes(image_key, validated.data, validated.mime_type)
    except Exception:
        logger.exception("Storage upload failed for key=%s", image_key)
        refund_analysis_rate_limit(user_id)
        raise AppException(
            status_code=503,
            code="STORAGE_UNAVAILABLE",
            message="이미지 저장소에 일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        )

    # 5. DB에 QUEUED 커밋
    # - flush() 실패/UNIQUE 충돌: DB 미반영이 확실하므로 자기 S3 객체 및 쿼터 즉시 보상
    # - commit() 중 OperationalError(연결 단절 등): 커밋 결과가 불명확하므로 S3 오삭제 방지
    now = datetime.now(timezone.utc)
    image_sha256 = hashlib.sha256(validated.data).hexdigest()
    job = AnalysisJob(
        id=job_id,
        user_id=user_id,
        idempotency_key=cleaned_key,
        status=AnalysisJobStatus.QUEUED.value,
        image_key=image_key,
        image_mime_type=validated.mime_type,
        image_size_bytes=validated.size_bytes,
        image_sha256=image_sha256,
        queued_at=now,
        quota_consumed_at=now,
        enqueued_at=None,
    )
    db.add(job)
    flushed = False
    try:
        db.flush()
        flushed = True
        db.commit()
    except IntegrityError:
        db.rollback()
        _compensate_unregistered_upload(storage, image_key, user_id)
        if cleaned_key is not None:
            existing = db.scalar(
                select(AnalysisJob).where(
                    AnalysisJob.user_id == user_id,
                    AnalysisJob.idempotency_key == cleaned_key,
                )
            )
            if existing is not None:
                return AnalysisCreateResponse(
                    job_id=existing.id,
                    status=existing.status,
                    image_url=build_image_url(storage, existing) or "",
                    created_at=existing.created_at,
                )
        raise
    except OperationalError:
        db.rollback()
        if not flushed:
            _compensate_unregistered_upload(storage, image_key, user_id)
        raise
    except Exception:
        db.rollback()
        if not flushed:
            _compensate_unregistered_upload(storage, image_key, user_id)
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
        enqueue(job.id)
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


def get_analysis_job_detail(
    *,
    job_id: UUID,
    user_id: UUID,
    db: Session,
    storage: StorageClient,
) -> AnalysisDetailResponse:
    job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == user_id,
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
                GoodsItem.user_id == user_id,
            )
        )

    return AnalysisDetailResponse(
        job_id=job.id,
        status=job.status,
        image_url=build_image_url(storage, job),
        suggestion=suggestion,
        error=error_info,
        goods_item_id=goods_item_id,
        completed_at=job.completed_at,
        expires_at=job.expires_at,
        created_at=job.created_at,
    )


def cancel_analysis_job(
    *,
    job_id: UUID,
    user_id: UUID,
    db: Session,
    storage: StorageClient,
) -> None:
    """미저장 분석 작업을 취소(폐기)하고 EXPIRING 선점·커밋 후 S3 이미지를 정리한다."""
    job = db.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == user_id,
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
        return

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
        return

    db.execute(
        update(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
        )
        .values(status=AnalysisJobStatus.EXPIRED.value)
    )
    db.commit()
