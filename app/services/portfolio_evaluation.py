from __future__ import annotations

from dataclasses import asdict, dataclass
from statistics import mean

from app.services.performance import calculate_performance


@dataclass(frozen=True, slots=True)
class PortfolioContribution:
    sample_size: int
    candidate_weight: float
    correlation_to_portfolio: float | None
    standalone_sharpe: float
    portfolio_sharpe_before: float
    portfolio_sharpe_after: float
    marginal_sharpe_delta: float
    portfolio_drawdown_before_pct: float
    portfolio_drawdown_after_pct: float
    marginal_drawdown_delta_pct: float
    improves_portfolio: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["reasons"] = list(self.reasons)
        return payload


class PortfolioContributionEvaluator:
    """Measures whether a strategy improves an existing portfolio, not merely itself."""

    def evaluate(
        self,
        strategy_returns: list[float],
        portfolio_returns: list[float],
        *,
        candidate_weight: float = 0.10,
        minimum_sharpe_delta: float = 0.0,
        maximum_absolute_correlation: float = 0.85,
        maximum_drawdown_increase_pct: float = 2.0,
        periods_per_year: int = 252,
    ) -> PortfolioContribution:
        weight = min(max(float(candidate_weight), 0.0), 1.0)
        size = min(len(strategy_returns), len(portfolio_returns))
        if size < 2:
            raise ValueError("At least two aligned strategy and portfolio returns are required.")

        strategy = [float(value) for value in strategy_returns[-size:]]
        portfolio = [float(value) for value in portfolio_returns[-size:]]
        combined = [((1.0 - weight) * base) + (weight * candidate) for base, candidate in zip(portfolio, strategy)]

        standalone = calculate_performance(strategy, periods_per_year)
        before = calculate_performance(portfolio, periods_per_year)
        after = calculate_performance(combined, periods_per_year)
        correlation = self._correlation(strategy, portfolio)
        sharpe_delta = after.sharpe_ratio - before.sharpe_ratio
        drawdown_delta = after.max_drawdown_pct - before.max_drawdown_pct

        reasons: list[str] = []
        if standalone.expectancy <= 0:
            reasons.append("Standalone expectancy is not positive after supplied costs.")
        if sharpe_delta <= minimum_sharpe_delta:
            reasons.append("Adding the strategy does not improve portfolio Sharpe sufficiently.")
        if correlation is not None and abs(correlation) > maximum_absolute_correlation:
            reasons.append("Strategy correlation exceeds the portfolio diversification limit.")
        if drawdown_delta > maximum_drawdown_increase_pct:
            reasons.append("Strategy increases portfolio drawdown beyond the permitted amount.")

        return PortfolioContribution(
            sample_size=size,
            candidate_weight=round(weight, 4),
            correlation_to_portfolio=round(correlation, 6) if correlation is not None else None,
            standalone_sharpe=standalone.sharpe_ratio,
            portfolio_sharpe_before=before.sharpe_ratio,
            portfolio_sharpe_after=after.sharpe_ratio,
            marginal_sharpe_delta=round(sharpe_delta, 6),
            portfolio_drawdown_before_pct=before.max_drawdown_pct,
            portfolio_drawdown_after_pct=after.max_drawdown_pct,
            marginal_drawdown_delta_pct=round(drawdown_delta, 6),
            improves_portfolio=not reasons,
            reasons=tuple(reasons),
        )

    def _correlation(self, left: list[float], right: list[float]) -> float | None:
        if len(left) != len(right) or len(left) < 2:
            return None
        left_mean = mean(left)
        right_mean = mean(right)
        numerator = sum((x - left_mean) * (y - right_mean) for x, y in zip(left, right))
        left_scale = sum((x - left_mean) ** 2 for x in left) ** 0.5
        right_scale = sum((y - right_mean) ** 2 for y in right) ** 0.5
        denominator = left_scale * right_scale
        return numerator / denominator if denominator > 0 else None
