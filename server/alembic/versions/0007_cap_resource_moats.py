"""add resource_moats and moat_note to agent_capabilities

Revision ID: 0007_cap_resource_moats
Revises: 0006_task_messages_input_req
Create Date: 2026-12-29 19:56:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_cap_resource_moats"
down_revision = "0006_task_messages_input_req"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_capabilities") as batch_op:
        batch_op.add_column(sa.Column("resource_moats", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("moat_note", sa.String(255), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("agent_capabilities") as batch_op:
        batch_op.drop_column("moat_note")
        batch_op.drop_column("resource_moats")
