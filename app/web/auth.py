# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import hmac
import threading
import time
from collections import deque

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from .. import events, passkeys
from ..config import get_settings
from ..db import get_db
from ..i18n import t
from ..passkeys import PasskeyError
from ..security import password_fingerprint
from .common import (
    ensure_csrf,
    redirect_to,
    render,
    root_path,
    safe_next,
    verify_csrf,
)

router = APIRouter()

# Failed logins per client address. Only failures count, so the operator is not locked
# out by their own successful logins; a success clears the address.
_attempts: dict[str, deque[float]] = {}
_locked_logged: dict[str, float] = {}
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


def _record_locked(ip: str) -> None:
    """One system log entry per address and window: blocked requests must not fill the log."""
    now = time.monotonic()
    with _attempts_lock:
        for known in [key for key, at in _locked_logged.items() if now - at >= WINDOW_SECONDS]:
            del _locked_logged[known]
        if ip in _locked_logged:
            return
        _locked_logged[ip] = now
    events.record("login_locked", "warn", ip=ip)


def _clear_failures(ip: str) -> None:
    with _attempts_lock:
        _attempts.pop(ip, None)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def password_ok(password: str) -> bool:
    return hmac.compare_digest(
        password.encode("utf-8"), get_settings().admin_password.encode("utf-8")
    )


def _login_page(request: Request, next: str, *, expired=False, error="", status_code=200):
    return render(
        request,
        "login.html",
        title=t("Sign in"),
        next=safe_next(next),
        expired=expired,
        error=error,
        status_code=status_code,
    )


def _start_session(request: Request, passkey: str | None = None) -> None:
    """Sign in. A session started with a passkey ends when that passkey is deleted."""
    request.session.clear()
    request.session["user"] = "admin"  # there is one operator (ADR 0029)
    request.session["pwf"] = password_fingerprint(get_settings())
    if passkey is not None:
        request.session["passkey"] = passkey
    ensure_csrf(request)
    request.state.user = "admin"


@router.get("/login", response_class=HTMLResponse, name="login")
def login_page(request: Request, next: str | None = None):
    if getattr(request.state, "user", None):
        return redirect_to(request, safe_next(next))
    return _login_page(request, next or "/", expired=request.query_params.get("expired") == "1")


@router.post("/login")
def login_submit(
    request: Request,
    password: str = Form(""),
    next: str = Form("/"),
    csrf_token: str = Form("", alias="_csrf"),
):
    verify_csrf(request, {"_csrf": csrf_token})
    client = client_ip(request)
    if _rate_limited(client):
        _record_locked(client)
        error = t("Too many attempts. Wait a minute and try again.")
        return _login_page(request, next, error=error, status_code=429)
    if not password_ok(password):
        _record_failure(client)
        events.record("login_failed", "warn", ip=client)
        return _login_page(request, next, error=t("Wrong password."), status_code=400)
    _clear_failures(client)
    _start_session(request)
    events.record("login_ok", "ok", ip=client)
    return redirect_to(request, safe_next(next))


# ---------------------------------------------------------------- passkeys (ADR 0030)


def check_passkey_request(request: Request, payload: dict) -> str:
    """CSRF token and login limit of a JSON request; returns the client address."""
    try:
        verify_csrf(request, payload)
    except HTTPException:
        raise PasskeyError(
            t("The form is out of date. Reload the page and try again."), 403
        ) from None
    client = client_ip(request)
    if _rate_limited(client):
        _record_locked(client)
        raise PasskeyError(t("Too many attempts. Wait a minute and try again."), 429)
    return client


def credential_of(payload: dict) -> dict:
    credential = payload.get("credential")
    if not isinstance(credential, dict):
        raise PasskeyError(t("The answer of the passkey is not valid."))
    return credential


def confirm_password(client: str, password: object) -> None:
    """Ask for the password again; a wrong one counts for the login limit."""
    if not password_ok(str(password or "")):
        _record_failure(client)
        events.record("login_failed", "warn", ip=client)
        raise PasskeyError(t("Wrong password."), 403)


@router.get("/login/passkey")
def login_passkey_available(host: str = "", db: Session = Depends(get_db)):
    return {"available": passkeys.available_for(db, host)}


@router.post("/login/passkey/options")
def login_passkey_options(request: Request, payload: dict = Body()):
    check_passkey_request(request, payload)
    return passkeys.login_options(request)


@router.post("/login/passkey")
def login_passkey(request: Request, payload: dict = Body(), db: Session = Depends(get_db)):
    client = check_passkey_request(request, payload)
    row = passkeys.authenticate(db, credential_of(payload))
    if row is None:
        _record_failure(client)
        events.record("login_failed", "warn", ip=client)
        raise PasskeyError(t("This passkey is not valid here. Sign in with the password."), 401)
    _clear_failures(client)
    _start_session(request, row.credential_id)
    events.record("login_ok", "ok", ip=client, passkey=row.name)
    return {"next": root_path(request) + safe_next(str(payload.get("next") or "/"))}


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    request.session.clear()
    events.record("logout", "info", ip=client_ip(request))
    return redirect_to(request, "/")
