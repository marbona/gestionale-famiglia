"""Add extra events and their independent expenses."""

from alembic import op
import sqlalchemy as sa

revision = "e7f4d6a2c901"
down_revision = "c5e8f2a3b1d4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "extra_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("budget_cents", sa.Integer(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "extra_event_expenses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("extra_events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("description", sa.String(250), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("payer", sa.String(6), nullable=False),
    )
    op.create_index("ix_extra_event_expenses_event_id", "extra_event_expenses", ["event_id"])


def downgrade():
    op.drop_table("extra_event_expenses")
    op.drop_table("extra_events")
