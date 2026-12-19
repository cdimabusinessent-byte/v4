from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN


@dataclass(frozen=True, slots=True)
class PositionSizeDecision:
    volume_lots: Decimal
    risk_budget: float
    estimated_loss_at_stop: float
    capped_by_configured_maximum: bool


class Mt5PositionSizer:
    """Calculates MT5 lots from equity, stop distance, and broker tick economics."""

    def calculate(
        self,
        *,
        equity: float,
        entry_price: float,
        stop_loss: float | None,
        risk_pct: float,
        configured_max_lots: float,
        specifications: dict[str, object],
        max_risk_pct: float | None = None,
    ) -> PositionSizeDecision:
        if equity <= 0:
            raise ValueError("MT5 risk sizing requires positive account equity.")
        if risk_pct <= 0:
            raise ValueError("MT5 risk sizing requires a positive risk percentage.")
        if max_risk_pct is not None:
            if max_risk_pct <= 0:
                raise ValueError("MT5 risk sizing requires a positive hard risk cap.")
            if risk_pct > max_risk_pct:
                raise ValueError(
                    f"MT5 risk per trade {risk_pct:g}% exceeds the {max_risk_pct:g}% hard cap."
                )
        if stop_loss is None or stop_loss <= 0 or stop_loss >= entry_price:
            raise ValueError("MT5 BUY risk sizing requires a valid stop below entry.")

        tick_size = float(specifications.get("trade_tick_size") or specifications.get("point") or 0.0)
        tick_value = float(
            specifications.get("trade_tick_value_loss")
            or specifications.get("trade_tick_value")
            or 0.0
        )
        volume_min = float(specifications.get("volume_min") or 0.0)
        volume_max = float(specifications.get("volume_max") or 0.0)
        volume_step = float(specifications.get("volume_step") or 0.0)
        if min(tick_size, tick_value, volume_min, volume_step) <= 0:
            raise ValueError("MT5 symbol specifications are incomplete for risk-based sizing.")

        stop_distance = Decimal(str(entry_price)) - Decimal(str(stop_loss))
        loss_per_lot = float((stop_distance / Decimal(str(tick_size))) * Decimal(str(tick_value)))
        risk_budget = equity * risk_pct / 100.0
        if loss_per_lot <= 0 or risk_budget <= 0:
            raise ValueError("MT5 risk sizing produced a non-positive risk budget or stop loss.")

        raw_lots = risk_budget / loss_per_lot
        configured_cap = max(0.0, float(configured_max_lots))
        broker_cap = volume_max if volume_max > 0 else raw_lots
        effective_cap = min(value for value in (broker_cap, configured_cap or broker_cap) if value > 0)
        capped_lots = min(raw_lots, effective_cap)
        steps = (Decimal(str(capped_lots)) / Decimal(str(volume_step))).to_integral_value(rounding=ROUND_DOWN)
        normalized = steps * Decimal(str(volume_step))
        if normalized < Decimal(str(volume_min)):
            raise ValueError(
                "Risk-based MT5 volume is below the broker minimum; opening the minimum would exceed the risk budget."
            )

        estimated_loss = float(normalized) * loss_per_lot
        if max_risk_pct is not None:
            max_budget = equity * max_risk_pct / 100.0
            if estimated_loss > max_budget + 1e-9:
                raise ValueError("Estimated loss at stop exceeds the hard risk cap.")
        return PositionSizeDecision(
            volume_lots=normalized,
            risk_budget=round(risk_budget, 8),
            estimated_loss_at_stop=round(estimated_loss, 8),
            capped_by_configured_maximum=raw_lots > effective_cap,
        )
