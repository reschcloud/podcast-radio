# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import hmac
import threading
import time
from collections import deque

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from ..config import get_settings
from ..i18n import t
from ..security import password_fingerprint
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
def login_page(request: Request, next: str | None = None):
    if getattr(request.state, "user", None):
        return redirect_to(request, safe_next(next))
    return render(
        request,
        "login.html",
        title=t("Sign in"),
        next=safe_next(next),
        expired=request.query_params.get("expired") == "1",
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
):
    verify_csrf(request, {"_csrf": csrf_token})
    client = request.client.host if request.client else "unknown"
    if _rate_limited(client):
        return render(
            request,
            "login.html",
            title=t("Sign in"),
            next=safe_next(next),
            expired=False,
            username=username,
            error=t("Too many attempts. Wait a minute and try again."),
            status_code=429,
        )
    settings = get_settings()
    username_ok = hmac.compare_digest(
        username.strip().encode("utf-8"), settings.admin_user.encode("utf-8")
    )
    password_ok = hmac.compare_digest(
        password.encode("utf-8"), settings.admin_password.encode("utf-8")
    )
    if not (username_ok and password_ok):
        return render(
            request,
            "login.html",
            title=t("Sign in"),
            next=safe_next(next),
            expired=False,
            username=username,
            error=t("Wrong username or password."),
            status_code=400,
        )
    request.session.clear()
    request.session["user"] = settings.admin_user
    request.session["pwf"] = password_fingerprint(settings)
    ensure_csrf(request)
    request.state.user = settings.admin_user
    return redirect_to(request, safe_next(next))


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    request.session.clear()
    return redirect_to(request, "/")
