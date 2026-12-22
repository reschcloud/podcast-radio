# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import hmac
import threading
import time
from collections import deque

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .. import events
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

# Failed logins per client address. Only failures count, so the operator is not locked
# out by their own successful logins; a success clears the address.
_attempts: dict[str, deque[float]] = {}
_attempts_lock = threading.Lock()
LIMIT = 5
WINDOW_SECONDS = 60
MAX_TRACKED = 10000


def _prune(now: float) -> None:
    cutoff = now - WINDOW_SECONDS
    for ip in [ip for ip, entries in _attempts.items() if not entries or entries[-1] < cutoff]:
        del _attempts[ip]


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    cutoff = now - WINDOW_SECONDS
    with _attempts_lock:
        entries = _attempts.get(ip)
        if not entries:
            return False
        while entries and entries[0] < cutoff:
            entries.popleft()
        return len(entries) >= LIMIT


def _record_failure(ip: str) -> None:
    now = time.monotonic()
    with _attempts_lock:
        if len(_attempts) >= MAX_TRACKED:
            _prune(now)
        _attempts.setdefault(ip, deque(maxlen=LIMIT * 2)).append(now)


def _clear_failures(ip: str) -> None:
    with _attempts_lock:
        _attempts.pop(ip, None)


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
        events.record("login_locked", "warn", ip=client)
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
        _record_failure(client)
        events.record("login_failed", "warn", ip=client)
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
    _clear_failures(client)
    request.session.clear()
    request.session["user"] = settings.admin_user
    request.session["pwf"] = password_fingerprint(settings)
    ensure_csrf(request)
    request.state.user = settings.admin_user
    events.record("login_ok", "ok", ip=client)
    return redirect_to(request, safe_next(next))


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    client = request.client.host if request.client else "unknown"
    request.session.clear()
    events.record("logout", "info", ip=client)
    return redirect_to(request, "/")
