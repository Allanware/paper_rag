import subprocess
import sys
import threading
import textwrap
from pathlib import Path

import pytest

from backend.metadata_db import MetadataDB
from backend.models import IngestionRecord


@pytest.fixture
def db(tmp_path):
    return MetadataDB(tmp_path / "test.db")


_WORKER_SCRIPT = textwrap.dedent("""
from pathlib import Path
import sys

from backend.metadata_db import MetadataDB
from backend.models import IngestionRecord

db = MetadataDB(Path(sys.argv[1]))
mode = sys.argv[2]

if mode == "catalog":
    doi = sys.argv[3]
    db.catalog_append({"doi": doi, "title": f"Paper {doi}"})
elif mode == "log":
    doi = sys.argv[3]
    paper_id = sys.argv[4]
    db.log_record(IngestionRecord(
        doi=doi,
        paper_id=paper_id,
        status="success",
        chunk_count=1,
        title=f"Paper {paper_id}",
        filename=f"{paper_id}.pdf",
    ))
elif mode == "project":
    project = sys.argv[3]
    doi = sys.argv[4]
    db.project_add_paper(project, {"doi": doi, "title": f"Paper {doi}"})
else:
    raise SystemExit(f"unknown mode: {mode}")
""")


def _run_process_workers(args_list):
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WORKER_SCRIPT, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for args in args_list
    ]
    results = []
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=20)
        results.append((proc.returncode, stdout, stderr))
    return results


# -- Catalog tests --


class TestCatalog:
    def test_empty(self, db):
        assert db.catalog_list_all() == []

    def test_append_and_list(self, db):
        entry = {
            "doi": "10.1234/test", "title": "Test", "year": 2024,
            "journal": "J", "authors": ["Smith A"], "source": "manual",
        }
        assert db.catalog_append(entry) is True
        papers = db.catalog_list_all()
        assert len(papers) == 1
        assert papers[0]["doi"] == "10.1234/test"
        assert papers[0]["authors"] == ["Smith A"]

    def test_dedup_by_doi(self, db):
        entry = {"doi": "10.1234/dup", "title": "Paper", "year": 2024}
        db.catalog_append(entry)
        assert db.catalog_append(entry) is False
        assert len(db.catalog_list_all()) == 1

    def test_case_insensitive_dedup(self, db):
        db.catalog_append({"doi": "10.1234/ABC", "title": "Upper"})
        assert db.catalog_append({"doi": "10.1234/abc", "title": "Lower"}) is False

    def test_get_by_doi(self, db):
        db.catalog_append({"doi": "10.1234/find", "title": "Find Me"})
        assert db.catalog_get_by_doi("10.1234/find") is not None
        assert db.catalog_get_by_doi("10.1234/FIND")["title"] == "Find Me"
        assert db.catalog_get_by_doi("10.9999/nope") is None

    def test_remove(self, db):
        db.catalog_append({"doi": "10.1234/rm", "title": "Remove"})
        assert db.catalog_remove("10.1234/rm") is True
        assert db.catalog_list_all() == []
        assert db.catalog_remove("10.1234/rm") is False

    def test_merge(self, db):
        db.catalog_append({"doi": "10.1/a", "title": "A"})
        added = db.catalog_merge([
            {"doi": "10.1/a", "title": "A dup"},
            {"doi": "10.1/b", "title": "B"},
        ])
        assert added == 1
        assert len(db.catalog_list_all()) == 2

    def test_no_doi_rejected(self, db):
        assert db.catalog_append({"title": "No DOI"}) is False

    def test_default_fields(self, db):
        db.catalog_append({"doi": "10.1/defaults"})
        p = db.catalog_get_by_doi("10.1/defaults")
        assert p["title"] == ""
        assert p["year"] == 0
        assert p["authors"] == []
        assert p["source"] == "manual"
        assert p["author_position"] == "n/a"
        assert p["pmid"] == ""


# -- Ingestion log tests --


