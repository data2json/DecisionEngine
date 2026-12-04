"""Add decision_graphs and decision_graph_runs tables.

Revision ID: 0002_graphs_and_runs
Revises: 0001_initial_schema
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_graphs_and_runs"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_graphs",
        sa.Column("name", sa.String(), primary_key=True, nullable=False),
        sa.Column("version", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="draft"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("spec_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_decision_graphs_status", "decision_graphs", ["status"])

    op.create_table(
        "decision_graph_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("graph_name", sa.String(), nullable=False),
        sa.Column("graph_version", sa.Integer(), nullable=False),
        sa.Column("is_shadow", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("input_state", sa.JSON(), nullable=False),
        sa.Column("extracted", sa.JSON(), nullable=False),
        sa.Column("decisions", sa.JSON(), nullable=False),
        sa.Column("tool_outputs", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("total_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_decision_graph_runs_name_version_created",
        "decision_graph_runs",
        ["graph_name", "graph_version", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_decision_graph_runs_name_version_created", table_name="decision_graph_runs")
    op.drop_table("decision_graph_runs")
    op.drop_index("ix_decision_graphs_status", table_name="decision_graphs")
    op.drop_table("decision_graphs")
