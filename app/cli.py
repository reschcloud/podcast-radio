# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Administrative CLI: create the first admin or reset a password.

Usage:
    python -m app.cli init-admin [--username admin] [--if-missing]
    python -m app.cli set-password <username>
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from .db import SessionLocal, run_migrations
from .models import User, utcnow
from .security import hash_password, random_password


def _print_credentials(username: str, password: str) -> None:
    print(f"username: {username}")
    print(f"password: {password}")


def init_admin(username: str, if_missing: bool) -> int:
    with SessionLocal() as db:
        existing = db.scalars(select(User)).first()
        if existing is not None:
            if if_missing:
                print(f"exists: {existing.username}")
                return 0
            print("error: an admin user already exists", file=sys.stderr)
            return 1
        password = random_password()
        db.add(User(username=username, password_hash=hash_password(password)))
        db.commit()
    _print_credentials(username, password)
    return 0


def set_password(username: str) -> int:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print(f"error: user {username!r} not found", file=sys.stderr)
            return 1
        password = random_password()
        user.password_hash = hash_password(password)
        user.updated_at = utcnow()
        db.commit()
    _print_credentials(username, password)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-admin")
    init.add_argument("--username", default="admin")
    init.add_argument("--if-missing", action="store_true")
    change = sub.add_parser("set-password")
    change.add_argument("username")
    args = parser.parse_args(argv)
    run_migrations()
    if args.command == "init-admin":
        return init_admin(args.username, args.if_missing)
    return set_password(args.username)


if __name__ == "__main__":
    sys.exit(main())
