from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Response, status
from redis import Redis
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus

router = APIRouter(tags=["health"])


def check_redis() -> bool:
    client = Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)
    try:
        return bool(client.ping())
    except Exception:
        return False
    finally:
        client.close()


def _collect_queue_metrics(db: Session) -> dict[str, int] | None:
    try:
        stuck_cutoff = datetime.now(timezone.utc) - timedelta(minutes=3)
        row = db.execute(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (AnalysisJob.status == AnalysisJobStatus.QUEUED.value)
                                & AnalysisJob.enqueued_at.is_(None),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("unqueued_jobs"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (AnalysisJob.status == AnalysisJobStatus.PROCESSING.value)
                                & (AnalysisJob.processing_started_at < stuck_cutoff),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("stuck_jobs"),
                func.coalesce(
                    func.sum(
                        case(
                            (AnalysisJob.status == AnalysisJobStatus.EXPIRING.value, 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("expiring_jobs"),
            )
        ).one()
        return {
            "unqueued_jobs": int(row.unqueued_jobs or 0),
            "stuck_jobs": int(row.stuck_jobs or 0),
            "expiring_jobs": int(row.expiring_jobs or 0),
        }
    except Exception:
        return None


@router.get("/health")
def health_check(response: Response, db: Session = Depends(get_db)) -> dict[str, object]:
    """컨테이너/로드밸런서 주기 헬스체크용 경량 엔드포인트.

    Redis 장애 시에도 핵심 API(로그인·컬렉션)는 정상 동작해야 하므로(Invariant 6),
    DB 정상 여부에 따라 HTTP 200/503을 결정하고 Redis 상태는 degraded로 분리 보고한다.
    """
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    redis_ok = check_redis()

    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if (db_ok and redis_ok) else "degraded",
        "dependencies": {
            "database": "ok" if db_ok else "error",
            "redis": "ok" if redis_ok else "error",
        },
        "features": {
            "core_api": "ok" if db_ok else "error",
            "async_analysis": "ok" if (db_ok and redis_ok) else "degraded",
        },
    }


@router.get("/health/queue")
def health_queue_metrics(response: Response, db: Session = Depends(get_db)) -> dict[str, object]:
    """운영 모니터링용 비동기 큐 적체 지표 (미발행·고착·만료중 건수)."""
    metrics = _collect_queue_metrics(db)
    if metrics is None:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "error", "queue": None}
    return {"status": "ok", "queue": metrics}
