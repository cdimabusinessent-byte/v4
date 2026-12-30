"""Server-side pair correlation from stored candles."""

from __future__ import annotations

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base
from app.models.intelligence import MarketCandleCache
from app.services.risk_correlation import measure_correlation


def _db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _cache(db: Session, symbol: str, closes: list[float], interval: str = "1h") -> None:
    payload = json.dumps([[index * 3600, close, close, close, close, 1] for index, close in enumerate(closes)])
    db.add(
        MarketCandleCache(
            symbol=symbol,
            interval=interval,
            provider="test",
            bars=len(closes),
            payload_json=payload,
        )
    )
    db.commit()


def test_correlation_is_measured_for_aligned_series() -> None:
    db = _db()
    closes = [1.0 + 0.01 * index + (0.02 if index % 2 else 0.0) for index in range(60)]
    _cache(db, "EURUSD", closes)
    _cache(db, "GBPUSD", [close * 1.1 for close in closes])
    result = measure_correlation(db, ["EURUSD", "GBPUSD"])
    assert result["reason"] is None
    assert result["observations"] == 59
    assert result["interval"] == "1h"
    assert result["values"]["EURUSD"]["GBPUSD"] == 1.0
    assert result["values"]["GBPUSD"]["EURUSD"] == 1.0
    assert result["values"]["EURUSD"]["EURUSD"] == 1.0
    db.close()


def test_correlation_explains_missing_and_thin_data() -> None:
    db = _db()
    missing = measure_correlation(db, ["EURUSD", "GBPUSD"])
    assert missing["values"]["EURUSD"]["GBPUSD"] is None
    assert "No stored candles" in (missing["reason"] or "")
    _cache(db, "EURUSD", [1.0 + index * 0.01 for index in range(6)])
    _cache(db, "GBPUSD", [1.0 + index * 0.02 for index in range(6)])
    thin = measure_correlation(db, ["EURUSD", "GBPUSD"])
    assert thin["values"]["EURUSD"]["GBPUSD"] is None
    assert "at least 20" in (thin["reason"] or "")
    single = measure_correlation(db, ["EURUSD"])
    assert single["reason"]
    db.close()
