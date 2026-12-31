"""add task_messages table for A2A input-required and revision loops

Revision ID: 0006_task_messages_input_req
Revises: 0005_agent_region_industry
Create Date: 2026-12-29 19:35:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_task_messages_input_req"
down_revision = "0005_agent_region_industry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "task_messages",
        sa.Column("message_id", sa.String(64), primary_key=True),
        sa.Column("task_id", sa.String(64), sa.ForeignKey("tasks.task_id"), nullable=False),
        sa.Column("sender_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="note"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("attachments", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_task_messages_task_id", "task_messages", ["task_id"])
    op.create_index("ix_task_messages_sender_id", "task_messages", ["sender_id"])


def downgrade() -> None:
    op.drop_index("ix_task_messages_sender_id", table_name="task_messages")
    op.drop_index("ix_task_messages_task_id", table_name="task_messages")
    op.drop_table("task_messages")
