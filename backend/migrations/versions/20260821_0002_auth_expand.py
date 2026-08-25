"""Add single-organization application authentication tables.

Business tables are intentionally not organization-scoped: this release is a
single-organization product and the singleton constraint below prevents it
from being used as an unisolated multi-organization deployment.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260821_0002"
down_revision = "20260819_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("organizations", sa.Column("id", sa.String(36), nullable=False), sa.Column("singleton_key", sa.Integer(), nullable=False, server_default="1"), sa.Column("slug", sa.String(64), nullable=False), sa.Column("display_name", sa.String(128), nullable=False), sa.Column("is_active", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.CheckConstraint("singleton_key = 1", name="ck_organizations_singleton_key"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("singleton_key", name="uq_organizations_singleton_key"), sa.UniqueConstraint("slug"))
    op.create_table("users", sa.Column("id", sa.String(36), nullable=False), sa.Column("organization_id", sa.String(36), nullable=False), sa.Column("email", sa.String(320), nullable=False), sa.Column("display_name", sa.String(160), nullable=False), sa.Column("is_active", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False), sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("organization_id", "email", name="uq_user_org_email"))
    op.create_index("ix_users_organization_id", "users", ["organization_id"])
    op.create_table("user_identities", sa.Column("id", sa.String(36), nullable=False), sa.Column("user_id", sa.String(36), nullable=False), sa.Column("issuer", sa.String(512), nullable=False), sa.Column("subject", sa.String(512), nullable=False), sa.Column("email_at_link", sa.String(320)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("issuer", "subject", name="uq_identity_issuer_subject"))
    op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])
    op.create_table("memberships", sa.Column("id", sa.String(36), nullable=False), sa.Column("user_id", sa.String(36), nullable=False), sa.Column("role", sa.String(24), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.CheckConstraint("role IN ('viewer','operator','group_manager','auditor','app_admin','ops_admin')", name="ck_membership_role"), sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("user_id", "role", name="uq_membership_user_role"))
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_table("auth_sessions", sa.Column("id", sa.String(36), nullable=False), sa.Column("user_id", sa.String(36), nullable=False), sa.Column("token_hash", sa.String(64), nullable=False), sa.Column("csrf_hash", sa.String(64), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False), sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("revoked_at", sa.DateTime(timezone=True)), sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("token_hash"))
    for name, column in (("ix_auth_sessions_user_id", "user_id"), ("ix_auth_sessions_token_hash", "token_hash"), ("ix_auth_sessions_idle_expires_at", "idle_expires_at"), ("ix_auth_sessions_absolute_expires_at", "absolute_expires_at"), ("ix_auth_sessions_revoked_at", "revoked_at")):
        op.create_index(name, "auth_sessions", [column], unique=name == "ix_auth_sessions_token_hash")
    op.create_table("oidc_login_transactions", sa.Column("id", sa.String(36), nullable=False), sa.Column("state_hash", sa.String(64), nullable=False), sa.Column("nonce_hash", sa.String(64), nullable=False), sa.Column("nonce_encrypted", sa.Text(), nullable=False), sa.Column("browser_binding_hash", sa.String(64), nullable=False), sa.Column("pkce_verifier_encrypted", sa.Text(), nullable=False), sa.Column("redirect_uri", sa.String(1024), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("consumed_at", sa.DateTime(timezone=True)), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("state_hash"))
    for name, column in (("ix_oidc_login_transactions_state_hash", "state_hash"), ("ix_oidc_login_transactions_expires_at", "expires_at"), ("ix_oidc_login_transactions_consumed_at", "consumed_at")):
        op.create_index(name, "oidc_login_transactions", [column], unique=name == "ix_oidc_login_transactions_state_hash")
    op.create_table("security_audit_logs", sa.Column("id", sa.String(36), nullable=False), sa.Column("organization_id", sa.String(36)), sa.Column("user_id", sa.String(36)), sa.Column("action", sa.String(64), nullable=False), sa.Column("request_id", sa.String(80)), sa.Column("remote_ip", sa.String(64)), sa.Column("details", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"), sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"), sa.PrimaryKeyConstraint("id"))
    for name, column in (("ix_security_audit_logs_organization_id", "organization_id"), ("ix_security_audit_logs_user_id", "user_id"), ("ix_security_audit_logs_action", "action")):
        op.create_index(name, "security_audit_logs", [column])


def downgrade() -> None:
    for table in ("security_audit_logs", "oidc_login_transactions", "auth_sessions", "memberships", "user_identities", "users", "organizations"):
        op.drop_table(table)
