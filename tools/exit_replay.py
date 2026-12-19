"""Bar-path replay for the exit management rules on recorded EURUSDz H1 bars.

The entry set is the trend-following setup measured in the setup review
(560-bar trailing window of closed H1 bars, closed 4H/1D EMA20/50 stacks,
EV gate, 2R check, W0/W1/W2 month windows, HTF neutral-allowed filter).

Each trade is then walked bar by bar with the real
``PositionManagementService.plan`` rules: intrabar stop and take-profit
checks first (stop wins when both levels touch in one bar), then the bar-close
management plan for break-even, partial profit, trailing, maximum holding
time and the optional trend-break exit. Cost is 8 bp per trade, the same as
the setup review.

Run from the repository root:

    python tools/exit_replay.py
"""

from __future__ import annotations

import bisect
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema
from app.services.position_management import PositionManagementService

DATA = ROOT / "data" / "recorded" / "eurusdz_1h.json"
COST_PCT = 0.08
H = 24


@dataclass(frozen=True)
class Entry:
    index: int
    time: int
    price: float
    stop: float
    take_profit: float
    window: str


@dataclass
class TradeResult:
    entry_index: int
    exit_index: int
    window: str
    gross_pct: float
    net_pct: float
    exit_reason: str
    bars: int
    partial_taken: bool = field(default=False)


def load_bars(path: Path = DATA) -> list[list[float]]:
    payload = json.loads(path.read_text())
    bars = [
        [int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]), int(b[6])]
        for b in payload["bars"]
    ]
    bars.sort(key=lambda item: item[0])
    return bars


