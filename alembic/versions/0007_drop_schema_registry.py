"""Drop legacy schema_registry table (unified into decision_graphs pipelines).

Revision ID: 0007_drop_schema_registry
Revises: 0006_enterprise_phases_3_to_5
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0007_drop_schema_registry"
down_revision = "0006_enterprise_phases_3_to_5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("schema_registry")


def downgrade() -> None:
    pass
