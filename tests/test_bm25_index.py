import threading
import time

from backend.ingestion.bm25_index import BM25Index
from backend.ingestion.store import DocumentStore


def test_add_and_search():
    idx = BM25Index()
    idx.add(["d1", "d2"], ["fluorescence lifetime imaging", "cell culture methods"])
    results = idx.search("fluorescence", top_k=1)
    assert len(results) == 1
    assert results[0][0] == "d1"


def test_persistence(tmp_path):
    path = tmp_path / "bm25.json"
    idx = BM25Index(persist_path=path)
    idx.add(["d1"], ["FLIM phasor analysis"])
    assert path.exists()
    idx2 = BM25Index(persist_path=path)
    results = idx2.search("phasor", top_k=1)
    assert results[0][0] == "d1"


def test_delete_by_prefix():
    idx = BM25Index()
    idx.add(["p1::chunk0", "p1::chunk1", "p2::chunk0"], ["a", "b", "c"])
    idx.delete_by_prefix("p1::")
    results = idx.search("a b c", top_k=10)
    assert all(r[0].startswith("p2") for r in results)


def test_multiple_instances_see_latest_persisted_updates(tmp_path):
    path = tmp_path / "bm25.json"
    worker1 = BM25Index(persist_path=path)
    worker2 = BM25Index(persist_path=path)

    worker1.add(["d1"], ["alpha beta gamma"])

    results = worker2.search("alpha", top_k=5)
    assert results
    assert results[0][0] == "d1"


def test_multiple_instances_do_not_overwrite_each_others_updates(tmp_path):
    path = tmp_path / "bm25.json"
    worker1 = BM25Index(persist_path=path)
    worker2 = BM25Index(persist_path=path)

    worker1.add(["d1"], ["alpha beta gamma"])
    worker2.add(["d2"], ["delta epsilon zeta"])

    reloaded = BM25Index(persist_path=path)
    alpha = {doc_id for doc_id, _score in reloaded.search("alpha", top_k=10)}
    delta = {doc_id for doc_id, _score in reloaded.search("delta", top_k=10)}

    assert "d1" in alpha
    assert "d2" in delta


def test_true_concurrent_saves_can_still_lose_updates(tmp_path):
    path = tmp_path / "bm25.json"
    worker1 = BM25Index(persist_path=path)
    worker2 = BM25Index(persist_path=path)

    barrier = threading.Barrier(2)
    original_save_1 = worker1._save
    original_save_2 = worker2._save

    def delayed_save_1():
        barrier.wait(timeout=2)
        time.sleep(0.05)
        original_save_1()

    def delayed_save_2():
        barrier.wait(timeout=2)
        original_save_2()

    worker1._save = delayed_save_1
    worker2._save = delayed_save_2

    t1 = threading.Thread(target=lambda: worker1.add(["d1"], ["alpha beta gamma"]))
    t2 = threading.Thread(target=lambda: worker2.add(["d2"], ["delta epsilon zeta"]))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    reloaded = BM25Index(persist_path=path)
    alpha = {doc_id for doc_id, _score in reloaded.search("alpha", top_k=10)}
    delta = {doc_id for doc_id, _score in reloaded.search("delta", top_k=10)}

    assert "d1" in alpha
    assert "d2" in delta


def test_persisted_delete_by_prefix_removes_ids_from_disk(tmp_path):
    path = tmp_path / "bm25.json"
    writer = BM25Index(persist_path=path)
    writer.add(["p1::chunk0", "p2::chunk0"], ["alpha beta", "gamma delta"])

    deleter = BM25Index(persist_path=path)
    deleter.delete_by_prefix("p1::")

    reloaded = BM25Index(persist_path=path)
    ids = {doc_id for doc_id, _score in reloaded.search("alpha gamma", top_k=10)}

    assert "p1::chunk0" not in ids
    assert "p2::chunk0" in ids


def test_stale_worker_delete_by_prefix_does_not_leave_deleted_ids_on_disk(tmp_path):
    path = tmp_path / "bm25.json"
    stale_worker = BM25Index(persist_path=path)
    writer = BM25Index(persist_path=path)

    writer.add(["p1::chunk0"], ["alpha beta"])
    stale_worker.delete_by_prefix("p1::")
    stale_worker.add(["p2::chunk0"], ["gamma delta"])

    reloaded = BM25Index(persist_path=path)
    ids = {doc_id for doc_id, _score in reloaded.search("alpha gamma", top_k=10)}

    assert "p1::chunk0" not in ids
    assert "p2::chunk0" in ids


def test_rebuild_bm25_index_removes_stale_persisted_ids(tmp_path):
    path = tmp_path / "bm25.json"
    idx = BM25Index(persist_path=path)
    idx.add(["old::chunk0"], ["alpha beta"])

    class FakeCollection:
        def get(self, include=None):
            return {"ids": ["new::chunk0"], "documents": ["gamma delta"]}

    class FakeStore:
        pass

    store = FakeStore()
    store._bm25 = idx
    store._collection = FakeCollection()

    DocumentStore.rebuild_bm25_index(store)

    reloaded = BM25Index(persist_path=path)
    ids = set(reloaded._ids)
    assert "old::chunk0" not in ids
    assert "new::chunk0" in ids
