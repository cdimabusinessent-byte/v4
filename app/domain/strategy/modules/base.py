from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from app.domain.strategy.types import StrategySignal


@dataclass(frozen=True, slots=True)
class StrategyContext:
    closes: list[float]
    highs: list[float]
    lows: list[float]
    volumes: list[float]
    timeframe: str
    atr_pct: float
    price: float
    # Candle anatomy needs real opens. Feeds that do not supply them fall back
    # to the previous close inside the strategies that need it.
    opens: list[float] | None = None
    # Live bid/ask spread as a fraction of price, when the caller has it.
    spread_pct: float | None = None
    # Volatility band from the regime classifier ('low'/'normal'/'high').
    # Used by trend-following to skip high-volatility losing periods.
    regime_volatility: str | None = None


class StrategyModule(Protocol):
    strategy_id: str

    def evaluate(self, context: StrategyContext) -> StrategySignal: ...


@dataclass(slots=True)
class CallableStrategyModule:
    strategy_id: str
    evaluator: Callable[[StrategyContext], StrategySignal]

    def evaluate(self, context: StrategyContext) -> StrategySignal:
        signal = self.evaluator(context)
        if signal.name != self.strategy_id:
            raise ValueError(
                f"Strategy module '{self.strategy_id}' returned signal identity '{signal.name}'."
            )
        return signal