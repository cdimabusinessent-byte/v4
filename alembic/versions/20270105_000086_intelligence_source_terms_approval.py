"""Record final terms approval for market intelligence sources.

Revision ID: 20270105_000086_intelligence_source_terms_approval
Revises: 20270104_000085_auto_trading_schedule
Create Date: 2027-01-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270105_000086_intelligence_source_terms_approval"
down_revision = "20270104_000085_auto_trading_schedule"
branch_labels = None
depends_on = None

_REVIEWED_AT = "2027-01-01T00:00:00+00:00"
_TERMS_NOTE = (
    "Terms reviewed and approved on 2027-01-01 per "
    "docs/INTELLIGENCE_SOURCE_TERMS_REVIEW.md. Store metadata, a short "
    "permitted excerpt, and the original URL only."
)


def upgrade() -> None:
    from sqlalchemy.orm import Session

    from app.services.intelligence.sources import seed_sources

    bind = op.get_bind()
    # Ensure the official source rows exist, then approve and enable them.
    session = Session(bind=bind)
    try:
        seed_sources(session)
        session.commit()
    finally:
        session.close()
    bind.execute(
        sa.text(
            "UPDATE intelligence_sources "
            "SET terms_reviewed_at = :reviewed_at, "
            "terms_note = :terms_note, "
            "enabled = :enabled "
            "WHERE kind IN ('rss', 'atom')"
        ),
        {
            "reviewed_at": _REVIEWED_AT,
            "terms_note": _TERMS_NOTE,
            "enabled": True,
        },
    )
    bind.execute(
        sa.text(
            "UPDATE intelligence_sources "
            "SET enabled = :enabled "
            "WHERE kind NOT IN ('rss', 'atom')"
        ),
        {"enabled": False},
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE intelligence_sources "
            "SET terms_reviewed_at = NULL, "
            "terms_note = :terms_note, "
            "enabled = :enabled"
        ),
        {
            "terms_note": "Not reviewed. Enable only after the access terms are recorded.",
            "enabled": False,
        },
    )
