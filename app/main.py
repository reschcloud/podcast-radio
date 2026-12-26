# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, appsettings, events, i18n, updatecheck
from .config import get_settings
from .db import SessionLocal, run_migrations
from .i18n import t
from .mix import sync_mix_station
from .passkeys import PasskeyError
from .passkeys import exists as passkey_exists
from .security import password_fingerprint, session_secret
from .seed import seed_example_stations
from .web import admin, auth, player, pwa
from .web.common import render, request_path, root_path
from .worker import worker

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_PATHS = {
    "/",
    "/login",
    "/login/passkey",
    "/login/passkey/options",
    "/healthz",
    "/manifest.webmanifest",
    "/sw.js",
    "/offline",
    "/apple-touch-icon.png",
    "/apple-touch-icon-precomposed.png",
    "/favicon.ico",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Never log request URLs: the Telegram bot token is part of its API URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    reasons = settings.insecure_reasons
    if reasons:
        message = "insecure configuration: " + "; ".join(reasons)
        if not settings.allow_insecure_defaults:
            raise RuntimeError(
                message
                + " (set PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS=true only for local development)"
            )
        log.warning("%s (allowed by PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS)", message)
    settings.ensure_dirs()
    run_migrations(settings)
    with SessionLocal() as db:
        appsettings.seed_defaults(db)
        seed_example_stations(db)
        updatecheck.load_preferences(db)
        sync_mix_station(db)
    worker.start()
    log.info("podcast-radio %s started", __version__)
    events.record("app_started", "info", version=__version__)
    try:
        yield
    finally:
        worker.stop()
        log.info("podcast-radio stopped")


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/static/") or path.startswith("/stream/")


async def _session_user(request: Request) -> str | None:
    """The signed-in operator. A new password ends all sessions, a deleted passkey its own."""
    user = request.session.get("user")
    if not user:
        return None
    if request.session.get("pwf") == password_fingerprint(get_settings()):
        passkey = request.session.get("passkey")
        if passkey is None or await run_in_threadpool(passkey_exists, passkey):
            return user
    request.session.clear()
    return None


def _set_security_headers(response, request: Request, path: str) -> None:
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'",
    )
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if (request.url.scheme == "https") or (
        request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
    ):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if not path.startswith("/static/") and not path.startswith("/stream/"):
        response.headers.setdefault("Cache-Control", "no-store")


SESSION_COOKIE = "podcast_radio_session"


class SecureCookieOnHttps:
    """Mark the session cookie Secure on HTTPS requests.

    With trusted proxies Uvicorn sets the scheme from X-Forwarded-Proto, so this works
    behind a reverse proxy without PODCAST_RADIO_COOKIE_SECURE=true.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("scheme") != "https":
            await self.app(scope, receive, send)
            return

        async def send_secure(message) -> None:
            if message["type"] == "http.response.start":
                headers = []
                for name, value in message.get("headers", []):
                    if (
                        name.lower() == b"set-cookie"
                        and value.startswith(SESSION_COOKIE.encode() + b"=")
                        and b"; secure" not in value.lower()
                    ):
                        value += b"; secure"
                    headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_secure)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Podcast Radio",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def language_auth_and_headers(request: Request, call_next):
        token = i18n.activate(
            i18n.negotiate(request.cookies.get(i18n.COOKIE), request.headers.get("accept-language"))
        )
        try:
            root = root_path(request)
            path = request.url.path
            if root and path.startswith(root):
                path = path[len(root) :] or "/"
            user = await _session_user(request)
            request.state.user = user
            if not _is_public(path) and user is None:
                target = f"{root}/login" if root else "/login"
                params = {"next": path + (f"?{request.url.query}" if request.url.query else "")}
                response = RedirectResponse(f"{target}?{urlencode(params)}", status_code=303)
                _set_security_headers(response, request, path)
                return response
            response = await call_next(request)
            _set_security_headers(response, request, path)
            return response
        finally:
            i18n.deactivate(token)

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret(settings.secret_key),
        session_cookie=SESSION_COOKIE,
        max_age=settings.session_max_age,
        https_only=settings.cookie_secure,
        same_site="lax",
    )
    app.add_middleware(SecureCookieOnHttps)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = str(exc.detail) if exc.detail else None
        if not _is_public(request_path(request)) and getattr(request.state, "user", None) is None:
            return JSONResponse({"error": detail or "HTTP error"}, status_code=exc.status_code)
        if exc.status_code == 403 and detail == "CSRF validation failed":
            detail = t("The form is out of date. Reload the page and try again.")
        return render(
            request,
            "error.html",
            title=t("Error"),
            message=detail or t("The request failed."),
            status_code=exc.status_code,
        )

    @app.exception_handler(PasskeyError)
    async def passkey_error(request: Request, exc: PasskeyError):
        return JSONResponse({"error": exc.message}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request_path(request))
        return JSONResponse({"error": "internal error"}, status_code=500)

    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
    app.include_router(auth.router)
    app.include_router(player.router)
    app.include_router(admin.router)
    app.include_router(pwa.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return _healthz()

    return app


def _healthz():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        log.exception("health check: database unavailable")
        return JSONResponse({"status": "error", "detail": "database unavailable"}, status_code=503)
    worker_ok = worker.healthy or not get_settings().worker_enabled
    body = {
        "status": "ok" if worker_ok else "error",
        "version": __version__,
        "worker": worker.running,
    }
    if not worker_ok:
        body["detail"] = "background worker stopped or made no progress"
        return JSONResponse(body, status_code=503)
    return body


app = create_app()
