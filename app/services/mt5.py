from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.config import Settings
from app.services.binance import SymbolRules

logger = logging.getLogger("beacon.mt5")

try:
    import MetaTrader5 as mt5
except ImportError:  # pragma: no cover
    mt5 = None


# One MT5 session per process at a time. The MT5 Python API keeps its
# connection state in the process, so a second initialize/shutdown pair while
# a read is running can break that read. The chart endpoint, the intelligence
# pass and any other reader in the web process share this lock.
_MT5_OPERATION_LOCK = threading.Lock()

# A session held longer than this is reported as stuck. A hung terminal keeps
# its thread, so later reads fail fast with Mt5SessionBusyError instead of
# waiting for ever. Only a process restart clears a truly hung call.
MT5_SESSION_STUCK_SECONDS = 60.0

_session_started_at: float | None = None
_session_thread: str | None = None


class Mt5SessionBusyError(RuntimeError):
    """Another MT5 call in this process held the session too long."""


def mt5_session_state() -> dict[str, Any]:
    """Describe the shared MT5 session for logs and health checks."""
    started = _session_started_at
    age = None if started is None else round(time.monotonic() - started, 3)
    return {
        "busy": _MT5_OPERATION_LOCK.locked(),
        "age_seconds": age,
        "thread": _session_thread,
        "stuck": bool(age is not None and age > MT5_SESSION_STUCK_SECONDS),
    }


def reset_mt5_session_state() -> None:
    """Clear the session marker. Used by tests and by a recovery path."""
    global _session_started_at, _session_thread
    _session_started_at = None
    _session_thread = None

MT5_TIMEFRAME_MAP = {
    "1m": "TIMEFRAME_M1",
    "5m": "TIMEFRAME_M5",
    "15m": "TIMEFRAME_M15",
    "30m": "TIMEFRAME_M30",
    "1h": "TIMEFRAME_H1",
    "4h": "TIMEFRAME_H4",
    "1d": "TIMEFRAME_D1",
}


