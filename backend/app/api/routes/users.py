"""User administration (admin only)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, admin
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.security import hash_password
from app.db.models import User
from app.db.session import get_read_db, session_scope
from app.schemas.api import UserOut

router = APIRouter(prefix="/users", tags=["users"])

Role = Literal["viewer", "reviewer", "admin"]


class UserAdminOut(UserOut):
    is_active: bool


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")
    full_name: str = Field(default="", max_length=200)
    role: Role = "viewer"
    password: str = Field(min_length=10, max_length=256)


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)


@router.get("", response_model=list[UserAdminOut], summary="List users")
def list_users(_: CurrentUser = Depends(admin), db: Session = Depends(get_read_db)) -> list[UserAdminOut]:
    return [UserAdminOut.model_validate(u) for u in db.scalars(select(User).order_by(User.email))]


@router.post("", response_model=UserAdminOut, status_code=201, summary="Create a user")
def create_user(body: UserCreate, _: CurrentUser = Depends(admin)) -> UserAdminOut:
    with session_scope() as db:
        if db.scalar(select(func.count(User.id)).where(func.lower(User.email) == body.email.lower())):
            raise ConflictError("A user with this email already exists.")
        u = User(email=body.email.lower(), full_name=body.full_name, role=body.role,
                 password_hash=hash_password(body.password))
        db.add(u)
        db.flush()
        return UserAdminOut.model_validate(u)


@router.patch("/{user_id}", response_model=UserAdminOut, summary="Change role, name, password or deactivate")
def update_user(user_id: uuid.UUID, body: UserUpdate, me: CurrentUser = Depends(admin)) -> UserAdminOut:
    with session_scope() as db:
        u = db.get(User, user_id)
        if u is None:
            raise NotFoundError("User not found.")
        if u.id == me.id and (body.role not in (None, "admin") or body.is_active is False):
            raise ValidationFailed("You cannot demote or deactivate your own account.")
        if body.full_name is not None:
            u.full_name = body.full_name
        if body.role is not None:
            u.role = body.role
        if body.is_active is not None:
            u.is_active = body.is_active
        if body.password:
            u.password_hash = hash_password(body.password)
        db.flush()
        return UserAdminOut.model_validate(u)
