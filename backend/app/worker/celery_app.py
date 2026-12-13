from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "gem_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.worker.tasks", "app.worker.maintenance"],
)

celery_app.conf.update(
    timezone="Asia/Seoul",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    result_expires=3600,
    task_soft_time_limit=45,
    task_time_limit=60,
    task_default_queue="analysis",
    task_routes={
        "gem.process_analysis_job": {"queue": "analysis"},
        "gem.expire_unsaved_jobs": {"queue": "maintenance"},
        "gem.reconcile_unqueued_jobs": {"queue": "maintenance"},
        "gem.recover_stuck_jobs": {"queue": "maintenance"},
        "gem.cleanup_expired_refresh_tokens": {"queue": "maintenance"},
        "gem.ping": {"queue": "maintenance"},
    },
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "reconcile-unqueued-jobs-every-minute": {
            "task": "gem.reconcile_unqueued_jobs",
            "schedule": 60.0,
        },
        "recover-stuck-jobs-every-minute": {
            "task": "gem.recover_stuck_jobs",
            "schedule": 60.0,
        },
        "expire-unsaved-jobs-every-10-minutes": {
            "task": "gem.expire_unsaved_jobs",
            "schedule": 600.0,
        },
        "cleanup-expired-refresh-tokens-daily": {
            "task": "gem.cleanup_expired_refresh_tokens",
            "schedule": 86400.0,
        },
    },
)


@celery_app.task(name="gem.ping", ignore_result=False)
def ping() -> str:
    return "pong"
