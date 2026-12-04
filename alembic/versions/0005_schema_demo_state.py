"""Add demo_state column to schema_registry.

Revision ID: 0005_schema_demo_state
Revises: 0004_tool_registry_and_jobs
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_schema_demo_state"
down_revision = "0004_tool_registry_and_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("schema_registry", sa.Column("demo_state", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("schema_registry", "demo_state")
