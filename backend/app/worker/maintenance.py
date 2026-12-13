from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import SessionLocal
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.goods import GoodsItem, Tag
from app.models.user import RefreshToken, User
from app.services.rate_limit import refund_daily_analysis_quota
from app.services.storage import StorageClient, get_storage_client
from app.worker.celery_app import celery_app
from app.worker.tasks import MAX_AUTO_RETRIES, enqueue_analysis_task

RECONCILE_GRACE_SECONDS = 30
QUEUE_TIMEOUT_MINUTES = 10
PROCESSING_LEASE_MINUTES = 3
BATCH_LIMIT = 100


def run_expire_unsaved_jobs(
    *,
    now: datetime | None = None,
    session_factory: sessionmaker[Session] = SessionLocal,
    storage: StorageClient | None = None,
) -> dict[str, int]:
    """배치 1: 24시간 미저장 만료 선점(EXPIRING 커밋) 후 S3 삭제 → EXPIRED 마감."""
    current = now or datetime.now(timezone.utc)
    storage_client = storage or get_storage_client()

    # 1단계: 조건부 UPDATE로 EXPIRING 선점 후 반드시 DB 커밋 (1회 최대 BATCH_LIMIT건)
    with session_factory() as db:
        target_ids = (
            select(AnalysisJob.id)
            .where(
                AnalysisJob.status.in_(
                    (AnalysisJobStatus.SUCCEEDED.value, AnalysisJobStatus.FAILED.value)
                ),
                AnalysisJob.expires_at.is_not(None),
                AnalysisJob.expires_at <= current,
            )
            .limit(BATCH_LIMIT)
        )
        claimed_rows = db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id.in_(target_ids),
                AnalysisJob.status.in_(
                    (AnalysisJobStatus.SUCCEEDED.value, AnalysisJobStatus.FAILED.value)
                ),
                AnalysisJob.expires_at.is_not(None),
                AnalysisJob.expires_at <= current,
            )
            .values(status=AnalysisJobStatus.EXPIRING.value, expires_at=None)
            .returning(AnalysisJob.id, AnalysisJob.image_key)
        ).all()
        db.commit()

    # 2단계: 선점 완료된 작업 + 이전 중단/삭제 실패로 남은 EXPIRING 작업 처리
    # updated_at ASC 순으로 라운드 로빈 처리해 반복 실패 행의 기아(Starvation) 현상 방지
    with session_factory() as db:
        expiring_rows = db.execute(
            select(AnalysisJob.id, AnalysisJob.image_key)
            .where(AnalysisJob.status == AnalysisJobStatus.EXPIRING.value)
            .order_by(AnalysisJob.updated_at.asc(), AnalysisJob.id.asc())
            .limit(BATCH_LIMIT)
        ).all()

    expired_count = 0
    failed_delete_count = 0
    for job_id, image_key in expiring_rows:
        try:
            storage_client.delete_object(image_key)
        except Exception:
            failed_delete_count += 1
            with session_factory() as db:
                db.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.id == job_id,
                        AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
                    )
                    .values(updated_at=datetime.now(timezone.utc))
                )
                db.commit()
            continue

        with session_factory() as db:
            updated = db.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == job_id,
                    AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
                )
                .values(status=AnalysisJobStatus.EXPIRED.value)
            )
            db.commit()
            if updated.rowcount == 1:
                expired_count += 1

    # 3단계: 탈퇴 진행 중(deleting_at IS NOT NULL)인 계정의 미정리 작업이 0건이면 DB 레코드 최종 삭제
    with session_factory() as db:
        deleting_user_ids = list(
            db.scalars(
                select(User.id)
                .where(User.deleting_at.is_not(None))
                .limit(BATCH_LIMIT)
            ).all()
        )

    for del_user_id in deleting_user_ids:
        with session_factory() as db:
            locked = db.scalar(
                select(User)
                .where(User.id == del_user_id, User.deleting_at.is_not(None))
                .with_for_update()
            )
            if locked is None:
                continue
            uncleaned = db.scalar(
                select(AnalysisJob.id)
                .where(
                    AnalysisJob.user_id == locked.id,
                    AnalysisJob.status != AnalysisJobStatus.EXPIRED.value,
                )
                .limit(1)
            )
            if uncleaned is None:
                db.execute(delete(GoodsItem).where(GoodsItem.user_id == locked.id))
                db.execute(delete(Tag).where(Tag.user_id == locked.id))
                db.execute(delete(AnalysisJob).where(AnalysisJob.user_id == locked.id))
                db.execute(delete(RefreshToken).where(RefreshToken.user_id == locked.id))
                db.execute(delete(User).where(User.id == locked.id))
                db.commit()

    return {
        "claimed": len(claimed_rows),
        "expired": expired_count,
        "failed_delete": failed_delete_count,
    }


