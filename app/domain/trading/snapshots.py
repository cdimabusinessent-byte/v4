"""
Market snapshot data structures and related exceptions.

This module contains the core data structures used throughout the trading domain
for representing market state and execution results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.binance import SymbolRules


@dataclass(slots=True)
class MarketSnapshot:
    """
    Immutable snapshot of market state for a single symbol at a point in time.
    
    Contains all data needed for trading decisions: price, RSI, position,
    strategy signals, ML predictions, professional analysis gates, etc.
    """
    signal_symbol: str
    market_data_symbol: str
    execution_symbol: str
    market_data_provider: str
    latest_price: float
    rsi: float
    position_quantity: float
    suggested_action: str
    rules: SymbolRules
    # Active strategy config that produced this snapshot (item 14, Step 7).
    # None means no config row was resolved; orders stay untagged.
    strategy_config_id: int | None = None
    strategy_config_track: str = ""
    strategy_vote_action: str = "HOLD"
    last_candle_open_time: int | None = None
    confidence: float = 0.0
    stop_loss: float | None = None
    take_profit: float | None = None
    regime: str = ""
    strategy_names: list[str] = field(default_factory=list)
    strategy_details: list[dict[str, Any]] = field(default_factory=list)
    strategy_weights: dict[str, float] = field(default_factory=dict)
    ml_probability_up: float | None = None
    ml_action: str | None = None
    pre_candle_close_action: str | None = None
    candle_close_gate_blocked: bool = False
    candle_close_gate_enabled: bool = False
    seconds_until_candle_close: int | None = None
    pre_confidence_action: str | None = None
    confidence_gate_blocked: bool = False
    confidence_gate_threshold: float = 0.0
    pro_analysis_vote_action: str | None = None
    pro_analysis_final_action: str | None = None
    pro_analysis_gate_blocked: bool = False
    pro_analysis_gate_reasons: list[str] = field(default_factory=list)
    pro_analysis_session_name: str | None = None
    pro_analysis_session_allowed: bool = True
    pro_analysis_quality_gate_passed: bool = True
    # Strategy-path session filter (plan point 6).
    strategy_session_allowed: bool = True
    # News stand-aside (plan point 6).
    news_stand_aside: bool = False
    news_stand_aside_reason: str | None = None
    pro_analysis_rr: float | None = None
    # Free macro bias snapshot fields (plan point 1).
    macro_bias: float = 0.0
    macro_bias_allowed: bool = True
    macro_bias_available: bool = False
    macro_bias_source: str = ""
    macro_as_of: str | None = None
    macro_stale: bool = False
    macro_proxy: str = ""
    # Cached signal-engine result for this snapshot (computed once).
    signal_engine_direction: str = "none"
    signal_engine_confidence: float = 0.0
    # Optional intelligence context. Off by default; controlled by strategy config.
    intelligence_mode: str | None = None
    intelligence_context: dict[str, Any] | None = None

    @property
    def symbol(self) -> str:
        """Backward compatibility alias for signal_symbol."""
        return self.signal_symbol


class ExecutionBlockedError(Exception):
    """Raised when an execution attempt is blocked by risk/reconciliation gates."""
    pass


def trade_to_dict(trade: Any | None) -> dict[str, Any] | None:
    """Convert a Trade ORM object to a JSON-serializable dictionary."""
    if trade is None:
        return None
    return {
        "id": trade.id,
        "symbol": trade.symbol,
        "signal_symbol": trade.signal_symbol or trade.symbol,
        "execution_symbol": trade.execution_symbol or trade.symbol,
        "side": trade.side,
        "quantity": trade.quantity,
        "price": trade.price,
        "intended_price": trade.intended_price,
        "fill_price": trade.fill_price,
        "slippage_pct": trade.slippage_pct,
        "fee_amount": trade.fee_amount,
        "quote_amount": trade.quote_amount,
        "rsi_value": trade.rsi_value,
        "entry_stop_loss": trade.entry_stop_loss,
        "entry_take_profit": trade.entry_take_profit,
        "strategy_weights": trade.strategy_weights,
        "strategy_config_id": getattr(trade, "strategy_config_id", None),
        "confidence": trade.confidence,
        "equity_before": trade.equity_before,
        "equity_after": trade.equity_after,
        "realized_pnl": trade.realized_pnl,
        "realized_pnl_pct": trade.realized_pnl_pct,
        "outcome": trade.outcome,
        "broker_position_id": trade.broker_position_id,
        "reconciliation_status": trade.reconciliation_status,
        "status": trade.status,
        "is_dry_run": trade.is_dry_run,
        "notes": trade.notes,
        "created_at": trade.created_at.isoformat(),
    }