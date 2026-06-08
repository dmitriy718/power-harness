.PHONY: setup dev test lint typecheck docker-up docker-build worker beat migrate reset integration-test

setup:
	python -m venv .venv || true
	.venv\Scripts\pip install --upgrade pip
	.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt

dev:
	.venv\Scripts\uvicorn app.main:app --reload --host ${HOST} --port ${PORT}

test:
	.venv\Scripts\pytest -q

lint:
	.venv\Scripts\ruff check .

typecheck:
	.venv\Scripts\mypy app

docker-up:
	docker compose up --build

docker-up-qdrant:
	docker compose up -d qdrant redis

docker-build:
	docker compose build api worker

integration-test:
	RUN_INTEGRATION=1 .venv\Scripts\pytest -q -m integration

worker:
	.venv\Scripts\celery -A app.tasks.worker:celery_app worker -Q nova --loglevel=info

beat:
	.venv\Scripts\celery -A app.tasks.worker:celery_app beat --loglevel=info

migrate:
	python -c "from app.storage.db import init_db; init_db()"

reset:
	rm -rf data || rmdir /S /Q data || true
	python -c "from app.storage.db import init_db; init_db()"
