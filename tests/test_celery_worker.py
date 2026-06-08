from app.tasks.worker import celery_app, monitor_github_actions, run_task


def test_celery_app_importable_and_task_registered():
    assert celery_app.main == "nova_agent"
    assert run_task.name == "app.tasks.worker.run_task"
    assert monitor_github_actions.name == "app.tasks.worker.monitor_github_actions"
    assert "app.tasks.worker.run_task" in celery_app.tasks
    assert "app.tasks.worker.monitor_github_actions" in celery_app.tasks
    assert "monitor-github-actions" in celery_app.conf.beat_schedule
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
