import time
import uuid
from .queue import celery_app
from ..observability.logging import get_logger
from ..storage.db import update_task_status, add_task_event

logger = get_logger("tasks.worker")


def _task_steps(spec: dict) -> int:
    raw_steps = spec.get("steps", 3)
    steps = int(raw_steps)
    if steps < 0:
        raise ValueError("steps must be greater than or equal to 0")
    return steps


@celery_app.task(bind=True)
def run_task(self, spec: dict):
    # use Celery task id as the canonical uuid
    task_id = str(self.request.id or uuid.uuid4())
    logger.info("Starting task %s spec=%s", task_id, spec)
    try:
        if not isinstance(spec, dict):
            raise TypeError("task spec must be a dict")

        update_task_status(task_id, "running")
        add_task_event(task_id, "task_started", {"spec": spec})

        # simple simulated long-running work with checkpoints
        steps = _task_steps(spec)
        for i in range(steps):
            logger.info("task %s step %s/%s", task_id, i + 1, steps)
            add_task_event(task_id, "task_step", {"step": i + 1, "steps": steps})
            time.sleep(1)
            # here we'd write checkpoints to DB or storage
        logger.info("task %s completed", task_id)
        update_task_status(task_id, "completed")
        add_task_event(task_id, "task_completed", {"result": "success"})
    except Exception as exc:
        logger.exception("task %s failed", task_id)
        update_task_status(task_id, "failed", force=True)
        add_task_event(task_id, "task_failed", {"error": str(exc)})
        return {"task_id": task_id, "status": "failed", "error": str(exc)}
    return {"task_id": task_id, "status": "completed"}


if __name__ == "__main__":
    logger.info("Worker module loaded. Start a Celery worker to execute tasks.")
