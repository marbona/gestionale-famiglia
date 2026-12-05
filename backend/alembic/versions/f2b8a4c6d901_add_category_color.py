"""Add optional custom colors to categories."""

import sqlalchemy as sa
from alembic import op

revision = "f2b8a4c6d901"
down_revision = "e7f4d6a2c901"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("categories", sa.Column("color", sa.String(7), nullable=True))


def downgrade() -> None:
    op.drop_column("categories", "color")
