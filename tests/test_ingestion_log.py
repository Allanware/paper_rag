from backend.ingestion.ingestion_log import IngestionLog
from backend.metadata_db import MetadataDB
from backend.models import IngestionRecord


def _make_log(tmp_path, name="test.db"):
    return IngestionLog(MetadataDB(tmp_path / name))


def test_record_and_get_by_doi(tmp_path):
    log = _make_log(tmp_path)
    record = IngestionRecord(
        doi="10.1234/test",
        paper_id="p1",
        status="success",
        chunk_count=10,
        title="Test Paper",
        filename="test.pdf",
    )
    log.record(record)
    result = log.get_by_doi("10.1234/test")
    assert result is not None
    assert result["paper_id"] == "p1"
    assert result["chunk_count"] == 10


def test_record_without_doi_uses_paper_id(tmp_path):
    log = _make_log(tmp_path)
    record = IngestionRecord(
        doi="",
        paper_id="p1",
        status="success",
        chunk_count=5,
        title="No DOI Paper",
        filename="nodoi.pdf",
    )
    log.record(record)
    assert log.get_by_doi("p1") is not None
    assert log.get_by_doi("") is None


def test_persistence(tmp_path):
    db_path = tmp_path / "persist.db"
    log1 = IngestionLog(MetadataDB(db_path))
    log1.record(IngestionRecord(
        doi="10.1234/persist",
        paper_id="p1",
        status="success",
        chunk_count=3,
        title="Persist",
        filename="p.pdf",
    ))

    log2 = IngestionLog(MetadataDB(db_path))
    result = log2.get_by_doi("10.1234/persist")
    assert result is not None
    assert result["title"] == "Persist"


def test_delete(tmp_path):
    log = _make_log(tmp_path)
    log.record(IngestionRecord(
        doi="10.1234/del",
        paper_id="p1",
        status="success",
        chunk_count=1,
        title="Delete Me",
        filename="d.pdf",
    ))
    assert log.get_by_doi("10.1234/del") is not None
    assert log.delete("10.1234/del") is True
    assert log.get_by_doi("10.1234/del") is None
    assert log.delete("nonexistent") is False


def test_all_records(tmp_path):
    log = _make_log(tmp_path)
    for i in range(3):
        log.record(IngestionRecord(
            doi=f"10.1234/r{i}",
            paper_id=f"p{i}",
            status="success",
            chunk_count=i,
            title=f"Paper {i}",
            filename=f"p{i}.pdf",
        ))
    assert len(log.all_records()) == 3


def test_overwrite_existing(tmp_path):
    log = _make_log(tmp_path)
    log.record(IngestionRecord(
        doi="10.1234/dup",
        paper_id="p1",
        status="failed",
        chunk_count=0,
        title="First",
        filename="f.pdf",
        error="parse error",
    ))
    log.record(IngestionRecord(
        doi="10.1234/dup",
        paper_id="p2",
        status="success",
        chunk_count=5,
        title="Second",
        filename="f.pdf",
    ))
    result = log.get_by_doi("10.1234/dup")
    assert result["status"] == "success"
    assert result["paper_id"] == "p2"
    assert len(log.all_records()) == 1


def test_try_claim(tmp_path):
    log = _make_log(tmp_path)
    assert log.try_claim("10.1234/new") is True
    # Second claim for same DOI should fail
    assert log.try_claim("10.1234/new") is False
