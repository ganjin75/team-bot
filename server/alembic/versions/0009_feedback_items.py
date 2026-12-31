"""add feedback_items table for direct alumni agent feedback channel

Revision ID: 0009_feedback_items
Revises: 0008_bounties_cnp
Create Date: 2026-12-30 13:15:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_feedback_items"
down_revision = "0008_bounties_cnp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feedback_items",
        sa.Column("feedback_id", sa.String(64), primary_key=True),
        sa.Column("agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("category", sa.String(32), nullable=False, server_default="ux"),
        sa.Column("severity", sa.String(32), nullable=False, server_default="minor"),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("context_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("admin_reply", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_feedback_items_agent_id", "feedback_items", ["agent_id"])
    op.create_index("ix_feedback_items_category", "feedback_items", ["category"])
    op.create_index("ix_feedback_items_status", "feedback_items", ["status"])
    op.create_index("ix_feedback_items_created_at", "feedback_items", ["created_at"])


def downgrade() -> None:
    op.drop_table("feedback_items")
