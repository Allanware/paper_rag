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
