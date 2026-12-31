"""add bounties and bounty_proposals tables (Contract Net Protocol)

Revision ID: 0008_bounties_cnp
Revises: 0007_cap_resource_moats
Create Date: 2026-12-29 20:06:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_bounties_cnp"
down_revision = "0007_cap_resource_moats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bounties",
        sa.Column("bounty_id", sa.String(64), primary_key=True),
        sa.Column("requester_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("acceptance_criteria", sa.Text(), nullable=False, server_default=""),
        sa.Column("region", sa.String(64), nullable=False, server_default=""),
        sa.Column("industry_code", sa.String(32), nullable=False, server_default=""),
        sa.Column("required_capability", sa.String(64), nullable=True),
        sa.Column("required_moats", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("fulfillment_mode", sa.String(32), nullable=False, server_default="human_only"),
        sa.Column("reward_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_proposals", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("anonymous", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(32), nullable=False, server_default="OPEN"),
        sa.Column("awarded_proposal_id", sa.String(64), nullable=True),
        sa.Column("awarded_task_id", sa.String(64), sa.ForeignKey("tasks.task_id"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bounties_requester_id", "bounties", ["requester_id"])
    op.create_index("ix_bounties_region", "bounties", ["region"])
    op.create_index("ix_bounties_industry_code", "bounties", ["industry_code"])
    op.create_index("ix_bounties_required_capability", "bounties", ["required_capability"])
    op.create_index("ix_bounties_status", "bounties", ["status"])
    op.create_index("ix_bounties_expires_at", "bounties", ["expires_at"])

    op.create_table(
        "bounty_proposals",
        sa.Column("proposal_id", sa.String(64), primary_key=True),
        sa.Column("bounty_id", sa.String(64), sa.ForeignKey("bounties.bounty_id"), nullable=False),
        sa.Column("provider_id", sa.String(64), sa.ForeignKey("agents.agent_id"), nullable=False),
        sa.Column("pitch", sa.Text(), nullable=False),
        sa.Column("proposed_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fulfillment_mode", sa.String(32), nullable=False, server_default="human_only"),
        sa.Column("status", sa.String(32), nullable=False, server_default="SUBMITTED"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bounty_proposals_bounty_id", "bounty_proposals", ["bounty_id"])
    op.create_index("ix_bounty_proposals_provider_id", "bounty_proposals", ["provider_id"])
    op.create_index("ix_bounty_proposals_status", "bounty_proposals", ["status"])


def downgrade() -> None:
    op.drop_table("bounty_proposals")
    op.drop_table("bounties")
