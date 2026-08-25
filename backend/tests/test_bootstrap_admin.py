from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.bootstrap_admin import BootstrapRefused, provision_app_admin
from app.config import Settings
from app.models import Membership, Organization, User, UserIdentity


def bootstrap_settings() -> Settings:
    return Settings(_env_file=None, public_origin="https://fod.example.test", oidc_issuer_url="https://issuer.example/realm", oidc_client_id="fod-web", oidc_client_secret="not-output", auth_encryption_key=Fernet.generate_key().decode())


def provision(db, **changes):
    values = {"organization_slug": "fod", "organization_name": "FOD", "subject": "admin-subject", "email": "admin@example.test", "display_name": "First Admin"}
    values.update(changes)
    return provision_app_admin(db, bootstrap_settings(), **values)


def test_bootstrap_creates_exactly_one_organization_identity_and_minimal_role(db) -> None:
    result = provision(db)
    assert result.created is True
    assert db.scalar(select(Organization).where(Organization.slug == "fod")) is not None
    user = db.scalar(select(User).where(User.email == "admin@example.test"))
    assert user is not None
    assert db.scalar(select(UserIdentity).where(UserIdentity.user_id == user.id)).subject == "admin-subject"
    assert list(db.scalars(select(Membership.role).where(Membership.user_id == user.id))) == ["app_admin"]


def test_bootstrap_is_idempotent_and_refuses_conflicting_organization_or_identity(db) -> None:
    assert provision(db).created is True
    assert provision(db).created is False
    with pytest.raises(BootstrapRefused, match="organization"):
        provision(db, organization_name="Other organization")
    with pytest.raises(BootstrapRefused, match="identity"):
        provision(db, email="other@example.test")
    assert len(list(db.scalars(select(Organization)))) == 1
    db.add(Organization(singleton_key=2, slug="other", display_name="Other"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_bootstrap_refuses_existing_non_admin_roles(db) -> None:
    provision(db)
    user = db.scalar(select(User).where(User.email == "admin@example.test"))
    assert user is not None
    db.add(Membership(user_id=user.id, role="viewer"))
    db.commit()
    with pytest.raises(BootstrapRefused, match="outside app_admin"):
        provision(db)
