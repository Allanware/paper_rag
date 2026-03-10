# Authentication & Authorization Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add user authentication (JWT + SQLite) and role-based authorization so the app can go public with proper access control.

**Architecture:** SQLite database (`data/users.db`) stores users and project memberships. JWT tokens (7-day expiry) issued on login/register, sent via `Authorization: Bearer` header. FastAPI dependencies enforce auth on protected routes. Frontend uses AuthContext with localStorage token and axios interceptor.

**Tech Stack:** python-jose[cryptography], passlib[bcrypt], SQLite3 (stdlib), React Context API

---

### Task 1: Add Python Dependencies

**Files:**
- Modify: `pyproject.toml:5-17`
- Modify: `.env.example`

**Step 1: Add auth dependencies to pyproject.toml**

In `pyproject.toml`, add to the `dependencies` list:

```python
    "python-jose[cryptography]>=3.3",
    "passlib[bcrypt]>=1.7",
```

**Step 2: Add new env vars to .env.example**

Append to `.env.example`:

```
# Auth
JWT_SECRET=change-me-to-a-random-secret
ADMIN_USERNAME=admin
ADMIN_PASSWORD=change-me
```

**Step 3: Add config vars to Settings**

In `backend/config.py`, add three fields to `Settings` class (after line 22):

```python
    jwt_secret: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
```

Add a property for the DB path (after line 48):

```python
    @property
    def users_db_path(self) -> Path:
        return self.data_dir / "users.db"
```

**Step 4: Install dependencies**

Run: `uv sync`
Expected: resolves and installs python-jose and passlib

**Step 5: Commit**

```bash
git add pyproject.toml .env.example backend/config.py uv.lock
git commit -m "feat: add auth dependencies and config vars (JWT, passlib, SQLite)"
```

---

### Task 2: Auth Database Layer (`backend/auth/database.py`)

**Files:**
- Create: `backend/auth/__init__.py`
- Create: `backend/auth/database.py`
- Test: `tests/test_auth_database.py`

**Step 1: Write the failing tests**

Create `tests/test_auth_database.py`:

```python
from __future__ import annotations

import pytest
from backend.auth.database import AuthDB


@pytest.fixture
def db(tmp_path):
    return AuthDB(tmp_path / "users.db")


def test_create_user(db):
    user = db.create_user("alice", "password123")
    assert user["username"] == "alice"
    assert user["is_admin"] is False
    assert "id" in user
    assert "password_hash" not in user


def test_create_duplicate_user(db):
    db.create_user("alice", "pw")
    with pytest.raises(ValueError, match="already exists"):
        db.create_user("alice", "pw2")


def test_authenticate_success(db):
    db.create_user("alice", "secret")
    user = db.authenticate("alice", "secret")
    assert user is not None
    assert user["username"] == "alice"


def test_authenticate_wrong_password(db):
    db.create_user("alice", "secret")
    assert db.authenticate("alice", "wrong") is None


def test_authenticate_nonexistent(db):
    assert db.authenticate("nobody", "pw") is None


def test_get_user_by_id(db):
    created = db.create_user("alice", "pw")
    found = db.get_user(created["id"])
    assert found is not None
    assert found["username"] == "alice"


def test_seed_admin(db):
    db.seed_admin("admin", "adminpw")
    user = db.authenticate("admin", "adminpw")
    assert user is not None
    assert user["is_admin"] is True


def test_seed_admin_idempotent(db):
    db.seed_admin("admin", "pw1")
    db.seed_admin("admin", "pw2")  # should not raise, updates password
    user = db.authenticate("admin", "pw2")
    assert user is not None
    assert user["is_admin"] is True


def test_add_project_member(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("my-proj", user["id"], is_creator=True)
    members = db.list_project_members("my-proj")
    assert len(members) == 1
    assert members[0]["username"] == "alice"
    assert members[0]["is_creator"] is True


def test_add_duplicate_member(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("proj", user["id"])
    with pytest.raises(ValueError, match="already a member"):
        db.add_project_member("proj", user["id"])


def test_remove_project_member(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("proj", user["id"])
    db.remove_project_member("proj", user["id"])
    assert db.list_project_members("proj") == []


def test_is_project_member(db):
    user = db.create_user("alice", "pw")
    assert db.is_project_member("proj", user["id"]) is False
    db.add_project_member("proj", user["id"])
    assert db.is_project_member("proj", user["id"]) is True


def test_is_project_creator(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("proj", user["id"], is_creator=True)
    assert db.is_project_creator("proj", user["id"]) is True


def test_get_user_projects(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("proj1", user["id"], is_creator=True)
    db.add_project_member("proj2", user["id"])
    projects = db.get_user_projects(user["id"])
    assert set(projects) == {"proj1", "proj2"}


def test_delete_project_members(db):
    u1 = db.create_user("alice", "pw")
    u2 = db.create_user("bob", "pw")
    db.add_project_member("proj", u1["id"], is_creator=True)
    db.add_project_member("proj", u2["id"])
    db.delete_project_members("proj")
    assert db.list_project_members("proj") == []


def test_get_user_by_username(db):
    db.create_user("alice", "pw")
    user = db.get_user_by_username("alice")
    assert user is not None
    assert user["username"] == "alice"
    assert db.get_user_by_username("nobody") is None
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_auth_database.py -v`
Expected: ImportError — `backend.auth.database` does not exist

**Step 3: Create the auth package and database module**

Create `backend/auth/__init__.py` (empty file).

Create `backend/auth/database.py`:

