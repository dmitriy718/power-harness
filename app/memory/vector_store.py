import math
import os
from typing import Any, Dict, List, Optional, Tuple

from ..observability.logging import get_logger

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as rest
    QDRANT_AVAILABLE = True
except Exception:
    QDRANT_AVAILABLE = False

logger = get_logger("memory.vector_store")

_vector_stores: Dict[Tuple[str, str, str, int, str], Any] = {}

class InMemoryVectorStore:
    def __init__(self, dim: int = 128, metric: str = "cosine"):
        self.dim = dim
        self.metric = metric
        self.collections: Dict[str, List[Dict[str, Any]]] = {}
        if self.metric not in {"cosine", "dot"}:
            raise ValueError(f"unsupported vector metric: {metric}")

    def upsert(self, collection: str, vectors: List[Dict[str, Any]]):
        col = self.collections.setdefault(collection, [])
        by_id = {
            item.get("id"): index
            for index, item in enumerate(col)
            if item.get("id") is not None
        }
        for vector in vectors:
            vec = list(vector.get("vector") or [])
            if len(vec) != self.dim:
                raise ValueError(f"vector dimension {len(vec)} does not match store dim {self.dim}")
            item = {**vector, "vector": vec}
            item_id = item.get("id")
            if item_id is not None and item_id in by_id:
                col[by_id[item_id]] = item
            else:
                if item_id is not None:
                    by_id[item_id] = len(col)
                col.append(item)
        return True

    def search(self, collection: str, query_vector, top_k: int = 10):
        col = self.collections.get(collection, [])
        query = list(query_vector or [])
        if len(query) != self.dim:
            raise ValueError(f"query dimension {len(query)} does not match store dim {self.dim}")

        def score(v: Dict[str, Any]) -> float:
            vec = list(v.get("vector") or [])
            dot = sum(a * b for a, b in zip(vec, query))
            vec_norm = math.sqrt(sum(a * a for a in vec))
            query_norm = math.sqrt(sum(b * b for b in query))
            if self.metric == "dot":
                return dot
            if vec_norm == 0 or query_norm == 0:
                return 0.0
            return dot / (vec_norm * query_norm)

        scored = []
        for item in col:
            with_score = dict(item)
            with_score["score"] = score(item)
            scored.append(with_score)
        return sorted(scored, key=lambda item: item["score"], reverse=True)[:top_k]

    def list(self, collection: str) -> List[Dict[str, Any]]:
        return [dict(item) for item in self.collections.get(collection, [])]

    def delete(self, collection: str, ids: List[Any]) -> bool:
        id_set = set(ids)
        col = self.collections.get(collection, [])
        self.collections[collection] = [item for item in col if item.get("id") not in id_set]
        return True


