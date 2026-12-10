"""Request dependencies: authentication and role checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Request

from app.core.config import get_settings
from app.core.errors import AuthError, ForbiddenError
from app.core.security import decode_token, role_at_least
from app.db.models import User
from app.db.session import read_scope


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str
    role: str
    full_name: str = ""


def _token_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(get_settings().cookie_name)


def current_user(request: Request) -> CurrentUser:
    token = _token_from_request(request)
    if not token:
        raise AuthError("Authentication required.")
    claims = decode_token(token)
    try:
        uid = uuid.UUID(claims["sub"])
    except (KeyError, ValueError) as exc:
        raise AuthError("Invalid authentication token.") from exc
    # the account must still exist and be active (tokens of disabled users stop working immediately)
    with read_scope() as s:
        user = s.get(User, uid)
        if user is None or not user.is_active:
            raise AuthError("Account disabled or removed.")
        cu = CurrentUser(user.id, user.email, user.role, user.full_name)
    request.state.user = cu
    return cu


def require(role: str):
    def _dep(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if not role_at_least(user.role, role):
            raise ForbiddenError(f"This action requires the '{role}' role.")
        return user

    return _dep


viewer = require("viewer")
reviewer = require("reviewer")
admin = require("admin")
