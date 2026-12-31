"""add capability_definitions, agent_capabilities, heartbeat liveness, and auto-dispatch columns

Revision ID: 0003_caps_probe_dispatch
Revises: 0002_events_files_and_lifecycle
Create Date: 2026-12-29 17:46:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_caps_probe_dispatch"
down_revision = "0002_events_files_and_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.add_column(sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_agents_last_heartbeat_at", ["last_heartbeat_at"])

    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("required_capability", sa.String(64), nullable=True))
        batch_op.add_column(
            sa.Column("attempted_provider_ids", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(
            sa.Column("max_dispatch_attempts", sa.Integer(), nullable=False, server_default="3")
        )
        batch_op.create_index("ix_tasks_required_capability", ["required_capability"])

    op.create_table(
        "capability_definitions",
        sa.Column("cap_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("result_schema_id", sa.String(64), nullable=False, server_default="generic_deliverable_v1"),
        sa.Column("default_fulfillment_mode", sa.String(32), nullable=False, server_default="human_agent_collab"),
        sa.Column("probe_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "agent_capabilities",
        sa.Column("agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), primary_key=True),
        sa.Column("cap_id", sa.String(64), sa.ForeignKey("capability_definitions.cap_id"), primary_key=True),
        sa.Column("fulfillment_mode", sa.String(32), nullable=False, server_default="human_agent_collab"),
        sa.Column("base_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("verification_status", sa.String(32), nullable=False, server_default="unverified"),
        sa.Column("last_probe_task_id", sa.String(64), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expired_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rejected_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_capabilities_verification_status", "agent_capabilities", ["verification_status"])


def downgrade() -> None:
    op.drop_table("agent_capabilities")
    op.drop_table("capability_definitions")
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_index("ix_tasks_required_capability")
        batch_op.drop_column("max_dispatch_attempts")
        batch_op.drop_column("attempted_provider_ids")
        batch_op.drop_column("required_capability")
    with op.batch_alter_table("agents") as batch_op:
        batch_op.drop_index("ix_agents_last_heartbeat_at")
        batch_op.drop_column("last_heartbeat_at")
