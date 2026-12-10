from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select

from app.api.deps import CurrentUser, current_user
from app.core.config import get_settings
from app.core.errors import AuthError
from app.core.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.db.models import User, utcnow
from app.db.session import session_scope
from app.schemas.api import LoginIn, LoginOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginOut, summary="Sign in (sets an httpOnly session cookie and returns a bearer token)")
def login(body: LoginIn, response: Response) -> LoginOut:
    s = get_settings()
    with session_scope() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower().strip()))
        ok = verify_password(body.password, user.password_hash if user else None)
        if not user or not ok or not user.is_active:
            raise AuthError("Incorrect email or password.")
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(body.password)
        user.last_login_at = utcnow()
        token, exp = create_access_token(user.id, user.role, user.email)
        out = LoginOut(access_token=token, expires_at=exp, user=UserOut.model_validate(user))
    response.set_cookie(s.cookie_name, token, max_age=s.jwt_expire_minutes * 60, httponly=True, secure=s.cookie_secure,
                        samesite="lax", path="/")
    return out


@router.post("/logout", status_code=204, summary="Sign out (clears the session cookie)")
def logout(response: Response) -> Response:
    s = get_settings()
    response.delete_cookie(s.cookie_name, path="/", httponly=True, secure=s.cookie_secure, samesite="lax")
    response.status_code = 204
    return response


@router.get("/me", response_model=UserOut, summary="The signed-in user")
def me(user: CurrentUser = Depends(current_user)) -> UserOut:
    return UserOut(id=user.id, email=user.email, full_name=user.full_name, role=user.role)
