"""Add multi-tenancy, RBAC api_keys, shadow routing fields, and webhook_deliveries.

Revision ID: 0006_enterprise_phases_3_to_5
Revises: 0005_schema_demo_state
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_enterprise_phases_3_to_5"
down_revision = "0005_schema_demo_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False, unique=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("pii_redaction_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retention_days", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "api_keys",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="operator"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_api_keys_tenant_id", "api_keys", ["tenant_id"])
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"])

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("delivered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_webhook_deliveries_event_created", "webhook_deliveries", ["event_type", "created_at"])

    # Nullable tenant_id on core tables
    for tbl in (
        "decision_jobs",
        "decision_audit_logs",
        "schema_registry",
        "decision_graphs",
        "decision_graph_runs",
        "review_tasks",
    ):
        op.add_column(tbl, sa.Column("tenant_id", sa.Uuid(), nullable=True))
        op.create_index(f"ix_{tbl}_tenant_id", tbl, ["tenant_id"])

    # Phase 4 shadow routing columns on decision_graphs
    op.add_column("decision_graphs", sa.Column("shadow_version", sa.Integer(), nullable=True))
    op.add_column(
        "decision_graphs",
        sa.Column("shadow_rate", sa.Float(), nullable=False, server_default="0.0"),
    )

    # Phase 5 webhook callback columns on decision_jobs
    op.add_column("decision_jobs", sa.Column("callback_url", sa.Text(), nullable=True))
    op.add_column("decision_jobs", sa.Column("callback_secret", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("decision_jobs", "callback_secret")
    op.drop_column("decision_jobs", "callback_url")
    op.drop_column("decision_graphs", "shadow_rate")
    op.drop_column("decision_graphs", "shadow_version")
    for tbl in (
        "review_tasks",
        "decision_graph_runs",
        "decision_graphs",
        "schema_registry",
        "decision_audit_logs",
        "decision_jobs",
    ):
        op.drop_index(f"ix_{tbl}_tenant_id", table_name=tbl)
        op.drop_column(tbl, "tenant_id")
    op.drop_index("ix_webhook_deliveries_event_created", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_index("ix_api_keys_key_hash", table_name="api_keys")
    op.drop_index("ix_api_keys_tenant_id", table_name="api_keys")
    op.drop_table("api_keys")
    op.drop_table("tenants")
