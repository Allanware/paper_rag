from __future__ import annotations

import logging
import secrets
import sqlite3
import string
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import bcrypt as _bcrypt

logger = logging.getLogger(__name__)

_INIT_MAX_RETRIES = 5
_INIT_BASE_DELAY = 0.1  # seconds; doubles each retry


def _hash_password(password: str) -> str:
    return _bcrypt.hashpw(password.encode(), _bcrypt.gensalt()).decode()


def _verify_password(password: str, hashed: str) -> bool:
    return _bcrypt.checkpw(password.encode(), hashed.encode())


class AuthDB:
    """SQLite-backed user and project membership store."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        """Set PRAGMAs and create tables, retrying on 'database is locked'."""
        delay = _INIT_BASE_DELAY
        for attempt in range(_INIT_MAX_RETRIES):
            try:
                self._conn.execute("PRAGMA busy_timeout=5000")
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA foreign_keys=ON")
                self._create_tables()
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == _INIT_MAX_RETRIES - 1:
                    raise
                logger.debug(
                    "AuthDB init attempt %d/%d failed (%s), retrying in %.1fs",
                    attempt + 1, _INIT_MAX_RETRIES, exc, delay,
                )
                time.sleep(delay)
                delay *= 2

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
            CREATE TABLE IF NOT EXISTS invite_codes (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                code          TEXT UNIQUE NOT NULL,
                created_by    INTEGER NOT NULL REFERENCES users(id),
                created_at    TEXT NOT NULL,
                used_by       INTEGER REFERENCES users(id),
                used_at       TEXT
            );
        """)

    def create_user(self, username: str, password: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        hashed = _hash_password(password)
        with self._lock:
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
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, password_hash, is_admin, created_at FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        if row is None or not _verify_password(password, row["password_hash"]):
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def get_user(self, user_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, is_admin, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def get_user_by_username(self, username: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, is_admin, created_at FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"]), "created_at": row["created_at"]}

    def seed_admin(self, username: str, password: str) -> None:
        hashed = _hash_password(password)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, created_at) VALUES (?, ?, 1, ?) "
                "ON CONFLICT(username) DO UPDATE SET password_hash = excluded.password_hash, is_admin = 1",
                (username, hashed, now),
            )
            self._conn.commit()

    # -- Project membership --

    def add_project_member(self, project_name: str, user_id: int, *, is_creator: bool = False) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO project_members (project_name, user_id, is_creator, added_at) VALUES (?, ?, ?, ?)",
                    (project_name, user_id, is_creator, now),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                raise ValueError(f"User {user_id} is already a member of '{project_name}'")

    def remove_project_member(self, project_name: str, user_id: int) -> None:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM project_members WHERE project_name = ? AND user_id = ?",
                (project_name, user_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"User {user_id} is not a member of project '{project_name}'")

    def list_project_members(self, project_name: str) -> list[dict]:
        with self._lock:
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
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM project_members WHERE project_name = ? AND user_id = ?",
                (project_name, user_id),
            ).fetchone()
        return row is not None

    def is_project_creator(self, project_name: str, user_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM project_members WHERE project_name = ? AND user_id = ? AND is_creator = 1",
                (project_name, user_id),
            ).fetchone()
        return row is not None

    def get_user_projects(self, user_id: int) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT project_name FROM project_members WHERE user_id = ? ORDER BY project_name",
                (user_id,),
            ).fetchall()
        return [r["project_name"] for r in rows]

    def list_all_users(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, username, is_admin, created_at FROM users ORDER BY id",
            ).fetchall()
        return [
            {"id": r["id"], "username": r["username"], "is_admin": bool(r["is_admin"]), "created_at": r["created_at"]}
            for r in rows
        ]

    def transfer_creator(self, project_name: str, new_creator_id: int) -> None:
        with self._lock:
            # Verify target is a member before clearing current creator
            cur = self._conn.execute(
                "SELECT 1 FROM project_members WHERE project_name = ? AND user_id = ?",
                (project_name, new_creator_id),
            )
            if cur.fetchone() is None:
                raise ValueError(f"User {new_creator_id} is not a member of project '{project_name}'")
            # Use a savepoint so we can roll back just the creator swap
            # if the target vanishes between precheck and the final UPDATE.
            self._conn.execute("SAVEPOINT transfer_creator")
            self._conn.execute(
                "UPDATE project_members SET is_creator = 0 WHERE project_name = ?",
                (project_name,),
            )
            cur2 = self._conn.execute(
                "UPDATE project_members SET is_creator = 1 WHERE project_name = ? AND user_id = ?",
                (project_name, new_creator_id),
            )
            if cur2.rowcount == 0:
                # Target vanished between precheck and update — restore old state
                self._conn.execute("ROLLBACK TO SAVEPOINT transfer_creator")
                raise ValueError(f"User {new_creator_id} vanished during transfer for project '{project_name}'")
            self._conn.execute("RELEASE SAVEPOINT transfer_creator")
            self._conn.commit()

    def delete_project_members(self, project_name: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM project_members WHERE project_name = ?", (project_name,))
            self._conn.commit()

    def delete_user(self, user_id: int) -> None:
        with self._lock:
            # Delete codes consumed by this user (they served their purpose)
            self._conn.execute("DELETE FROM invite_codes WHERE used_by = ?", (user_id,))
            # Delete unused codes created by this user
            self._conn.execute("DELETE FROM invite_codes WHERE created_by = ? AND used_by IS NULL", (user_id,))
            # Re-assign remaining codes (created by user, used by others) to admin
            self._conn.execute("UPDATE invite_codes SET created_by = (SELECT id FROM users WHERE is_admin = 1 LIMIT 1) WHERE created_by = ?", (user_id,))
            self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._conn.commit()

    def restore_project_members(self, snapshot: list[dict]) -> None:
        """Re-add members from a snapshot (rollback helper).

        Logs failures but does not raise, so the caller's rollback can
        continue restoring other resources.
        """
        for m in snapshot:
            try:
                self.add_project_member(m["project_name"], m["user_id"], is_creator=m["is_creator"])
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(
                    "restore_project_members failed for user %s in %s: %s",
                    m["user_id"], m["project_name"], e,
                )

    def get_created_projects(self, user_id: int) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT project_name FROM project_members WHERE user_id = ? AND is_creator = 1 ORDER BY project_name",
                (user_id,),
            ).fetchall()
        return [r["project_name"] for r in rows]

    # -- Invite codes --

    def create_invite_code(self, created_by: int, _max_retries: int = 5) -> dict:
        alphabet = string.ascii_uppercase + string.digits
        now = datetime.now(timezone.utc).isoformat()
        for attempt in range(_max_retries):
            code = "".join(secrets.choice(alphabet) for _ in range(8))
            try:
                with self._lock:
                    self._conn.execute(
                        "INSERT INTO invite_codes (code, created_by, created_at) VALUES (?, ?, ?)",
                        (code, created_by, now),
                    )
                    self._conn.commit()
                return {"code": code, "created_by": created_by, "created_at": now}
            except sqlite3.IntegrityError:
                if attempt == _max_retries - 1:
                    raise
                continue

    def list_invite_codes(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ic.id, ic.code, ic.created_at, ic.used_at,
                          creator.username AS created_by_username,
                          used.username AS used_by_username
                   FROM invite_codes ic
                   JOIN users creator ON ic.created_by = creator.id
                   LEFT JOIN users used ON ic.used_by = used.id
                   ORDER BY ic.id DESC""",
            ).fetchall()
        return [
            {
                "id": r["id"],
                "code": r["code"],
                "created_by": r["created_by_username"],
                "created_at": r["created_at"],
                "used_by": r["used_by_username"],
                "used_at": r["used_at"],
            }
            for r in rows
        ]

    def validate_and_use_invite_code(self, code: str, user_id: int) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            # Atomic: only updates if code exists AND is unused
            cur = self._conn.execute(
                "UPDATE invite_codes SET used_by = ?, used_at = ? WHERE code = ? AND used_by IS NULL",
                (user_id, now, code),
            )
            self._conn.commit()
        return cur.rowcount == 1

    def delete_invite_code(self, code: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, used_by FROM invite_codes WHERE code = ?", (code,)
            ).fetchone()
            if row is None:
                return False
            if row["used_by"] is not None:
                return False
            self._conn.execute("DELETE FROM invite_codes WHERE id = ?", (row["id"],))
            self._conn.commit()
        return True
