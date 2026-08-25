"""Application authentication and authorization boundary.

This module deliberately keeps browser cookies opaque.  Identity assertions are
accepted only from the configured OIDC issuer, and every API caller is reduced
to a database-backed ``Principal`` before business code runs.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import timedelta, timezone
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx
from authlib.jose import JoseError, jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from .config import Settings, get_settings
from .database import get_db
from .models import AuthSession, Membership, OIDCLoginTransaction, SecurityAuditLog, User, UserIdentity, utcnow

SESSION_COOKIE = "__Secure-fod_session"
TX_COOKIE = "__Secure-fod_oidc_tx"
CSRF_COOKIE = "__Secure-fod_csrf"
SESSION_IDLE = timedelta(minutes=30)
SESSION_ABSOLUTE = timedelta(hours=8)
TX_TTL = timedelta(minutes=10)
ROLES = frozenset({"viewer", "operator", "group_manager", "auditor", "app_admin", "ops_admin"})


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _random_token(size: int = 32) -> str:
    return secrets.token_urlsafe(size)


def _pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def _jwt_header(token: str) -> dict[str, Any]:
    try:
        encoded = token.split(".", 1)[0]
        return json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("ID token header is invalid") from exc


def _unauthorized(code: str = "authentication_required", message: str = "需要登录后才能访问") -> HTTPException:
    return HTTPException(status_code=401, detail={"code": code, "message": message})


def _forbidden(code: str = "permission_denied", message: str = "当前账号没有此操作权限") -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


@dataclass(frozen=True)
class Principal:
    user_id: str
    organization_id: str
    email: str
    display_name: str
    roles: frozenset[str]
    session_id: str

    @property
    def audit_actor(self) -> str:
        """Trusted audit identity; never derived from a client header."""
        return f"user:{self.user_id}"

    def can(self, capability: str) -> bool:
        if capability == "aggregate.read":
            return bool(self.roles & {"viewer", "operator", "group_manager", "auditor", "ops_admin"})
        if capability == "business.read":
            return bool(self.roles & {"operator", "group_manager", "auditor", "ops_admin"})
        if capability == "business.write":
            return bool(self.roles & {"operator", "group_manager", "ops_admin"})
        if capability == "security.manage":
            return "app_admin" in self.roles
        return False


class OIDCClient:
    """Small discovery-driven OIDC client, designed for dependency overrides in tests."""

    def discovery(self, issuer: str) -> dict[str, Any]:
        response = httpx.get(f"{issuer.rstrip('/')}/.well-known/openid-configuration", timeout=10.0)
        response.raise_for_status()
        document = response.json()
        if document.get("issuer") != issuer.rstrip("/"):
            raise ValueError("OIDC discovery issuer does not match configured issuer")
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = document.get(field)
            if not isinstance(value, str) or not value.startswith("https://"):
                raise ValueError(f"OIDC discovery has unsafe {field}")
        return document

    def exchange_code(self, token_endpoint: str, client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str) -> dict[str, Any]:
        response = httpx.post(
            token_endpoint,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
            headers={"Accept": "application/json"},
            timeout=10.0,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload.get("id_token"), str):
            raise ValueError("OIDC token response did not contain an id_token")
        return payload

    def jwks(self, jwks_uri: str) -> dict[str, Any]:
        response = httpx.get(jwks_uri, timeout=10.0)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload.get("keys"), list):
            raise ValueError("OIDC JWKS response is invalid")
        return payload


def get_oidc_client() -> OIDCClient:
    return OIDCClient()


def callback_url(settings: Settings) -> str:
    if not settings.external_base_url:
        raise HTTPException(status_code=503, detail={"code": "auth_unavailable", "message": "认证服务尚未配置"})
    return f"{settings.external_base_url}/fod/auth/callback"


def _set_tx_cookie(response: Response, binding: str) -> None:
    response.set_cookie(TX_COOKIE, binding, max_age=600, secure=True, httponly=True, samesite="lax", path="/fod/auth")


def _clear_tx_cookie(response: Response) -> None:
    response.delete_cookie(TX_COOKIE, secure=True, httponly=True, samesite="lax", path="/fod/auth")


def _set_session_cookies(response: Response, token: str, csrf: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=int(SESSION_ABSOLUTE.total_seconds()), secure=True, httponly=True, samesite="lax", path="/fod")
    response.set_cookie(CSRF_COOKIE, csrf, max_age=int(SESSION_ABSOLUTE.total_seconds()), secure=True, httponly=False, samesite="strict", path="/fod")


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True, samesite="lax", path="/fod")
    response.delete_cookie(CSRF_COOKIE, secure=True, httponly=False, samesite="strict", path="/fod")


def _audit(db: Session, request: Request, action: str, *, user: User | None = None, details: dict[str, Any] | None = None) -> None:
    db.add(SecurityAuditLog(
        organization_id=user.organization_id if user else None,
        user_id=user.id if user else None,
        action=action,
        request_id=getattr(request.state, "request_id", None),
        remote_ip=request.client.host if request.client else None,
        details=details or {},
    ))


def oidc_login(request: Request, response: Response, db: Session, settings: Settings, oidc: OIDCClient) -> str:
    settings.validate_auth()
    if not settings.oidc_issuer_url or not settings.oidc_client_id or not settings.auth_encryption_key:
        raise HTTPException(status_code=503, detail={"code": "auth_unavailable", "message": "认证服务尚未配置"})
    try:
        document = oidc.discovery(settings.oidc_issuer_url.rstrip("/"))
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "oidc_unavailable", "message": "身份服务暂时不可用"}) from exc
    state, nonce, binding = _random_token(), _random_token(), _random_token()
    verifier = _random_token(64)
    now = utcnow()
    db.add(OIDCLoginTransaction(
        state_hash=_digest(state), nonce_hash=_digest(nonce), browser_binding_hash=_digest(binding),
        nonce_encrypted=Fernet(settings.auth_encryption_key.encode("ascii")).encrypt(nonce.encode("ascii")).decode("ascii"),
        pkce_verifier_encrypted=Fernet(settings.auth_encryption_key.encode("ascii")).encrypt(verifier.encode("ascii")).decode("ascii"),
        redirect_uri=callback_url(settings), expires_at=now + TX_TTL,
    ))
    _audit(db, request, "oidc_login_started", details={"issuer": document["issuer"]})
    db.commit()
    _set_tx_cookie(response, binding)
    return f"{document['authorization_endpoint']}?{urlencode({'response_type': 'code', 'client_id': settings.oidc_client_id, 'redirect_uri': callback_url(settings), 'scope': 'openid email profile', 'state': state, 'nonce': nonce, 'code_challenge': _pkce_challenge(verifier), 'code_challenge_method': 'S256'})}"


def _decode_id_token(id_token: str, document: dict[str, Any], settings: Settings, nonce: str, oidc: OIDCClient) -> dict[str, Any]:
    try:
        header = _jwt_header(id_token)
        if header.get("alg") not in {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"}:
            raise ValueError("ID token has forbidden signing algorithm")
        claims = jwt.decode(id_token, oidc.jwks(document["jwks_uri"]))
        claims.validate(leeway=0)
    except (JoseError, ValueError, httpx.HTTPError) as exc:
        raise ValueError("ID token signature or standard claims are invalid") from exc
    issuer = settings.oidc_issuer_url.rstrip("/")
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if claims.get("iss") != issuer or settings.oidc_client_id not in audiences or not claims.get("sub"):
        raise ValueError("ID token issuer, audience, or subject is invalid")
    now = int(utcnow().astimezone(timezone.utc).timestamp())
    if not isinstance(claims.get("exp"), int) or not isinstance(claims.get("iat"), int) or claims["exp"] <= now or claims["iat"] > now:
        raise ValueError("ID token exp or iat is invalid")
    if len(audiences) > 1 and claims.get("azp") != settings.oidc_client_id:
        raise ValueError("ID token azp is required for multiple audiences")
    if claims.get("azp") and claims.get("azp") != settings.oidc_client_id:
        raise ValueError("ID token azp is invalid")
    if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(_digest(claims["nonce"]), _digest(nonce)):
        raise ValueError("ID token nonce is invalid")
    return dict(claims)


def oidc_callback(request: Request, response: Response, db: Session, settings: Settings, oidc: OIDCClient, *, state: str, code: str) -> User:
    binding = request.cookies.get(TX_COOKIE)
    if not binding:
        raise _unauthorized("invalid_login_transaction", "登录事务不存在或已过期")
    now = utcnow()
    transaction = db.execute(
        update(OIDCLoginTransaction)
        .where(OIDCLoginTransaction.state_hash == _digest(state), OIDCLoginTransaction.browser_binding_hash == _digest(binding), OIDCLoginTransaction.consumed_at.is_(None), OIDCLoginTransaction.expires_at > now)
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
        .returning(OIDCLoginTransaction)
    ).scalar_one_or_none()
    _clear_tx_cookie(response)
    if transaction is None:
        db.rollback()
        raise _unauthorized("invalid_login_transaction", "登录事务不存在、已过期或已使用")
    try:
        verifier = Fernet(settings.auth_encryption_key.encode("ascii")).decrypt(transaction.pkce_verifier_encrypted.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeDecodeError) as exc:
        db.commit()
        raise _unauthorized("invalid_login_transaction", "登录事务无法验证") from exc
    try:
        document = oidc.discovery(settings.oidc_issuer_url.rstrip("/"))
        tokens = oidc.exchange_code(document["token_endpoint"], settings.oidc_client_id, settings.oidc_client_secret, code, transaction.redirect_uri, verifier)
        # The nonce itself is not retained.  It is generated independently from state and
        # encrypted alongside the verifier in current deployments; legacy rows are rejected.
        nonce = Fernet(settings.auth_encryption_key.encode("ascii")).decrypt(transaction.nonce_encrypted.encode("ascii")).decode("ascii")
        if not hmac.compare_digest(_digest(nonce), transaction.nonce_hash):
            raise ValueError("OIDC transaction nonce is invalid")
        claims = _decode_id_token(tokens["id_token"], document, settings, nonce, oidc)
    except (httpx.HTTPError, ValueError, InvalidToken) as exc:
        _audit(db, request, "oidc_callback_failed", details={"reason": type(exc).__name__})
        db.commit()
        raise _unauthorized("oidc_login_failed", "身份服务返回的登录信息无效") from exc
    identity = db.scalar(select(UserIdentity).options(joinedload(UserIdentity.user)).where(UserIdentity.issuer == settings.oidc_issuer_url.rstrip("/"), UserIdentity.subject == claims["sub"]))
    if identity is None or not identity.user.is_active or not identity.user.organization.is_active:
        _audit(db, request, "oidc_login_denied", user=identity.user if identity else None, details={"reason": "unknown_or_disabled"})
        db.commit()
        raise _forbidden("account_not_authorized", "该身份尚未获准访问系统")
    _audit(db, request, "oidc_login_succeeded", user=identity.user)
    db.commit()
    return identity.user


def create_session(db: Session, response: Response, user: User) -> None:
    now = utcnow()
    token, csrf = _random_token(), _random_token()
    db.add(AuthSession(user_id=user.id, token_hash=_digest(token), csrf_hash=_digest(csrf), last_seen_at=now, idle_expires_at=now + SESSION_IDLE, absolute_expires_at=now + SESSION_ABSOLUTE))
    db.commit()
    _set_session_cookies(response, token, csrf)


def get_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _unauthorized()
    now = utcnow()
    session = db.scalar(select(AuthSession).options(joinedload(AuthSession.user).selectinload(User.memberships), joinedload(AuthSession.user).joinedload(User.organization)).where(AuthSession.token_hash == _digest(token)))
    if session is None or session.revoked_at is not None or _as_utc(session.idle_expires_at) <= now or _as_utc(session.absolute_expires_at) <= now or not session.user.is_active or not session.user.organization.is_active:
        raise _unauthorized("session_invalid", "登录已失效，请重新登录")
    if now - _as_utc(session.last_seen_at) > timedelta(minutes=1):
        session.last_seen_at = now
        session.idle_expires_at = min(now + SESSION_IDLE, _as_utc(session.absolute_expires_at))
        db.commit()
    roles = frozenset(item.role for item in session.user.memberships if item.role in ROLES)
    return Principal(session.user.id, session.user.organization_id, session.user.email, session.user.display_name, roles, session.id)


def require_capability(capability: str):
    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.can(capability):
            raise _forbidden()
        return principal
    return dependency


def verify_csrf_request(request: Request, principal: Principal, db: Session, settings: Settings) -> Principal:
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    provided = request.headers.get("x-csrf-token")
    cookie = request.cookies.get(CSRF_COOKIE)
    if not settings.external_base_url or origin != settings.external_base_url or site != "same-origin" or not provided or not cookie or not hmac.compare_digest(provided, cookie):
        raise _forbidden("csrf_validation_failed", "写操作的来源或 CSRF 校验失败")
    session = db.get(AuthSession, principal.session_id)
    if session is None or not hmac.compare_digest(session.csrf_hash, _digest(provided)):
        raise _forbidden("csrf_validation_failed", "写操作的 CSRF 校验失败")
    return principal


def verify_write_request(request: Request, principal: Principal = Depends(require_capability("business.write")), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> Principal:
    return verify_csrf_request(request, principal, db, settings)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
AggregateReader = Annotated[Principal, Depends(require_capability("aggregate.read"))]
BusinessReader = Annotated[Principal, Depends(require_capability("business.read"))]
BusinessWriter = Annotated[Principal, Depends(verify_write_request)]
