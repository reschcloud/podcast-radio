# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Sign-in without a username (ADR 0029) and with passkeys (ADR 0030).

``Device`` is a software authenticator: it does what Face ID or a password manager does.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import select
from webauthn.helpers import bytes_to_base64url as b64

from app import events, passkeys
from app.db import SessionLocal
from app.models import Passkey

PASSWORD = "password12345"  # gitleaks:allow
HOST = "radio.example.org"
ORIGIN = f"https://{HOST}"
UP, UV, AT = 0x01, 0x04, 0x40


class Device:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = secrets.token_bytes(32)
        self.count = 0

    def _client_data(self, kind: str, options: dict, origin: str) -> bytes:
        data = {"type": kind, "challenge": options["challenge"], "origin": origin}
        return json.dumps(data).encode()

    def _auth_data(self, rp_id: str, flags: int, extra: bytes = b"") -> bytes:
        head = hashlib.sha256(rp_id.encode()).digest() + bytes([flags])
        return head + struct.pack(">I", self.count) + extra

    def _answer(self, **response: object) -> dict:
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "clientExtensionResults": {},
            "response": response,
        }

    def create(self, options: dict, origin: str = ORIGIN, flags: int = UP | UV) -> dict:
        n = self.key.public_key().public_numbers()
        x, y = n.x.to_bytes(32, "big"), n.y.to_bytes(32, "big")
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: x, -3: y})
        extra = bytes(16) + struct.pack(">H", len(self.id)) + self.id + cose
        auth_data = self._auth_data(options["rp"]["id"], flags | AT, extra)
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return self._answer(
            clientDataJSON=b64(self._client_data("webauthn.create", options, origin)),
            attestationObject=b64(attestation),
        )

    def get(
        self,
        options: dict,
        origin: str = ORIGIN,
        flags: int = UP | UV,
        rp_id: str | None = None,
    ) -> dict:
        client_data = self._client_data("webauthn.get", options, origin)
        auth_data = self._auth_data(rp_id or options["rpId"], flags)
        signed = auth_data + hashlib.sha256(client_data).digest()
        return self._answer(
            clientDataJSON=b64(client_data),
            authenticatorData=b64(auth_data),
            signature=b64(self.key.sign(signed, ec.ECDSA(hashes.SHA256()))),
            userHandle=b64(passkeys.USER_HANDLE),
        )


def _csrf(client) -> str:
    # The sign-in form, or the sign-out button after the redirect of a signed-in client.
    page = client.get("/login").text
    match = re.search(r'name="_csrf" value="([^"]+)"', page)
    assert match is not None
    return match.group(1)


def _post(client, path: str, **payload):
    return client.post(path, json={"_csrf": _csrf(client), **payload}, follow_redirects=False)


def _password_login(client) -> None:
    data = {"_csrf": _csrf(client), "password": PASSWORD}
    assert client.post("/login", data=data, follow_redirects=False).status_code == 303


def _signed_in(client) -> bool:
    return client.get("/admin", follow_redirects=False).status_code == 200


def _options(client, password: str = PASSWORD):
    return _post(client, "/admin/settings/passkeys/options", password=password)


def _register(client, device: Device, name: str = "iPhone") -> None:
    credential = device.create(_options(client).json())
    response = _post(client, "/admin/settings/passkeys", name=name, credential=credential)
    assert response.status_code == 200, response.text


def _login(client, device: Device, next: str = "/admin", **kw):
    options = _post(client, "/login/passkey/options").json()
    return _post(client, "/login/passkey", credential=device.get(options, **kw), next=next)


def _delete(client, passkey_id: int, **data):
    return client.post(
        f"/admin/settings/passkeys/{passkey_id}/delete",
        data={"_csrf": _csrf(client), **data},
        follow_redirects=False,
    )


@pytest.fixture
def web(client):
    client.headers["Origin"] = ORIGIN
    _password_login(client)
    return client


@pytest.fixture
def device(web) -> Device:
    device = Device()
    _register(web, device)
    web.cookies.clear()
    return device


def test_login_form_has_only_a_password(client):
    page = client.get("/login").text
    form = page[page.index('<form method="post" action="/login"') :]
    form = form[: form.index("</form>")]
    assert "username" not in form
    # AutoFill (ADR 0029): the password is the first input and has a label with "for".
    assert form.index('<label for="password">') < form.index("<input")
    assert form.index("<input") == form.index('<input id="password" name="password"')
    assert 'id="passkey-login"' in form and "hidden>" in form


def test_register_and_login(web, device):
    assert not _signed_in(web)
    response = _login(web, device, next="/admin/settings")
    assert response.status_code == 200, response.text
    assert response.json() == {"next": "/admin/settings"}
    page = web.get("/admin/settings").text
    assert "Domain: radio.example.org" in page and "Last used: just now" in page
    assert "with the passkey iPhone." in page
    # The password still works.
    web.cookies.clear()
    _password_login(web)
    assert _signed_in(web)


def test_login_does_not_redirect_to_other_sites(web, device):
    assert _login(web, device, next="https://evil.example.org/x").json() == {"next": "/"}


def test_options_ask_for_verification(web, device):
    _password_login(web)
    created = _options(web).json()
    assert created["rp"]["id"] == HOST
    assert created["authenticatorSelection"]["userVerification"] == "required"
    assert created["authenticatorSelection"]["residentKey"] == "required"
    assert [item["id"] for item in created["excludeCredentials"]] == [b64(device.id)]
    login = _post(web, "/login/passkey/options").json()
    assert login["userVerification"] == "required"
    assert not login.get("allowCredentials")  # reveals no passkeys


