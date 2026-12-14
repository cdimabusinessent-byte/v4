"""Merge the API-keys and web-push migration heads.

Revision ID: 20261214_000032_merge_api_keys_and_push
Revises: 20261213_000031_api_keys_notifications, 20261214_000027_push_delivery
Create Date: 2026-12-14

Two branches of work each added migrations:
- the production-readiness work ended at
  ``20261213_000031_api_keys_notifications`` (personal API keys and tenant
  in-app notifications), and
- the PWA/web-push work ended at ``20261214_000027_push_delivery``
  (push notifications, subscriptions, and per-user delivery rows).

Both changes are wanted. This empty revision makes one head so upgrades run
both branches in order. It changes no schema and no data.
"""

from __future__ import annotations

revision = "20261214_000032_merge_api_keys_and_push"
down_revision = (
    "20261213_000031_api_keys_notifications",
    "20261214_000027_push_delivery",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