def resample(bars: list[list[float]], seconds: int) -> tuple[list[int], list[float]]:
    buckets: dict[int, float] = {}
    for bar in bars:
        start = (int(bar[0]) // seconds) * seconds
        buckets[start] = float(bar[4])
    starts = sorted(buckets)
    return starts, [buckets[item] for item in starts]


def htf_at(starts: list[int], closes: list[float], seconds: int, close_time: int, cache: dict[int, str]) -> str:
    last_index = bisect.bisect_right(starts, close_time - seconds) - 1
    if last_index < 0:
        return "none"
    if last_index in cache:
        return cache[last_index]
    window = closes[max(0, last_index - 119): last_index + 1]
    if len(window) < 50:
        result = "none"
    else:
        fast = _ema(window, 20)
        slow = _ema(window, 50)
        result = "up" if fast > slow else "down" if fast < slow else "none"
    cache[last_index] = result
    return result


def window_of(ts: int) -> str | None:
    dt = datetime.fromtimestamp(ts, UTC)
    key = (dt.year, dt.month)
    if key >= (2025, 10):
        return "W0"
    if key >= (2024, 9):
        return "W1"
    if key >= (2023, 8):
        return "W2"
    return None


def trend_following_entries(bars: list[list[float]]) -> list[Entry]:
    settings = Settings(enabled_strategies="trend-following")
    engine = StrategyEngine(settings)
    module = engine._strategy_modules["trend-following"]
    classifier = engine.regime_classifier
    cost_bps = settings.backtest_spread_bps + settings.backtest_slippage_bps
    threshold = max(2.0, 0.25 * cost_bps)
    starts_4h, closes_4h = resample(bars, 4 * 3600)
    starts_1d, closes_1d = resample(bars, 24 * 3600)
    cache_4h: dict[int, str] = {}
    cache_1d: dict[int, str] = {}

    entries: list[Entry] = []
    for entry_bar in range(60, len(bars) - H):
        sl = bars[max(0, entry_bar - 559): entry_bar + 1]
        opens = [bar[1] for bar in sl]
        highs = [bar[2] for bar in sl]
        lows = [bar[3] for bar in sl]
        closes = [bar[4] for bar in sl]
        volumes = [bar[5] for bar in sl]
        context = StrategyContext(
            closes,
            highs,
            lows,
            volumes,
            "1h",
            _atr_pct(highs, lows, closes),
            closes[-1],
            opens,
            regime_label=None,
            regime_trend_side=None,
            htf_trend="none",
        )
        signal = module.evaluate(context)
        if signal.action not in {"BUY", "SELL"} or signal.stop_loss is None or signal.take_profit is None:
            continue
        price = closes[-1]
        risk = abs(price - float(signal.stop_loss))
        reward = abs(float(signal.take_profit) - price)
        if risk <= 0 or reward / risk < 2.0:
            continue
        p_hit = signal.confidence
        sl_bps = risk / price * 10000.0
        tp_bps = reward / price * 10000.0
        if p_hit * tp_bps - (1.0 - p_hit) * sl_bps - cost_bps < threshold:
            continue
        regime = classifier.classify(
            {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes}
        )
        if not engine.is_eligible("trend-following", "1h", regime.label, regime.trend_side):
            continue
        close_time = int(bars[entry_bar][0]) + 3600
        t4 = htf_at(starts_4h, closes_4h, 4 * 3600, close_time, cache_4h)
        t1 = htf_at(starts_1d, closes_1d, 24 * 3600, close_time, cache_1d)
        htf = t4 if t4 == t1 and t4 != "none" else "none"
        if htf == "down":
            continue
        window = window_of(int(bars[entry_bar][0]))
        if window is None:
            continue
        entries.append(
            Entry(
                index=entry_bar,
                time=int(bars[entry_bar][0]),
                price=price,
                stop=float(signal.stop_loss),
                take_profit=float(signal.take_profit),
                window=window,
            )
        )
    return entries


def _apply_long_state(state: SimpleNamespace, action: SimpleNamespace) -> None:
    """Mirror PositionManagementService.apply for a long trade (no database)."""
    if action.action == "AMEND_STOP" and action.new_stop is not None:
        state.current_stop = max(state.current_stop, float(action.new_stop))
        if state.current_stop <= state.entry_price:
            state.stage = "BREAK_EVEN"
    elif action.action == "PARTIAL_AND_AMEND":
        state.remaining_quantity = max(0.0, state.remaining_quantity - float(action.exit_quantity))
        if action.new_stop is not None:
            state.current_stop = max(state.current_stop, float(action.new_stop))
        state.stage = "PARTIAL_PROFIT"
    elif action.action == "EXIT_ALL":
        state.stage = "EXIT_PENDING"
    state.version += 1


def replay_variant(
    bars: list[list[float]],
    entries: list[Entry],
    *,
    trend_break_exit_enabled: bool,
    trailing_mode: str,
    trailing_distance_r: float = 1.0,
) -> list[TradeResult]:
    settings = Settings(
        trend_break_exit_enabled=trend_break_exit_enabled,
        trailing_mode=trailing_mode,
        trailing_distance_r=trailing_distance_r,
    )
    service = PositionManagementService(settings)
    policy_json = json.dumps(service.exit_policy())
    closes = [bar[4] for bar in bars]
    highs = [bar[2] for bar in bars]
    lows = [bar[3] for bar in bars]
    opens = [bar[1] for bar in bars]

    results: list[TradeResult] = []
    last_exit_index = -1
    for number, entry in enumerate(entries):
        if entry.index <= last_exit_index:
            continue
        entry_time = datetime.fromtimestamp(entry.time + 3600, UTC)
        state = SimpleNamespace(
            id=number,
            version=1,
            stage="OPEN",
            opened_at=entry_time,
            entry_price=entry.price,
            initial_stop=entry.stop,
            current_stop=entry.stop,
            take_profit=entry.take_profit,
            remaining_quantity=1.0,
            policy_json=policy_json,
        )
        exit_qty = 0.0
        exit_value = 0.0
        exit_index = entry.index
        exit_reason = "end_of_data"
        partial_taken = False
        closed = False

        for bar_index in range(entry.index + 1, len(bars)):
            exit_index = bar_index
            bar_close = datetime.fromtimestamp(int(bars[bar_index][0]) + 3600, UTC)
            if lows[bar_index] <= state.current_stop:
                fill = opens[bar_index] if opens[bar_index] <= state.current_stop else state.current_stop
                exit_qty += state.remaining_quantity
                exit_value += state.remaining_quantity * float(fill)
                exit_reason = "stop"
                closed = True
                break
            if highs[bar_index] >= state.take_profit:
                fill = opens[bar_index] if opens[bar_index] >= state.take_profit else state.take_profit
                exit_qty += state.remaining_quantity
                exit_value += state.remaining_quantity * float(fill)
                exit_reason = "take_profit"
                closed = True
                break

            atr: float | None = None
            if trailing_mode == "atr":
                atr_pct = _atr_pct(highs[: bar_index + 1], lows[: bar_index + 1], closes[: bar_index + 1])
                atr = atr_pct * closes[bar_index] if atr_pct > 0 else None
            trend_broken = False
            if trend_break_exit_enabled and bar_index + 1 >= 20:
                trend_broken = closes[bar_index] < _ema(closes[: bar_index + 1], 20)
            action = service.plan(
                state,
                closes[bar_index],
                now=bar_close,
                atr=atr,
                trend_broken=trend_broken,
            )
            if action.action == "NONE":
                continue
            if action.action == "PARTIAL_AND_AMEND":
                quantity = min(state.remaining_quantity, float(action.exit_quantity))
                if quantity > 0:
                    exit_qty += quantity
                    exit_value += quantity * closes[bar_index]
                    partial_taken = True
                _apply_long_state(state, action)
                if state.remaining_quantity <= 1e-12:
                    exit_reason = "partial_and_amend"
                    closed = True
                    break
                continue
            if action.action == "AMEND_STOP":
                _apply_long_state(state, action)
                continue
            # EXIT_ALL
            exit_qty += state.remaining_quantity
            exit_value += state.remaining_quantity * closes[bar_index]
            exit_reason = action.reason
            closed = True
            _apply_long_state(state, action)
            break

        if not closed and state.remaining_quantity > 1e-12:
            exit_qty += state.remaining_quantity
            exit_value += state.remaining_quantity * closes[exit_index]
            exit_reason = "end_of_data"

        if exit_qty <= 0:
            continue
        gross_pct = (exit_value / exit_qty / entry.price - 1.0) * 100.0
        results.append(
            TradeResult(
                entry_index=entry.index,
                exit_index=exit_index,
                window=entry.window,
                gross_pct=gross_pct,
                net_pct=gross_pct - COST_PCT,
                exit_reason=exit_reason,
                bars=exit_index - entry.index,
                partial_taken=partial_taken,
            )
        )
        last_exit_index = exit_index
    return results


VARIANTS = (
    ("defaults", {"trend_break_exit_enabled": False, "trailing_mode": "r"}),
    ("trend_break", {"trend_break_exit_enabled": True, "trailing_mode": "r"}),
    ("trail_atr", {"trend_break_exit_enabled": False, "trailing_mode": "atr"}),
    ("trend_break_atr", {"trend_break_exit_enabled": True, "trailing_mode": "atr"}),
)


def _reason_group(reason: str) -> str:
    text = reason.lower()
    if "trend break" in text:
        return "trend_break"
    if "maximum holding" in text:
        return "max_hold"
    if "stop" in text:
        return "stop"
    if "partial" in text:
        return "partial_and_amend"
    if "end_of_data" in text:
        return "end_of_data"
    return reason[:40]


def summarize(results: list[TradeResult]) -> dict[str, object]:
    if not results:
        return {"n": 0, "net": 0.0, "win": 0.0, "bars": 0.0, "reasons": {}}
    reasons: dict[str, int] = {}
    for item in results:
        key = _reason_group(item.exit_reason)
        reasons[key] = reasons.get(key, 0) + 1
    return {
        "n": len(results),
        "net": sum(item.net_pct for item in results) / len(results),
        "win": 100.0 * sum(1 for item in results if item.net_pct > 0) / len(results),
        "bars": sum(item.bars for item in results) / len(results),
        "partial": sum(1 for item in results if item.partial_taken),
        "reasons": reasons,
    }


def main() -> None:
    bars = load_bars()
    entries = trend_following_entries(bars)
    first = datetime.fromtimestamp(bars[0][0], UTC).strftime("%Y-%m-%d")
    last = datetime.fromtimestamp(bars[-1][0], UTC).strftime("%Y-%m-%d")
    print("# Exit replay")
    print()
    print(f"Bars: {len(bars)} EURUSDz H1, {first}..{last}. Candidate trend-following entries: {len(entries)}.")
    print("Cost: 8 bp per trade. Entry at the signal bar close; exits from the next bar.")
    print()
    print("| Variant | Window | n | net % | win % | avg bars | partial | exit reasons |")
    print("|---|---|---:|---:|---:|---:|---:|---|")
    for name, kwargs in VARIANTS:
        results = replay_variant(bars, entries, **kwargs)
        for window in ("W0", "W1", "W2", "Total"):
            subset = results if window == "Total" else [item for item in results if item.window == window]
            stats = summarize(subset)
            reasons = ", ".join(f"{key} {value}" for key, value in sorted(stats["reasons"].items()))
            print(
                f"| {name} | {window} | {stats['n']} | {stats['net']:+.4f} | {stats['win']:.1f} "
                f"| {stats['bars']:.1f} | {stats['partial']} | {reasons or '-'} |"
            )


if __name__ == "__main__":
    main()
