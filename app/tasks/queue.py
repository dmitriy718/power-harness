from celery import Celery

from ..config import _bool_env, settings

BROKER = settings.redis_url
BACKEND = settings.redis_url

celery_app = Celery("nova_agent", broker=BROKER, backend=BACKEND)
celery_app.conf.update(
    task_routes={
        "app.tasks.worker.run_task": {"queue": "nova"},
        "app.tasks.worker.monitor_github_actions": {"queue": "nova"},
    },
    beat_schedule={
        "monitor-github-actions": {
            "task": "app.tasks.worker.monitor_github_actions",
            "schedule": float(settings.github_monitor_interval_seconds),
        }
    },
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    task_acks_late=False,
    worker_prefetch_multiplier=1,
    task_always_eager=_bool_env("CELERY_TASK_ALWAYS_EAGER", False),
    task_store_eager_result=_bool_env("CELERY_TASK_STORE_EAGER_RESULT", False),
)
