from __future__ import annotations

from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel

from backend.auth.dependencies import get_current_user, require_admin
from backend.auth.tokens import create_token
from backend.config import settings
from backend.ingestion.dependencies import get_auth_db, get_project_manager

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

    # Handle projects where user is creator
    pm = get_project_manager()
    deleted_projects: list[str] = []
    for project_name in db.get_created_projects(user_id):
        members = db.list_project_members(project_name)
        other_members = [m for m in members if m["id"] != user_id]
        if other_members:
            # Transfer creator to earliest member
            db.transfer_creator(project_name, other_members[0]["id"])
        else:
            # No members left — delete the project
            pm.delete(project_name)
            db.delete_project_members(project_name)
            deleted_projects.append(project_name)

    db.delete_user(user_id)
    return {"deleted_user_id": user_id, "deleted_projects": deleted_projects}
