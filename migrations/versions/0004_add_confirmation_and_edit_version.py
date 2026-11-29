"""Store confirmation replay data and observation edit versions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("client_token", sa.Uuid(), nullable=True))
    op.add_column("sessions", sa.Column("confirmation_hash", sa.Text(), nullable=True))
    op.add_column("sessions", sa.Column("confirmation_result", postgresql.JSONB(), nullable=True))
    op.create_unique_constraint("uq_sessions_client_token", "sessions", ["client_token"])
    op.add_column(
        "observations",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_check_constraint("ck_observations_version_positive", "observations", "version > 0")


def downgrade() -> None:
    op.drop_constraint("ck_observations_version_positive", "observations", type_="check")
    op.drop_column("observations", "version")
    op.drop_constraint("uq_sessions_client_token", "sessions", type_="unique")
    op.drop_column("sessions", "confirmation_result")
    op.drop_column("sessions", "confirmation_hash")
    op.drop_column("sessions", "client_token")