```python
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from passlib.hash import bcrypt


class AuthDB:
    """SQLite-backed user and project membership store."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._create_tables()

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                username      TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                is_admin      BOOLEAN DEFAULT 0,
                created_at    TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS project_members (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name  TEXT NOT NULL,
                user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                is_creator    BOOLEAN DEFAULT 0,
                added_at      TEXT NOT NULL,
                UNIQUE(project_name, user_id)
            );
        """)

    def create_user(self, username: str, password: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        hashed = bcrypt.hash(password)
        try:
            cur = self._conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, created_at) VALUES (?, ?, 0, ?)",
                (username, hashed, now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError(f"User '{username}' already exists")
        return {"id": cur.lastrowid, "username": username, "is_admin": False, "created_at": now}

    def authenticate(self, username: str, password: str) -> dict | None:
        row = self._conn.execute(
            "SELECT id, username, password_hash, is_admin, created_at FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if row is None or not bcrypt.verify(password, row["password_hash"]):
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def get_user(self, user_id: int) -> dict | None:
        row = self._conn.execute(
            "SELECT id, username, is_admin, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def get_user_by_username(self, username: str) -> dict | None:
        row = self._conn.execute(
            "SELECT id, username, is_admin, created_at FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def seed_admin(self, username: str, password: str) -> None:
        hashed = bcrypt.hash(password)
        now = datetime.now(timezone.utc).isoformat()
        existing = self._conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            self._conn.execute(
                "UPDATE users SET password_hash = ?, is_admin = 1 WHERE username = ?",
                (hashed, username),
            )
        else:
            self._conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, created_at) VALUES (?, ?, 1, ?)",
                (username, hashed, now),
            )
        self._conn.commit()

    # ── Project membership ──

    def add_project_member(self, project_name: str, user_id: int, *, is_creator: bool = False) -> None:
        now = datetime.now(timezone.utc).isoformat()
        try:
            self._conn.execute(
                "INSERT INTO project_members (project_name, user_id, is_creator, added_at) VALUES (?, ?, ?, ?)",
                (project_name, user_id, is_creator, now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError(f"User {user_id} is already a member of '{project_name}'")

    def remove_project_member(self, project_name: str, user_id: int) -> None:
        self._conn.execute(
            "DELETE FROM project_members WHERE project_name = ? AND user_id = ?",
            (project_name, user_id),
        )
        self._conn.commit()

    def list_project_members(self, project_name: str) -> list[dict]:
        rows = self._conn.execute(
            """SELECT u.id, u.username, u.is_admin, pm.is_creator, pm.added_at
               FROM project_members pm JOIN users u ON pm.user_id = u.id
               WHERE pm.project_name = ?
               ORDER BY pm.added_at""",
            (project_name,),
        ).fetchall()
        return [
            {"id": r["id"], "username": r["username"], "is_admin": bool(r["is_admin"]),
             "is_creator": bool(r["is_creator"]), "added_at": r["added_at"]}
            for r in rows
        ]

    def is_project_member(self, project_name: str, user_id: int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM project_members WHERE project_name = ? AND user_id = ?",
            (project_name, user_id),
        ).fetchone()
        return row is not None

    def is_project_creator(self, project_name: str, user_id: int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM project_members WHERE project_name = ? AND user_id = ? AND is_creator = 1",
            (project_name, user_id),
        ).fetchone()
        return row is not None

    def get_user_projects(self, user_id: int) -> list[str]:
        rows = self._conn.execute(
            "SELECT project_name FROM project_members WHERE user_id = ? ORDER BY project_name",
            (user_id,),
        ).fetchall()
        return [r["project_name"] for r in rows]

    def delete_project_members(self, project_name: str) -> None:
        self._conn.execute("DELETE FROM project_members WHERE project_name = ?", (project_name,))
        self._conn.commit()
```

**Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_auth_database.py -v`
Expected: All tests PASS

**Step 5: Commit**

```bash
git add backend/auth/ tests/test_auth_database.py
git commit -m "feat: auth database layer — users, membership, admin seeding"
```

---

### Task 3: JWT Token Utilities and Auth Dependencies

**Files:**
- Create: `backend/auth/tokens.py`
- Create: `backend/auth/dependencies.py`
- Test: `tests/test_auth_tokens.py`

**Step 1: Write the failing tests**

Create `tests/test_auth_tokens.py`:

```python
from __future__ import annotations

import pytest
from backend.auth.tokens import create_token, decode_token


def test_create_and_decode():
    token = create_token(user_id=1, username="alice", is_admin=False, secret="testsecret")
    payload = decode_token(token, secret="testsecret")
    assert payload["sub"] == 1
    assert payload["username"] == "alice"
    assert payload["is_admin"] is False


def test_decode_invalid_token():
    assert decode_token("garbage", secret="testsecret") is None


def test_decode_wrong_secret():
    token = create_token(user_id=1, username="alice", is_admin=False, secret="secret1")
    assert decode_token(token, secret="secret2") is None


def test_admin_flag():
    token = create_token(user_id=1, username="admin", is_admin=True, secret="s")
    payload = decode_token(token, secret="s")
    assert payload["is_admin"] is True
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_auth_tokens.py -v`
Expected: ImportError

**Step 3: Implement token utilities**

Create `backend/auth/tokens.py`:

```python
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt

ALGORITHM = "HS256"
EXPIRE_DAYS = 7


