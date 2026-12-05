"""Execution symbol selection and volume management."""

from __future__ import annotations

from typing import Any

from app.config import Settings

from .snapshots import MarketSnapshot


class SymbolService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._selected_execution_symbols: list[str] = []
        self._symbol_execution_volumes: dict[str, float] = {}
        self._mt5_live_order_enabled_symbols: set[str] = set()

    def get_available_execution_symbols(self) -> list[str]:
        if self.settings.effective_execution_provider == "mt5":
            return list(dict.fromkeys(self.settings.effective_mt5_symbols))
        return [self._get_execution_symbol()]

    def get_selected_execution_symbols(self) -> list[str]:
        available = self.get_available_execution_symbols()
        if self.settings.effective_execution_provider != "mt5":
            self._selected_execution_symbols = list(available)
            return list(available)
        selected = [symbol for symbol in self._selected_execution_symbols if symbol in available]
        if not selected and available:
            selected = [available[0]]
            self._selected_execution_symbols = list(selected)
        return list(selected)

    def set_selected_execution_symbols(self, symbols: list[str]) -> list[str]:
        available = self.get_available_execution_symbols()
        if self.settings.effective_execution_provider != "mt5":
            self._selected_execution_symbols = list(available)
            return list(self._selected_execution_symbols)

        normalized: list[str] = []
        for item in symbols or []:
            value = str(item or "").strip()
            if value and value not in normalized:
                normalized.append(value)

        invalid = [symbol for symbol in normalized if symbol not in available]
        if invalid:
            raise ValueError(f"Unknown execution symbol(s): {', '.join(invalid)}")
        if not normalized:
            raise ValueError("Select at least one execution symbol before running the bot.")

        self._selected_execution_symbols = list(normalized)
        if normalized:
            self.settings.mt5_symbol = normalized[0]
        return list(self._selected_execution_symbols)

    def get_symbol_execution_volumes(self) -> dict[str, float]:
        available = self.get_available_execution_symbols()
        default_volume = float(self.settings.mt5_volume_lots)
        for symbol in available:
            self._symbol_execution_volumes.setdefault(symbol, default_volume)
        return {symbol: float(self._symbol_execution_volumes.get(symbol, default_volume)) for symbol in available}

    def set_symbol_execution_volume(self, symbol: str, volume_lots: float) -> dict[str, float]:
        available = self.get_available_execution_symbols()
        normalized_symbol = str(symbol or "").strip()
        if normalized_symbol not in available:
            raise ValueError(f"Unknown execution symbol '{normalized_symbol}'.")
        normalized_volume = round(float(volume_lots), 2)
        if normalized_volume < 0.01:
            raise ValueError("Volume must be at least 0.01 lots.")
        self._symbol_execution_volumes[normalized_symbol] = normalized_volume
        if normalized_symbol == self.settings.mt5_symbol:
            self.settings.mt5_volume_lots = normalized_volume
        return {"symbol": normalized_symbol, "volume_lots": normalized_volume}

    def get_mt5_live_order_toggle_states(self) -> list[dict[str, Any]]:
        if not self.settings.mt5_live_order_symbol_toggle_enabled:
            return []
        selected = self.settings.effective_mt5_live_order_toggle_symbols
        if not selected:
            return []
        return [{"symbol": symbol, "enabled": symbol in self._mt5_live_order_enabled_symbols} for symbol in selected]

    def set_mt5_live_order_symbol_enabled(self, symbol: str, enabled: bool) -> dict[str, Any]:
        if not self.settings.mt5_live_order_symbol_toggle_enabled:
            raise ValueError("MT5 live-order symbol toggle feature is disabled.")
        selected = set(self.settings.effective_mt5_live_order_toggle_symbols)
        if not selected:
            raise ValueError("No MT5 toggle symbols are configured.")
        if symbol not in selected:
            raise ValueError(f"Symbol {symbol} is not configured for MT5 live-order toggles.")
        if enabled:
            self._mt5_live_order_enabled_symbols.add(symbol)
        else:
            self._mt5_live_order_enabled_symbols.discard(symbol)
        return {"symbol": symbol, "enabled": symbol in self._mt5_live_order_enabled_symbols}

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        if action != "BUY" or not self.settings.mt5_live_order_symbol_toggle_enabled:
            return None
        if execution_symbol not in self._mt5_live_order_enabled_symbols:
            return f"MT5 live-order toggle: {execution_symbol} is not enabled for live orders."
        return None

    def _get_execution_symbol(self) -> str:
        if self.settings.effective_execution_provider == "mt5":
            return self.settings.mt5_symbol
        return self.settings.trading_symbol

    def register_market_data_client(self, provider: str, client: Any) -> None:
        if not hasattr(self, "_market_data_clients"):
            self._market_data_clients = {}
        self._market_data_clients[provider] = client

    def get_strategy_catalog(self) -> list[dict[str, Any]]:
        raise NotImplementedError("Must be implemented by TradingService")

    def apply_strategy_governance(self, active_strategy_names: list[str]) -> None:
        raise NotImplementedError("Must be implemented by TradingService")