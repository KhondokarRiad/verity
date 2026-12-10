"""User management: first-run seeding and helpers."""

from __future__ import annotations

import logging

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import User
from app.db.session import session_scope

log = logging.getLogger(__name__)

DEMO_USERS = (
    ("reviewer@verity.local", "Riley Reviewer", "reviewer", "Review!2024"),
    ("viewer@verity.local", "Val Viewer", "viewer", "Viewer!2024"),
)


def seed_users() -> None:
    """Create the admin account on an empty database (and demo users outside production)."""
    s = get_settings()
    with session_scope() as db:
        if db.scalar(select(func.count(User.id))):
            return
        db.add(User(email=s.admin_email.lower(), full_name="Administrator", role="admin",
                    password_hash=hash_password(s.admin_password)))
        if s.seed_demo_users and s.environment != "production":
            for email, name, role, pw in DEMO_USERS:
                db.add(User(email=email, full_name=name, role=role, password_hash=hash_password(pw)))
        log.info("seeded initial user accounts")
