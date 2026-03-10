# Authentication & Authorization Design

## Approach: JWT + SQLite

Stateless JWT tokens for auth, SQLite for user/membership storage. Everything stays in `data/`.

## Data Model

SQLite at `data/users.db`:

```sql
CREATE TABLE users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin      BOOLEAN DEFAULT FALSE,
    created_at    TEXT NOT NULL  -- ISO timestamp
);

CREATE TABLE project_members (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_name  TEXT NOT NULL,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    is_creator    BOOLEAN DEFAULT FALSE,
    added_at      TEXT NOT NULL,  -- ISO timestamp
    UNIQUE(project_name, user_id)
);
```

Admin seeded on startup from `ADMIN_USERNAME` + `ADMIN_PASSWORD` env vars.

## New Config Vars

- `JWT_SECRET` (required) — signing key for tokens
- `ADMIN_USERNAME` (required) — admin account username
- `ADMIN_PASSWORD` (required) — admin account password (hashed on seed)

## Backend: New Module `backend/auth/`

### Files
- `database.py` — SQLite connection, table creation, admin seeding
- `models.py` — dataclasses for User, TokenPayload
- `dependencies.py` — FastAPI deps: `get_current_user`, `get_optional_user`, `require_admin`
- `router.py` — auth endpoints

### Auth Endpoints
- `POST /auth/register` — open registration, returns JWT
- `POST /auth/login` — returns JWT
- `GET /auth/me` — returns current user info

### Member Endpoints (on management router)
- `GET /projects/{name}/members` — list members (requires membership or admin)
- `POST /projects/{name}/members` — add member by username (creator or admin only)
- `DELETE /projects/{name}/members/{user_id}` — remove member (creator or admin only)

### JWT
- Payload: `{"sub": user_id, "username": "...", "is_admin": false, "exp": ...}`
- Expiry: 7 days
- Header: `Authorization: Bearer <token>`

## Authorization Matrix

| Endpoint | Auth | Rule |
|----------|------|------|
| `POST /auth/register` | No | Open |
| `POST /auth/login` | No | Open |
| `GET /auth/me` | Yes | Any user |
| `GET /health` | No | Open |
| `POST /query` (core) | No | Anonymous OK |
| `POST /query` (project) | Yes | Member or admin |
| `GET /papers` (core) | No | Anonymous OK |
| `GET /papers` (project) | Yes | Member or admin |
| `GET /papers` (all) | Yes | Core + user's projects |
| `POST /papers` (core) | Yes | Admin only |
| `POST /papers` (project) | Yes | Member or admin |
| `POST /papers/doi` (core) | Yes | Admin only |
| `POST /papers/doi` (project) | Yes | Member or admin |
| `DELETE /papers/{id}` (core) | Yes | Admin only |
| `DELETE /papers/{id}` (project) | Yes | Member or admin |
| `GET /projects` | Yes | User's projects (admin sees all) |
| `POST /projects` | Yes | Any user (becomes creator) |
| `DELETE /projects/{name}` | Yes | Creator or admin |
| `GET /projects/{name}/members` | Yes | Member or admin |
| `POST /projects/{name}/members` | Yes | Creator or admin |
| `DELETE /projects/{name}/members/{user_id}` | Yes | Creator or admin |

## Frontend Changes

### New Pages
- `/login` — username + password, link to register
- `/register` — username + password + confirm

### Auth State
- `AuthContext` — JWT + user info, `login()`, `logout()`, `register()`, `isAdmin`, `user`
- Token in `localStorage`, axios interceptor adds Bearer header
- 401 response → redirect to `/login`

### Navigation
- Logged out: only Query tab (core-only), Login/Register links
- Logged in: all tabs, username + Logout in header
- Admin badge if admin

### Scope Selector
- Anonymous: no selector on Query (always core)
- Logged in: "Core Library" + user's projects only
- "All Papers" = core + user's projects

### Library Page
- Anonymous: core papers only, no scope selector
- Logged in: filtered by membership
- Delete buttons per authorization matrix

### Members UI
- "Members" button on each project section in Library
- Opens panel showing member list
- Creator/admin: username input to add, X to remove members

## Telegram Bot
- Disabled for now (removed from startup lifespan)

## Dependencies (new)
- `python-jose[cryptography]` — JWT encoding/decoding
- `passlib[bcrypt]` — password hashing
