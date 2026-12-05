from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


@dataclass(slots=True)
class SessionWindow:
    name: str
    start_hour: int
    end_hour: int


@dataclass(slots=True)
class ActiveSessions:
    sessions: list[str]
    current_hour: int
    overlap_active: bool
    allowed_for_style: list[str]
    style_name: str


class SessionAnalyzer:
    """Analyzes trading sessions and overlap windows."""
    
    SESSION_WINDOWS_UTC: dict[str, tuple[int, int]] = {
        "London open": (7, 10),
        "London session": (7, 16),
        "London/New York overlap": (12, 16),
        "New York open": (13, 16),
        "New York morning": (13, 17),
        "Daily close review": (20, 22),
        "London session confirmation": (8, 11),
    }
    
    STYLE_SESSION_MAP: dict[str, list[str]] = {
        "SCALPING": ["London open", "London/New York overlap", "New York open"],
        "DAY TRADING": ["London session", "London/New York overlap", "New York morning"],
        "SWING": ["Daily close review", "London session confirmation"],
    }
    
    def __init__(self, settings: Any):
        self.settings = settings
    
    def get_active_sessions(self, as_of: datetime | None = None) -> list[str]:
        """Get currently active session names."""
        current = as_of.astimezone(UTC) if as_of else datetime.now(UTC)
        hour = current.hour
        active_sessions: list[str] = []
        for name, (start_hour, end_hour) in self.SESSION_WINDOWS_UTC.items():
            if start_hour <= hour < end_hour:
                active_sessions.append(name)
        return active_sessions
    
    def get_allowed_sessions(self, trading_style: str) -> list[str]:
        """Get allowed sessions for a trading style."""
        style_label = str(trading_style or "DAY TRADING").strip().upper().replace("_", " ")
        return self.STYLE_SESSION_MAP.get(style_label, self.STYLE_SESSION_MAP["DAY TRADING"])
    
    def resolve_session_name(self, active_sessions: list[str], allowed_sessions: list[str]) -> str:
        """Resolve the most appropriate session name."""
        preferred_active = [session for session in active_sessions if session in allowed_sessions]
        for session in preferred_active:
            if "overlap" in session.lower():
                return session
        if preferred_active:
            return preferred_active[0]
        for session in active_sessions:
            if "overlap" in session.lower():
                return session
        if active_sessions:
            return active_sessions[0]
        return "Off session"
    
    def check_session_allowed(
        self,
        trading_style: str,
        as_of: datetime | None = None,
        require_session_filter: bool = False,
        disable_overlap: bool = False,
    ) -> tuple[bool, str, list[str]]:
        """
        Check if trading is allowed based on session filters.
        
        Returns:
            tuple of (session_allowed, session_name, active_sessions)
        """
        active_sessions = self.get_active_sessions(as_of)
        allowed_sessions = self.get_allowed_sessions(trading_style)
        session_name = self.resolve_session_name(active_sessions, allowed_sessions)
        overlap_active = "London/New York overlap" in active_sessions
        
        session_allowed = True
        if require_session_filter:
            session_allowed = any(session in allowed_sessions for session in active_sessions)
        if disable_overlap and overlap_active:
            session_allowed = False
        
        return session_allowed, session_name, active_sessions
    
    def get_overlap_status(self, as_of: datetime | None = None) -> dict[str, Any]:
        """Get detailed overlap status."""
        active_sessions = self.get_active_sessions(as_of)
        overlap_active = "London/New York overlap" in active_sessions
        return {
            "overlap_active": overlap_active,
            "active_sessions": active_sessions,
            "current_hour": (datetime.now(UTC).hour if not as_of else as_of.astimezone(UTC).hour),
        }