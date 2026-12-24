from datetime import datetime, timedelta, timezone

from app.domain.strategy.fvg_sell_setup import news_blocks
from app.services.news_calendar import NewsEvent


def test_news_blocks_upcoming_event():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    ev = NewsEvent("CPI", now + timedelta(minutes=30))
    assert news_blocks(now, [ev]) is True


def test_news_allows_after_event():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    ev = NewsEvent("CPI", now - timedelta(minutes=30))
    assert news_blocks(now, [ev]) is False
