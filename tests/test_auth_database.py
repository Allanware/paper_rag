from __future__ import annotations

from unittest.mock import patch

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


def test_transfer_creator(db):
    alice = db.create_user("alice", "pw")
    bob = db.create_user("bob", "pw")
    db.add_project_member("proj", alice["id"], is_creator=True)
    db.add_project_member("proj", bob["id"])
    assert db.is_project_creator("proj", alice["id"]) is True
    assert db.is_project_creator("proj", bob["id"]) is False
    db.transfer_creator("proj", bob["id"])
    assert db.is_project_creator("proj", alice["id"]) is False
    assert db.is_project_creator("proj", bob["id"]) is True


def test_transfer_creator_does_not_clear_existing_creator_when_target_missing(db):
    alice = db.create_user("alice", "pw")
    bob = db.create_user("bob", "pw")
    db.add_project_member("proj", alice["id"], is_creator=True)
    db.add_project_member("proj", bob["id"])

    try:
        db.transfer_creator("proj", 999999)
    except Exception:
        pass

    members = db.list_project_members("proj")
    assert any(m["id"] == alice["id"] and m["is_creator"] for m in members), members


def test_transfer_creator_does_not_leave_project_creatorless_if_target_vanishes_mid_transfer(tmp_path):
    db1 = AuthDB(tmp_path / "users.db")
    db2 = AuthDB(tmp_path / "users.db")

    alice = db1.create_user("alice", "pw")
    bob = db1.create_user("bob", "pw")
    db1.add_project_member("proj", alice["id"], is_creator=True)
    db1.add_project_member("proj", bob["id"])

    class ProxyConn:
        def __init__(self, real):
            self._real = real

        def execute(self, sql, params=()):
            if sql.startswith("UPDATE project_members SET is_creator = 0"):
                db2.remove_project_member("proj", bob["id"])
            return self._real.execute(sql, params)

        def commit(self):
            return self._real.commit()

    real_conn = db1._conn
    db1._conn = ProxyConn(real_conn)
    try:
        with pytest.raises(ValueError):
            db1.transfer_creator("proj", bob["id"])
    finally:
        db1._conn = real_conn

    members = db1.list_project_members("proj")
    assert any(m["id"] == alice["id"] and m["is_creator"] for m in members), members


def test_list_all_users_empty(db):
    assert db.list_all_users() == []


def test_list_all_users(db):
    db.create_user("alice", "pw")
    db.create_user("bob", "pw")
    db.seed_admin("admin", "pw")
    users = db.list_all_users()
    assert len(users) == 3
    usernames = {u["username"] for u in users}
    assert usernames == {"alice", "bob", "admin"}
    # Verify field types
    for u in users:
        assert isinstance(u["id"], int)
        assert isinstance(u["is_admin"], bool)
        assert "created_at" in u
        assert "password_hash" not in u
    # Admin flag correct
    admin = next(u for u in users if u["username"] == "admin")
    assert admin["is_admin"] is True
    non_admin = next(u for u in users if u["username"] == "alice")
    assert non_admin["is_admin"] is False


def test_delete_user(db):
    user = db.create_user("alice", "pw")
    assert db.get_user(user["id"]) is not None
    db.delete_user(user["id"])
    assert db.get_user(user["id"]) is None


def test_delete_user_cascades_memberships(db):
    user = db.create_user("alice", "pw")
    db.add_project_member("proj", user["id"])
    db.delete_user(user["id"])
    assert db.list_project_members("proj") == []


def test_get_created_projects(db):
    alice = db.create_user("alice", "pw")
    bob = db.create_user("bob", "pw")
    db.add_project_member("proj1", alice["id"], is_creator=True)
    db.add_project_member("proj2", alice["id"])
    db.add_project_member("proj3", alice["id"], is_creator=True)
    db.add_project_member("proj2", bob["id"], is_creator=True)
    created = db.get_created_projects(alice["id"])
    assert set(created) == {"proj1", "proj3"}


def test_create_invite_code_retries_collision(db):
    admin = db.create_user("admin", "pw")

    choices = iter("A" * 16 + "B" * 32)

    with patch("backend.auth.database.secrets.choice", side_effect=lambda alphabet: next(choices)):
        first = db.create_invite_code(admin["id"])
        second = db.create_invite_code(admin["id"])

    assert first["code"] == "AAAAAAAA"
    assert second["code"] == "BBBBBBBB"
    assert second["code"] != first["code"]