def run_reconcile_unqueued_jobs(
    *,
    now: datetime | None = None,
    session_factory: sessionmaker[Session] = SessionLocal,
    enqueue_fn: Callable[[UUID], None] = enqueue_analysis_task,
) -> dict[str, int]:
    """배치 2: 미발행 QUEUED 재발행 및 10분 초과 장기 대기 FAILED 마감."""
    current = now or datetime.now(timezone.utc)
    timeout_cutoff = current - timedelta(minutes=QUEUE_TIMEOUT_MINUTES)
    reconcile_cutoff = current - timedelta(seconds=RECONCILE_GRACE_SECONDS)

    timed_out_count = 0
    requeued_count = 0

    # 1) queued_at 기준 10분 초과 장기 대기 → FAILED(QUEUE_UNAVAILABLE) 마감
    with session_factory() as db:
        stale_queued = db.execute(
            select(AnalysisJob.id, AnalysisJob.attempt_no, AnalysisJob.queued_at)
            .where(
                AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                AnalysisJob.queued_at <= timeout_cutoff,
            )
            .limit(BATCH_LIMIT)
        ).all()

    for job_id, observed_attempt, observed_queued_at in stale_queued:
        with session_factory() as db:
            refund_row = db.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == job_id,
                    AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                    AnalysisJob.attempt_no == observed_attempt,
                    AnalysisJob.queued_at == observed_queued_at,
                    AnalysisJob.queued_at <= timeout_cutoff,
                )
                .values(
                    status=AnalysisJobStatus.FAILED.value,
                    error_code="QUEUE_UNAVAILABLE",
                    error_message="작업 대기 시간이 초과되었습니다. 다시 시도해 주세요.",
                    completed_at=current,
                    expires_at=current + timedelta(hours=24),
                )
                .returning(AnalysisJob.user_id, AnalysisJob.quota_consumed_at, AnalysisJob.queued_at)
            ).first()
            db.commit()
            if refund_row is not None:
                refunded_user_id, quota_consumed_at, queued_at = refund_row
                refund_daily_analysis_quota(refunded_user_id, now=quota_consumed_at or queued_at)
                timed_out_count += 1

    # 2) 30초 이상 미발행(enqueued_at IS NULL) + 백오프 도달(next_retry_at <= now) → 재발행
    with session_factory() as db:
        pending_enqueue = db.execute(
            select(AnalysisJob.id, AnalysisJob.attempt_no, AnalysisJob.queued_at)
            .where(
                AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                AnalysisJob.enqueued_at.is_(None),
                AnalysisJob.queued_at <= reconcile_cutoff,
                AnalysisJob.queued_at > timeout_cutoff,
                or_(AnalysisJob.next_retry_at.is_(None), AnalysisJob.next_retry_at <= current),
            )
            .order_by(AnalysisJob.updated_at.asc(), AnalysisJob.id.asc())
            .limit(BATCH_LIMIT)
        ).all()

    for job_id, observed_attempt, observed_queued_at in pending_enqueue:
        try:
            enqueue_fn(job_id)
        except Exception:
            with session_factory() as db:
                db.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.id == job_id,
                        AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                        AnalysisJob.enqueued_at.is_(None),
                    )
                    .values(updated_at=datetime.now(timezone.utc))
                )
                db.commit()
            continue

        with session_factory() as db:
            updated = db.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == job_id,
                    AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                    AnalysisJob.attempt_no == observed_attempt,
                    AnalysisJob.queued_at == observed_queued_at,
                    AnalysisJob.enqueued_at.is_(None),
                )
                .values(enqueued_at=datetime.now(timezone.utc))
            )
            db.commit()
            if updated.rowcount == 1:
                requeued_count += 1

    return {"requeued": requeued_count, "timed_out": timed_out_count}


