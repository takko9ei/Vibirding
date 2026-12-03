"""Record committed dialogue modifications."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dialogue_write_audit",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("intent", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.CheckConstraint(
            "intent IN ('create_observation', 'update_observation', 'delete_observation', "
            "'create_outing', 'update_outing', 'delete_outing')",
            name="ck_dialogue_write_audit_intent",
        ),
    )


def downgrade() -> None:
    op.drop_table("dialogue_write_audit")
