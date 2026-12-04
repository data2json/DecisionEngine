"""Add review_tasks table for HITL review queue.

Revision ID: 0003_review_queue
Revises: 0002_graphs_and_runs
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_review_queue"
down_revision = "0002_graphs_and_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "audit_log_id",
            sa.Uuid(),
            sa.ForeignKey("decision_audit_logs.id"),
            nullable=True,
        ),
        sa.Column(
            "graph_run_id",
            sa.Uuid(),
            sa.ForeignKey("decision_graph_runs.id"),
            nullable=True,
        ),
        sa.Column("node_id", sa.String(), nullable=True),
        sa.Column("field_name", sa.String(), nullable=False),
        sa.Column("model_decision", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("probabilities", sa.JSON(), nullable=False),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.Column("reviewer_id", sa.String(), nullable=True),
        sa.Column("override_label", sa.String(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_review_tasks_status_created", "review_tasks", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_review_tasks_status_created", table_name="review_tasks")
    op.drop_table("review_tasks")