class TestIngestionLog:
    def test_record_and_get(self, db):
        rec = IngestionRecord(
            doi="10.1234/test", paper_id="p1", status="success",
            chunk_count=10, title="Test", filename="t.pdf",
        )
        db.log_record(rec)
        result = db.log_get_by_doi("10.1234/test")
        assert result is not None
        assert result["paper_id"] == "p1"
        assert result["chunk_count"] == 10

    def test_get_empty_doi(self, db):
        assert db.log_get_by_doi("") is None

    def test_overwrite(self, db):
        db.log_record(IngestionRecord(
            doi="10.1/x", paper_id="p1", status="failed",
            chunk_count=0, title="First", filename="f.pdf", error="err",
        ))
        db.log_record(IngestionRecord(
            doi="10.1/x", paper_id="p2", status="success",
            chunk_count=5, title="Second", filename="f.pdf",
        ))
        result = db.log_get_by_doi("10.1/x")
        assert result["status"] == "success"
        assert result["paper_id"] == "p2"

    def test_delete(self, db):
        db.log_record(IngestionRecord(
            doi="10.1/del", paper_id="p1", status="success",
            chunk_count=1, title="Del", filename="d.pdf",
        ))
        assert db.log_delete("10.1/del") is True
        assert db.log_get_by_doi("10.1/del") is None
        assert db.log_delete("nonexistent") is False

    def test_all_records(self, db):
        for i in range(3):
            db.log_record(IngestionRecord(
                doi=f"10.1/r{i}", paper_id=f"p{i}", status="success",
                chunk_count=i, title=f"Paper {i}", filename=f"p{i}.pdf",
            ))
        assert len(db.log_all_records()) == 3

    def test_record_without_doi_uses_paper_id(self, db):
        db.log_record(IngestionRecord(
            doi="", paper_id="p1", status="success",
            chunk_count=5, title="No DOI", filename="n.pdf",
        ))
        assert db.log_get_by_doi("p1") is not None
        assert db.log_get_by_doi("") is None

    def test_warnings_roundtrip(self, db):
        db.log_record(IngestionRecord(
            doi="10.1/w", paper_id="p1", status="success",
            chunk_count=1, title="W", filename="w.pdf",
            warnings=["warn1", "warn2"],
        ))
        result = db.log_get_by_doi("10.1/w")
        assert result["warnings"] == ["warn1", "warn2"]


# -- try_claim tests --


class TestTryClaim:
    def test_claim_new_doi(self, db):
        assert db.log_try_claim("10.1234/new") is True
        result = db.log_get_by_doi("10.1234/new")
        assert result["status"] == "in_progress"

    def test_claim_blocked_by_in_progress(self, db):
        db.log_try_claim("10.1234/claimed")
        assert db.log_try_claim("10.1234/claimed") is False

    def test_claim_blocked_by_success(self, db):
        db.log_record(IngestionRecord(
            doi="10.1234/done", paper_id="p1", status="success",
            chunk_count=5, title="Done", filename="d.pdf",
        ))
        assert db.log_try_claim("10.1234/done") is False

    def test_claim_succeeds_after_failed(self, db):
        db.log_record(IngestionRecord(
            doi="10.1234/fail", paper_id="p1", status="failed",
            chunk_count=0, title="Fail", filename="f.pdf", error="err",
        ))
        assert db.log_try_claim("10.1234/fail") is True
        result = db.log_get_by_doi("10.1234/fail")
        assert result["status"] == "in_progress"

    def test_claim_succeeds_after_delete(self, db):
        db.log_record(IngestionRecord(
            doi="10.1234/del", paper_id="p1", status="success",
            chunk_count=1, title="Del", filename="d.pdf",
        ))
        db.log_delete("10.1234/del")
        assert db.log_try_claim("10.1234/del") is True

    def test_claim_empty_doi(self, db):
        assert db.log_try_claim("") is True

    def test_record_overwrites_claim(self, db):
        """log_record() should overwrite an in_progress claim with final status."""
        db.log_try_claim("10.1/claimed")
        db.log_record(IngestionRecord(
            doi="10.1/claimed", paper_id="p1", status="success",
            chunk_count=5, title="Done", filename="d.pdf",
        ))
        result = db.log_get_by_doi("10.1/claimed")
        assert result["status"] == "success"
        assert result["paper_id"] == "p1"


# -- Project papers tests --


