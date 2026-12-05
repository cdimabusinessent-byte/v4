"""Add empirical execution cost observations and profiles."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_000014"
down_revision = "20261202_000013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "execution_cost_observations" not in tables:
        op.create_table(
            "execution_cost_observations",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("provider", sa.String(20), nullable=False),
            sa.Column("execution_symbol", sa.String(32), nullable=False),
            sa.Column("session_label", sa.String(20), nullable=False),
            sa.Column("spread_bps", sa.Float(), nullable=False),
            sa.Column("slippage_bps", sa.Float(), nullable=False),
            sa.Column("fee_bps", sa.Float(), nullable=False),
            sa.Column("source", sa.String(40), nullable=False),
            sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        )
        for column in ("provider", "execution_symbol", "session_label", "source", "observed_at"):
            op.create_index(f"ix_execution_cost_observations_{column}", "execution_cost_observations", [column])
    if "execution_cost_profiles" not in tables:
        op.create_table(
            "execution_cost_profiles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("provider", sa.String(20), nullable=False),
            sa.Column("execution_symbol", sa.String(32), nullable=False),
            sa.Column("session_label", sa.String(20), nullable=False),
            sa.Column("sample_size", sa.Integer(), nullable=False),
            sa.Column("median_spread_bps", sa.Float(), nullable=False),
            sa.Column("median_slippage_bps", sa.Float(), nullable=False),
            sa.Column("median_fee_bps", sa.Float(), nullable=False),
            sa.Column("observed_from", sa.DateTime(timezone=True), nullable=False),
            sa.Column("observed_to", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("provider", "execution_symbol", "session_label", name="uq_execution_cost_profile_scope"),
        )
        for column in ("provider", "execution_symbol", "session_label", "updated_at"):
            op.create_index(f"ix_execution_cost_profiles_{column}", "execution_cost_profiles", [column])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "execution_cost_profiles" in tables:
        op.drop_table("execution_cost_profiles")
    if "execution_cost_observations" in tables:
        op.drop_table("execution_cost_observations")
