import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, or_, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging_config import configure_logging, job_id_var
from app.db.session import SessionLocal
from app.models.analysis_job import AICallLog, AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.services.ai_analyzer import AIAnalyzer, AIAnalyzerError, get_ai_analyzer
from app.services.rate_limit import refund_daily_analysis_quota
from app.services.storage import StorageClient, get_storage_client
from app.worker.celery_app import celery_app

configure_logging()
logger = logging.getLogger("app.worker")

MAX_AUTO_RETRIES = 2
RETRY_BACKOFF_SECONDS = (5, 15)


def enqueue_analysis_task(job_id: UUID, countdown: int | None = None) -> None:
    if countdown is not None and countdown > 0:
        process_analysis_job.apply_async(args=[str(job_id)], countdown=countdown)
    else:
        process_analysis_job.delay(str(job_id))


def run_analysis_job(
    job_id: UUID,
    *,
    session_factory: sessionmaker[Session] = SessionLocal,
    storage: StorageClient | None = None,
    analyzer: AIAnalyzer | None = None,
    schedule_retry: Callable[[UUID, int], None] | None = None,
) -> str:
    """Celery 워커 실행 본문. 단위/통합 테스트에서 직접 호출 가능하도록 분리."""
    token = job_id_var.set(str(job_id))
    try:
        outcome = _run_analysis_job_impl(
            job_id,
            session_factory=session_factory,
            storage=storage,
            analyzer=analyzer,
            schedule_retry=schedule_retry,
        )
        logger.info("analysis_job_finished outcome=%s", outcome)
        return outcome
    finally:
        job_id_var.reset(token)


def _run_analysis_job_impl(
    job_id: UUID,
    *,
    session_factory: sessionmaker[Session] = SessionLocal,
    storage: StorageClient | None = None,
    analyzer: AIAnalyzer | None = None,
    schedule_retry: Callable[[UUID, int], None] | None = None,
) -> str:
    storage_client = storage or get_storage_client()
    ai_analyzer = analyzer or get_ai_analyzer()
    now = datetime.now(timezone.utc)

    # 1. 선점 및 실행 회차(attempt_no) 발급
    with session_factory() as db:
        claimed = db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == job_id,
                AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                or_(AnalysisJob.next_retry_at.is_(None), AnalysisJob.next_retry_at <= now),
            )
            .values(
                status=AnalysisJobStatus.PROCESSING.value,
                processing_started_at=now,
                attempt_no=AnalysisJob.attempt_no + 1,
            )
            .returning(
                AnalysisJob.user_id,
                AnalysisJob.attempt_no,
                AnalysisJob.image_key,
                AnalysisJob.image_mime_type,
                AnalysisJob.retry_count,
            )
        ).first()
        db.commit()

    if claimed is None:
        return "skipped"

    user_id, my_attempt, image_key, image_mime_type, current_retry_count = claimed

    # 2. 이미지 다운로드 및 AI 모델 호출
    try:
        try:
            image_bytes = storage_client.download_bytes(image_key)
        except FileNotFoundError as exc:
            raise AIAnalyzerError(
                code="INVALID_IMAGE",
                message="저장된 이미지를 찾을 수 없습니다. 다시 업로드해 주세요.",
                retryable=False,
            ) from exc

        result = ai_analyzer.analyze(image_bytes=image_bytes, mime_type=image_mime_type)
    except AIAnalyzerError as err:
        # 파싱 실패 등 실제 AI 응답 과금이 발생한 오류도 ai_call_logs에 누락 없이 기록
        if err.model_name and (err.input_tokens > 0 or err.output_tokens > 0 or err.estimated_cost_usd > 0):
            with session_factory() as db:
                db.add(
                    AICallLog(
                        user_id=user_id,
                        analysis_job_id=job_id,
                        attempt_no=my_attempt,
                        model_name=err.model_name,
                        status="PARSE_FAILED",
                        input_tokens=err.input_tokens,
                        output_tokens=err.output_tokens,
                        estimated_cost_usd=err.estimated_cost_usd,
                        latency_ms=err.latency_ms,
                    )
                )
                db.commit()
        return _handle_analysis_failure(
            job_id=job_id,
            my_attempt=my_attempt,
            current_retry_count=current_retry_count,
            error_code=err.code,
            error_message=err.message,
            retryable=err.retryable,
            session_factory=session_factory,
            schedule_retry=schedule_retry,
        )
    except Exception:
        return _handle_analysis_failure(
            job_id=job_id,
            my_attempt=my_attempt,
            current_retry_count=current_retry_count,
            error_code="AI_UPSTREAM_ERROR",
            error_message="AI 분석 중 일시적인 오류가 발생했습니다.",
            retryable=True,
            session_factory=session_factory,
            schedule_retry=schedule_retry,
        )

    # 3. 성공 완료 시 조건부 Fencing UPDATE
    completed_at = datetime.now(timezone.utc)
    expires_at = completed_at + timedelta(hours=24)
    with session_factory() as db:
        updated = db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == job_id,
                AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                AnalysisJob.attempt_no == my_attempt,
            )
            .values(
                status=AnalysisJobStatus.SUCCEEDED.value,
                result_json=result.output.model_dump(mode="json"),
                model_name=result.model_name,
                prompt_version=result.prompt_version,
                input_tokens=func.coalesce(AnalysisJob.input_tokens, 0) + result.input_tokens,
                output_tokens=func.coalesce(AnalysisJob.output_tokens, 0) + result.output_tokens,
                estimated_cost_usd=func.coalesce(AnalysisJob.estimated_cost_usd, Decimal("0"))
                + result.estimated_cost_usd,
                latency_ms=result.latency_ms,
                error_code=None,
                error_message=None,
                completed_at=completed_at,
                expires_at=expires_at,
            )
        )
        # Fencing으로 폐기된 좀비 호출도 과금 비용 관측을 위해 ai_call_logs에 기록
        db.add(
            AICallLog(
                user_id=user_id,
                analysis_job_id=job_id,
                attempt_no=my_attempt,
                model_name=result.model_name,
                status="SUCCEEDED" if updated.rowcount == 1 else "FENCED_OUT",
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                estimated_cost_usd=result.estimated_cost_usd,
                latency_ms=result.latency_ms,
            )
        )
        db.commit()

    return "succeeded" if updated.rowcount == 1 else "fenced"


