"""Merge the tenant-repair and outcome-label migration heads.

Revision ID: 20261211_000025_merge_tenant_and_labels
Revises: 20261202_000023, 20261210_000024_position_level_observations
Create Date: 2026-12-11

Two branches of work each added migrations:
- the tenant work ended at ``20261202_000023`` (legacy halt repair, cost-profile
  tenant constraint), and
- the strategy work ended at ``20261210_000024_position_level_observations``
  (outcome labels and stop/target observation times).

Both changes are wanted. This empty revision makes one head so upgrades run
both branches in order. It changes no schema and no data.
"""

from __future__ import annotations

revision = "20261211_000025_merge_tenant_and_labels"
down_revision = (
    "20261202_000023",
    "20261210_000024_position_level_observations",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
