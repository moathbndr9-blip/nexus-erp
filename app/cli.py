from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from .config import settings
from .database import Base, build_engine, build_session_factory
from .models import User
from .security import hash_password


def ensure_admin() -> None:
    if not settings.admin_email or not settings.admin_password:
        raise SystemExit("Set NEXUS_ADMIN_EMAIL and NEXUS_ADMIN_PASSWORD before creating the first owner.")
    if len(settings.admin_password) < 12:
        raise SystemExit("NEXUS_ADMIN_PASSWORD must be at least 12 characters.")
    engine = build_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)
    SessionLocal = build_session_factory(engine)
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.email == settings.admin_email.lower()))
        if existing:
            print(f"Owner account already exists: {existing.email}")
            return
        user = User(name="Workspace Owner", email=settings.admin_email.lower(),
                    password_hash=hash_password(settings.admin_password), role="owner")
        db.add(user)
        db.commit()
        print(f"Created owner account: {user.email}")
    engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="NexusERP administration commands")
    parser.add_argument("command", choices=["ensure-admin"])
    args = parser.parse_args()
    if args.command == "ensure-admin":
        ensure_admin()


if __name__ == "__main__":
    main()
