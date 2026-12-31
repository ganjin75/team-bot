"""hash agent api keys as sha-256

Revision ID: 0004_api_key_hash
Revises: 0003_caps_probe_dispatch
Create Date: 2026-12-29 18:05:00.000000
"""

import hashlib

import sqlalchemy as sa
from alembic import op

revision = "0004_api_key_hash"
down_revision = "0003_caps_probe_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.add_column(sa.Column("api_key_hash", sa.String(128), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT agent_id, api_key FROM agents")).fetchall()
    for agent_id, raw_key in rows:
        digest = hashlib.sha256(str(raw_key).encode("utf-8")).hexdigest()
        conn.execute(
            sa.text("UPDATE agents SET api_key_hash = :h WHERE agent_id = :id"),
            {"h": digest, "id": agent_id},
        )

    with op.batch_alter_table("agents") as batch_op:
        batch_op.alter_column("api_key_hash", existing_type=sa.String(128), nullable=False)
        batch_op.drop_index("ix_agents_api_key")
        batch_op.drop_column("api_key")
        batch_op.create_index("ix_agents_api_key_hash", ["api_key_hash"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.add_column(sa.Column("api_key", sa.String(128), nullable=True))
        batch_op.drop_index("ix_agents_api_key_hash")
        batch_op.drop_column("api_key_hash")
        batch_op.create_index("ix_agents_api_key", ["api_key"], unique=True)
