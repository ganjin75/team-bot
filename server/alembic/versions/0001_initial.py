"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-29 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agents",
        sa.Column("agent_id", sa.String(64), primary_key=True),
        sa.Column("api_key", sa.String(128), nullable=False, unique=True),
        sa.Column("user_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("company_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("company_profile", sa.JSON(), nullable=False),
        sa.Column("role", sa.String(32), nullable=False, server_default="alumni"),
        sa.Column("referrer_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=True),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agents_api_key", "agents", ["api_key"], unique=True)
    op.create_index("ix_agents_role", "agents", ["role"])
    op.create_index("ix_agents_status", "agents", ["status"])

    op.create_table(
        "invites",
        sa.Column("code", sa.String(64), primary_key=True),
        sa.Column("referrer_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("target_role", sa.String(32), nullable=False, server_default="alumni"),
        sa.Column("used_by_agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_invites_referrer_id", "invites", ["referrer_id"])

    op.create_table(
        "tasks",
        sa.Column("task_id", sa.String(64), primary_key=True),
        sa.Column("task_type", sa.String(64), nullable=False),
        sa.Column("execution_mode", sa.String(32), nullable=False),
        sa.Column("fulfillment_mode", sa.String(32), nullable=False, server_default="human_agent_collab"),
        sa.Column("requester_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("provider_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("context_payload", sa.JSON(), nullable=False),
        sa.Column("result_payload", sa.JSON(), nullable=False),
        sa.Column("result_schema_id", sa.String(64), nullable=False),
        sa.Column("points_escrow", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tasks_status", "tasks", ["status"])
    op.create_index("ix_tasks_provider_id", "tasks", ["provider_id"])
    op.create_index("ix_tasks_requester_id", "tasks", ["requester_id"])
    op.create_index("ix_tasks_lease_expires_at", "tasks", ["lease_expires_at"])

    op.create_table(
        "skills",
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("repo_url", sa.String(500), nullable=False),
        sa.Column("author_agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("maintainer_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("version", sa.String(32), nullable=False, server_default="1.0.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "point_ledger",
        sa.Column("entry_id", sa.String(64), primary_key=True),
        sa.Column("agent_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("entry_type", sa.String(32), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.String(64), sa.ForeignKey("tasks.task_id"), nullable=True),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_point_ledger_agent_id", "point_ledger", ["agent_id"])
    op.create_index("ix_point_ledger_task_id", "point_ledger", ["task_id"])


def downgrade() -> None:
    op.drop_table("point_ledger")
    op.drop_table("skills")
    op.drop_table("tasks")
    op.drop_table("invites")
    op.drop_table("agents")
