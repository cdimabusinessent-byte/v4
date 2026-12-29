from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PositionManagementState, Trade


DEFAULT_EXIT_POLICY: dict[str, Any] = {
    "use_auto_exit_plan": True,
    "break_even_r": 1.0,
    "partial_target_r": 2.0,
    "partial_fraction": 0.5,
    "trailing_distance_r": 1.0,
    "maximum_holding_minutes": 1440,
}


@dataclass(frozen=True, slots=True)
class ManagementAction:
    action: str
    state_id: int
    expected_version: int
    new_stop: float | None = None
    exit_quantity: float = 0.0
    reason: str = ""


class PositionManagementService:
    def __init__(self, settings: object | None = None) -> None:
        self.settings = settings

    def exit_policy(self) -> dict[str, Any]:
        """Read the exit-plan values from settings, or use the defaults."""
        source = self.settings
        policy = {
            "use_auto_exit_plan": bool(
                getattr(source, "use_auto_exit_plan", DEFAULT_EXIT_POLICY["use_auto_exit_plan"])
            ),
            "break_even_r": float(getattr(source, "break_even_r", DEFAULT_EXIT_POLICY["break_even_r"])),
            "partial_target_r": float(getattr(source, "partial_target_r", DEFAULT_EXIT_POLICY["partial_target_r"])),
            "partial_fraction": float(getattr(source, "partial_fraction", DEFAULT_EXIT_POLICY["partial_fraction"])),
            "trailing_distance_r": float(getattr(source, "trailing_distance_r", DEFAULT_EXIT_POLICY["trailing_distance_r"])),
            "maximum_holding_minutes": float(
                getattr(source, "maximum_holding_minutes", DEFAULT_EXIT_POLICY["maximum_holding_minutes"])
            ),
        }
        if policy["break_even_r"] <= 0:
            raise ValueError("break_even_r must be greater than zero.")
        if policy["partial_target_r"] <= 0:
            raise ValueError("partial_target_r must be greater than zero.")
        if not 0 < policy["partial_fraction"] < 1:
            raise ValueError("partial_fraction must be between 0 and 1.")
        if policy["trailing_distance_r"] <= 0:
            raise ValueError("trailing_distance_r must be greater than zero.")
        if policy["maximum_holding_minutes"] < 1:
            raise ValueError("maximum_holding_minutes must be at least 1.")
        return policy

    def _emit_proactive(self, db: Session, tenant_id: str, event_type: str, *, symbol: str | None = None) -> None:
        if not bool(getattr(self.settings, "ai_companion_proactive_enabled", False)):
            return
        try:
            from app.services.ai_proactive import AiProactiveService
            from app.services.tenancy import TenantScope

            AiProactiveService(self.settings).emit_event(
                db,
                TenantScope(tenant_id=str(tenant_id)),
                event_type,
                symbol=symbol,
            )
        except Exception:
            db.rollback()

    def register_entry(
        self,
        db: Session,
        trade: Trade,
        *,
        time_stop_minutes: float | None = None,
        time_stop_bars: int | None = None,
        time_stop_label: str | None = None,
    ) -> PositionManagementState:
        """Open management state and save its exit policy.

        A setup time stop (for example the mean-reversion 20-bar stop) is saved
        in the same policy copy, so it stays with the position after settings
        change and is enforced by ``plan()``.
        """
        existing = db.scalar(
            select(PositionManagementState).where(
                PositionManagementState.entry_trade_id == trade.id,
                PositionManagementState.tenant_id == trade.tenant_id,
            )
        )
        if existing is not None:
            return existing
        entry = float(trade.fill_price or trade.price)
        side = str(getattr(trade, "side", "BUY") or "BUY").upper()
        if side == "SELL":
            stop = float(trade.entry_stop_loss or (entry * 1.02))
            if stop <= entry:
                raise ValueError("Short position management requires an initial stop above entry.")
        else:
            stop = float(trade.entry_stop_loss or (entry * 0.98))
            if stop >= entry:
                raise ValueError("Long position management requires an initial stop below entry.")
        policy: dict[str, Any] = dict(self.exit_policy())
        if time_stop_minutes is not None:
            if time_stop_minutes <= 0:
                raise ValueError("time_stop_minutes must be greater than zero.")
            policy["time_stop_minutes"] = float(time_stop_minutes)
            if time_stop_bars is not None:
                policy["time_stop_bars"] = int(time_stop_bars)
            if time_stop_label:
                policy["time_stop_label"] = str(time_stop_label)
        state = PositionManagementState(
            tenant_id=trade.tenant_id,
            entry_trade_id=trade.id,
            execution_symbol=str(trade.execution_symbol or trade.symbol),
            stage="PENDING_ENTRY" if trade.status == "QUEUED" else "OPEN",
            entry_price=entry,
            initial_stop=stop,
            current_stop=stop,
            take_profit=trade.entry_take_profit,
            initial_quantity=float(trade.quantity),
            remaining_quantity=float(trade.quantity),
            highest_price=entry,
            lowest_price=entry,
            policy_json=json.dumps(policy),
            version=1,
            opened_at=trade.created_at or datetime.now(UTC),
        )
        db.add(state)
        db.commit()
        db.refresh(state)
        if state.stage == "OPEN":
            self._emit_proactive(db, trade.tenant_id, "position_opened", symbol=state.execution_symbol)
        return state

    def observe(self, db: Session, state: PositionManagementState, price: float, tenant_id: str) -> PositionManagementState:
        """Record an observed price against the stop and the target.

        The first observation of each level is kept. The outcome label then knows
        which level came first, even when the exit fill is at the other one. This
        is a price observation, not a bar path: a spike between two cycles is not
        seen here.
        """
        if state.tenant_id != tenant_id or state.stage in {"CLOSED", "ENTRY_FAILED"}:
            return state
        now = datetime.now(UTC)
        changed = False
        if price > state.highest_price:
            state.highest_price = price
            changed = True
        if state.lowest_price is None or price < state.lowest_price:
            state.lowest_price = price
            changed = True
        is_short = state.initial_stop > state.entry_price
        target_new = False
        stop_new = False
        near_stop = False
        if state.take_profit is not None and state.target_reached_at is None:
            if (is_short and price <= state.take_profit) or (not is_short and price >= state.take_profit):
                state.target_reached_at = now
                target_new = True
                changed = True
        if state.stop_reached_at is None:
            if (is_short and price >= state.current_stop) or (not is_short and price <= state.current_stop):
                state.stop_reached_at = now
                stop_new = True
                changed = True
            elif abs(price - state.current_stop) <= abs(state.entry_price - state.initial_stop) * 0.1:
                near_stop = True
        if changed:
            state.updated_at = now
            db.add(state)
            db.commit()
            db.refresh(state)
            if stop_new:
                self._emit_proactive(db, tenant_id, "stopped_out", symbol=state.execution_symbol)
            elif target_new:
                self._emit_proactive(db, tenant_id, "target_hit", symbol=state.execution_symbol)
            elif near_stop:
                self._emit_proactive(db, tenant_id, "near_stop", symbol=state.execution_symbol)
        elif near_stop:
            self._emit_proactive(db, tenant_id, "near_stop", symbol=state.execution_symbol)
        return state

    def activate(self, db: Session, entry_trade_id: int, tenant_id: str) -> None:
        state = db.scalar(
            select(PositionManagementState).where(
                PositionManagementState.entry_trade_id == entry_trade_id,
                PositionManagementState.tenant_id == tenant_id,
            )
        )
        if state is not None and state.stage == "PENDING_ENTRY":
            state.stage = "OPEN"
            state.version += 1
            state.updated_at = datetime.now(UTC)
            db.commit()

    def plan(
        self,
        state: PositionManagementState,
        current_price: float,
        now: datetime | None = None,
        atr: float | None = None,
        trend_broken: bool = False,
        signal_flipped: bool = False,
    ) -> ManagementAction:
        if state.stage in {"CLOSED", "EXIT_PENDING", "ENTRY_FAILED", "PENDING_ENTRY"}:
            return ManagementAction("NONE", state.id, state.version, reason=f"State is {state.stage}.")
        timestamp = now or datetime.now(UTC)
        opened_at = state.opened_at if state.opened_at.tzinfo else state.opened_at.replace(tzinfo=UTC)
        policy = json.loads(state.policy_json)
        is_short = state.initial_stop > state.entry_price
        if is_short:
            risk = state.initial_stop - state.entry_price
            stop_hit = current_price >= state.current_stop
            target_hit = state.take_profit is not None and current_price <= state.take_profit
        else:
            risk = state.entry_price - state.initial_stop
            stop_hit = current_price <= state.current_stop
            target_hit = state.take_profit is not None and current_price >= state.take_profit
        if stop_hit:
            return ManagementAction("EXIT_ALL", state.id, state.version, exit_quantity=state.remaining_quantity, reason="Stop invalidation.")
        if risk <= 0:
            return ManagementAction("EXIT_ALL", state.id, state.version, exit_quantity=state.remaining_quantity, reason="Invalid risk geometry.")
        if not bool(policy.get("use_auto_exit_plan", True)):
            return ManagementAction("NONE", state.id, state.version, reason="Auto exit plan is off.")
        if timestamp - opened_at >= timedelta(minutes=int(policy["maximum_holding_minutes"])):
            return ManagementAction("EXIT_ALL", state.id, state.version, exit_quantity=state.remaining_quantity, reason="Maximum holding time reached.")
        setup_time_stop = policy.get("time_stop_minutes")
        if setup_time_stop is not None and timestamp - opened_at >= timedelta(
            minutes=float(setup_time_stop)
        ):
            label = str(policy.get("time_stop_label") or "Setup")
            bars = policy.get("time_stop_bars")
            detail = f" ({int(bars)} bars)" if bars else ""
            return ManagementAction(
                "EXIT_ALL",
                state.id,
                state.version,
                exit_quantity=state.remaining_quantity,
                reason=f"{label} time stop reached{detail}.",
            )
        if is_short:
            r_multiple = (state.entry_price - current_price) / risk
        else:
            r_multiple = (current_price - state.entry_price) / risk
        # Trend-break exit: close when the signal timeframe closes against the position.
        trend_break_enabled = bool(getattr(self.settings, "trend_break_exit_enabled", False))
        if trend_break_enabled and trend_broken:
            return ManagementAction("EXIT_ALL", state.id, state.version, exit_quantity=state.remaining_quantity, reason="Trend break exit.")
        # Signal-engine flip exit (Phase 3): exit when the model flips direction.
        if signal_flipped and r_multiple > 0:
            if bool(getattr(self.settings, "signal_engine_shadow_mode", False)):
                import logging

                logging.getLogger("signal_engine.shadow").info(
                    "Shadow flip-exit would close state %s (r=%.2f).", state.id, r_multiple
                )
                return ManagementAction(
                    "NONE", state.id, state.version, reason="Shadow: signal engine flipped (not exited)."
                )
            return ManagementAction("EXIT_ALL", state.id, state.version, exit_quantity=state.remaining_quantity, reason="Signal engine flipped.")
        partial_target_r = float(policy["partial_target_r"])
        break_even_r = float(policy["break_even_r"])
        trailing_distance_r = float(policy["trailing_distance_r"])
        trailing_mode = str(getattr(self.settings, "trailing_mode", "r") or "r").lower()
        if trailing_mode == "atr" and atr is not None and atr > 0:
            trail_distance = atr * trailing_distance_r
        else:
            trail_distance = risk * trailing_distance_r
        if r_multiple >= partial_target_r and state.stage != "PARTIAL_PROFIT":
            if is_short:
                trailing = min(state.current_stop, current_price + trail_distance)
            else:
                trailing = max(state.current_stop, current_price - trail_distance)
            return ManagementAction(
                "PARTIAL_AND_AMEND",
                state.id,
                state.version,
                new_stop=trailing,
                exit_quantity=state.remaining_quantity * float(policy["partial_fraction"]),
                reason=f"{partial_target_r:g}-R partial profit and structure-preserving trail.",
            )
        break_even_condition = (state.current_stop > state.entry_price) if is_short else (state.current_stop < state.entry_price)
        if r_multiple >= break_even_r and break_even_condition:
            return ManagementAction(
                "AMEND_STOP",
                state.id,
                state.version,
                new_stop=state.entry_price,
                reason=f"{break_even_r:g}-R break-even protection.",
            )
        if state.stage == "PARTIAL_PROFIT":
            if is_short:
                trailing = min(state.current_stop, current_price + trail_distance)
                improved = trailing < state.current_stop
            else:
                trailing = max(state.current_stop, current_price - trail_distance)
                improved = trailing > state.current_stop
            if improved:
                return ManagementAction(
                    "AMEND_STOP",
                    state.id,
                    state.version,
                    new_stop=trailing,
                    reason="Structure-preserving trail.",
                )
        return ManagementAction("NONE", state.id, state.version, reason="No management transition required.")

    def apply(
        self,
        db: Session,
        action: ManagementAction,
        observed_price: float,
        tenant_id: str,
    ) -> PositionManagementState:
        state = db.get(PositionManagementState, action.state_id)
        if state is None or state.tenant_id != tenant_id:
            raise ValueError("Position management state no longer exists.")
        if state.version != action.expected_version:
            raise ValueError("Position management state changed; discard stale broker action.")
        state.highest_price = max(state.highest_price, observed_price)
        if state.lowest_price is None or observed_price < state.lowest_price:
            state.lowest_price = observed_price
        is_short = state.initial_stop > state.entry_price
        if action.action == "AMEND_STOP" and action.new_stop is not None:
            if is_short:
                state.current_stop = min(state.current_stop, action.new_stop)
                if state.current_stop >= state.entry_price:
                    state.stage = "BREAK_EVEN"
            else:
                state.current_stop = max(state.current_stop, action.new_stop)
                if state.current_stop <= state.entry_price:
                    state.stage = "BREAK_EVEN"
        elif action.action == "PARTIAL_AND_AMEND":
            state.remaining_quantity = max(0.0, state.remaining_quantity - action.exit_quantity)
            if action.new_stop is not None:
                if is_short:
                    state.current_stop = min(state.current_stop, action.new_stop)
                else:
                    state.current_stop = max(state.current_stop, action.new_stop)
            state.stage = "PARTIAL_PROFIT"
        elif action.action == "EXIT_ALL":
            state.stage = "EXIT_PENDING"
        state.version += 1
        state.updated_at = datetime.now(UTC)
        db.commit()
        db.refresh(state)
        if action.action == "PARTIAL_AND_AMEND":
            self._emit_proactive(db, tenant_id, "partial_target", symbol=state.execution_symbol)
        elif action.action == "EXIT_ALL" and str(action.reason or "").lower().startswith("stop invalidation"):
            self._emit_proactive(db, tenant_id, "stopped_out", symbol=state.execution_symbol)
        return state

    def close_symbol(self, db: Session, execution_symbol: str, tenant_id: str) -> None:
        query = select(PositionManagementState).where(
            PositionManagementState.execution_symbol == execution_symbol,
            PositionManagementState.stage.not_in(["CLOSED", "ENTRY_FAILED"]),
            PositionManagementState.tenant_id == tenant_id,
        )
        states = db.scalars(query).all()
        now = datetime.now(UTC)
        for state in states:
            state.stage = "CLOSED"
            state.remaining_quantity = 0.0
            state.closed_at = now
            state.updated_at = now
            state.version += 1
            db.add(state)
        if states:
            db.commit()