class TestProjectPapers:
    def test_add_and_get(self, db):
        db.project_add_paper("proj", {
            "doi": "10.1/a", "title": "Paper A", "year": 2024,
            "journal": "J1", "authors": ["Smith A"],
        })
        papers = db.project_get_papers("proj")
        assert len(papers) == 1
        assert papers[0]["title"] == "Paper A"
        assert papers[0]["authors"] == ["Smith A"]

    def test_dedup(self, db):
        db.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        db.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        assert len(db.project_get_papers("proj")) == 1

    def test_same_paper_different_projects(self, db):
        db.project_add_paper("proj1", {"doi": "10.1/a", "title": "A"})
        db.project_add_paper("proj2", {"doi": "10.1/a", "title": "A"})
        assert len(db.project_get_papers("proj1")) == 1
        assert len(db.project_get_papers("proj2")) == 1

    def test_remove_paper(self, db):
        db.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        db.project_remove_paper("proj", "10.1/a")
        assert db.project_get_papers("proj") == []

    def test_remove_paper_from_all(self, db):
        db.project_add_paper("proj1", {"doi": "10.1/x", "title": "X"})
        db.project_add_paper("proj2", {"doi": "10.1/x", "title": "X"})
        db.project_remove_paper_from_all("10.1/x")
        assert db.project_get_papers("proj1") == []
        assert db.project_get_papers("proj2") == []

    def test_get_paper_dois(self, db):
        db.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        db.project_add_paper("proj", {"doi": "10.1/b", "title": "B"})
        dois = db.project_get_paper_dois("proj")
        assert set(dois) == {"10.1/a", "10.1/b"}

    def test_delete_all_papers(self, db):
        db.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        db.project_add_paper("proj", {"doi": "10.1/b", "title": "B"})
        db.project_delete_all_papers("proj")
        assert db.project_get_papers("proj") == []

    def test_no_doi_ignored(self, db):
        db.project_add_paper("proj", {"title": "No DOI"})
        assert db.project_get_papers("proj") == []

    def test_empty_project(self, db):
        assert db.project_get_papers("nonexistent") == []
        assert db.project_get_paper_dois("nonexistent") == []


# -- Thread safety --


class TestThreadSafety:
    def test_concurrent_catalog_appends(self, db):
        errors = []

        def append_paper(i):
            try:
                db.catalog_append({"doi": f"10.1/{i}", "title": f"Paper {i}"})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=append_paper, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert len(db.catalog_list_all()) == 20

    def test_concurrent_claims(self, db):
        """Only one thread should successfully claim a DOI."""
        results = []

        def claim():
            results.append(db.log_try_claim("10.1234/race"))

        threads = [threading.Thread(target=claim) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count(True) == 1
        assert results.count(False) == 9

    def test_concurrent_project_adds(self, db):
        errors = []

        def add_paper(i):
            try:
                db.project_add_paper("proj", {"doi": f"10.1/{i}", "title": f"Paper {i}"})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_paper, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert len(db.project_get_papers("proj")) == 20


class TestProcessSafety:
    def test_concurrent_catalog_appends_across_processes(self, tmp_path):
        db_path = tmp_path / "process-catalog.db"
        MetadataDB(db_path)
        results = _run_process_workers(
            [(str(db_path), "catalog", f"10.1/{i}") for i in range(10)],
        )
        assert all(returncode == 0 for returncode, _, _ in results), results
        db = MetadataDB(db_path)
        assert len(db.catalog_list_all()) == 10

    def test_concurrent_log_records_across_processes(self, tmp_path):
        db_path = tmp_path / "process-log.db"
        MetadataDB(db_path)
        results = _run_process_workers(
            [(str(db_path), "log", f"10.2/{i}", f"p{i}") for i in range(10)],
        )
        assert all(returncode == 0 for returncode, _, _ in results), results
        db = MetadataDB(db_path)
        records = db.log_all_records()
        assert len(records) == 10
        assert {r["paper_id"] for r in records} == {f"p{i}" for i in range(10)}

    def test_concurrent_project_adds_across_processes(self, tmp_path):
        db_path = tmp_path / "process-project.db"
        MetadataDB(db_path)
        results = _run_process_workers(
            [(str(db_path), "project", "proj", f"10.3/{i}") for i in range(10)],
        )
        assert all(returncode == 0 for returncode, _, _ in results), results
        db = MetadataDB(db_path)
        papers = db.project_get_papers("proj")
        assert len(papers) == 10
        assert {p["doi"] for p in papers} == {f"10.3/{i}" for i in range(10)}


# -- Persistence --


class TestPersistence:
    def test_catalog_persists(self, tmp_path):
        db_path = tmp_path / "persist.db"
        db1 = MetadataDB(db_path)
        db1.catalog_append({"doi": "10.1/persist", "title": "Persist"})
        db2 = MetadataDB(db_path)
        assert len(db2.catalog_list_all()) == 1

    def test_log_persists(self, tmp_path):
        db_path = tmp_path / "persist.db"
        db1 = MetadataDB(db_path)
        db1.log_record(IngestionRecord(
            doi="10.1/persist", paper_id="p1", status="success",
            chunk_count=3, title="Persist", filename="p.pdf",
        ))
        db2 = MetadataDB(db_path)
        result = db2.log_get_by_doi("10.1/persist")
        assert result is not None
        assert result["title"] == "Persist"

    def test_project_papers_persist(self, tmp_path):
        db_path = tmp_path / "persist.db"
        db1 = MetadataDB(db_path)
        db1.project_add_paper("proj", {"doi": "10.1/a", "title": "A"})
        db2 = MetadataDB(db_path)
        assert len(db2.project_get_papers("proj")) == 1
