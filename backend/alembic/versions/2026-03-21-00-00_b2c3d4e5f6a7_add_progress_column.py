"""Add progress column to executions.

Revision ID: b2c3d4e5f6a7
Revises: e8eb57add5b7
Create Date: 2026-03-21 00:00:00.000000
"""

import sqlalchemy as sa

from alembic import op

revision = "b2c3d4e5f6a7"
down_revision = "e8eb57add5b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("executions", sa.Column("progress", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("executions", "progress")
