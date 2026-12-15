# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..i18n import t
from ..models import User
from ..security import password_fingerprint, verify_password
from .common import (
    ensure_csrf,
    redirect_to,
    render,
    safe_next,
    verify_csrf,
)

router = APIRouter()

_attempts: dict[str, deque[float]] = {}
_attempts_lock = threading.Lock()
LIMIT = 5
WINDOW_SECONDS = 60


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    cutoff = now - WINDOW_SECONDS
    with _attempts_lock:
        entries = _attempts.setdefault(ip, deque())
        while entries and entries[0] < cutoff:
            entries.popleft()
        if len(entries) >= LIMIT:
            return True
        entries.append(now)
        return False


@router.get("/login", response_class=HTMLResponse, name="login")
def login_page(request: Request, next: str | None = None, db: Session = Depends(get_db)):
    if getattr(request.state, "user", None):
        return redirect_to(request, safe_next(next))
    user_count = db.scalar(select(func.count()).select_from(User)) or 0
    return render(
        request,
        "login.html",
        title=t("Sign in"),
        next=safe_next(next),
        expired=request.query_params.get("expired") == "1",
        no_users=user_count == 0,
        username="",
        error="",
    )


@router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    client = request.client.host if request.client else "unknown"
    if _rate_limited(client):
        user_count = db.scalar(select(func.count()).select_from(User)) or 0
        return render(
            request,
            "login.html",
            title=t("Sign in"),
            next=safe_next(next),
            expired=False,
            no_users=user_count == 0,
            username=username,
            error=t("Too many attempts. Wait a minute and try again."),
            status_code=429,
        )
    user = db.scalar(select(User).where(User.username == username.strip()))
    if user is None or not verify_password(password, user.password_hash):
        user_count = db.scalar(select(func.count()).select_from(User)) or 0
        return render(
            request,
            "login.html",
            title=t("Sign in"),
            next=safe_next(next),
            expired=False,
            no_users=user_count == 0,
            username=username,
            error=t("Wrong username or password."),
            status_code=400,
        )
    request.session.clear()
    request.session["uid"] = user.id
    request.session["pwf"] = password_fingerprint(get_settings(), user.password_hash)
    ensure_csrf(request)
    request.state.user = user
    return redirect_to(request, safe_next(next))


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    request.session.clear()
    return redirect_to(request, "/")
