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
    return {"id": user["sub"], "username": user["username"], "is_admin": user.get("is_admin", False)}


@router.get("/users")
def list_users(user: dict = Depends(get_current_user)):
    """Any logged-in user sees all usernames (for member add). Admin also sees created_at."""
    db = get_auth_db()
    users = db.list_all_users()
    if user.get("is_admin"):
        return users
    return [{"id": u["id"], "username": u["username"]} for u in users]
