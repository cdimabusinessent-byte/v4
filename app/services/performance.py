from __future__ import annotations

from dataclasses import asdict, dataclass
from math import sqrt
from statistics import mean, pstdev


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    sample_size: int
    total_return_pct: float
    expectancy: float
    sharpe_ratio: float
    sortino_ratio: float
    profit_factor: float
    win_rate_pct: float
    average_win: float
    average_loss: float
    max_drawdown_pct: float
    maximum_consecutive_losses: int

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


def calculate_performance(returns: list[float], periods_per_year: int = 252) -> PerformanceMetrics:
    clean = [float(value) for value in returns]
    if not clean:
        return PerformanceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)

    wins = [value for value in clean if value > 0]
    losses = [value for value in clean if value < 0]
    average = mean(clean)
    volatility = pstdev(clean) if len(clean) > 1 else 0.0
    downside = [min(value, 0.0) for value in clean]
    downside_deviation = sqrt(sum(value * value for value in downside) / len(downside)) if downside else 0.0
    annualizer = sqrt(max(1, int(periods_per_year)))

    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0)

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    consecutive_losses = 0
    maximum_consecutive_losses = 0
    for value in clean:
        equity *= 1.0 + value
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
        if value < 0:
            consecutive_losses += 1
            maximum_consecutive_losses = max(maximum_consecutive_losses, consecutive_losses)
        else:
            consecutive_losses = 0

    return PerformanceMetrics(
        sample_size=len(clean),
        total_return_pct=round((equity - 1.0) * 100.0, 6),
        expectancy=round(average, 8),
        sharpe_ratio=round((average / volatility) * annualizer, 6) if volatility > 0 else 0.0,
        sortino_ratio=round((average / downside_deviation) * annualizer, 6) if downside_deviation > 0 else 0.0,
        profit_factor=round(profit_factor, 6) if profit_factor != float("inf") else 999.0,
        win_rate_pct=round((len(wins) / len(clean)) * 100.0, 4),
        average_win=round(mean(wins), 8) if wins else 0.0,
        average_loss=round(mean(losses), 8) if losses else 0.0,
        max_drawdown_pct=round(max_drawdown * 100.0, 6),
        maximum_consecutive_losses=maximum_consecutive_losses,
    )
