import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


@pytest.fixture
def client():
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.anyio
async def test_create_project(client):
    resp = await client.post("/projects", json={"name": "test-proj", "description": "A test"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "test-proj"


@pytest.mark.anyio
async def test_list_projects(client):
    await client.post("/projects", json={"name": "p1"})
    resp = await client.get("/projects")
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
