from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AllocationDecision:
    weights: dict[str, float]
    risk_budgets: dict[str, float]


class PortfolioRiskAllocator:
    QUOTES = ("USDT", "USDC", "USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD")

    def signed_currency_exposure(self, positions: list[dict[str, float | str]]) -> dict[str, float]:
        exposures: dict[str, float] = {}
        for position in positions:
            symbol = str(position["symbol"]).upper().replace("/", "").replace("-", "")
            quantity = float(position.get("quantity") or 0.0)
            price = float(position.get("price") or 0.0)
            base, quote = self._split_symbol(symbol)
            exposures[base] = exposures.get(base, 0.0) + quantity
            exposures[quote] = exposures.get(quote, 0.0) - (quantity * price)
        return exposures

    def allocate(
        self,
        strategy_quality: dict[str, float],
        strategy_volatility: dict[str, float],
        total_risk_budget: float,
    ) -> AllocationDecision:
        if total_risk_budget <= 0:
            raise ValueError("Total risk budget must be positive.")
        scores: dict[str, float] = {}
        for strategy, quality in strategy_quality.items():
            volatility = max(float(strategy_volatility.get(strategy, 0.0)), 1e-6)
            scores[strategy] = max(0.0, float(quality)) / volatility
        total = sum(scores.values())
        if total <= 0:
            raise ValueError("No strategy has a positive risk-adjusted allocation score.")
        weights = {strategy: score / total for strategy, score in scores.items()}
        return AllocationDecision(
            weights=weights,
            risk_budgets={strategy: weight * total_risk_budget for strategy, weight in weights.items()},
        )

    def _split_symbol(self, symbol: str) -> tuple[str, str]:
        for quote in self.QUOTES:
            if symbol.endswith(quote) and len(symbol) > len(quote):
                return symbol[: -len(quote)], quote
        raise ValueError(f"Cannot infer base/quote currencies for '{symbol}'.")
