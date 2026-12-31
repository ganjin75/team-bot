"""add spec_json and review_note to agent_capabilities for structured capability gatekeeping

Revision ID: 0010_cap_spec_and_review
Revises: 0009_feedback_items
Create Date: 2026-12-30 13:52:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_cap_spec_and_review"
down_revision = "0009_feedback_items"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_capabilities",
        sa.Column("spec_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "agent_capabilities",
        sa.Column("review_note", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("agent_capabilities", "review_note")
    op.drop_column("agent_capabilities", "spec_json")
