from __future__ import annotations

from datetime import timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from authlib.jose import JsonWebKey, jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.requests import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    TX_COOKIE,
    OIDCClient,
    Principal,
    _decode_id_token,
    _digest,
    create_session,
    get_principal,
    get_oidc_client,
    oidc_callback,
    oidc_login,
    verify_write_request,
)
from app.config import Settings
from app.config import get_settings
from app.database import get_db
from app.main import app
from app.models import AuthSession, Membership, OIDCLoginTransaction, Organization, User, UserIdentity, utcnow


class FakeOIDC(OIDCClient):
    def __init__(self, token: str, jwks: dict) -> None:
        self.token = token
        self._jwks = jwks
        self.exchanges: list[dict] = []

    def discovery(self, issuer: str) -> dict:
        return {"issuer": issuer, "authorization_endpoint": "https://issuer.example/authorize", "token_endpoint": "https://issuer.example/token", "jwks_uri": "https://issuer.example/jwks"}

    def exchange_code(self, token_endpoint: str, client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str) -> dict:
        self.exchanges.append({"endpoint": token_endpoint, "client_id": client_id, "code": code, "redirect_uri": redirect_uri, "verifier": verifier})
        return {"id_token": self.token}

    def jwks(self, jwks_uri: str) -> dict:
        return self._jwks


def request(*, cookie: str = "", headers: dict[str, str] | None = None) -> Request:
    values = [(b"host", b"testserver")]
    if cookie:
        values.append((b"cookie", cookie.encode()))
    values.extend((key.lower().encode(), value.encode()) for key, value in (headers or {}).items())
    result = Request({"type": "http", "method": "GET", "scheme": "https", "path": "/auth/callback", "headers": values, "client": ("127.0.0.1", 1234)})
    result.state.request_id = "auth-test"
    return result


def auth_settings() -> Settings:
    return Settings(_env_file=None, public_origin="https://fod.example.test", oidc_issuer_url="https://issuer.example", oidc_client_id="fod-web", oidc_client_secret="secret", auth_encryption_key=Fernet.generate_key().decode())


def signed_token(settings: Settings, nonce: str, changes: dict | None = None, alg: str = "RS256") -> tuple[str, dict]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = JsonWebKey.import_key(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo), {"kid": "test-key"})
    claims = {"iss": settings.oidc_issuer_url, "sub": "subject-1", "aud": settings.oidc_client_id, "exp": int((utcnow() + timedelta(minutes=5)).timestamp()), "iat": int(utcnow().timestamp()), "nonce": nonce}
    claims.update(changes or {})
    signing_key = b"test-hmac-key" if alg.startswith("HS") else key
    return jwt.encode({"alg": alg, "kid": "test-key"}, claims, signing_key).decode(), {"keys": [public.as_dict()]}


def create_identity(db: Session, settings: Settings) -> User:
    org = Organization(slug="test-org", display_name="Test organization")
    user = User(organization=org, email="operator@example.test", display_name="Operator")
    db.add_all([org, user, UserIdentity(user=user, issuer=settings.oidc_issuer_url, subject="subject-1"), Membership(user=user, role="ops_admin")])
    db.commit()
    return user


def cookie_value(response: RedirectResponse, name: str) -> str:
    values = response.headers.get_list("set-cookie") if hasattr(response.headers, "get_list") else response.headers.getlist("set-cookie")
    for value in values:
        if value.startswith(f"{name}="):
            return value.split(";", 1)[0].split("=", 1)[1]
    raise AssertionError(f"missing {name} cookie")