class QdrantVectorStore:
    def __init__(self, url: Optional[str] = None, dim: int = 128, metric: str = "cosine"):
        from typing import Any as _Any

        self.url = url or os.environ.get("QDRANT_URL")
        self.dim = dim
        self.metric = metric
        if self.metric not in {"cosine", "dot"}:
            raise ValueError(f"unsupported vector metric: {metric}")
        if not QDRANT_AVAILABLE:
            raise RuntimeError("qdrant-client not available")
        if self.url and self.url.startswith("path:"):
            self.client: _Any = QdrantClient(path=self.url.removeprefix("path:"))
        else:
            self.client = QdrantClient(url=self.url)

    def _expected_distance(self):
        return rest.Distance.COSINE if self.metric == "cosine" else rest.Distance.DOT

    def _vector_config_values(self, collection: str) -> tuple[int | None, str | None]:
        info = self.client.get_collection(collection_name=collection)
        config = getattr(info, "config", None)
        params = getattr(config, "params", None)
        vectors = getattr(params, "vectors", None)
        if isinstance(vectors, dict):
            vectors = next(iter(vectors.values()), None)
        if vectors is None:
            return None, None
        size = vectors.get("size") if isinstance(vectors, dict) else getattr(vectors, "size", None)
        distance = (
            vectors.get("distance")
            if isinstance(vectors, dict)
            else getattr(vectors, "distance", None)
        )
        return size, str(distance).lower() if distance is not None else None

    def _validate_collection(self, collection: str) -> None:
        size, distance = self._vector_config_values(collection)
        expected_distance = str(self._expected_distance()).lower()
        if size != self.dim:
            raise ValueError(
                f"Qdrant collection {collection} has dim {size}, expected {self.dim}"
            )
        if distance is None or (
            distance != expected_distance and not distance.endswith(f".{self.metric}")
        ):
            raise ValueError(
                f"Qdrant collection {collection} has metric {distance}, expected {self.metric}"
            )

    def _ensure_collection(self, collection: str) -> None:
        try:
            if not self.client.collection_exists(collection_name=collection):
                logger.info("Creating Qdrant collection %s with dim=%s", collection, self.dim)
                self.client.create_collection(
                    collection_name=collection,
                    vectors_config=rest.VectorParams(
                        size=self.dim,
                        distance=self._expected_distance(),
                    ),
                )
            else:
                self._validate_collection(collection)
        except Exception as exc:
            logger.warning("Qdrant collection validation failed for %s: %s", collection, exc)
            raise

    def upsert(self, collection: str, vectors: List[Dict[str, Any]]):
        self._ensure_collection(collection)
        points = []
        for i, v in enumerate(vectors):
            vid = v.get("id")
            if vid is None:
                vid = i
            vec = v.get("vector") or []
            if len(vec) != self.dim:
                raise ValueError(f"vector dimension {len(vec)} does not match store dim {self.dim}")
            payload = v.get("payload") or {}
            points.append(rest.PointStruct(id=vid, vector=list(vec), payload=payload))
        try:
            self.client.upsert(collection_name=collection, points=points, wait=True)
            return True
        except Exception:
            logger.exception("Qdrant upsert failed for %s", collection)
            logger.debug("Failed vectors=%s", vectors)
            return False

    def search(self, collection: str, query_vector, top_k: int = 10):
        try:
            self._ensure_collection(collection)
            response = self.client.query_points(
                collection_name=collection,
                query=list(query_vector),
                limit=top_k,
                with_payload=True,
            )
            results = []
            for point in getattr(response, "points", []):
                results.append(
                    {
                        "id": getattr(point, "id", None),
                        "score": getattr(point, "score", None),
                        "payload": getattr(point, "payload", None),
                        "vector": getattr(point, "vector", None),
                    }
                )
            return results
        except Exception as exc:
            logger.warning("Qdrant search failed for %s: %s", collection, exc)
            return []

    def list(self, collection: str) -> List[Dict[str, Any]]:
        self._ensure_collection(collection)
        points, _offset = self.client.scroll(
            collection_name=collection,
            limit=100,
            with_payload=True,
            with_vectors=True,
        )
        return [
            {
                "id": getattr(point, "id", None),
                "payload": getattr(point, "payload", None),
                "vector": getattr(point, "vector", None),
            }
            for point in points
        ]

    def delete(self, collection: str, ids: List[Any]) -> bool:
        self._ensure_collection(collection)
        self.client.delete(
            collection_name=collection,
            points_selector=rest.PointIdsList(points=ids),
            wait=True,
        )
        return True


# Factory

def reset_vector_store_cache() -> None:
    _vector_stores.clear()


def get_vector_store(
    url: Optional[str] = None,
    dim: int = 128,
    metric: str = "cosine",
    collection_name: Optional[str] = None,
):
    collection_key = collection_name or ""

    qdrant_url = url or os.environ.get("QDRANT_URL")
    if qdrant_url and QDRANT_AVAILABLE:
        cache_key = ("qdrant", qdrant_url, collection_key, dim, metric)
        if cache_key in _vector_stores:
            return _vector_stores[cache_key]
        try:
            store = QdrantVectorStore(url=qdrant_url, dim=dim, metric=metric)
            _vector_stores[cache_key] = store
            logger.info("Using Qdrant vector store at %s", qdrant_url)
            return store
        except Exception as exc:
            logger.warning("Qdrant unavailable, falling back to in-memory vector store: %s", exc)
    elif qdrant_url and not QDRANT_AVAILABLE:
        logger.warning("Qdrant URL configured but qdrant-client is not installed; using in-memory vector store")
    else:
        logger.info("No Qdrant configuration found; using in-memory vector store")

    cache_key = ("memory", qdrant_url or "", collection_key, dim, metric)
    if cache_key not in _vector_stores:
        _vector_stores[cache_key] = InMemoryVectorStore(dim=dim, metric=metric)
    return _vector_stores[cache_key]
