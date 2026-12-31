"""Server-side what-if stress test for current open exposure."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PositionManagementState, Trade

MAX_STRESS_MOVE_PCT = 50.0


def build_stress_test(
    db: Session,
    tenant_id: str,
    *,
    move_pct: float = 1.0,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Estimate the impact of a market move on open positions.

    A BUY position loses when the market falls. A SELL position gains. The
    server computes every value; the browser only shows the result.
    """
    try:
        move = float(move_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("Move percent must be a number.") from exc
    if move != move or move in (float("inf"), float("-inf")):
        raise ValueError("Move percent must be a finite number.")
    if abs(move) > MAX_STRESS_MOVE_PCT:
        raise ValueError(f"Move percent must be between -{int(MAX_STRESS_MOVE_PCT)} and {int(MAX_STRESS_MOVE_PCT)}.")
    wanted = (symbol or "").strip().upper() or None

    states = db.scalars(
        select(PositionManagementState).where(PositionManagementState.tenant_id == tenant_id)
    ).all()
    open_states = [row for row in states if str(row.stage or "").upper() != "CLOSED"]
    trade_ids = [row.entry_trade_id for row in open_states if row.entry_trade_id is not None]
    trades = (
        {
            row.id: row
            for row in db.scalars(
                select(Trade).where(Trade.tenant_id == tenant_id, Trade.id.in_(trade_ids))
            ).all()
        }
        if trade_ids
        else {}
    )

    by_symbol: dict[str, dict[str, float | int]] = {}
    for state in open_states:
        trade = trades.get(state.entry_trade_id)
        side = str(getattr(trade, "side", "BUY") or "BUY").upper()
        entry = float(state.entry_price or 0.0)
        quantity = abs(float(state.remaining_quantity or 0.0))
        gross = abs(quantity * entry)
        signed = gross if side != "SELL" else -gross
        key = str(state.execution_symbol or "").strip().upper() or "UNKNOWN"
        bucket = by_symbol.setdefault(key, {"gross_notional": 0.0, "signed_notional": 0.0, "positions": 0})
        bucket["gross_notional"] += gross
        bucket["signed_notional"] += signed
        bucket["positions"] += 1

    items = []
    for key in sorted(by_symbol, key=lambda item: by_symbol[item]["gross_notional"], reverse=True):
        if wanted is not None and key != wanted:
            continue
        gross = float(by_symbol[key]["gross_notional"])
        signed = float(by_symbol[key]["signed_notional"])
        items.append(
            {
                "symbol": key,
                "gross_notional": round(gross, 2),
                "signed_notional": round(signed, 2),
                "estimated_impact": round(signed * move / 100.0, 2),
                "positions": int(by_symbol[key]["positions"]),
            }
        )

    gross_total = round(sum(item["gross_notional"] for item in items), 2)
    signed_total = round(sum(item["signed_notional"] for item in items), 2)
    impact_total = round(sum(item["estimated_impact"] for item in items), 2)

    if not items:
        message = f"No open {wanted} exposure to stress." if wanted else "No open exposure to stress."
    else:
        label = wanted or "all open exposure"
        message = f"If {label} moves {move:+.2f}%, estimated impact is {impact_total:,.2f}."

    return {
        "schema_version": "1.0",
        "as_of": datetime.now(UTC).isoformat(),
        "symbol": wanted,
        "move_pct": round(move, 4),
        "gross_notional": gross_total,
        "signed_notional": signed_total,
        "estimated_impact": impact_total,
        "positions": sum(item["positions"] for item in items),
        "items": items,
        "message": message,
    }
