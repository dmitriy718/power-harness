import os

import pytest

from app.config import settings
from app.tasks.worker import celery_app

pytestmark = pytest.mark.integration


@pytest.mark.skipif(os.environ.get("RUN_INTEGRATION") != "1", reason="RUN_INTEGRATION=1 not set")
def test_celery_broker_connection_and_registered_task():
    try:
        with celery_app.connection_for_read() as connection:
            connection.ensure_connection(max_retries=1)
    except Exception as exc:
        pytest.skip(f"Celery broker unavailable at {settings.redis_url}: {exc}")

    assert "app.tasks.worker.run_task" in celery_app.tasks