def _handle_analysis_failure(
    *,
    job_id: UUID,
    my_attempt: int,
    current_retry_count: int,
    error_code: str,
    error_message: str,
    retryable: bool,
    session_factory: sessionmaker[Session],
    schedule_retry: Callable[[UUID, int], None] | None,
) -> str:
    now = datetime.now(timezone.utc)

    if retryable and current_retry_count < MAX_AUTO_RETRIES:
        backoff = RETRY_BACKOFF_SECONDS[min(current_retry_count, len(RETRY_BACKOFF_SECONDS) - 1)]
        next_retry_at = now + timedelta(seconds=backoff)

        with session_factory() as db:
            updated = db.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == job_id,
                    AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                    AnalysisJob.attempt_no == my_attempt,
                )
                .values(
                    status=AnalysisJobStatus.QUEUED.value,
                    queued_at=now,
                    next_retry_at=next_retry_at,
                    enqueued_at=None,
                    retry_count=current_retry_count + 1,
                    error_code=error_code,
                    error_message=error_message,
                )
            )
            db.commit()

        if updated.rowcount != 1:
            return "fenced"

        # 워커가 Celery countdown으로 직접 재예약 (발행 실패 시 Phase 4 재조정 배치가 안전망으로 복구)
        try:
            if schedule_retry is not None:
                schedule_retry(job_id, backoff)
            else:
                enqueue_analysis_task(job_id, countdown=backoff)
        except Exception:
            return "retry_queued_unconfirmed"

        with session_factory() as db:
            db.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == job_id,
                    AnalysisJob.status == AnalysisJobStatus.QUEUED.value,
                    AnalysisJob.attempt_no == my_attempt,
                    AnalysisJob.enqueued_at.is_(None),
                )
                .values(enqueued_at=datetime.now(timezone.utc))
            )
            db.commit()

        return "retry_scheduled"

    # 영구 오류 또는 재시도 한도 초과 → FAILED 마감 + 최초 차감 날짜(quota_consumed_at) 기준 일일 할당량 1회 환급
    expires_at = now + timedelta(hours=24)
    with session_factory() as db:
        refund_row = db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == job_id,
                AnalysisJob.status == AnalysisJobStatus.PROCESSING.value,
                AnalysisJob.attempt_no == my_attempt,
            )
            .values(
                status=AnalysisJobStatus.FAILED.value,
                error_code=error_code,
                error_message=error_message,
                completed_at=now,
                expires_at=expires_at,
            )
            .returning(AnalysisJob.user_id, AnalysisJob.quota_consumed_at, AnalysisJob.queued_at)
        ).first()
        db.commit()

    if refund_row is not None:
        refunded_user_id, quota_consumed_at, queued_at = refund_row
        refund_daily_analysis_quota(refunded_user_id, now=quota_consumed_at or queued_at)
        return "failed"
    return "fenced"


@celery_app.task(
    name="gem.process_analysis_job",
    soft_time_limit=55,
    time_limit=70,
)
def process_analysis_job(job_id: str) -> str:
    return run_analysis_job(UUID(job_id))
