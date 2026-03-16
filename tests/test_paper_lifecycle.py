"""Tests for paper delete cleanup and .bib upload.

Covers:
- Deleting a paper only in one project → full cleanup
- Deleting a shared paper → removes from one project only
- Deleting a project → cleans up its exclusive papers, unlinks shared ones
- .bib endpoint parses entries and returns DOIs
- .bib auth edge cases
"""
from __future__ import annotations

import os
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient, ASGITransport

os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.main import app
from backend.models import CORE_MARKER, ChunkMetadata


# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    import backend.config
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test/api")


async def _make_invite(client):
    admin = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = admin.json()["token"]
    resp = await client.post("/auth/invite", headers={"Authorization": f"Bearer {token}"})
    return resp.json()["code"]


async def _register(client, username, password="testpw"):
    code = await _make_invite(client)
    resp = await client.post("/auth/register", json={"username": username, "password": password, "invite_code": code})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _seed_paper(store, paper_id, doi, projects, log=None, pm=None):
    """Insert a paper directly into the store for testing delete behavior."""
    meta = ChunkMetadata(
        paper_id=paper_id,
        paper_title=f"Test Paper {paper_id}",
        paper_authors="Test et al., 2024",
        paper_year=2024,
        section_path="Methods",
        chunk_type="text",
        chunk_index=0,
        projects=projects,
        paper_doi=doi,
        paper_journal="Test Journal",
    )
    store.add_chunks([f"test content for {paper_id}"], [meta])
    if log:
        from backend.models import IngestionRecord
        log.record(IngestionRecord(
            doi=doi, paper_id=paper_id, status="success",
            chunk_count=1, title=f"Test Paper {paper_id}", filename=f"{doi.replace('/', '_')}.pdf",
        ))
    if pm:
        for p in projects:
            if p != CORE_MARKER:
                pm.add_paper(p, {
                    "doi": doi,
                    "title": f"Test Paper {paper_id}",
                    "year": 2024,
                    "journal": "Test Journal",
                    "authors": ["Test"],
                    "source": "manual",
                })


# ===========================================================================
# 1. DELETE PAPER — SINGLE PROJECT (FULL DELETE)
# ===========================================================================

class TestDeletePaperSingleProject:
    @pytest.mark.anyio
    async def test_delete_exclusive_paper_removes_chunks(self, client):
        """Deleting a paper only in one project should fully delete it."""
        from backend.ingestion.dependencies import get_store, get_ingestion_log, get_project_manager

        owner = await _register(client, "dsp_owner")
        await client.post("/projects", json={"name": "dsp-proj"}, headers=_auth(owner))

        store = get_store()
        log = get_ingestion_log()
        pm = get_project_manager()
        _seed_paper(store, "paper-excl", "10.1234/exclusive", ["dsp-proj"], log=log, pm=pm)

        # Verify paper exists
        found = store.find_paper_by_doi("10.1234/exclusive")
        assert found is not None

        resp = await client.delete(f"/papers/{found['paper_id']}", headers=_auth(owner))
        assert resp.status_code == 200
        assert resp.json().get("deleted_chunks", 0) > 0

        # Paper should be fully gone
        assert store.find_paper_by_doi("10.1234/exclusive") is None
        assert log.get_by_doi("10.1234/exclusive") is None


# ===========================================================================
# 2. DELETE PAPER — SHARED ACROSS PROJECTS (REMOVE FROM ONE)
# ===========================================================================

class TestDeletePaperShared:
    @pytest.mark.anyio
    async def test_delete_shared_paper_removes_from_one_project(self, client):
        """Deleting a shared paper should only remove it from the user's project."""
        from backend.ingestion.dependencies import get_store, get_ingestion_log, get_project_manager

        owner_a = await _register(client, "dsh_a")
        owner_b = await _register(client, "dsh_b")
        await client.post("/projects", json={"name": "dsh-proj-a"}, headers=_auth(owner_a))
        await client.post("/projects", json={"name": "dsh-proj-b"}, headers=_auth(owner_b))

        store = get_store()
        log = get_ingestion_log()
        pm = get_project_manager()
        _seed_paper(store, "paper-shared", "10.1234/shared", ["dsh-proj-a", "dsh-proj-b"], log=log, pm=pm)

        found = store.find_paper_by_doi("10.1234/shared")
        assert found is not None

        # Owner A deletes — should only remove from proj-a (must specify project for shared papers)
        resp = await client.delete(f"/papers/{found['paper_id']}?project=dsh-proj-a", headers=_auth(owner_a))
        assert resp.status_code == 200
        assert resp.json().get("removed_from") == "dsh-proj-a"

        # Paper still exists with proj-b
        still_there = store.find_paper_by_doi("10.1234/shared")
        assert still_there is not None
        assert "dsh-proj-b" in still_there["projects"]
        assert "dsh-proj-a" not in still_there["projects"]


# ===========================================================================
# 3. DELETE PROJECT — CLEANUP
# ===========================================================================

