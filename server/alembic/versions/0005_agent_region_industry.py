"""add region and industry_code columns to agents

Revision ID: 0005_agent_region_industry
Revises: 0004_api_key_hash
Create Date: 2026-12-29 19:02:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_agent_region_industry"
down_revision = "0004_api_key_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.add_column(sa.Column("region", sa.String(64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("industry_code", sa.String(32), nullable=False, server_default=""))
        batch_op.create_index("ix_agents_region", ["region"])
        batch_op.create_index("ix_agents_industry_code", ["industry_code"])


def downgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.drop_index("ix_agents_industry_code")
        batch_op.drop_index("ix_agents_region")
        batch_op.drop_column("industry_code")
        batch_op.drop_column("region")