def test_available_only_for_the_domain(web):
    def available(host: str) -> bool:
        return web.get("/login/passkey", params={"host": host}).json()["available"]

    assert available(HOST) is False
    _register(web, Device())
    web.cookies.clear()
    assert available(HOST) is True
    assert available("other.example.org") is False


def test_adding_needs_session_password_and_csrf(web):
    response = _options(web, "wrong")
    assert response.status_code == 403 and response.json() == {"error": "Wrong password."}
    path = "/admin/settings/passkeys/options"
    assert web.post(path, json={"password": PASSWORD}).status_code == 403
    assert web.post("/login/passkey/options", json={}).status_code == 403
    web.cookies.clear()
    assert _options(web).status_code == 303
    assert _post(web, "/admin/settings/passkeys", name="x", credential={}).status_code == 303


@pytest.mark.parametrize("name", ["", "  ", "x" * 81])
def test_name_is_checked(web, name):
    credential = Device().create(_options(web).json())
    response = _post(web, "/admin/settings/passkeys", name=name, credential=credential)
    assert response.status_code == 400


@pytest.mark.parametrize(
    "origin", ["http://radio.example.org", "https://192.168.1.5", "https://[::1]", "null", ""]
)
def test_needs_https_and_a_domain(web, origin):
    web.headers["Origin"] = origin
    assert _options(web).status_code == 400
    assert _post(web, "/login/passkey/options").status_code == 400


def test_localhost_works_for_development(web):
    web.headers["Origin"] = "http://localhost:8000"
    assert _options(web).json()["rp"]["id"] == "localhost"


@pytest.mark.parametrize(
    "kw",
    [
        {"origin": "https://evil.example.org"},
        {"rp_id": "evil.example.org"},
        {"flags": UP},  # without Face ID or PIN
    ],
)
def test_login_refuses_wrong_answers(web, device, kw):
    assert _login(web, device, **kw).status_code == 401
    assert not _signed_in(web)
    assert events.recent()[0]["kind"] == "login_failed"


def test_login_refuses_foreign_key_and_unknown_passkey(web, device):
    fake = Device()
    assert _login(web, fake).status_code == 401
    fake.id = device.id
    assert _login(web, fake).status_code == 401
    assert not _signed_in(web)


def test_register_refuses_missing_verification_and_duplicates(web):
    credential = Device().create(_options(web).json(), flags=UP)
    response = _post(web, "/admin/settings/passkeys", name="x", credential=credential)
    assert response.status_code == 400
    device = Device()
    _register(web, device)
    credential = device.create(_options(web).json())
    response = _post(web, "/admin/settings/passkeys", name="x", credential=credential)
    assert response.status_code == 409
    with SessionLocal() as db:
        assert len(db.scalars(select(Passkey)).all()) == 1


def test_challenge_is_single_use_and_bound_to_its_purpose(web, device, monkeypatch):
    credential = device.get(_post(web, "/login/passkey/options").json())
    assert _post(web, "/login/passkey", credential=credential).status_code == 200
    web.cookies.clear()
    assert _post(web, "/login/passkey", credential=credential).status_code == 400
    # A request for a new passkey is not good for a sign-in.
    _password_login(web)
    created = _options(web).json()
    credential = device.get({"challenge": created["challenge"], "rpId": HOST})
    assert _post(web, "/login/passkey", credential=credential).status_code == 400
    monkeypatch.setattr(passkeys, "CHALLENGE_SECONDS", -1)
    assert _login(web, device).status_code == 400


@pytest.mark.parametrize(
    "credential",
    [
        None,
        "x",
        {},
        {"response": None},
        {"response": {"clientDataJSON": "%%%"}},
        {"response": {"clientDataJSON": b64(b"[]")}},
        {"response": {"clientDataJSON": b64(b'{"challenge": 5}')}},
    ],
)
def test_broken_answers_are_refused(client, credential):
    response = _post(client, "/login/passkey", credential=credential)
    assert response.status_code == 400 and response.json()["error"]


def test_copied_passkey_is_detected_by_the_counter(web, device):
    device.count = 5
    assert _login(web, device).status_code == 200
    device.count = 4
    assert _login(web, device).status_code == 401


def test_failed_passkeys_count_for_the_login_limit(web, device):
    for _ in range(5):
        assert _login(web, Device()).status_code == 401
    assert _post(web, "/login/passkey/options").status_code == 429
    data = {"_csrf": _csrf(web), "password": PASSWORD}
    assert web.post("/login", data=data).status_code == 429


def test_delete_ends_its_sessions_but_not_the_current_one(web, device):
    with SessionLocal() as db:
        passkey_id = db.scalar(select(Passkey.id))
    lost = TestClient(web.app, headers={"Origin": ORIGIN})
    assert _login(lost, device).status_code == 200
    assert _login(web, device).status_code == 200
    assert _signed_in(lost)

    question = _delete(web, passkey_id)
    assert question.status_code == 200 and "Delete the passkey iPhone?" in question.text
    assert _delete(web, passkey_id, confirmed="1").status_code == 303
    # A new passkey must not bring the old session back, even if it gets the same row id.
    _register(web, Device(), "New")
    assert not _signed_in(lost)
    assert _signed_in(web)
    assert _login(web, device).status_code == 401
    assert _delete(web, 999, confirmed="1").status_code == 404


def test_passkey_survives_a_new_password(web, device, monkeypatch):
    from app.config import get_settings

    assert _login(web, device).status_code == 200
    monkeypatch.setattr(get_settings(), "admin_password", "brand-new-password-123")
    assert not _signed_in(web)
    assert _login(web, device).status_code == 200
    assert _signed_in(web)
