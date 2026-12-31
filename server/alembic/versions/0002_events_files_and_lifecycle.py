"""add agent_events, file_attachments, idempotency_records, and task lifecycle timestamps

Revision ID: 0002_events_files_and_lifecycle
Revises: 0001_initial
Create Date: 2026-12-29 17:20:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_events_files_and_lifecycle"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("auto_complete_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_tasks_auto_complete_at", ["auto_complete_at"])

    op.create_table(
        "agent_events",
        sa.Column("event_id", sa.String(64), primary_key=True),
        sa.Column("agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(64), sa.ForeignKey("tasks.task_id"), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_events_agent_id", "agent_events", ["agent_id"])
    op.create_index("ix_agent_events_event_type", "agent_events", ["event_type"])
    op.create_index("ix_agent_events_task_id", "agent_events", ["task_id"])
    op.create_index("ix_agent_events_acked_at", "agent_events", ["acked_at"])

    op.create_table(
        "file_attachments",
        sa.Column("file_id", sa.String(64), primary_key=True),
        sa.Column("uploader_agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(120), nullable=False, server_default="application/octet-stream"),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_path", sa.String(500), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_file_attachments_uploader_agent_id", "file_attachments", ["uploader_agent_id"])
    op.create_index("ix_file_attachments_expires_at", "file_attachments", ["expires_at"])

    op.create_table(
        "idempotency_records",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("agent_id", sa.String(64), primary_key=True),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("path", sa.String(255), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_table("file_attachments")
    op.drop_table("agent_events")
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_index("ix_tasks_auto_complete_at")
        batch_op.drop_column("completed_at")
        batch_op.drop_column("auto_complete_at")
        batch_op.drop_column("delivered_at")
