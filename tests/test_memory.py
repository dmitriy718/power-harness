from app.memory.sqlite_store import SQLiteMemoryStore


def test_memory_save_and_search(tmp_path):
    db = tmp_path / "test.db"
    store = SQLiteMemoryStore(db_path=str(db))
    mid = store.save_memory(project_id=1, kind="episodic", content="This is an important decision to remember.")
    assert isinstance(mid, int)
    results = store.search("important")
    assert len(results) >= 1


def test_memory_list_filters_project_zero(tmp_path):
    db = tmp_path / "test.db"
    store = SQLiteMemoryStore(db_path=str(db))
    zero_id = store.save_memory(project_id=0, kind="episodic", content="zero project")
    store.save_memory(project_id=1, kind="episodic", content="one project")

    results = store.list(project_id=0)

    assert [row["id"] for row in results] == [zero_id]
    assert {row["project_id"] for row in results} == {0}


def test_memory_list_none_returns_all_projects(tmp_path):
    db = tmp_path / "test.db"
    store = SQLiteMemoryStore(db_path=str(db))
    store.save_memory(project_id=0, kind="episodic", content="zero project")
    store.save_memory(project_id=1, kind="episodic", content="one project")

    results = store.list(project_id=None)

    assert {row["project_id"] for row in results} == {0, 1}


def test_memory_list_filters_project_one(tmp_path):
    db = tmp_path / "test.db"
    store = SQLiteMemoryStore(db_path=str(db))
    store.save_memory(project_id=0, kind="episodic", content="zero project")
    one_id = store.save_memory(project_id=1, kind="episodic", content="one project")

    results = store.list(project_id=1)

    assert [row["id"] for row in results] == [one_id]
    assert {row["project_id"] for row in results} == {1}
