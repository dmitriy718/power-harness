import os
import sys
import tempfile
from pathlib import Path

import pytest

# Ensure project root is on sys.path for imports
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TEST_DIR = Path(tempfile.mkdtemp(prefix="nova-tests-"))
os.environ.setdefault("NOVA_SKIP_DOTENV", "1")
os.environ.setdefault("DATABASE_URL", f"sqlite://{TEST_DIR / 'nova_agent.db'}")
os.environ.setdefault("DRY_RUN", "true")
os.environ.setdefault("EMBEDDING_DIM", "128")


@pytest.fixture(autouse=True)
def reset_runtime_state():
    from app.memory.vector_store import reset_vector_store_cache
    from app.tasks.queue import celery_app

    celery_app.conf.task_always_eager = False
    reset_vector_store_cache()
    yield
    celery_app.conf.task_always_eager = False
    reset_vector_store_cache()
