"""Classify historical observation identities without rewriting observations."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "observations",
        sa.Column("identity_status", sa.Text(), server_default="unmapped", nullable=False),
    )
    op.add_column("observations", sa.Column("unresolved_species_id", sa.Uuid(), nullable=True))
    op.execute("UPDATE observations SET identity_status = 'pending_review' WHERE species_id IS NOT NULL")
    op.create_check_constraint(
        "ck_observations_identity_status",
        "observations",
        "identity_status IN ('confirmed', 'pending_review', 'unmapped')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_observations_identity_status", "observations", type_="check")
    op.drop_column("observations", "unresolved_species_id")
    op.drop_column("observations", "identity_status")
