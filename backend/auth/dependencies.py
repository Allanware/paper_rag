from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.auth.tokens import decode_token
from backend.config import settings
from backend.ingestion.dependencies import get_auth_db

_bearer = HTTPBearer(auto_error=False)


def _verify_user_exists(payload: dict) -> dict | None:
    """Confirm the token's subject still exists in the database.

    Returns the payload enriched with current DB state, or None if the
    user has been deleted since the token was issued.
    """
    db = get_auth_db()
    user = db.get_user(payload["sub"])
    if user is None:
        return None
    # Refresh admin status from DB in case it changed after token was issued
    payload["is_admin"] = user.get("is_admin", False)
    return payload


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_token(credentials.credentials, secret=settings.jwt_secret)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    verified = _verify_user_exists(payload)
    if verified is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer exists")
    return verified


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    if credentials is None:
        return None
    payload = decode_token(credentials.credentials, secret=settings.jwt_secret)
    if payload is None:
        return None
    return _verify_user_exists(payload)


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user
