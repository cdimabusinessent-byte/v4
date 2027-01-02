"""Enable the nine former HTML intelligence sources via their official RSS/Atom feeds.

Revision ID: 20270109_000090_html_sources_to_rss
Revises: 20270108_000089_rbnz_automated_access_permission
Create Date: 2027-01-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270109_000090_html_sources_to_rss"
down_revision = "20270108_000089_rbnz_automated_access_permission"
branch_labels = None
depends_on = None

_REVIEWED_AT = "2027-01-01T00:00:00+00:00"
_TERMS_NOTE = (
    "Terms reviewed and approved on 2027-01-01 per "
    "docs/INTELLIGENCE_SOURCE_TERMS_REVIEW.md. Store metadata, a short "
    "permitted excerpt, and the original URL only."
)

# code -> (kind, url)
_SOURCE_UPDATES = {
    "bank_of_japan": ("rss", "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    "bank_of_canada": ("rss", "https://bankofcanada.ca/content_type/press/feed/"),
    "rba": ("rss", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    "snb": ("rss", "https://www.snb.ch/public/rss/en/news"),
    "us_bls": ("rss", "https://www.bls.gov/feed/bls_latest.rss"),
    "us_bea": ("rss", "https://apps.bea.gov/rss/rss.xml"),
    "us_census": ("rss", "https://www.census.gov/content/census/en/newsroom/press-releases.xml"),
    "eurostat": ("atom", "https://ec.europa.eu/eurostat/en/search?p_p_id=estatsearchportlet_WAR_estatsearchportlet&p_p_lifecycle=2&p_p_state=maximized&p_p_mode=view&p_p_resource_id=atom&_estatsearchportlet_WAR_estatsearchportlet_collection=CAT_PREREL"),
    "uk_ons": ("rss", "https://www.ons.gov.uk/releasecalendar?rss"),
}


def upgrade() -> None:
    bind = op.get_bind()
    for code, (kind, url) in _SOURCE_UPDATES.items():
        bind.execute(
            sa.text(
                "UPDATE intelligence_sources "
                "SET kind = :kind, url = :url, enabled = :enabled, "
                "terms_reviewed_at = :reviewed_at, terms_note = :terms_note "
                "WHERE code = :code"
            ),
            {
                "kind": kind,
                "url": url,
                "enabled": True,
                "reviewed_at": _REVIEWED_AT,
                "terms_note": _TERMS_NOTE,
                "code": code,
            },
        )


def downgrade() -> None:
    bind = op.get_bind()
    # Revert to the previous HTML homepage entries and disable them, matching
    # the state before this migration. URLs and kinds only; terms review is
    # left in place.
    _REVERT = {
        "bank_of_japan": "https://www.boj.or.jp/en/",
        "bank_of_canada": "https://www.bankofcanada.ca/press/",
        "rba": "https://www.rba.gov.au/media-releases/",
        "snb": "https://www.snb.ch/en/",
        "us_bls": "https://www.bls.gov/",
        "us_bea": "https://www.bea.gov/",
        "us_census": "https://www.census.gov/",
        "eurostat": "https://ec.europa.eu/eurostat",
        "uk_ons": "https://www.ons.gov.uk/",
    }
    for code, url in _REVERT.items():
        bind.execute(
            sa.text(
                "UPDATE intelligence_sources "
                "SET kind = 'html', url = :url, enabled = FALSE "
                "WHERE code = :code"
            ),
            {"url": url, "code": code},
        )
