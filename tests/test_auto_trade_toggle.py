from __future__ import annotations

import os
import tempfile

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.services.trading import TradingService


def _settings(state_path: str) -> Settings:
    return Settings(auto_trade_state_path=state_path)


def test_auto_trade_toggle_blocks_buy_when_disabled() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts._selected_execution_symbols = ["BTCUSDT"]
    ts.get_available_execution_symbols = lambda: ["BTCUSDT"]  # type: ignore

    result = ts.set_auto_trade_symbol_enabled("BTCUSDT", False)
    assert result["enabled"] is False
    assert ts._auto_trade_block_reason("BTCUSDT", "BUY") is not None
    assert ts._auto_trade_block_reason("BTCUSDT", "SELL") is None


def test_auto_trade_toggle_persists_across_instances() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts.get_available_execution_symbols = lambda: ["BTCUSDT"]  # type: ignore
    ts.set_auto_trade_symbol_enabled("BTCUSDT", False)

    ts2 = TradingService(_settings(path))
    ts2.get_available_execution_symbols = lambda: ["BTCUSDT"]  # type: ignore
    states = ts2.get_auto_trade_toggle_states()
    assert states == [{"symbol": "BTCUSDT", "enabled": False}]


def test_auto_trade_toggle_rejects_unknown_symbol() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts.get_available_execution_symbols = lambda: ["BTCUSDT"]  # type: ignore
    try:
        ts.set_auto_trade_symbol_enabled("UNKNOWN", True)
    except ValueError as exc:
        assert "Unknown execution symbol" in str(exc)
    else:
        raise AssertionError("Expected ValueError")


def test_signal_engine_block_reason_abstains() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts.settings.signal_engine_shadow_mode = False
    # Force a scorer that abstains (low confidence).
    from app.domain.strategy.signal_engine import SignalEngine

    ts.signal_engine = SignalEngine(scorer=lambda _f: {"long": 0.3, "short": 0.2})
    # Build a minimal candle series of enough length.
    import random

    random.seed(1)
    closes = [100.0]
    for _ in range(215):
        closes.append(closes[-1] * (1 + random.gauss(0, 0.001)))
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    opens = [closes[0]] + closes[:-1]
    vols = [100.0] * len(closes)
    times = [1_700_000_000 + i * 3600 for i in range(len(closes))]
    series = {
        "opens": opens,
        "highs": highs,
        "lows": lows,
        "closes": closes,
        "volumes": vols,
        "timestamps": times,
    }
    snap = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=closes[-1],
        rsi=50.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=None,  # type: ignore
        signal_engine_direction="flat",
        signal_engine_confidence=0.3,
    )
    reason = ts._signal_engine_block_reason(snap)
    assert reason is not None
    assert "abstains" in reason


def test_signal_engine_block_reason_allows_matching_direction() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    from app.domain.strategy.signal_engine import SignalEngine

    ts.signal_engine = SignalEngine(scorer=lambda _f: {"long": 0.9, "short": 0.1})
    import random

    random.seed(1)
    closes = [100.0]
    for _ in range(215):
        closes.append(closes[-1] * (1 + random.gauss(0, 0.001)))
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    opens = [closes[0]] + closes[:-1]
    vols = [100.0] * len(closes)
    times = [1_700_000_000 + i * 3600 for i in range(len(closes))]
    series = {
        "opens": opens,
        "highs": highs,
        "lows": lows,
        "closes": closes,
        "volumes": vols,
        "timestamps": times,
    }
    snap = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=closes[-1],
        rsi=50.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=None,  # type: ignore
        signal_engine_direction="long",
        signal_engine_confidence=0.9,
    )
    assert ts._signal_engine_block_reason(snap) is None


def test_signal_engine_veto_shadow_mode_does_not_block(caplog) -> None:
    import logging

    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts.settings.signal_engine_shadow_mode = True
    snap = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=100.0,
        rsi=50.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=None,  # type: ignore
        signal_engine_direction="short",
        signal_engine_confidence=0.9,
    )
    with caplog.at_level(logging.INFO, logger="signal_engine.shadow"):
        reason = ts._signal_engine_block_reason(snap)
    assert reason is None
    assert any("Shadow veto" in rec.message for rec in caplog.records)


def test_signal_engine_veto_real_mode_blocks(caplog) -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    ts = TradingService(_settings(path))
    ts.settings.signal_engine_shadow_mode = False
    snap = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=100.0,
        rsi=50.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=None,  # type: ignore
        signal_engine_direction="short",
        signal_engine_confidence=0.9,
    )
    reason = ts._signal_engine_block_reason(snap)
    assert reason is not None
    assert "blocks BUY" in reason
