"""initial execution schema

Revision ID: e8eb57add5b7
Revises:
Create Date: 2026-03-18 00:00:00.000000
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision = "e8eb57add5b7"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TYPE graphtype AS ENUM ('scrape', 'scrape_bulk')")
    op.execute("CREATE TYPE executionstatus AS ENUM ('pending', 'running', 'completed', 'failed', 'timeout')")

    op.create_table(
        "executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "graph_type",
            sa.Enum("scrape", "scrape_bulk", name="graphtype", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "completed",
                "failed",
                "timeout",
                name="executionstatus",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state_json", postgresql.JSONB, nullable=True),
        sa.Column("current_node", sa.String(255), nullable=True),
        sa.Column("current_node_progress", sa.Integer, default=0),
        sa.Column("urls", postgresql.JSONB, nullable=False),
        sa.Column("prompt", sa.Text, nullable=True),
        sa.Column("schema_json", postgresql.JSONB, nullable=True),
        sa.Column("request", postgresql.JSONB, nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=True),
        sa.Column("result", postgresql.JSONB, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("elapsed_secs", sa.Numeric, nullable=True),
    )

    op.create_index("ix_executions_status", "executions", ["status"])
    op.create_index("ix_executions_graph_type_status", "executions", ["graph_type", "status"])
    op.create_index(
        "ix_executions_state_json_gin",
        "executions",
        ["state_json"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_executions_result_gin",
        "executions",
        ["result"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_table("executions")
    op.execute("DROP TYPE executionstatus")
    op.execute("DROP TYPE graphtype")