class TestDeleteProjectCleanup:
    @pytest.mark.anyio
    async def test_delete_project_removes_exclusive_papers(self, client):
        """Deleting a project should fully delete papers exclusive to it."""
        from backend.ingestion.dependencies import get_store, get_ingestion_log, get_project_manager

        admin = await _admin_token(client)
        await client.post("/projects", json={"name": "dpc-proj"}, headers=_auth(admin))

        store = get_store()
        log = get_ingestion_log()
        pm = get_project_manager()
        _seed_paper(store, "paper-proj-only", "10.1234/projonly", ["dpc-proj"], log=log, pm=pm)

        # Verify paper exists
        assert store.find_paper_by_doi("10.1234/projonly") is not None

        resp = await client.delete("/projects/dpc-proj", headers=_auth(admin))
        assert resp.status_code == 200
        assert resp.json()["deleted_papers"] == 1

        # Paper fully gone
        assert store.find_paper_by_doi("10.1234/projonly") is None
        assert log.get_by_doi("10.1234/projonly") is None

    @pytest.mark.anyio
    async def test_delete_project_keeps_shared_papers(self, client):
        """Deleting a project should keep papers that also belong to other projects."""
        from backend.ingestion.dependencies import get_store, get_ingestion_log, get_project_manager

        admin = await _admin_token(client)
        await client.post("/projects", json={"name": "dpk-del"}, headers=_auth(admin))
        await client.post("/projects", json={"name": "dpk-keep"}, headers=_auth(admin))

        store = get_store()
        log = get_ingestion_log()
        pm = get_project_manager()
        _seed_paper(store, "paper-multi", "10.1234/multi", ["dpk-del", "dpk-keep"], log=log, pm=pm)

        resp = await client.delete("/projects/dpk-del", headers=_auth(admin))
        assert resp.status_code == 200
        assert resp.json()["deleted_papers"] == 0

        # Paper still exists, only in dpk-keep
        still_there = store.find_paper_by_doi("10.1234/multi")
        assert still_there is not None
        assert "dpk-keep" in still_there["projects"]
        assert "dpk-del" not in still_there["projects"]


# ===========================================================================
# 4. BIB ENDPOINT
# ===========================================================================

SAMPLE_BIB = """\
@article{wang_carm1_2014,
    title = {CARM1 Methylates Chromatin Remodeling Factor BAF155},
    doi = {10.1016/j.ccr.2013.12.007},
    author = {Wang, Lu and Zhao, Zibo},
    year = {2014},
}

@article{no_doi_entry,
    title = {Paper Without DOI},
    author = {Smith, John},
    year = {2020},
}

@article{another_with_doi,
    title = {Another Paper},
    doi = {10.1038/ncomms15571},
    author = {Shishkova, Evgenia},
    year = {2017},
}
"""


class TestBibEndpoint:
    @pytest.mark.anyio
    async def test_bib_parses_entries_and_extracts_dois(self, client):
        """POST /papers/bib should parse .bib and return entries with DOIs."""
        token = await _register(client, "bib_user")
        await client.post("/projects", json={"name": "bib-proj"}, headers=_auth(token))

        resp = await client.post(
            "/papers/bib",
            files={"file": ("test.bib", SAMPLE_BIB.encode(), "application/octet-stream")},
            headers=_auth(token),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["entries"]) == 3

        dois = [e["doi"] for e in data["entries"] if e["doi"]]
        assert len(dois) == 2
        assert "10.1016/j.ccr.2013.12.007" in dois
        assert "10.1038/ncomms15571" in dois

        # Entry without DOI should have doi=None
        no_doi = [e for e in data["entries"] if e["doi"] is None]
        assert len(no_doi) == 1
        assert "Without DOI" in no_doi[0]["title"]

    @pytest.mark.anyio
    async def test_bib_no_auth_401(self, client):
        """POST /papers/bib without auth should 401."""
        resp = await client.post(
            "/papers/bib",
            files={"file": ("test.bib", b"@article{x, title={T}}", "application/octet-stream")},
        )
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_bib_wrong_extension_400(self, client):
        """POST /papers/bib with non-.bib file should 400."""
        token = await _register(client, "bib_ext_user")
        resp = await client.post(
            "/papers/bib",
            files={"file": ("test.txt", b"not a bib", "text/plain")},
            headers=_auth(token),
        )
        assert resp.status_code == 400

    @pytest.mark.anyio
    async def test_bib_empty_file(self, client):
        """POST /papers/bib with empty .bib should return empty entries."""
        token = await _register(client, "bib_empty_user")
        resp = await client.post(
            "/papers/bib",
            files={"file": ("empty.bib", b"", "application/octet-stream")},
            headers=_auth(token),
        )
        assert resp.status_code == 200
        assert resp.json()["entries"] == []


# ===========================================================================
# 5. PDF UPLOAD EXTENSION CHECK
# ===========================================================================

class TestPdfExtensionCheck:
    @pytest.mark.anyio
    async def test_upload_non_pdf_400(self, client):
        """POST /papers with a non-PDF file should 400."""
        token = await _register(client, "ext_user")
        await client.post("/projects", json={"name": "ext-proj"}, headers=_auth(token))
        resp = await client.post(
            "/papers?project=ext-proj",
            files={"file": ("test.txt", b"not a pdf", "text/plain")},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "PDF" in resp.json()["detail"]
