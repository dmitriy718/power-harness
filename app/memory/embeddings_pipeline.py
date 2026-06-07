from datetime import datetime, timezone
from typing import List, Optional
from ..config import settings
from ..llm import make_embeddings
from .vector_store import get_vector_store
from ..observability.logging import get_logger

logger = get_logger("memory.embeddings")


def index_texts(
    collection: str,
    texts: List[str],
    ids: Optional[List[str]] = None,
    project_id: Optional[int] = None,
    kind: str = "document",
    source: str = "api",
):
    emb = make_embeddings()
    vectors = emb.embed_documents(texts, dim=settings.vector_dim)
    store = get_vector_store(
        url=settings.qdrant_url or None,
        dim=settings.vector_dim,
        metric=settings.vector_metric,
    )
    points = []
    for i, vec in enumerate(vectors):
        pid = ids[i] if ids and i < len(ids) else None
        payload = {
            "text": texts[i],
            "project_id": project_id,
            "kind": kind,
            "source": source,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        points.append({"id": pid or i, "vector": vec, "payload": payload})
    ok = store.upsert(collection, points)
    logger.info("Indexed %s vectors into %s", len(points), collection)
    return ok


def query_similar(collection: str, query: str, top_k: int = 5):
    emb = make_embeddings()
    qvec = emb.embed_query(query, dim=settings.vector_dim)
    store = get_vector_store(
        url=settings.qdrant_url or None,
        dim=settings.vector_dim,
        metric=settings.vector_metric,
    )
    res = store.search(collection, qvec, top_k=top_k)
    return res
