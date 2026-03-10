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
