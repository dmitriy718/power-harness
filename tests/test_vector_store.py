from app.embeddings import EmbeddingsProvider
from types import SimpleNamespace

import pytest

from app.memory.vector_store import InMemoryVectorStore, QdrantVectorStore, get_vector_store


def test_embeddings_and_vector_store(monkeypatch):
    monkeypatch.delenv("QDRANT_URL", raising=False)
    emb = EmbeddingsProvider(dim=16)
    texts = ["hello world", "blue widget design", "important decision to remember"]
    vectors = emb.embed(texts)
    assert len(vectors) == 3
    vs = get_vector_store(url=None, dim=16)
    # upsert vectors with ids and payloads
    items = []
    for i, v in enumerate(vectors):
        items.append({"id": i, "vector": v, "payload": {"text": texts[i]}})
    assert vs.upsert("testcol", items)
    q = vectors[1]
    res = vs.search("testcol", q, top_k=2)
    assert len(res) >= 1
    # top result payload should be text[1]
    top = res[0]
    # handle both in-memory and qdrant shaped results
    payload = top.get("payload") or top.get("payload")
    assert payload is not None


def test_in_memory_upsert_replaces_duplicate_id():
    store = InMemoryVectorStore(dim=2)

    store.upsert(
        "docs",
        [{"id": "same", "vector": [1.0, 0.0], "payload": {"version": 1}}],
    )
    store.upsert(
        "docs",
        [{"id": "same", "vector": [0.0, 1.0], "payload": {"version": 2}}],
    )

    results = store.search("docs", [0.0, 1.0], top_k=10)
    assert len(results) == 1
    assert results[0]["id"] == "same"
    assert results[0]["payload"] == {"version": 2}


def test_cosine_ranking_is_not_raw_dot_product():
    store = InMemoryVectorStore(dim=2)
    store.upsert(
        "docs",
        [
            {"id": "large-off-axis", "vector": [100.0, 1.0], "payload": {}},
            {"id": "unit-exact", "vector": [1.0, 0.0], "payload": {}},
        ],
    )

    results = store.search("docs", [1.0, 0.0], top_k=2)

    assert results[0]["id"] == "unit-exact"
    assert results[0]["score"] == 1.0


def test_zero_vectors_have_deterministic_scores():
    store = InMemoryVectorStore(dim=2)
    store.upsert(
        "docs",
        [
            {"id": "zero", "vector": [0.0, 0.0], "payload": {}},
            {"id": "nonzero", "vector": [1.0, 0.0], "payload": {}},
        ],
    )

    results = store.search("docs", [0.0, 0.0], top_k=2)

    assert [result["score"] for result in results] == [0.0, 0.0]


def test_vector_dimension_mismatch_is_clear():
    store = InMemoryVectorStore(dim=3)

    try:
        store.upsert("docs", [{"id": "bad", "vector": [1.0, 0.0], "payload": {}}])
    except ValueError as exc:
        assert "vector dimension 2 does not match store dim 3" in str(exc)
    else:
        raise AssertionError("dimension mismatch should fail")


def test_dot_metric_is_respected():
    store = InMemoryVectorStore(dim=2, metric="dot")
    store.upsert(
        "docs",
        [
            {"id": "large", "vector": [100.0, 1.0], "payload": {}},
            {"id": "unit", "vector": [1.0, 0.0], "payload": {}},
        ],
    )

    results = store.search("docs", [1.0, 0.0], top_k=2)

    assert results[0]["id"] == "large"


def test_vector_list_and_delete():
    store = InMemoryVectorStore(dim=2)
    store.upsert(
        "docs",
        [
            {"id": "a", "vector": [1.0, 0.0], "payload": {}},
            {"id": "b", "vector": [0.0, 1.0], "payload": {}},
        ],
    )

    assert {item["id"] for item in store.list("docs")} == {"a", "b"}
    assert store.delete("docs", ["a"]) is True
    assert {item["id"] for item in store.list("docs")} == {"b"}


class FakeQdrantClient:
    def __init__(self, size: int, distance: str):
        self.size = size
        self.distance = distance

    def collection_exists(self, collection_name: str) -> bool:
        return True

    def get_collection(self, collection_name: str):
        vectors = SimpleNamespace(size=self.size, distance=self.distance)
        params = SimpleNamespace(vectors=vectors)
        config = SimpleNamespace(params=params)
        return SimpleNamespace(config=config)


def test_qdrant_existing_collection_dimension_mismatch_is_clear():
    store = QdrantVectorStore.__new__(QdrantVectorStore)
    store.dim = 4
    store.metric = "cosine"
    store.client = FakeQdrantClient(size=3, distance="Cosine")

    with pytest.raises(ValueError, match="has dim 3, expected 4"):
        store._ensure_collection("docs")


def test_qdrant_existing_collection_metric_mismatch_is_clear():
    store = QdrantVectorStore.__new__(QdrantVectorStore)
    store.dim = 4
    store.metric = "cosine"
    store.client = FakeQdrantClient(size=4, distance="Dot")

    with pytest.raises(ValueError, match="has metric dot, expected cosine"):
        store._ensure_collection("docs")


def test_vector_store_cache_is_keyed_by_dimension(monkeypatch):
    monkeypatch.delenv("QDRANT_URL", raising=False)

    dim_three = get_vector_store(url=None, dim=3)
    dim_five = get_vector_store(url=None, dim=5)

    assert dim_three is not dim_five
    assert dim_three.dim == 3
    assert dim_five.dim == 5


def test_vector_store_cache_is_keyed_by_url(monkeypatch):
    monkeypatch.setattr("app.memory.vector_store.QDRANT_AVAILABLE", False)

    first = get_vector_store(url="memory-a", dim=3)
    second = get_vector_store(url="memory-b", dim=3)

    assert first is not second
