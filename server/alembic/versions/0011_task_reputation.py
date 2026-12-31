"""add transaction-linked reputation fields (rating/review on tasks, rating_sum/count on agent_capabilities)

Revision ID: 0011_task_reputation
Revises: 0010_cap_spec_and_review
Create Date: 2026-12-30 15:30:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0011_task_reputation"
down_revision = "0010_cap_spec_and_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("rating", sa.Integer(), nullable=True))
    op.add_column("tasks", sa.Column("review_text", sa.Text(), nullable=False, server_default=""))
    op.add_column("agent_capabilities", sa.Column("rating_sum", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("agent_capabilities", sa.Column("rating_count", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("agent_capabilities", "rating_count")
    op.drop_column("agent_capabilities", "rating_sum")
    op.drop_column("tasks", "review_text")
    op.drop_column("tasks", "rating")
