import pytest

from tools.exit_replay import Entry, replay_variant

START = 1_700_000_000


def _bar(index: int, open_: float, high: float, low: float, close: float) -> list[float]:
    return [START + index * 3600, open_, high, low, close, 100.0, 0]


def _entry() -> Entry:
    return Entry(index=0, time=START, price=100.0, stop=95.0, take_profit=110.0, window="W0")


def test_replay_stop_wins_when_stop_and_target_touch_in_one_bar() -> None:
    bars = [
        _bar(0, 100, 100.5, 99.5, 100),
        _bar(1, 100, 111, 94, 100),
        _bar(2, 100, 101, 99, 100),
    ]
    results = replay_variant(bars, [_entry()], trend_break_exit_enabled=False, trailing_mode="r")
    assert len(results) == 1
    trade = results[0]
    assert trade.exit_reason == "stop"
    assert trade.bars == 1
    assert trade.gross_pct == pytest.approx(-5.0)
    assert trade.net_pct == pytest.approx(-5.08)


def test_replay_trend_break_exits_before_max_holding() -> None:
    bars = [_bar(0, 100, 100.5, 99.5, 100)]
    for index in range(1, 19):
        close = 100.0 + index
        bars.append(_bar(index, close - 0.05, close + 0.05, close - 0.05, close))
    for index in range(19, 30):
        bars.append(_bar(index, 104.0, 104.5, 102.0, 103.0))
    entry = Entry(index=0, time=START, price=100.0, stop=90.0, take_profit=150.0, window="W0")

    defaults = replay_variant(bars, [entry], trend_break_exit_enabled=False, trailing_mode="r")
    with_break = replay_variant(bars, [entry], trend_break_exit_enabled=True, trailing_mode="r")
    assert len(defaults) == 1 and len(with_break) == 1
    assert defaults[0].exit_reason == "Maximum holding time reached."
    assert defaults[0].bars == 24
    assert with_break[0].exit_reason == "Trend break exit."
    assert with_break[0].bars == 19


def test_replay_partial_profit_then_trailing_mode_changes_remaining_exit() -> None:
    bars = [_bar(0, 100, 100.05, 99.95, 100)]
    for index in range(1, 15):
        close = 100.0 + 1.5 * index
        bars.append(_bar(index, close - 0.5, close + 0.05, close - 0.05, close))
    bars.append(_bar(15, 121, 121.2, 118.5, 119))
    for index in range(16, 30):
        bars.append(_bar(index, 119, 120, 118, 119))
    entry = Entry(index=0, time=START, price=100.0, stop=90.0, take_profit=1000.0, window="W0")

    with_r = replay_variant(bars, [entry], trend_break_exit_enabled=False, trailing_mode="r")
    with_atr = replay_variant(bars, [entry], trend_break_exit_enabled=False, trailing_mode="atr")
    assert len(with_r) == 1 and len(with_atr) == 1
    assert with_r[0].partial_taken is True
    assert with_atr[0].partial_taken is True
    assert with_atr[0].exit_index == 15
    assert with_r[0].exit_index == 24
    assert with_atr[0].net_pct > with_r[0].net_pct
