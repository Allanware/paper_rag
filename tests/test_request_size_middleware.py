from __future__ import annotations

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse


def _make_request(*, body_chunks: list[bytes], headers: list[tuple[bytes, bytes]]) -> Request:
    chunks = list(body_chunks)

    async def receive():
        if chunks:
            body = chunks.pop(0)
            return {
                "type": "http.request",
                "body": body,
                "more_body": bool(chunks),
            }
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/auth/login",
        "raw_path": b"/auth/login",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
        "scheme": "http",
        "http_version": "1.1",
    }
    return Request(scope, receive)


@pytest.mark.anyio
async def test_oversized_body_without_content_length_is_rejected(monkeypatch):
    import backend.main

    monkeypatch.setattr(backend.main, "MAX_CONTENT_LENGTH", 100)
    request = _make_request(
        body_chunks=[b"x" * 120],
        headers=[(b"content-type", b"application/json")],
    )

    called = False

    async def call_next(req: Request):
        nonlocal called
        called = True
        data = await req.body()
        return JSONResponse({"len": len(data)})

    response = await backend.main.reject_oversized_requests(request, call_next)

    assert response.status_code == 413
    assert not called
    assert b"too large" in response.body.lower()


@pytest.mark.anyio
async def test_invalid_content_length_header_returns_400(monkeypatch):
    import backend.main

    monkeypatch.setattr(backend.main, "MAX_CONTENT_LENGTH", 100)
    request = _make_request(
        body_chunks=[b'{"username":"u","password":"pw"}'],
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", b"garbage"),
        ],
    )

    called = False

    async def call_next(req: Request):
        nonlocal called
        called = True
        return JSONResponse({"ok": True})

    response = await backend.main.reject_oversized_requests(request, call_next)

    assert response.status_code == 400
    assert not called
    assert b"content-length" in response.body.lower()


@pytest.mark.anyio
async def test_headerless_request_is_not_prebuffered_into_request_body(monkeypatch):
    import backend.main

    monkeypatch.setattr(backend.main, "MAX_CONTENT_LENGTH", 100)
    request = _make_request(
        body_chunks=[b"abc", b"def"],
        headers=[(b"content-type", b"application/json")],
    )

    async def call_next(req: Request):
        assert not hasattr(req, "_body")
        chunks = []
        async for chunk in req.stream():
            chunks.append(chunk)
        return JSONResponse({"len": len(b"".join(chunks))})

    response = await backend.main.reject_oversized_requests(request, call_next)

    assert response.status_code == 200
