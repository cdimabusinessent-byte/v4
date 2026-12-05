from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class TradingStyleProfile:
    name: str
    timeframes: tuple[str, ...]
    anchor_timeframe: str
    alignment_timeframes: tuple[str, str]
    entry_confirmation_timeframe: str
    vwap_timeframe: str
    allowed_sessions: list[str]


class StyleAnalyzer:
    """Analyzes trading style profiles and their configurations."""
    
    STYLE_SESSION_MAP: dict[str, list[str]] = {
        "SCALPING": ["London open", "London/New York overlap", "New York open"],
        "DAY TRADING": ["London session", "London/New York overlap", "New York morning"],
        "SWING": ["Daily close review", "London session confirmation"],
    }
    
    STYLE_TIMEFRAME_MAP: dict[str, tuple[str, ...]] = {
        "SCALPING": ("1m", "5m", "15m"),
        "DAY TRADING": ("15m", "1h", "4h"),
        "SWING": ("1h", "4h", "1d"),
    }
    
    STYLE_ANCHOR_TIMEFRAME: dict[str, str] = {
        "SCALPING": "5m",
        "DAY TRADING": "1h",
        "SWING": "4h",
    }
    
    STYLE_ALIGNMENT_TIMEFRAMES: dict[str, tuple[str, str]] = {
        "SCALPING": ("15m", "5m"),
        "DAY TRADING": ("4h", "1h"),
        "SWING": ("1d", "4h"),
    }
    
    STYLE_ENTRY_CONFIRMATION_TIMEFRAME: dict[str, str] = {
        "SCALPING": "1m",
        "DAY TRADING": "15m",
        "SWING": "1h",
    }
    
    STYLE_VWAP_TIMEFRAME: dict[str, str] = {
        "SCALPING": "5m",
        "DAY TRADING": "15m",
        "SWING": "1h",
    }
    
    RISK_MAP: dict[str, float] = {
        "LOW": 0.01,
        "MEDIUM": 0.015,
        "HIGH": 0.02,
    }
    
    def __init__(self, settings: Any):
        self.settings = settings
    
    def get_style_profile(self, trading_style: str) -> TradingStyleProfile:
        """Get the complete trading style profile."""
        style_label = self._normalize_trading_style(trading_style)
        return TradingStyleProfile(
            name=style_label,
            timeframes=self.STYLE_TIMEFRAME_MAP[style_label],
            anchor_timeframe=self.STYLE_ANCHOR_TIMEFRAME[style_label],
            alignment_timeframes=self.STYLE_ALIGNMENT_TIMEFRAMES[style_label],
            entry_confirmation_timeframe=self.STYLE_ENTRY_CONFIRMATION_TIMEFRAME[style_label],
            vwap_timeframe=self.STYLE_VWAP_TIMEFRAME[style_label],
            allowed_sessions=self.STYLE_SESSION_MAP[style_label],
        )
    
    def _normalize_trading_style(self, value: str) -> str:
        candidate = str(value or "DAY TRADING").strip().upper().replace("_", " ")
        return candidate if candidate in self.STYLE_TIMEFRAME_MAP else "DAY TRADING"
    
    def _normalize_risk_tolerance(self, value: str) -> str:
        candidate = str(value or "LOW").strip().upper()
        return candidate if candidate in self.RISK_MAP else "LOW"
    
    def get_risk_pct(self, risk_tolerance: str) -> float:
        """Get risk percentage for risk tolerance."""
        return self.RISK_MAP[self._normalize_risk_tolerance(risk_tolerance)]
    
    def get_allowed_sessions(self, trading_style: str) -> list[str]:
        """Get allowed sessions for trading style."""
        style_label = self._normalize_trading_style(trading_style)
        return self.STYLE_SESSION_MAP.get(style_label, self.STYLE_SESSION_MAP["DAY TRADING"])
    
    def get_timeframe_stack(self, trading_style: str) -> list[str]:
        """Get the timeframe stack for a trading style."""
        style_label = self._normalize_trading_style(trading_style)
        return list(self.STYLE_TIMEFRAME_MAP.get(style_label, self.STYLE_TIMEFRAME_MAP["DAY TRADING"]))
    
    def get_alignment_timeframes(self, trading_style: str) -> tuple[str, str]:
        """Get the alignment timeframes for higher timeframe filter."""
        style_label = self._normalize_trading_style(trading_style)
        return self.STYLE_ALIGNMENT_TIMEFRAMES.get(style_label, self.STYLE_ALIGNMENT_TIMEFRAMES["DAY TRADING"])
    
    def get_entry_confirmation_timeframe(self, trading_style: str) -> str:
        """Get the entry confirmation timeframe."""
        style_label = self._normalize_trading_style(trading_style)
        return self.STYLE_ENTRY_CONFIRMATION_TIMEFRAME.get(style_label, self.STYLE_ENTRY_CONFIRMATION_TIMEFRAME["DAY TRADING"])
    
    def get_vwap_timeframe(self, trading_style: str) -> str:
        """Get the VWAP reference timeframe."""
        style_label = self._normalize_trading_style(trading_style)
        return self.STYLE_VWAP_TIMEFRAME.get(style_label, self.STYLE_VWAP_TIMEFRAME["DAY TRADING"])
    
    def get_anchor_timeframe(self, trading_style: str) -> str:
        """Get the anchor timeframe for trade idea construction."""
        style_label = self._normalize_trading_style(trading_style)
        return self.STYLE_ANCHOR_TIMEFRAME.get(style_label, self.STYLE_ANCHOR_TIMEFRAME["DAY TRADING"])