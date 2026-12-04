"""Add tool_registry and tool_jobs tables for decoupled tool workers.

Revision ID: 0004_tool_registry_and_jobs
Revises: 0003_review_queue
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_tool_registry_and_jobs"
down_revision = "0003_review_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tool_registry",
        sa.Column("name", sa.String(), primary_key=True, nullable=False),
        sa.Column("kind", sa.String(), nullable=False, server_default="python"),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("http_method", sa.String(), nullable=False, server_default="GET"),
        sa.Column("headers", sa.JSON(), nullable=True),
        sa.Column("params_schema", sa.JSON(), nullable=False),
        sa.Column("timeout_s", sa.Float(), nullable=False, server_default="10"),
        sa.Column("max_response_bytes", sa.Integer(), nullable=False, server_default="262144"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tool_registry_kind", "tool_registry", ["kind"])

    op.create_table(
        "tool_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tool_name", sa.String(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("result_payload", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.String(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_tool_jobs_status_created", "tool_jobs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_tool_jobs_status_created", table_name="tool_jobs")
    op.drop_table("tool_jobs")
    op.drop_index("ix_tool_registry_kind", table_name="tool_registry")
    op.drop_table("tool_registry")
