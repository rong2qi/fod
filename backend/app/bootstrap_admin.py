"""Provision the one pre-authorized OIDC application administrator.

Run this only after ``alembic upgrade head`` and from a controlled host:
``python -m app.bootstrap_admin --organization-slug ... --organization-name ...``.
The command intentionally never accepts or emits OIDC client secrets, Fernet
keys, session tokens, or ID tokens.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .database import SessionLocal
from .models import Membership, Organization, User, UserIdentity


class BootstrapRefused(ValueError):
    """The existing authorization state is not safe to modify automatically."""


@dataclass(frozen=True)
class BootstrapResult:
    organization_slug: str
    email: str
    subject: str
    created: bool


def provision_app_admin(
    db: Session,
    settings: Settings,
    *,
    organization_slug: str,
    organization_name: str,
    subject: str,
    email: str,
    display_name: str,
) -> BootstrapResult:
    """Create or exactly re-use the single organization and its app admin."""
    settings.validate_auth()
    if not settings.oidc_issuer_url:
        raise BootstrapRefused("OIDC_ISSUER_URL is required")
    values = (organization_slug, organization_name, subject, email, display_name)
    if any(not value.strip() for value in values):
        raise BootstrapRefused("organization and administrator identifiers must be non-empty")

    organizations = list(db.scalars(select(Organization).order_by(Organization.created_at)))
    if len(organizations) > 1:
        raise BootstrapRefused("database has more than one organization")
    created = False
    if organizations:
        organization = organizations[0]
        if organization.slug != organization_slug or organization.display_name != organization_name:
            raise BootstrapRefused("existing organization does not match requested organization")
        if not organization.is_active:
            raise BootstrapRefused("existing organization is inactive")
    else:
        organization = Organization(slug=organization_slug, display_name=organization_name)
        db.add(organization)
        db.flush()
        created = True

    issuer = settings.oidc_issuer_url.rstrip("/")
    identity = db.scalar(select(UserIdentity).where(UserIdentity.issuer == issuer, UserIdentity.subject == subject))
    if identity is None:
        if db.scalar(select(User).where(User.organization_id == organization.id, User.email == email)):
            raise BootstrapRefused("email is already assigned without this OIDC identity")
        user = User(organization_id=organization.id, email=email, display_name=display_name)
        db.add(user)
        db.flush()
        db.add(UserIdentity(user_id=user.id, issuer=issuer, subject=subject, email_at_link=email))
        created = True
    else:
        user = identity.user
        if user.organization_id != organization.id or user.email != email or user.display_name != display_name:
            raise BootstrapRefused("existing OIDC identity does not match requested administrator")
        if not user.is_active:
            raise BootstrapRefused("existing administrator is inactive")

    roles = set(db.scalars(select(Membership.role).where(Membership.user_id == user.id)))
    if roles - {"app_admin"}:
        raise BootstrapRefused("administrator already has roles outside app_admin")
    if "app_admin" not in roles:
        db.add(Membership(user_id=user.id, role="app_admin"))
        created = True
    db.commit()
    return BootstrapResult(organization.slug, user.email, subject, created)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Provision the single FOD application administrator")
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--organization-name", required=True)
    parser.add_argument("--subject", required=True, help="OIDC subject claim; do not supply an ID token")
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with SessionLocal() as db:
            result = provision_app_admin(db, get_settings(), **vars(args))
    except BootstrapRefused as exc:
        print(f"bootstrap refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"organization_slug": result.organization_slug, "email": result.email, "subject": result.subject, "created": result.created}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