def create_token(*, user_id: int, username: str, is_admin: bool, secret: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(days=EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "username": username,
        "is_admin": is_admin,
        "exp": expire,
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_token(token: str, *, secret: str) -> dict | None:
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None
```

**Step 4: Implement FastAPI dependencies**

Create `backend/auth/dependencies.py`:

```python
from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.auth.tokens import decode_token
from backend.config import settings

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_token(credentials.credentials, secret=settings.jwt_secret)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    return payload


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    if credentials is None:
        return None
    payload = decode_token(credentials.credentials, secret=settings.jwt_secret)
    return payload  # None if invalid — treat as anonymous


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user
```

**Step 5: Run tests**

Run: `uv run pytest tests/test_auth_tokens.py -v`
Expected: All PASS

**Step 6: Commit**

```bash
git add backend/auth/tokens.py backend/auth/dependencies.py tests/test_auth_tokens.py
git commit -m "feat: JWT token create/decode and FastAPI auth dependencies"
```

---

### Task 4: Auth Singleton + Startup Seeding

**Files:**
- Modify: `backend/ingestion/dependencies.py` (add auth_db singleton)
- Modify: `backend/main.py` (seed admin on startup, disable Telegram)

**Step 1: Add AuthDB singleton to dependencies**

In `backend/ingestion/dependencies.py`, add at the top-level (alongside existing singletons):

```python
from backend.auth.database import AuthDB

_auth_db: AuthDB | None = None

def get_auth_db() -> AuthDB:
    global _auth_db
    if _auth_db is None:
        from backend.config import settings
        _auth_db = AuthDB(settings.users_db_path)
    return _auth_db
```

**Step 2: Modify `backend/main.py` lifespan**

Replace the entire Telegram bot startup block in `lifespan()` (lines 43-75) with:

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Seed admin user on startup
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)
    yield
```

Remove the Telegram imports and globals at the top (`_bot_app`, `_bot_lock_fd`, `_BOT_INIT_RETRIES`, `_BOT_INIT_DELAY`, `_BOT_LOCK_PATH`, `_try_acquire_bot_lock`).

**Step 3: Add auth router to main.py**

After the existing router includes (line 90), add:

```python
from backend.auth.router import router as auth_router
app.include_router(auth_router)
```

(The auth router will be created in Task 5.)

**Step 4: Add `/auth` proxy to Vite config**

In `frontend/vite.config.ts`, add to the proxy object:

```typescript
      "/auth": "http://localhost:8001",
```

**Step 5: Commit**

```bash
git add backend/ingestion/dependencies.py backend/main.py frontend/vite.config.ts
git commit -m "feat: auth DB singleton, admin seeding on startup, disable Telegram bot"
```

---

### Task 5: Auth Router (Register / Login / Me)

**Files:**
- Create: `backend/auth/router.py`
- Test: `tests/test_auth_api.py`

**Step 1: Write the failing tests**

Create `tests/test_auth_api.py`:

```python
from __future__ import annotations

import os
import pytest
from httpx import AsyncClient, ASGITransport

# Set test config before importing app
os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.main import app


@pytest.fixture
def client():
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_register(client):
    resp = await client.post("/auth/register", json={"username": "alice", "password": "secret123"})
    assert resp.status_code == 200
    data = resp.json()
    assert "token" in data
    assert data["user"]["username"] == "alice"


@pytest.mark.anyio
async def test_register_duplicate(client):
    await client.post("/auth/register", json={"username": "bob", "password": "pw"})
    resp = await client.post("/auth/register", json={"username": "bob", "password": "pw2"})
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_login(client):
    await client.post("/auth/register", json={"username": "carol", "password": "pw"})
    resp = await client.post("/auth/login", json={"username": "carol", "password": "pw"})
    assert resp.status_code == 200
    assert "token" in resp.json()


@pytest.mark.anyio
async def test_login_wrong_password(client):
    await client.post("/auth/register", json={"username": "dave", "password": "pw"})
    resp = await client.post("/auth/login", json={"username": "dave", "password": "wrong"})
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_me(client):
    reg = await client.post("/auth/register", json={"username": "eve", "password": "pw"})
    token = reg.json()["token"]
    resp = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["username"] == "eve"


@pytest.mark.anyio
async def test_me_no_token(client):
    resp = await client.get("/auth/me")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_admin_login(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["user"]["is_admin"] is True
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_auth_api.py -v`
Expected: ImportError — `backend.auth.router` does not exist

**Step 3: Implement the auth router**

Create `backend/auth/router.py`:

```python
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel

from backend.auth.dependencies import get_current_user
from backend.auth.tokens import create_token
from backend.config import settings
from backend.ingestion.dependencies import get_auth_db

router = APIRouter(prefix="/auth", tags=["auth"])


class AuthRequest(BaseModel):
    username: str
    password: str


@router.post("/register")
def register(req: AuthRequest):
    db = get_auth_db()
    try:
        user = db.create_user(req.username, req.password)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already taken")
    token = create_token(
        user_id=user["id"], username=user["username"],
        is_admin=user["is_admin"], secret=settings.jwt_secret,
    )
    return {"token": token, "user": user}


@router.post("/login")
def login(req: AuthRequest):
    db = get_auth_db()
    user = db.authenticate(req.username, req.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_token(
        user_id=user["id"], username=user["username"],
        is_admin=user["is_admin"], secret=settings.jwt_secret,
    )
    return {"token": token, "user": user}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return user
```

**Step 4: Run tests**

Run: `uv run pytest tests/test_auth_api.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/auth/router.py tests/test_auth_api.py
git commit -m "feat: auth API — register, login, me endpoints"
```

---

### Task 6: Protect Management Endpoints (Projects + Papers)

**Files:**
- Modify: `backend/management/router.py`
- Test: `tests/test_auth_management.py`

**Step 1: Write the failing tests**

Create `tests/test_auth_management.py`:

```python
from __future__ import annotations

import os
import pytest
from httpx import AsyncClient, ASGITransport

os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.main import app


@pytest.fixture
def client():
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


async def _register(client, username="testuser", password="pw"):
    resp = await client.post("/auth/register", json={"username": username, "password": password})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_list_projects_requires_auth(client):
    resp = await client.get("/projects")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_create_project_requires_auth(client):
    resp = await client.post("/projects", json={"name": "p1"})
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_create_project_adds_creator_membership(client):
    token = await _register(client, "creator1")
    resp = await client.post("/projects", json={"name": "my-proj"}, headers=_auth(token))
    assert resp.status_code == 200
    # Creator should see this project in their list
    resp2 = await client.get("/projects", headers=_auth(token))
    names = [p["name"] for p in resp2.json()]
    assert "my-proj" in names


@pytest.mark.anyio
async def test_non_member_cannot_see_project(client):
    token1 = await _register(client, "user-a")
    token2 = await _register(client, "user-b")
    await client.post("/projects", json={"name": "secret-proj"}, headers=_auth(token1))
    resp = await client.get("/projects", headers=_auth(token2))
    names = [p["name"] for p in resp.json()]
    assert "secret-proj" not in names


@pytest.mark.anyio
async def test_admin_sees_all_projects(client):
    token = await _register(client, "user-c")
    await client.post("/projects", json={"name": "hidden-proj"}, headers=_auth(token))
    admin = await _admin_token(client)
    resp = await client.get("/projects", headers=_auth(admin))
    names = [p["name"] for p in resp.json()]
    assert "hidden-proj" in names


@pytest.mark.anyio
async def test_delete_project_creator_only(client):
    token1 = await _register(client, "owner1")
    token2 = await _register(client, "other1")
    await client.post("/projects", json={"name": "del-proj"}, headers=_auth(token1))
    # Non-member cannot delete
    resp = await client.delete("/projects/del-proj", headers=_auth(token2))
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_delete_project_admin_can(client):
    token = await _register(client, "owner2")
    await client.post("/projects", json={"name": "admin-del"}, headers=_auth(token))
    admin = await _admin_token(client)
    resp = await client.delete("/projects/admin-del", headers=_auth(admin))
    assert resp.status_code == 200
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_auth_management.py -v`
Expected: Tests fail (endpoints don't require auth yet)

**Step 3: Add auth to management router**

Modify `backend/management/router.py`. Add imports at top:

```python
from fastapi import Depends
from backend.auth.dependencies import get_current_user, get_optional_user, require_admin
from backend.ingestion.dependencies import get_auth_db
```

Modify each endpoint:

**`list_projects`** — filter by user's memberships:
```python
@router.get("/projects")
async def list_projects(user: dict = Depends(get_current_user)):
    from backend.ingestion.dependencies import get_project_manager
    pm = get_project_manager()
    all_projects = pm.list_all()
    if user.get("is_admin"):
        return all_projects
    db = get_auth_db()
    user_projects = set(db.get_user_projects(user["sub"]))
    return [p for p in all_projects if p["name"] in user_projects]
```

**`create_project`** — auto-add creator as member:
```python
@router.post("/projects")
async def create_project(req: CreateProjectRequest, user: dict = Depends(get_current_user)):
    from backend.ingestion.dependencies import get_project_manager
    pm = get_project_manager()
    result = pm.create(req.name, req.description or "")
    db = get_auth_db()
    db.add_project_member(req.name, user["sub"], is_creator=True)
    return result
```

**`delete_project`** — creator or admin only, also clean up memberships:
```python
@router.delete("/projects/{name}")
async def delete_project(name: str, user: dict = Depends(get_current_user)):
    from backend.ingestion.dependencies import get_project_manager
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can delete")
    pm = get_project_manager()
    deleted = pm.delete(name)
    if deleted:
        db.delete_project_members(name)
    return {"deleted": deleted}
```

**`list_papers`** — add auth based on scope:
```python
@router.get("/papers")
async def list_papers(
    project: str | None = None,
    scope: str | None = None,
    user: dict | None = Depends(get_optional_user),
):
    db = get_auth_db()
    # Core-only or no filter with no scope: anonymous OK
    if scope == "core" or (project is None and scope is None and user is None):
        # Anonymous can only see core
        return _build_paper_list(scope="core") if user is None else _build_paper_list(project=project, scope=scope)
    # Project scope requires membership
    if project is not None:
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        if not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
        return _build_paper_list(project=project)
    # "all" scope (no project, no scope filter) — return core + user's projects
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if user.get("is_admin"):
        return _build_paper_list()
    user_projects = db.get_user_projects(user["sub"])
    papers = _build_paper_list(scope="core")
    for proj_name in user_projects:
        proj_papers = _build_paper_list(project=proj_name)
        # Add only non-core papers from this project (core already included)
        seen_ids = {p["paper_id"] for p in papers}
        for p in proj_papers:
            if p["paper_id"] not in seen_ids:
                papers.append(p)
                seen_ids.add(p["paper_id"])
    return papers
```

**`delete_paper`** — determine if core or project paper, enforce rules:
```python
@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str, user: dict = Depends(get_current_user)):
    from backend.ingestion.dependencies import get_ingestion_log, get_store, get_bm25, get_catalog, get_project_manager
    log = get_ingestion_log()
    db = get_auth_db()

    # Find which group this paper belongs to
    record = log.get_by_paper_id(paper_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Paper not found")

    # Check if it's a core paper
    catalog = get_catalog()
    is_core = any(
        (e.get("doi", "").lower().strip() == record.doi.lower().strip())
        for e in catalog.list_papers()
    ) if record.doi else False

    if is_core:
        if not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Only admin can delete core papers")
    else:
        # Project paper — find which project(s) it belongs to and check membership
        pm = get_project_manager()
        member_of_any = False
        for proj in pm.list_all():
            proj_dois = pm.get_paper_dois(proj["name"])
            if record.doi and record.doi.lower().strip() in [d.lower().strip() for d in proj_dois]:
                if user.get("is_admin") or db.is_project_member(proj["name"], user["sub"]):
                    member_of_any = True
                    break
        if not member_of_any:
            raise HTTPException(status_code=403, detail="Not authorized to delete this paper")

    # Proceed with deletion (existing logic)
    store = get_store()
    bm25 = get_bm25()
    deleted_ids = store.delete_paper(paper_id)
    bm25.remove_documents(deleted_ids)
    if record.doi:
        catalog.remove_paper(record.doi)
        pm = get_project_manager()
        pm.remove_paper_from_all(record.doi)
    log.remove(paper_id)
    if record.filename:
        from backend.config import settings
        pdf = settings.raw_dir / record.filename
        if pdf.exists():
            pdf.unlink()
    return {"paper_id": paper_id, "deleted_chunks": len(deleted_ids)}
```

**Step 4: Run tests**

Run: `uv run pytest tests/test_auth_management.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/management/router.py tests/test_auth_management.py
git commit -m "feat: protect management endpoints with auth — projects filtered by membership"
```

---

### Task 7: Protect Ingestion Endpoints

**Files:**
- Modify: `backend/ingestion/router.py`

**Step 1: Add auth to upload endpoints**

In `backend/ingestion/router.py`, add imports:

```python
from fastapi import Depends
from backend.auth.dependencies import get_current_user, require_admin
from backend.ingestion.dependencies import get_auth_db
```

Modify `upload_pdf` signature (around line 294):

```python
async def upload_pdf(
    file: UploadFile = File(...),
    project: str | None = Query(None),
    core: bool = Query(False),
    force: bool = Query(False),
    user: dict = Depends(get_current_user),
):
```

Add authorization check at the start of the function body:

```python
    db = get_auth_db()
    if core and not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admin can add to core library")
    if project and not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
        raise HTTPException(status_code=403, detail="Not a member of this project")
```

Modify `add_by_doi` similarly (around line 331):

```python
async def add_by_doi(body: dict, user: dict = Depends(get_current_user)):
```

Add the same authorization check at the start.

**Step 2: Run existing tests to check nothing breaks**

Run: `uv run pytest tests/ -v`
Expected: Auth tests pass, existing tests may need JWT env vars — update `tests/test_api.py` to set `os.environ["JWT_SECRET"] = "test"` at top.

**Step 3: Commit**

```bash
git add backend/ingestion/router.py
git commit -m "feat: protect ingestion endpoints — admin for core, member for project"
```

---

### Task 8: Protect Query Endpoint

**Files:**
- Modify: `backend/retrieval/router.py`

**Step 1: Add optional auth to query**

In `backend/retrieval/router.py`, add imports:

```python
from fastapi import Depends
from backend.auth.dependencies import get_optional_user
from backend.ingestion.dependencies import get_auth_db
```

Modify the `query` function signature to accept optional user:

```python
async def query(req: QueryRequest, user: dict | None = Depends(get_optional_user)):
```

Add authorization check at the start of the function body:

```python
    # Project queries require membership
    if req.project:
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        db = get_auth_db()
        if not user.get("is_admin") and not db.is_project_member(req.project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
    # Core-only or unscoped queries are allowed for anonymous users
```

**Step 2: Commit**

```bash
git add backend/retrieval/router.py
git commit -m "feat: protect query endpoint — project queries require membership"
```

---

### Task 9: Member Management Endpoints

**Files:**
- Modify: `backend/management/router.py` (add member endpoints)
- Test: `tests/test_auth_members.py`

**Step 1: Write the failing tests**

Create `tests/test_auth_members.py`:

```python
from __future__ import annotations

import os
import pytest
from httpx import AsyncClient, ASGITransport

os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.main import app


@pytest.fixture
def client():
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


async def _register(client, username, password="pw"):
    resp = await client.post("/auth/register", json={"username": username, "password": password})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_list_members(client):
    token = await _register(client, "mem-owner")
    await client.post("/projects", json={"name": "mem-proj"}, headers=_auth(token))
    resp = await client.get("/projects/mem-proj/members", headers=_auth(token))
    assert resp.status_code == 200
    members = resp.json()
    assert any(m["username"] == "mem-owner" for m in members)


@pytest.mark.anyio
async def test_add_member(client):
    owner_token = await _register(client, "add-owner")
    await _register(client, "add-member")
    await client.post("/projects", json={"name": "add-proj"}, headers=_auth(owner_token))
    resp = await client.post(
        "/projects/add-proj/members",
        json={"username": "add-member"},
        headers=_auth(owner_token),
    )
    assert resp.status_code == 200
    members_resp = await client.get("/projects/add-proj/members", headers=_auth(owner_token))
    usernames = [m["username"] for m in members_resp.json()]
    assert "add-member" in usernames


@pytest.mark.anyio
async def test_non_creator_cannot_add_member(client):
    owner = await _register(client, "nc-owner")
    member_token = await _register(client, "nc-member")
    await _register(client, "nc-target")
    await client.post("/projects", json={"name": "nc-proj"}, headers=_auth(owner))
    # Add nc-member to project first
    await client.post("/projects/nc-proj/members", json={"username": "nc-member"}, headers=_auth(owner))
    # nc-member tries to add nc-target — should fail
    resp = await client.post(
        "/projects/nc-proj/members",
        json={"username": "nc-target"},
        headers=_auth(member_token),
    )
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_remove_member(client):
    owner = await _register(client, "rm-owner")
    await _register(client, "rm-member")
    await client.post("/projects", json={"name": "rm-proj"}, headers=_auth(owner))
    await client.post("/projects/rm-proj/members", json={"username": "rm-member"}, headers=_auth(owner))
    # Get member user_id
    members = (await client.get("/projects/rm-proj/members", headers=_auth(owner))).json()
    member_id = next(m["id"] for m in members if m["username"] == "rm-member")
    resp = await client.delete(f"/projects/rm-proj/members/{member_id}", headers=_auth(owner))
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_non_member_cannot_list_members(client):
    owner = await _register(client, "vis-owner")
    outsider = await _register(client, "vis-outsider")
    await client.post("/projects", json={"name": "vis-proj"}, headers=_auth(owner))
    resp = await client.get("/projects/vis-proj/members", headers=_auth(outsider))
    assert resp.status_code == 403
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_auth_members.py -v`
Expected: 404 — endpoints don't exist yet

**Step 3: Add member endpoints to management router**

In `backend/management/router.py`, add these endpoints:

```python
class AddMemberRequest(BaseModel):
    username: str


@router.get("/projects/{name}/members")
async def list_members(name: str, user: dict = Depends(get_current_user)):
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_member(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Not a member of this project")
    return db.list_project_members(name)


@router.post("/projects/{name}/members")
async def add_member(name: str, req: AddMemberRequest, user: dict = Depends(get_current_user)):
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can add members")
    target = db.get_user_by_username(req.username)
    if target is None:
        raise HTTPException(status_code=404, detail=f"User '{req.username}' not found")
    try:
        db.add_project_member(name, target["id"])
    except ValueError:
        raise HTTPException(status_code=409, detail="User is already a member")
    return {"added": req.username}


@router.delete("/projects/{name}/members/{user_id}")
async def remove_member(name: str, user_id: int, user: dict = Depends(get_current_user)):
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can remove members")
    db.remove_project_member(name, user_id)
    return {"removed": user_id}
```

**Step 4: Run tests**

Run: `uv run pytest tests/test_auth_members.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/management/router.py tests/test_auth_members.py
git commit -m "feat: member management endpoints — list, add, remove members"
```

---

### Task 10: Frontend — Auth Context and API Client

**Files:**
- Create: `frontend/src/contexts/AuthContext.tsx`
- Modify: `frontend/src/api.ts`

**Step 1: Create AuthContext**

Create `frontend/src/contexts/AuthContext.tsx`:

```tsx
import { createContext, useContext, useState, useEffect, ReactNode } from "react";
import api from "../api";

interface User {
  id: number;
  username: string;
  is_admin: boolean;
}

interface AuthContextValue {
  user: User | null;
  token: string | null;
  login: (username: string, password: string) => Promise<void>;
  register: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const TOKEN_KEY = "auth_token";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));

  useEffect(() => {
    if (token) {
      api.get("/auth/me", { headers: { Authorization: `Bearer ${token}` } })
        .then(res => setUser(res.data))
        .catch(() => { setToken(null); localStorage.removeItem(TOKEN_KEY); });
    }
  }, [token]);

  const login = async (username: string, password: string) => {
    const res = await api.post("/auth/login", { username, password });
    const { token: t, user: u } = res.data;
    localStorage.setItem(TOKEN_KEY, t);
    setToken(t);
    setUser(u);
  };

  const register = async (username: string, password: string) => {
    const res = await api.post("/auth/register", { username, password });
    const { token: t, user: u } = res.data;
    localStorage.setItem(TOKEN_KEY, t);
    setToken(t);
    setUser(u);
  };

  const logout = () => {
    localStorage.removeItem(TOKEN_KEY);
    setToken(null);
    setUser(null);
  };

  return (
    <AuthContext.Provider value={{ user, token, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
```

**Step 2: Add axios interceptor to api.ts**

In `frontend/src/api.ts`, add after `const api = axios.create(...)`:

```typescript
// Attach auth token to every request
api.interceptors.request.use((config) => {
  const token = localStorage.getItem("auth_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});
```

Add auth API functions to the default export:

```typescript
  loginUser: (username: string, password: string) =>
    api.post("/auth/login", { username, password }).then(r => r.data),

  registerUser: (username: string, password: string) =>
    api.post("/auth/register", { username, password }).then(r => r.data),

  getMe: () => api.get("/auth/me").then(r => r.data),

  // Members
  listMembers: (project: string) =>
    api.get(`/projects/${project}/members`).then(r => r.data),

  addMember: (project: string, username: string) =>
    api.post(`/projects/${project}/members`, { username }).then(r => r.data),

  removeMember: (project: string, userId: number) =>
    api.delete(`/projects/${project}/members/${userId}`).then(r => r.data),
```

**Step 3: Commit**

```bash
git add frontend/src/contexts/AuthContext.tsx frontend/src/api.ts
git commit -m "feat: frontend AuthContext and API auth interceptor"
```

---

### Task 11: Frontend — Login and Register Pages

**Files:**
- Create: `frontend/src/pages/LoginPage.tsx`
- Create: `frontend/src/pages/RegisterPage.tsx`
- Modify: `frontend/src/index.css` (add auth form styles)

**Step 1: Create LoginPage**

Create `frontend/src/pages/LoginPage.tsx`:

```tsx
import { useState, FormEvent } from "react";
import { useNavigate, Link } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await login(username, password);
      navigate("/");
    } catch (err: any) {
      setError(err.response?.data?.detail || "Login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <form className="auth-form" onSubmit={handleSubmit}>
        <h2>Log in</h2>
        {error && <div className="status-banner error">{error}</div>}
        <label>
          Username
          <input type="text" value={username} onChange={e => setUsername(e.target.value)} required autoFocus />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} required />
        </label>
        <button type="submit" disabled={loading}>{loading ? "Logging in..." : "Log in"}</button>
        <p className="auth-link">Don't have an account? <Link to="/register">Register</Link></p>
      </form>
    </div>
  );
}
```

**Step 2: Create RegisterPage**

Create `frontend/src/pages/RegisterPage.tsx`:

```tsx
import { useState, FormEvent } from "react";
import { useNavigate, Link } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    if (password !== confirm) {
      setError("Passwords do not match");
      return;
    }
    setLoading(true);
    try {
      await register(username, password);
      navigate("/");
    } catch (err: any) {
      setError(err.response?.data?.detail || "Registration failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <form className="auth-form" onSubmit={handleSubmit}>
        <h2>Create account</h2>
        {error && <div className="status-banner error">{error}</div>}
        <label>
          Username
          <input type="text" value={username} onChange={e => setUsername(e.target.value)} required autoFocus />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} required />
        </label>
        <label>
          Confirm password
          <input type="password" value={confirm} onChange={e => setConfirm(e.target.value)} required />
        </label>
        <button type="submit" disabled={loading}>{loading ? "Creating..." : "Create account"}</button>
        <p className="auth-link">Already have an account? <Link to="/login">Log in</Link></p>
      </form>
    </div>
  );
}
```

**Step 3: Add CSS styles**

Append to `frontend/src/index.css`:

```css
/* Auth pages */
.auth-page {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 60vh;
}

.auth-form {
  width: 100%;
  max-width: 360px;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.auth-form h2 {
  margin: 0 0 0.5rem;
}

.auth-form label {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-size: 0.875rem;
  font-weight: 500;
}

.auth-form input {
  padding: 0.5rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 0.875rem;
}

.auth-form button {
  padding: 0.5rem;
  background: var(--accent, #2563eb);
  color: #fff;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  cursor: pointer;
}

.auth-form button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.auth-link {
  text-align: center;
  font-size: 0.8125rem;
  color: var(--text-secondary, #6b7280);
}

.auth-link a {
  color: var(--accent, #2563eb);
}

/* User header section */
.user-header {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin-left: auto;
  font-size: 0.8125rem;
}

.user-header .admin-badge {
  background: var(--accent, #2563eb);
  color: #fff;
  padding: 0.125rem 0.5rem;
  border-radius: 9999px;
  font-size: 0.6875rem;
  font-weight: 600;
}

.user-header button {
  background: none;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.25rem 0.625rem;
  cursor: pointer;
  font-size: 0.8125rem;
}
```

**Step 4: Commit**

```bash
git add frontend/src/pages/LoginPage.tsx frontend/src/pages/RegisterPage.tsx frontend/src/index.css
git commit -m "feat: login and register pages with form styles"
```

---

### Task 12: Frontend — App Shell with Auth-Aware Navigation

**Files:**
- Modify: `frontend/src/App.tsx`

**Step 1: Update App.tsx with auth-aware routing**

Replace `frontend/src/App.tsx` entirely:

```tsx
import { BrowserRouter, Routes, Route, NavLink, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { ProjectProvider } from "./contexts/ProjectContext";
import QueryPage from "./pages/QueryPage";
import UploadPage from "./pages/UploadPage";
import LibraryPage from "./pages/LibraryPage";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";

function Shell() {
  const { user, logout } = useAuth();

  return (
    <div className="app-shell">
      <nav className="app-nav">
        <NavLink to="/" end>Query</NavLink>
        {user && <NavLink to="/upload">Upload</NavLink>}
        {user && <NavLink to="/library">Library</NavLink>}
        {user ? (
          <div className="user-header">
            <span>{user.username}</span>
            {user.is_admin && <span className="admin-badge">admin</span>}
            <button onClick={logout}>Log out</button>
          </div>
        ) : (
          <div className="user-header">
            <NavLink to="/login">Log in</NavLink>
          </div>
        )}
      </nav>
      <Routes>
        <Route path="/" element={<QueryPage />} />
        <Route path="/upload" element={user ? <UploadPage /> : <Navigate to="/login" />} />
        <Route path="/library" element={user ? <LibraryPage /> : <Navigate to="/login" />} />
        <Route path="/login" element={user ? <Navigate to="/" /> : <LoginPage />} />
        <Route path="/register" element={user ? <Navigate to="/" /> : <RegisterPage />} />
      </Routes>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ProjectProvider>
          <Shell />
        </ProjectProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
```

**Step 2: Commit**

```bash
git add frontend/src/App.tsx
git commit -m "feat: auth-aware navigation — login/register routes, protected tabs"
```

---

### Task 13: Frontend — Scope Selector Auth Filtering

**Files:**
- Modify: `frontend/src/components/ScopeSelector.tsx`
- Modify: `frontend/src/contexts/ProjectContext.tsx`
- Modify: `frontend/src/pages/QueryPage.tsx`
- Modify: `frontend/src/pages/LibraryPage.tsx`

**Step 1: Update ProjectContext to respect auth**

The `ProjectContext` currently loads ALL projects via `GET /projects`. After Task 6, the backend already filters by membership. So `ProjectContext` doesn't need major changes — the backend handles filtering. But we need to handle the case where the user is not logged in (the endpoint now returns 401).

In `frontend/src/contexts/ProjectContext.tsx`, import `useAuth`:

```typescript
import { useAuth } from "./AuthContext";
```

In the `ProjectProvider`, get the user from auth context and only fetch projects when logged in:

```typescript
const { user } = useAuth();

useEffect(() => {
  if (user) {
    refreshProjects();
  } else {
    setProjects([]);
    setScope("core");
  }
}, [user]);
```

**Step 2: Update QueryPage for anonymous users**

In `frontend/src/pages/QueryPage.tsx`, import `useAuth` and conditionally render the scope selector:

```typescript
import { useAuth } from "../contexts/AuthContext";
// ...
const { user } = useAuth();
```

If `user` is null, don't render the scope selector and force core-only queries:

```tsx
{user && <ScopeSelector />}
```

And when building the query params, if no user, always use `core_only: true`.

**Step 3: Update LibraryPage for anonymous users**

In `frontend/src/pages/LibraryPage.tsx`, import `useAuth`:

```typescript
import { useAuth } from "../contexts/AuthContext";
// ...
const { user } = useAuth();
```

If no user, show core papers only without scope selector.

**Step 4: Commit**

```bash
git add frontend/src/contexts/ProjectContext.tsx frontend/src/components/ScopeSelector.tsx frontend/src/pages/QueryPage.tsx frontend/src/pages/LibraryPage.tsx
git commit -m "feat: scope selector respects auth — anonymous gets core only"
```

---

### Task 14: Frontend — Members UI

**Files:**
- Create: `frontend/src/components/MemberList.tsx`
- Modify: `frontend/src/components/PaperList.tsx` (add Members button per project section)
- Modify: `frontend/src/index.css` (add member panel styles)

**Step 1: Create MemberList component**

Create `frontend/src/components/MemberList.tsx`:

```tsx
import { useState, useEffect } from "react";
import api from "../api";
import { useAuth } from "../contexts/AuthContext";

interface Member {
  id: number;
  username: string;
  is_admin: boolean;
  is_creator: boolean;
  added_at: string;
}

interface Props {
  project: string;
  onClose: () => void;
}

export default function MemberList({ project, onClose }: Props) {
  const { user } = useAuth();
  const [members, setMembers] = useState<Member[]>([]);
  const [newUsername, setNewUsername] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const isCreatorOrAdmin = user && (
    user.is_admin || members.some(m => m.id === user.id && m.is_creator)
  );

  useEffect(() => { loadMembers(); }, [project]);

  const loadMembers = async () => {
    try {
      const data = await api.listMembers(project);
      setMembers(data);
    } catch { setError("Failed to load members"); }
    finally { setLoading(false); }
  };

  const handleAdd = async () => {
    if (!newUsername.trim()) return;
    setError("");
    try {
      await api.addMember(project, newUsername.trim());
      setNewUsername("");
      loadMembers();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to add member");
    }
  };

  const handleRemove = async (userId: number) => {
    try {
      await api.removeMember(project, userId);
      loadMembers();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to remove member");
    }
  };

  if (loading) return null;

  return (
    <div className="member-panel">
      <div className="member-panel-header">
        <h3>Members of {project}</h3>
        <button className="member-close" onClick={onClose}>×</button>
      </div>
      {error && <div className="status-banner error">{error}</div>}
      <ul className="member-list">
        {members.map(m => (
          <li key={m.id} className="member-item">
            <span>{m.username}</span>
            {m.is_creator && <span className="member-role">creator</span>}
            {m.is_admin && <span className="admin-badge">admin</span>}
            {isCreatorOrAdmin && !m.is_creator && (
              <button className="member-remove" onClick={() => handleRemove(m.id)}>×</button>
            )}
          </li>
        ))}
      </ul>
      {isCreatorOrAdmin && (
        <div className="member-add">
          <input
            type="text"
            placeholder="Username to add"
            value={newUsername}
            onChange={e => setNewUsername(e.target.value)}
            onKeyDown={e => e.key === "Enter" && handleAdd()}
          />
          <button onClick={handleAdd}>Add</button>
        </div>
      )}
    </div>
  );
}
```

**Step 2: Add member panel styles to index.css**

Append to `frontend/src/index.css`:

```css
/* Member panel */
.member-panel {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 1rem;
  margin: 0.5rem 0 1rem;
  background: var(--surface, #f9fafb);
}

.member-panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.member-panel-header h3 {
  margin: 0;
  font-size: 0.875rem;
}

.member-close {
  background: none;
  border: none;
  font-size: 1.25rem;
  cursor: pointer;
  color: var(--text-secondary, #6b7280);
}

.member-list {
  list-style: none;
  padding: 0;
  margin: 0.5rem 0;
}

.member-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.375rem 0;
  font-size: 0.8125rem;
}

.member-role {
  color: var(--text-secondary, #6b7280);
  font-size: 0.75rem;
}

.member-remove {
  background: none;
  border: none;
  color: #ef4444;
  cursor: pointer;
  font-size: 1rem;
  margin-left: auto;
}

.member-add {
  display: flex;
  gap: 0.5rem;
  margin-top: 0.5rem;
}

.member-add input {
  flex: 1;
  padding: 0.375rem 0.625rem;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 0.8125rem;
}

.member-add button {
  padding: 0.375rem 0.75rem;
  background: var(--accent, #2563eb);
  color: #fff;
  border: none;
  border-radius: 6px;
  font-size: 0.8125rem;
  cursor: pointer;
}

.members-btn {
  background: none;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.25rem 0.5rem;
  font-size: 0.75rem;
  cursor: pointer;
  margin-left: 0.5rem;
  color: var(--text-secondary, #6b7280);
}
```

**Step 3: Add Members button to PaperList section headers**

In `frontend/src/components/PaperList.tsx`, import `MemberList` and `useState`:

```typescript
import MemberList from "./MemberList";
```

For each project section header, add a "Members" button that toggles the MemberList component. Add state to track which project's member panel is open:

```typescript
const [membersProject, setMembersProject] = useState<string | null>(null);
```

In the section header rendering (where `section-header` is rendered), add after the section name:

```tsx
{section.group !== "Core Library" && (
  <button className="members-btn" onClick={() =>
    setMembersProject(membersProject === section.group ? null : section.group)
  }>
    Members
  </button>
)}
```

After the section header, render the member list if open:

```tsx
{membersProject === section.group && (
  <MemberList project={section.group} onClose={() => setMembersProject(null)} />
)}
```

**Step 4: Commit**

```bash
git add frontend/src/components/MemberList.tsx frontend/src/components/PaperList.tsx frontend/src/index.css
git commit -m "feat: members UI — list, add, remove members per project"
```

---

### Task 15: Update CLAUDE.md Files and .env.example

**Files:**
- Modify: `backend/CLAUDE.md`
- Modify: `CLAUDE.md`
- Modify: `.env.example`

**Step 1: Update backend/CLAUDE.md**

Add new section after "Structure":

```markdown
## Authentication

JWT + SQLite auth system in `auth/` subpackage:

- `auth/database.py` — SQLite user/membership store (`data/users.db`)
- `auth/tokens.py` — JWT create/decode (7-day expiry, HS256)
- `auth/dependencies.py` — FastAPI deps: `get_current_user`, `get_optional_user`, `require_admin`
- `auth/router.py` — `/auth/register`, `/auth/login`, `/auth/me`

Admin seeded on startup from `ADMIN_USERNAME` + `ADMIN_PASSWORD` env vars.
Telegram bot is disabled (will be re-integrated later).
```

Add auth vars to the Configuration table:

```markdown
| `JWT_SECRET` | JWT signing secret (required for auth) |
| `ADMIN_USERNAME` | Admin account username (default: `admin`) |
| `ADMIN_PASSWORD` | Admin account password (hashed on startup) |
```

**Step 2: Update root CLAUDE.md**

Add note about auth under Quick start, before the curl examples.

**Step 3: Update .env.example**

Already done in Task 1.

**Step 4: Commit**

```bash
git add backend/CLAUDE.md CLAUDE.md .env.example
git commit -m "docs: update CLAUDE.md files with auth system documentation"
```

---

### Task 16: Fix Existing Tests

**Files:**
- Modify: `tests/test_api.py`
- Modify: `tests/test_list_papers_endpoint.py`
- Modify: `tests/test_duplicate_detection.py`

**Step 1: Update existing tests to work with auth**

All existing integration tests that hit protected endpoints need auth tokens. Add to the top of each test file:

```python
import os
os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"
```

For tests that create projects or add papers, register a user first and pass the token:

```python
async def _get_admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]
```

Then add `headers={"Authorization": f"Bearer {token}"}` to relevant requests.

**Step 2: Run full test suite**

Run: `uv run pytest tests/ -v`
Expected: All PASS

**Step 3: Commit**

```bash
git add tests/
git commit -m "fix: update existing tests to work with auth requirements"
```

---

### Task 17: End-to-End Verification

**Step 1: Set up .env with auth vars**

Add to your `.env`:
```
JWT_SECRET=your-random-secret-here
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your-admin-password
```

**Step 2: Start backend**

Run: `uv run uvicorn backend.main:app --reload --port 8001`
Expected: starts without errors, admin user seeded

**Step 3: Start frontend**

Run: `cd frontend && npm run dev`
Expected: Vite dev server starts

**Step 4: Manual test checklist**

- [ ] Visit http://localhost:5173 — see Query page, no Upload/Library tabs, no scope selector
- [ ] Query core library works without login
- [ ] Click "Log in" → login page appears
- [ ] Register a new account → redirected to home, see all tabs
- [ ] Create a project → visible in scope selector
- [ ] Upload a paper to project → succeeds
- [ ] Click Members button → see yourself as creator
- [ ] Add another user as member
- [ ] Log in as admin → see all projects
- [ ] Admin can delete core papers
- [ ] Non-member cannot see another user's project
- [ ] Log out → back to anonymous view

**Step 5: Final commit**

```bash
git add -A
git commit -m "feat: complete auth system — JWT login, role-based access, member management"
```