def test_oidc_code_pkce_browser_binding_and_replay_protection(db: Session) -> None:
    settings = auth_settings()
    user = create_identity(db, settings)
    first_response = RedirectResponse("/fod/")
    # Login creates the nonce; sign a token only after reading the protected row.
    bootstrap = FakeOIDC("placeholder", {"keys": []})
    location = oidc_login(request(), first_response, db, settings, bootstrap)
    query = parse_qs(urlparse(location).query)
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://fod.example.test/fod/auth/callback"]
    binding = cookie_value(first_response, TX_COOKIE)
    transaction = db.scalar(select(OIDCLoginTransaction).where(OIDCLoginTransaction.state_hash == _digest(query["state"][0])))
    assert transaction is not None
    nonce = Fernet(settings.auth_encryption_key.encode()).decrypt(transaction.nonce_encrypted.encode()).decode()
    token, jwks = signed_token(settings, nonce)
    oidc = FakeOIDC(token, jwks)
    callback_response = RedirectResponse("/fod/")
    logged_in = oidc_callback(request(cookie=f"{TX_COOKIE}={binding}"), callback_response, db, settings, oidc, state=query["state"][0], code="authorization-code")
    assert logged_in.id == user.id
    assert oidc.exchanges[0]["verifier"]
    assert "Path=/fod/auth" in first_response.headers["set-cookie"]
    with pytest.raises(HTTPException) as replay:
        oidc_callback(request(cookie=f"{TX_COOKIE}={binding}"), RedirectResponse("/fod/"), db, settings, oidc, state=query["state"][0], code="authorization-code")
    assert replay.value.status_code == 401


def test_oidc_rejects_wrong_browser_and_invalid_claims(db: Session) -> None:
    settings = auth_settings()
    create_identity(db, settings)
    response = RedirectResponse("/fod/")
    location = oidc_login(request(), response, db, settings, FakeOIDC("placeholder", {"keys": []}))
    state = parse_qs(urlparse(location).query)["state"][0]
    with pytest.raises(HTTPException) as wrong_browser:
        oidc_callback(request(cookie=f"{TX_COOKIE}=other-browser"), RedirectResponse("/fod/"), db, settings, FakeOIDC("placeholder", {"keys": []}), state=state, code="code")
    assert wrong_browser.value.status_code == 401
    token, jwks = signed_token(settings, "wrong-nonce")
    with pytest.raises(ValueError):
        _decode_id_token(token, FakeOIDC(token, jwks).discovery(settings.oidc_issuer_url), settings, "expected-nonce", FakeOIDC(token, jwks))


@pytest.mark.parametrize("changes, nonce, alg", [
    ({"iss": "https://wrong.example"}, "nonce", "RS256"), ({"aud": "other"}, "nonce", "RS256"),
    ({"aud": ["fod-web", "other"]}, "nonce", "RS256"), ({"aud": ["fod-web", "other"], "azp": "other"}, "nonce", "RS256"),
    ({"exp": int((utcnow() - timedelta(seconds=1)).timestamp())}, "nonce", "RS256"), ({"iat": int((utcnow() + timedelta(minutes=2)).timestamp())}, "nonce", "RS256"),
    ({}, "wrong", "RS256"), ({}, "nonce", "HS256"),
])
def test_id_token_claim_matrix_fails_closed(changes: dict, nonce: str, alg: str) -> None:
    settings = auth_settings()
    token, jwks = signed_token(settings, "nonce", changes, alg)
    oidc = FakeOIDC(token, jwks)
    with pytest.raises(ValueError):
        _decode_id_token(token, oidc.discovery(settings.oidc_issuer_url), settings, nonce, oidc)
    with pytest.raises(ValueError):
        _decode_id_token(token, oidc.discovery(settings.oidc_issuer_url), settings, "nonce", FakeOIDC(token, {"keys": []}))


