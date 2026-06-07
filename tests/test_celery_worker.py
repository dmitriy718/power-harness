from app.tasks.worker import celery_app, run_task


def test_celery_app_importable_and_task_registered():
    assert celery_app.main == "nova_agent"
    assert run_task.name == "app.tasks.worker.run_task"
    assert "app.tasks.worker.run_task" in celery_app.tasks
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
