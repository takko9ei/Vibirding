"""Add explicit outings and confirmed memo membership."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("place", sa.Text()),
        sa.Column("obs_date", sa.Date()),
    )
    op.create_table(
        "outing_memos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("outing_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["id"], ["sessions.id"], name="fk_outing_memos_first_session_id", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["outing_id"], ["outings.id"], name="fk_outing_memos_outing_id", ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_outing_memos_outing_id", "outing_memos", ["outing_id"])
    op.add_column("sessions", sa.Column("outing_memo_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_sessions_outing_memo_id", "sessions", "outing_memos",
        ["outing_memo_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index("ix_sessions_outing_memo_id", "sessions", ["outing_memo_id"])


def downgrade() -> None:
    op.drop_index("ix_sessions_outing_memo_id", table_name="sessions")
    op.drop_constraint("fk_sessions_outing_memo_id", "sessions", type_="foreignkey")
    op.drop_column("sessions", "outing_memo_id")
    op.drop_table("outing_memos")
    op.drop_table("outings")