def test_session_expiry_revoke_and_csrf_origin_metadata(db: Session) -> None:
    settings = auth_settings()
    user = create_identity(db, settings)
    response = RedirectResponse("/fod/")
    create_session(db, response, user)
    session_token, csrf = cookie_value(response, SESSION_COOKIE), cookie_value(response, CSRF_COOKIE)
    principal = get_principal(request(cookie=f"{SESSION_COOKIE}={session_token}"), db)
    assert principal.can("business.write")
    good = request(cookie=f"{SESSION_COOKIE}={session_token}; {CSRF_COOKIE}={csrf}", headers={"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf})
    assert verify_write_request(good, principal, db, settings) == principal
    bad = request(cookie=f"{SESSION_COOKIE}={session_token}; {CSRF_COOKIE}={csrf}", headers={"Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site", "X-CSRF-Token": csrf})
    with pytest.raises(HTTPException) as invalid_origin:
        verify_write_request(bad, principal, db, settings)
    assert invalid_origin.value.status_code == 403
    stored = db.scalar(select(AuthSession).where(AuthSession.token_hash == _digest(session_token)))
    assert stored is not None
    stored.revoked_at = utcnow()
    db.commit()
    with pytest.raises(HTTPException) as revoked:
        get_principal(request(cookie=f"{SESSION_COOKIE}={session_token}"), db)
    assert revoked.value.status_code == 401


@pytest.mark.parametrize(
    "headers_builder, cookie_builder, mutate_db, expected_status",
    [
        (lambda csrf, settings: {"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin"}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", False, 403),
        (lambda csrf, settings: {"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf}, lambda token, csrf: f"{SESSION_COOKIE}={token}", False, 403),
        (lambda csrf, settings: {"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": "different-token"}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", False, 403),
        (lambda csrf, settings: {"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", True, 403),
        (lambda csrf, settings: {"Origin": settings.public_origin, "X-CSRF-Token": csrf}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", False, 403),
        (lambda csrf, settings: {"Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site", "X-CSRF-Token": csrf}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", False, 403),
        (lambda csrf, settings: {"Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf}, lambda token, csrf: f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}", False, None),
    ],
    ids=("missing-header", "missing-cookie", "header-cookie-mismatch", "stored-hash-mismatch", "missing-fetch-metadata", "cross-site", "valid"),
)
def test_verify_write_request_csrf_matrix_uses_fresh_sessions(
    db: Session,
    headers_builder,
    cookie_builder,
    mutate_db: bool,
    expected_status: int | None,
) -> None:
    """Every CSRF negative path is isolated so revocation cannot mask a later case."""
    settings = auth_settings()
    user = create_identity(db, settings)
    issued = RedirectResponse("/fod/")
    create_session(db, issued, user)
    token, csrf = cookie_value(issued, SESSION_COOKIE), cookie_value(issued, CSRF_COOKIE)
    principal = get_principal(request(cookie=f"{SESSION_COOKIE}={token}"), db)
    if mutate_db:
        stored = db.get(AuthSession, principal.session_id)
        assert stored is not None
        stored.csrf_hash = _digest("not-the-browser-token")
        db.commit()
    candidate = request(
        cookie=cookie_builder(token, csrf),
        headers=headers_builder(csrf, settings),
    )
    if expected_status is None:
        assert verify_write_request(candidate, principal, db, settings) == principal
    else:
        with pytest.raises(HTTPException) as rejected:
            verify_write_request(candidate, principal, db, settings)
        assert rejected.value.status_code == expected_status


def test_session_idle_absolute_and_sliding_boundaries_handle_sqlite_datetimes(db: Session) -> None:
    settings = auth_settings()
    user = create_identity(db, settings)
    issued = RedirectResponse("/fod/")
    create_session(db, issued, user)
    token = cookie_value(issued, SESSION_COOKIE)
    stored = db.scalar(select(AuthSession).where(AuthSession.token_hash == _digest(token)))
    assert stored is not None
    # SQLite returns naive values despite timezone=True; the security checks must
    # interpret them as UTC instead of crashing or extending a stale session.
    stored.last_seen_at = utcnow() - timedelta(minutes=2)
    stored.idle_expires_at = utcnow() + timedelta(minutes=5)
    stored.absolute_expires_at = utcnow() + timedelta(minutes=10)
    db.commit()
    get_principal(request(cookie=f"{SESSION_COOKIE}={token}"), db)
    db.refresh(stored)
    assert stored.last_seen_at.replace(tzinfo=timezone.utc) > utcnow() - timedelta(minutes=1)
    assert stored.idle_expires_at.replace(tzinfo=timezone.utc) <= stored.absolute_expires_at.replace(tzinfo=timezone.utc)
    stored.idle_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    with pytest.raises(HTTPException):
        get_principal(request(cookie=f"{SESSION_COOKIE}={token}"), db)
    stored.idle_expires_at = utcnow() + timedelta(minutes=1)
    stored.absolute_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    with pytest.raises(HTTPException):
        get_principal(request(cookie=f"{SESSION_COOKIE}={token}"), db)


def test_anonymous_business_api_is_denied_and_role_capabilities_are_explicit(session_factory) -> None:
    previous = dict(app.dependency_overrides)
    def override_db():
        with session_factory() as session:
            yield session
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as raw_client:
            assert raw_client.get("/api/v1/dashboard/overview").status_code == 401
            assert raw_client.get("/api/v1/alerts").status_code == 401
            assert raw_client.post("/api/v1/alerts/nope/claim", json={}).status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)

    expected = {
        "viewer": (True, False, False, False),
        "operator": (True, True, True, False),
        "group_manager": (True, True, True, False),
        "auditor": (True, True, False, False),
        "app_admin": (False, False, False, True),
        "ops_admin": (True, True, True, False),
    }
    for role, capabilities in expected.items():
        principal = Principal("user", "org", "u@example.test", "U", frozenset({role}), "session")
        assert tuple(principal.can(item) for item in ("aggregate.read", "business.read", "business.write", "security.manage")) == capabilities


def test_logout_is_csrf_protected_revokes_session_and_clears_cookies(session_factory) -> None:
    settings = auth_settings()
    with session_factory() as db:
        user = create_identity(db, settings)
        issued = RedirectResponse("/fod/")
        create_session(db, issued, user)
        token, csrf = cookie_value(issued, SESSION_COOKIE), cookie_value(issued, CSRF_COOKIE)
    previous = dict(app.dependency_overrides)
    def override_db():
        with session_factory() as session:
            yield session
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: settings
    cookie = f"{SESSION_COOKIE}={token}; {CSRF_COOKIE}={csrf}"
    headers = {"Cookie": cookie, "Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf}
    try:
        with TestClient(app) as raw_client:
            for invalid in ({}, {"Cookie": cookie, "Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": "bad"}, {"Cookie": cookie, "Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site", "X-CSRF-Token": csrf}):
                assert raw_client.post("/auth/logout", headers=invalid).status_code in {401, 403}
            response = raw_client.post("/auth/logout", headers=headers)
            assert response.status_code == 204
            assert "Max-Age=0" in ";".join(response.headers.get_list("set-cookie"))
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
    with session_factory() as db:
        stored = db.scalar(select(AuthSession).where(AuthSession.token_hash == _digest(token)))
        assert stored is not None and stored.revoked_at is not None


@pytest.mark.parametrize("value", ["http://fod.example.test", "https://user:pass@fod.example.test", "https://fod.example.test/path", "https://fod.example.test/?query=1", "https://fod.example.test/#fragment"])
def test_production_rejects_unsafe_public_origin(value: str) -> None:
    settings = Settings(_env_file=None, app_env="production", public_origin=value, oidc_issuer_url="https://issuer.example/realm", oidc_client_id="client", oidc_client_secret="secret", auth_encryption_key=Fernet.generate_key().decode())
    with pytest.raises(ValueError):
        settings.validate_auth()


def test_production_requires_fixed_valid_auth_key() -> None:
    settings = Settings(_env_file=None, app_env="production", public_origin="https://fod.example.test/", oidc_issuer_url="https://issuer.example/realm", oidc_client_id="client", oidc_client_secret="secret")
    with pytest.raises(ValueError):
        settings.validate_auth()


def test_partial_or_unsafe_oidc_configuration_fails_closed() -> None:
    with pytest.raises(ValueError, match="incomplete"):
        Settings(_env_file=None, oidc_issuer_url="https://issuer.example").validate_auth()
    with pytest.raises(ValueError, match="OIDC_ISSUER_URL"):
        Settings(_env_file=None, public_origin="https://fod.example.test", oidc_issuer_url="http://issuer.example", oidc_client_id="client", oidc_client_secret="secret", auth_encryption_key=Fernet.generate_key().decode()).validate_auth()


def test_oversized_untrusted_request_id_is_replaced(client) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "x" * 81})
    assert response.status_code == 200
    assert response.headers["x-request-id"] != "x" * 81
    assert len(response.headers["x-request-id"]) <= 80


def test_six_roles_enforce_real_http_endpoint_matrix(session_factory) -> None:
    settings = auth_settings()
    credentials: dict[str, tuple[str, str]] = {}
    with session_factory() as db:
        org = Organization(slug="matrix-org", display_name="Matrix")
        db.add(org)
        db.commit()
        for role in ("viewer", "operator", "group_manager", "auditor", "app_admin", "ops_admin"):
            user = User(organization_id=org.id, email=f"{role}@example.test", display_name=role)
            db.add_all([user, Membership(user=user, role=role)])
            db.commit()
            issued = RedirectResponse("/fod/")
            create_session(db, issued, user)
            credentials[role] = (cookie_value(issued, SESSION_COOKIE), cookie_value(issued, CSRF_COOKIE))
    previous = dict(app.dependency_overrides)
    def override_db():
        with session_factory() as session:
            yield session
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: settings
    expected = {
        "viewer": (200, 403, 403), "operator": (200, 200, 422), "group_manager": (200, 200, 422),
        "auditor": (200, 200, 403), "app_admin": (403, 403, 403), "ops_admin": (200, 200, 422),
    }
    try:
        with TestClient(app) as raw_client:
            for role, (session_token, csrf) in credentials.items():
                cookie = f"{SESSION_COOKIE}={session_token}; {CSRF_COOKIE}={csrf}"
                write_headers = {"Cookie": cookie, "Origin": settings.public_origin, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf, "X-FOD-Actor": "spoofed"}
                overview_status, alerts_status, write_status = expected[role]
                assert raw_client.get("/api/v1/dashboard/overview", headers={"Cookie": cookie}).status_code == overview_status
                assert raw_client.get("/api/v1/rankings", headers={"Cookie": cookie}).status_code == overview_status
                assert raw_client.get("/api/v1/alerts", headers={"Cookie": cookie}).status_code == alerts_status
                assert raw_client.post("/api/v1/alerts/missing/claim", headers=write_headers, json={"project_group": "fod", "project_code": "flow-roleod", "expected_version": 1}).status_code == write_status
                result_status = 404 if write_status == 422 else write_status
                assert raw_client.patch("/api/v1/alerts/missing/result", headers=write_headers, json={"result": "closed", "expected_version": 1}).status_code == result_status
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_oidc_http_routes_use_dependency_override_and_emit_security_audit(session_factory) -> None:
    settings = auth_settings()
    with session_factory() as db:
        create_identity(db, settings)
    oidc = FakeOIDC("placeholder", {"keys": []})
    previous = dict(app.dependency_overrides)
    def override_db():
        with session_factory() as session:
            yield session
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_oidc_client] = lambda: oidc
    try:
        with TestClient(app) as raw_client:
            login = raw_client.get("/auth/login", follow_redirects=False)
            assert login.status_code == 302 and login.headers["cache-control"] == "no-store"
            query = parse_qs(urlparse(login.headers["location"]).query)
            assert query["response_type"] == ["code"] and query["code_challenge_method"] == ["S256"]
            assert "Secure" in login.headers["set-cookie"] and "HttpOnly" in login.headers["set-cookie"] and "Path=/fod/auth" in login.headers["set-cookie"]
            binding = cookie_value(login, TX_COOKIE)
            with session_factory() as db:
                transaction = db.scalar(select(OIDCLoginTransaction).where(OIDCLoginTransaction.state_hash == _digest(query["state"][0])))
                assert transaction is not None
                nonce = Fernet(settings.auth_encryption_key.encode()).decrypt(transaction.nonce_encrypted.encode()).decode()
            oidc.token, oidc._jwks = signed_token(settings, nonce)
            callback = raw_client.get(f"/auth/callback?state={query['state'][0]}&code=good", headers={"Cookie": f"{TX_COOKIE}={binding}"}, follow_redirects=False)
            assert callback.status_code == 302 and callback.headers["cache-control"] == "no-store"
            session_token, csrf = cookie_value(callback, SESSION_COOKIE), cookie_value(callback, CSRF_COOKIE)
            me = raw_client.get("/api/v1/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={session_token}; {CSRF_COOKIE}={csrf}"})
            assert me.status_code == 200 and me.headers["cache-control"] == "no-store" and me.json()["csrf_token"] == csrf
            assert raw_client.get(f"/auth/callback?state={query['state'][0]}&code=replay", headers={"Cookie": f"{TX_COOKIE}={binding}"}, follow_redirects=False).status_code == 401
        with session_factory() as db:
            actions = [row.action for row in db.scalars(select(__import__("app.models", fromlist=["SecurityAuditLog"]).SecurityAuditLog)).all()]
            assert {"oidc_login_started", "oidc_login_succeeded"} <= set(actions)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
