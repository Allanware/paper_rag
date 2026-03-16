from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Depends, Request, status

logger = logging.getLogger(__name__)
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user, require_admin
from backend.auth.tokens import create_token
from backend.config import settings
from backend.ingestion.dependencies import get_auth_db, get_project_service
from backend.rate_limit import limiter

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=6)
    invite_code: str = Field(min_length=1)


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/register")
@limiter.limit("3/minute")
def register(req: RegisterRequest, request: Request):
    db = get_auth_db()
    try:
        user = db.create_user(req.username, req.password)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already taken")
    try:
        invite_valid = db.validate_and_use_invite_code(req.invite_code, user["id"])
    except Exception:
        try:
            db.delete_user(user["id"])
        except Exception as cleanup_err:
            logger.error("Failed to roll back user %s after invite validation error: %s", user["id"], cleanup_err)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Registration failed and rollback failed. Contact an administrator.",
            )
        raise
    if not invite_valid:
        try:
            db.delete_user(user["id"])
        except Exception as cleanup_err:
            logger.error("Failed to roll back user %s after invalid invite: %s", user["id"], cleanup_err)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Registration failed and rollback failed. Contact an administrator.",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or already used invite code")
    token = create_token(
        user_id=user["id"], username=user["username"],
        is_admin=user["is_admin"], secret=settings.jwt_secret,
    )
    return {"token": token, "user": user}


@router.post("/login")
@limiter.limit("5/minute")
def login(req: LoginRequest, request: Request):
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
    return {"id": user["sub"], "username": user["username"], "is_admin": user.get("is_admin", False)}


@router.get("/users")
def list_users(user: dict = Depends(get_current_user)):
    """Any logged-in user sees all usernames (for member add). Admin also sees created_at."""
    db = get_auth_db()
    users = db.list_all_users()
    if user.get("is_admin"):
        return users
    return [{"id": u["id"], "username": u["username"]} for u in users]


@router.delete("/users/{user_id}")
def delete_user(user_id: int, admin: dict = Depends(require_admin)):
    db = get_auth_db()
    target = db.get_user(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target["id"] == admin["sub"]:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    if target["is_admin"]:
        raise HTTPException(status_code=400, detail="Cannot delete another admin")

    service = get_project_service()
    return service.delete_user(user_id)


# -- Invite code management (admin only) --


@router.post("/invite")
def create_invite(admin: dict = Depends(require_admin)):
    db = get_auth_db()
    result = db.create_invite_code(admin["sub"])
    return result


@router.get("/invites")
def list_invites(admin: dict = Depends(require_admin)):
    db = get_auth_db()
    return db.list_invite_codes()


@router.delete("/invite/{code}")
def revoke_invite(code: str, admin: dict = Depends(require_admin)):
    db = get_auth_db()
    if not db.delete_invite_code(code):
        raise HTTPException(status_code=404, detail="Invite code not found or already used")
    return {"revoked": code}