class Mt5TradingClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def operation_timeout_seconds(self) -> float:
        return max(1.0, float(getattr(self.settings, "mt5_operation_timeout_seconds", 5.0) or 5.0))

    @property
    def operation_max_retries(self) -> int:
        return max(0, int(getattr(self.settings, "mt5_operation_max_retries", 0) or 0))

    @property
    def operation_retry_backoff_seconds(self) -> float:
        return max(0.0, float(getattr(self.settings, "mt5_operation_retry_backoff_seconds", 0.0) or 0.0))

    def _build_order_comment(self, client_order_id: str | None = None) -> str:
        # Keep the MT5 comment minimal for compatibility across broker bridges.
        return "v2"

    def _ensure_library(self) -> Any:
        if mt5 is None:
            raise RuntimeError("MetaTrader5 Python package is not installed.")
        return mt5

    def _connect(self) -> Any:
        mt5_lib = self._ensure_library()
        initialized = mt5_lib.initialize(
            path=self.settings.mt5_terminal_path,
            login=self.settings.mt5_login or None,
            password=self.settings.mt5_password,
            server=self.settings.mt5_server or None,
        )
        if not initialized:
            code, message = mt5_lib.last_error()
            raise RuntimeError(f"MT5 initialize failed ({code}): {message}")
        return mt5_lib

    def _shutdown(self, mt5_lib: Any) -> None:
        mt5_lib.shutdown()

    @property
    def session_lock_timeout_seconds(self) -> float:
        """How long a read waits for the shared session before it fails.

        Zero or less means auto: half the operation timeout, between 0.5 and
        30 seconds. The wait therefore ends before the caller's own timeout,
        so the caller sees a clear busy error and not a vague timeout. A hung
        terminal costs one bounded wait, not a permanent block of every later
        read.
        """
        configured = float(getattr(self.settings, "mt5_session_lock_timeout_seconds", 0.0) or 0.0)
        if configured > 0:
            return configured
        return min(30.0, max(0.5, 0.5 * self.operation_timeout_seconds))

    def _execute_with_connection(self, operation: Any) -> Any:
        global _session_started_at, _session_thread
        wait_seconds = self.session_lock_timeout_seconds
        if not _MT5_OPERATION_LOCK.acquire(timeout=wait_seconds):
            state = mt5_session_state()
            held = state["age_seconds"]
            detail = f"held {held:.1f}s" if held is not None else "held for an unknown time"
            logger.warning(
                "mt5_session_busy wait_seconds=%.1f held_seconds=%s thread=%s stuck=%s",
                wait_seconds,
                held,
                state["thread"],
                state["stuck"],
            )
            raise Mt5SessionBusyError(
                f"MT5 session busy for more than {wait_seconds:.1f}s ({detail}). "
                "The previous MT5 call is stuck; restart the web process if it does not clear."
            )
        _session_started_at = time.monotonic()
        _session_thread = threading.current_thread().name
        try:
            mt5_lib = self._connect()
            try:
                return operation(mt5_lib)
            finally:
                self._shutdown(mt5_lib)
        finally:
            _session_started_at = None
            _session_thread = None
            _MT5_OPERATION_LOCK.release()

    async def _run_operation(self, label: str, operation: Any) -> Any:
        attempts = self.operation_max_retries + 1
        backoff = self.operation_retry_backoff_seconds

        for attempt in range(1, attempts + 1):
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(self._execute_with_connection, operation),
                    timeout=self.operation_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                if attempt >= attempts:
                    timeout = self.operation_timeout_seconds
                    raise RuntimeError(
                        f"MT5 {label} timed out after {timeout:.1f}s. Check terminal connectivity, login, and broker server."
                    ) from exc
                if backoff > 0:
                    await asyncio.sleep(backoff * attempt)
            except Mt5SessionBusyError:
                # A stuck session is not retried: every retry would just wait
                # the same bounded time again.
                raise
            except RuntimeError as exc:
                if attempt >= attempts or not self._is_transient_mt5_error(exc):
                    raise
                if backoff > 0:
                    await asyncio.sleep(backoff * attempt)

        raise RuntimeError(f"MT5 {label} failed after retries.")

    def _is_transient_mt5_error(self, exc: RuntimeError) -> bool:
        text = str(exc).lower()
        transient_markers = (
            "timed out",
            "timeout",
            "no connection",
            "network",
            "initialize failed",
            "trade context busy",
            "temporar",
            "connection",
        )
        return any(marker in text for marker in transient_markers)

    def _select_klines_symbol(self, mt5_lib: Any, symbol: str) -> str:
        """Select the broker name for a requested pair.

        Brokers often add a suffix to public names, for example BTCUSDTz for
        BTCUSDT. Use the exact name when it works; otherwise use the shortest
        available name that starts with the requested pair and has a short
        suffix. This only changes the market data read, not execution.
        """
        if mt5_lib.symbol_select(symbol, True):
            return symbol
        code, message = mt5_lib.last_error()
        target = symbol.strip().upper()
        names = [
            str(item.name).strip()
            for item in (mt5_lib.symbols_get() or [])
            if getattr(item, "name", None)
        ]
        matches = [
            name
            for name in names
            if name.upper().startswith(target) and 0 < len(name) - len(target) <= 3
        ]
        matches.sort(key=lambda name: (len(name), name))
        for name in matches:
            if mt5_lib.symbol_select(name, True):
                return name
        raise RuntimeError(f"MT5 symbol selection failed for {symbol} ({code}): {message}")

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[Any]]:
        def operation(mt5_lib: Any) -> list[list[Any]]:
            resolved_symbol = self._select_klines_symbol(mt5_lib, symbol)
            timeframe_name = MT5_TIMEFRAME_MAP.get(interval)
            if timeframe_name is None:
                supported = ", ".join(sorted(MT5_TIMEFRAME_MAP))
                raise ValueError(f"Unsupported MT5 interval '{interval}'. Supported values: {supported}.")
            timeframe = getattr(mt5_lib, timeframe_name)
            rates = mt5_lib.copy_rates_from_pos(resolved_symbol, timeframe, 0, limit)
            if rates is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 rates request failed ({code}): {message}")
            return [[row["time"], row["open"], row["high"], row["low"], row["close"], row["tick_volume"]] for row in rates]
        return await self._run_operation("rates request", operation)

    async def get_exchange_info(self, symbol: str) -> SymbolRules:
        def operation(mt5_lib: Any) -> SymbolRules:
            selected = mt5_lib.symbol_select(symbol, True)
            if not selected:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol selection failed for {symbol} ({code}): {message}")
            info = mt5_lib.symbol_info(symbol)
            if info is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol info failed ({code}): {message}")
            volume_step = Decimal(str(info.volume_step or 0.01))
            volume_min = Decimal(str(info.volume_min or volume_step))
            contract_size = Decimal(str(info.trade_contract_size or 1))
            return SymbolRules(
                symbol=symbol,
                base_asset=symbol,
                quote_asset="USD",
                step_size=volume_step,
                min_qty=volume_min,
                min_notional=contract_size * volume_min,
            )
        return await self._run_operation("exchange info lookup", operation)

    async def get_symbol_specifications(self, symbol: str) -> dict[str, float | int | str]:
        def operation(mt5_lib: Any) -> dict[str, float | int | str]:
            selected = mt5_lib.symbol_select(symbol, True)
            if not selected:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol selection failed for {symbol} ({code}): {message}")
            info = mt5_lib.symbol_info(symbol)
            if info is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol info failed for {symbol} ({code}): {message}")

            return {
                "symbol": symbol,
                "point": float(getattr(info, "point", 0.0) or 0.0),
                "digits": int(getattr(info, "digits", 0) or 0),
                "volume_min": float(getattr(info, "volume_min", 0.0) or 0.0),
                "volume_max": float(getattr(info, "volume_max", 0.0) or 0.0),
                "volume_step": float(getattr(info, "volume_step", 0.0) or 0.0),
                "trade_contract_size": float(getattr(info, "trade_contract_size", 0.0) or 0.0),
                "trade_tick_size": float(getattr(info, "trade_tick_size", 0.0) or 0.0),
                "trade_tick_value": float(getattr(info, "trade_tick_value", 0.0) or 0.0),
                "trade_tick_value_profit": float(getattr(info, "trade_tick_value_profit", 0.0) or 0.0),
                "trade_tick_value_loss": float(getattr(info, "trade_tick_value_loss", 0.0) or 0.0),
                "currency_profit": str(getattr(info, "currency_profit", "") or ""),
            }
        return await self._run_operation("symbol specification lookup", operation)

    async def get_terminal_info(self) -> dict[str, Any]:
        """Return terminal state. ``trade_allowed`` is the AutoTrading button."""

        def operation(mt5_lib: Any) -> dict[str, Any]:
            info = mt5_lib.terminal_info()
            if info is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 terminal info failed ({code}): {message}")
            return info._asdict()

        return await self._run_operation("terminal info lookup", operation)

    async def get_account_info(self) -> dict[str, Any]:
        def operation(mt5_lib: Any) -> dict[str, Any]:
            info = mt5_lib.account_info()
            if info is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 account info failed ({code}): {message}")
            return info._asdict()
        return await self._run_operation("account info lookup", operation)

    async def get_symbols(self) -> list[str]:
        def operation(mt5_lib: Any) -> list[str]:
            symbols = mt5_lib.symbols_get()
            if symbols is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol list failed ({code}): {message}")
            names = {
                str(item.name).strip()
                for item in symbols
                if getattr(item, "name", None)
                and (getattr(item, "visible", False) or getattr(item, "select", False))
            }
            if not names:
                names = {str(item.name).strip() for item in symbols if getattr(item, "name", None)}
            return sorted(names)

        return await self._run_operation("broker symbol lookup", operation)

    async def get_open_position_volume(self, symbol: str) -> float:
        def operation(mt5_lib: Any) -> float:
            mt5_lib.symbol_select(symbol, True)
            positions = mt5_lib.positions_get(symbol=symbol)
            if positions is None:
                return 0.0
            buy_type = int(getattr(mt5_lib, "POSITION_TYPE_BUY", 0))
            return float(
                sum(
                    float(position.volume) if int(getattr(position, "type", buy_type)) == buy_type else -float(position.volume)
                    for position in positions
                )
            )
        return await self._run_operation("open position lookup", operation)

    async def get_open_positions(self, symbol: str) -> list[dict[str, Any]]:
        def operation(mt5_lib: Any) -> list[dict[str, Any]]:
            mt5_lib.symbol_select(symbol, True)
            positions = mt5_lib.positions_get(symbol=symbol)
            if positions is None:
                return []
            buy_type = int(getattr(mt5_lib, "POSITION_TYPE_BUY", 0))
            payload: list[dict[str, Any]] = []
            for position in positions:
                item = position._asdict()
                item["direction"] = "BUY" if int(item.get("type", buy_type)) == buy_type else "SELL"
                payload.append(item)
            return payload
        return await self._run_operation("open positions lookup", operation)

    async def get_active_positions_count(self) -> int:
        def operation(mt5_lib: Any) -> int:
            positions = mt5_lib.positions_get()
            if positions is None:
                return 0
            return int(len(positions))
        return await self._run_operation("active position count lookup", operation)

    async def get_open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        def operation(mt5_lib: Any) -> list[dict[str, Any]]:
            if symbol:
                mt5_lib.symbol_select(symbol, True)
                orders = mt5_lib.orders_get(symbol=symbol)
            else:
                orders = mt5_lib.orders_get()
            if orders is None:
                return []
            return [order._asdict() for order in orders]
        return await self._run_operation("open orders lookup", operation)

    async def get_recent_deals(self, lookback_hours: int = 24) -> list[dict[str, Any]]:
        def operation(mt5_lib: Any) -> list[dict[str, Any]]:
            to_time = datetime.now(UTC)
            from_time = to_time - timedelta(hours=max(1, lookback_hours))
            deals = mt5_lib.history_deals_get(from_time, to_time)
            if deals is None:
                return []
            return [deal._asdict() for deal in deals]
        return await self._run_operation("deal history lookup", operation)

    async def get_symbol_market_state(self, symbol: str) -> dict[str, float]:
        def operation(mt5_lib: Any) -> dict[str, float]:
            mt5_lib.symbol_select(symbol, True)
            info = mt5_lib.symbol_info(symbol)
            tick = mt5_lib.symbol_info_tick(symbol)
            if info is None or tick is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 market state failed ({code}): {message}")

            bid = float(getattr(tick, "bid", 0.0) or 0.0)
            ask = float(getattr(tick, "ask", 0.0) or 0.0)
            point = float(getattr(info, "point", 0.00001) or 0.00001)
            digits = int(getattr(info, "digits", 5) or 5)
            spread_points = max(0.0, (ask - bid) / max(point, 1e-12))
            pip_factor = 10.0 if digits in {3, 5} else 1.0
            spread_pips = spread_points / pip_factor

            return {
                "bid": bid,
                "ask": ask,
                "point": point,
                "digits": float(digits),
                "spread_points": spread_points,
                "spread_pips": spread_pips,
            }
        return await self._run_operation("market state lookup", operation)

    async def check_auto_execution_ready(self, symbol: str) -> dict[str, Any]:
        def operation(mt5_lib: Any) -> dict[str, Any]:
            selected = mt5_lib.symbol_select(symbol, True)
            if not selected:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol selection failed ({code}): {message}")

            account = mt5_lib.account_info()
            if account is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 account info failed ({code}): {message}")

            symbol_info = mt5_lib.symbol_info(symbol)
            tick = mt5_lib.symbol_info_tick(symbol)
            if symbol_info is None or tick is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 symbol readiness failed ({code}): {message}")

            volume = float(getattr(symbol_info, "volume_min", 0.01) or 0.01)
            price = float(getattr(tick, "ask", 0.0) or 0.0)
            if price <= 0:
                raise RuntimeError("MT5 symbol tick has no valid ask price.")

            request = {
                "action": mt5_lib.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": volume,
                "type": mt5_lib.ORDER_TYPE_BUY,
                "price": price,
                "deviation": self.settings.mt5_deviation,
                "magic": self.settings.mt5_magic,
                "type_time": mt5_lib.ORDER_TIME_GTC,
                "type_filling": mt5_lib.ORDER_FILLING_IOC,
                "comment": "readiness-check",
            }

            if not hasattr(mt5_lib, "order_check"):
                return {
                    "ready": True,
                    "symbol": symbol,
                    "reason": "order_check_unavailable",
                }

            check_result = mt5_lib.order_check(request)
            if check_result is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 order_check failed ({code}): {message}")

            check_dict = check_result._asdict()
            retcode = int(check_dict.get("retcode") or 0)
            success_codes = {
                0,
                int(getattr(mt5_lib, "TRADE_RETCODE_DONE", 10009)),
                int(getattr(mt5_lib, "TRADE_RETCODE_PLACED", 10008)),
                int(getattr(mt5_lib, "TRADE_RETCODE_DONE_PARTIAL", 10010)),
            }
            return {
                "ready": retcode in success_codes,
                "symbol": symbol,
                "retcode": retcode,
                "comment": check_dict.get("comment", ""),
            }
        return await self._run_operation("readiness check", operation)

    async def place_market_buy(
        self,
        symbol: str,
        volume: Decimal,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._place_market_order(
            symbol=symbol,
            volume=volume,
            order_type="BUY",
            stop_loss=stop_loss,
            take_profit=take_profit,
            client_order_id=client_order_id,
        )

    async def place_market_sell(
        self,
        symbol: str,
        volume: Decimal,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._place_market_order(
            symbol=symbol,
            volume=volume,
            order_type="SELL",
            stop_loss=stop_loss,
            take_profit=take_profit,
            client_order_id=client_order_id,
        )

    async def close_position(
        self,
        symbol: str,
        volume: Decimal,
        position_ticket: int,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        if int(position_ticket) <= 0:
            raise ValueError("A valid MT5 position ticket is required to close a position.")
        return await self._place_market_order(
            symbol=symbol,
            volume=volume,
            order_type="SELL",
            client_order_id=client_order_id,
            position_ticket=int(position_ticket),
        )

    async def modify_position_protection(
        self,
        symbol: str,
        position_ticket: int,
        stop_loss: float,
        take_profit: float | None = None,
    ) -> dict[str, Any]:
        if int(position_ticket) <= 0:
            raise ValueError("A valid MT5 position ticket is required to amend protection.")
        if stop_loss <= 0:
            raise ValueError("A positive stop loss is required to amend protection.")

        def operation(mt5_lib: Any) -> dict[str, Any]:
            request = {
                "action": mt5_lib.TRADE_ACTION_SLTP,
                "symbol": symbol,
                "position": int(position_ticket),
                "sl": float(stop_loss),
                "magic": self.settings.mt5_magic,
            }
            if take_profit is not None:
                request["tp"] = float(take_profit)
            result = mt5_lib.order_send(request)
            if result is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 protection amendment failed ({code}): {message}")
            payload = result._asdict()
            success = {
                int(getattr(mt5_lib, "TRADE_RETCODE_DONE", 10009)),
                int(getattr(mt5_lib, "TRADE_RETCODE_NO_CHANGES", 10025)),
            }
            if int(payload.get("retcode") or 0) not in success:
                raise RuntimeError(f"MT5 protection amendment rejected: {payload.get('comment', 'unknown error')}")
            return payload

        return await self._run_operation("position protection amendment", operation)

    async def _place_market_order(
        self,
        symbol: str,
        volume: Decimal,
        order_type: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str | None = None,
        position_ticket: int | None = None,
    ) -> dict[str, Any]:
        def operation(mt5_lib: Any) -> dict[str, Any]:
            mt5_lib.symbol_select(symbol, True)
            tick = mt5_lib.symbol_info_tick(symbol)
            if tick is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 tick request failed ({code}): {message}")

            type_map = {
                "BUY": mt5_lib.ORDER_TYPE_BUY,
                "SELL": mt5_lib.ORDER_TYPE_SELL,
            }
            price = tick.ask if order_type == "BUY" else tick.bid
            request = {
                "action": mt5_lib.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": float(volume),
                "type": type_map[order_type],
                "price": price,
                "deviation": self.settings.mt5_deviation,
                "magic": self.settings.mt5_magic,
                "comment": self._build_order_comment(client_order_id),
                "type_time": mt5_lib.ORDER_TIME_GTC,
                "type_filling": mt5_lib.ORDER_FILLING_IOC,
            }
            if position_ticket is not None:
                request["position"] = int(position_ticket)
            if stop_loss is not None:
                request["sl"] = float(stop_loss)
            if take_profit is not None:
                request["tp"] = float(take_profit)
            result = mt5_lib.order_send(request)
            if result is None:
                code, message = mt5_lib.last_error()
                raise RuntimeError(f"MT5 order_send failed ({code}): {message}")
            result_dict = result._asdict()
            if result_dict.get("retcode") != mt5_lib.TRADE_RETCODE_DONE:
                raise RuntimeError(f"MT5 order rejected: {result_dict.get('comment', 'unknown error')}")
            return result_dict
        return await self._run_operation(f"{order_type.lower()} order", operation)