def run_recover_stuck_jobs(
    *,
    now: datetime | None = None,
    session_factory: sessionmaker[Session] = SessionLocal,
) -> dict[str, int]:
    """배치 3: 3분 초과 PROCESSING 고착 작업을 attempt_no Fencing 조건으로 복구/마감."""
    current = now or datetime.now(timezone.utc)
    lease_cutoff = current - timedelta(minutes=PROCESSING_LEASE_MINUTES)

    with session_factory() as db:
        stuck_rows = db.execute(
            select(AnalysisJob.id, AnalysisJob.attempt_no, AnalysisJob.retry_count)
            .where(
                AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                AnalysisJob.processing_started_at.is_not(None),
                AnalysisJob.processing_started_at <= lease_cutoff,
            )
            .limit(BATCH_LIMIT)
        ).all()

    requeued = 0
    failed = 0
    for job_id, observed_attempt, retry_count in stuck_rows:
        with session_factory() as db:
            if retry_count < MAX_AUTO_RETRIES:
                updated = db.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.id == job_id,
                        AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                        AnalysisJob.attempt_no == observed_attempt,
                        AnalysisJob.processing_started_at <= lease_cutoff,
                    )
                    .values(
                        status=AnalysisJobStatus.QUEUED.value,
                        queued_at=current,
                        next_retry_at=None,
                        enqueued_at=None,
                        processing_started_at=None,
                        retry_count=retry_count + 1,
                    )
                )
                db.commit()
                if updated.rowcount == 1:
                    requeued += 1
            else:
                refund_row = db.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.id == job_id,
                        AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                        AnalysisJob.attempt_no == observed_attempt,
                        AnalysisJob.processing_started_at <= lease_cutoff,
                    )
                    .values(
                        status=AnalysisJobStatus.FAILED.value,
                        error_code="WORKER_TIMEOUT",
                        error_message="분석 처리 시간이 초과되었습니다. 다시 시도해 주세요.",
                        completed_at=current,
                        expires_at=current + timedelta(hours=24),
                    )
                    .returning(AnalysisJob.user_id, AnalysisJob.quota_consumed_at, AnalysisJob.queued_at)
                ).first()
                db.commit()
                if refund_row is not None:
                    refunded_user_id, quota_consumed_at, queued_at = refund_row
                    refund_daily_analysis_quota(refunded_user_id, now=quota_consumed_at or queued_at)
                    failed += 1

    return {"requeued": requeued, "failed": failed}


def run_cleanup_expired_refresh_tokens(
    *,
    now: datetime | None = None,
    session_factory: sessionmaker[Session] = SessionLocal,
) -> int:
    """만료된 refresh_tokens 행 정리 (일 1회)."""
    current = now or datetime.now(timezone.utc)
    with session_factory() as db:
        result = db.execute(delete(RefreshToken).where(RefreshToken.expires_at <= current))
        db.commit()
        return int(result.rowcount or 0)


@celery_app.task(name="gem.expire_unsaved_jobs")
def expire_unsaved_jobs_task() -> dict[str, int]:
    return run_expire_unsaved_jobs()


@celery_app.task(name="gem.reconcile_unqueued_jobs")
def reconcile_unqueued_jobs_task() -> dict[str, int]:
    return run_reconcile_unqueued_jobs()


@celery_app.task(name="gem.recover_stuck_jobs")
def recover_stuck_jobs_task() -> dict[str, int]:
    return run_recover_stuck_jobs()


@celery_app.task(name="gem.cleanup_expired_refresh_tokens")
def cleanup_expired_refresh_tokens_task() -> int:
    return run_cleanup_expired_refresh_tokens()
