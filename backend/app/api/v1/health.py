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
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    redis_ok = check_redis()
    overall_ok = db_ok and redis_ok
    queue_metrics = _collect_queue_metrics(db) if db_ok else None

    if not overall_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if overall_ok else "degraded",
        "dependencies": {
            "database": "ok" if db_ok else "error",
            "redis": "ok" if redis_ok else "error",
        },
        "queue": queue_metrics,
    }
