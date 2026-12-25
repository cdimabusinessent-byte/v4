"""Tests for pair-aware RSI variant selection."""


from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def _series():
    return {"closes": [100.0] * 100, "highs": [101.0] * 100, "lows": [99.0] * 100, "volumes": [1.0] * 100}


def engine_with_variants():
    return StrategyEngine(
        Settings(enabled_strategies="rsi-signal,rsi-signal-gbpusdz,rsi-signal-usdjpyz")
    )


def test_symbol_selects_matching_variant():
    engine = engine_with_variants()
    decision = engine.evaluate(_series(), "1h", symbol="GBPUSDz")
    assert [s.name for s in decision.all_strategies] == ["rsi-signal-gbpusdz"]


def test_broker_suffix_maps_to_same_variant():
    engine = engine_with_variants()
    for symbol in ("GBPUSD", "GBPUSDm", "GBPUSD."):
        decision = engine.evaluate(_series(), "1h", symbol=symbol)
        assert [s.name for s in decision.all_strategies] == ["rsi-signal-gbpusdz"], symbol


def test_unknown_pair_falls_back_to_generic():
    engine = engine_with_variants()
    decision = engine.evaluate(_series(), "1h", symbol="EURUSDz")
    assert [s.name for s in decision.all_strategies] == ["rsi-signal"]


def test_no_symbol_runs_all_active_variants():
    engine = engine_with_variants()
    decision = engine.evaluate(_series(), "1h")
    assert {s.name for s in decision.all_strategies} == {
        "rsi-signal",
        "rsi-signal-gbpusdz",
        "rsi-signal-usdjpyz",
    }


def test_enabled_variant_ignored_on_different_symbol():
    engine = StrategyEngine(Settings(enabled_strategies="rsi-signal-gbpusdz"))
    decision = engine.evaluate(_series(), "1h", symbol="USDJPYz")
    assert "rsi-signal-gbpusdz" not in [s.name for s in decision.all_strategies]