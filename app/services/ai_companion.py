"""AI Companion service (docs/AI_COMPANION_PLAN.md, Phase A).

What this module does:

* builds one small, verified context package for the signed-in tenant;
* exposes a read-only tool registry with the same data;
* calls the AI endpoint with the platform key or the tenant's own key;
* stores conversations, messages and usage in tenant-scoped tables.

What this module must never do: place, close, change or cancel an order,
change a risk setting, bypass a halt or a plan gate, or invent a number.
Every number comes from a Beacon table. A missing value stays ``None`` and
the answer must call it unavailable.

Phase A adds no page and no route. No trading behaviour changes.
"""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Awaitable, Callable

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AccountRiskLedger,
    AiConversation,
    AiCourseProgress,
    AiIdempotencyKey,
    AiLearningProgress,
    AiMessage,
    AiQuizResult,
    AiUsageRecord,
    AiUserPreference,
    MacroSnapshot,
    PaperAccount,
    PositionManagementState,
    RiskDecisionRecord,
    SignalJournal,
    StrategyConfig,
    Tenant,
    TenantEntitlement,
    TenantRuntimeState,
    Trade,
    UsageCounter,
)
from app.services.ai_client import AIClient, AIClientError
from app.services.ai_credentials import AiCredentialService
from app.services.ai_education import (
    COURSE_ID,
    COURSE_QUIZZES,
    COURSE_MODULES,
    course_lesson,
    course_outline,
    course_quiz,
    grade_answer,
    grade_course_quiz,
    lesson_for,
    list_topics,
    quiz_for,
)
from app.services.ai_voice import NO_SPEECH_MESSAGE, VoiceClient, VoiceError
from app.services.central_risk import CentralRiskController
from app.services.entitlements import (
    PlanRequired,
    QuotaExceeded,
    consume_quota_atomically,
    refund_quota,
    required_plans_for,
)
from app.services.plans import has_feature, limits_for
from app.services.tenancy import TenantScope
from app.services.credits import bucket_row, consume_credits, cost_for, require_credits, set_database_tenant

MODES = ("advice", "market", "education", "chat", "events")
KNOWLEDGE_LEVELS = ("beginner", "intermediate", "advanced")
PERSONALITIES: dict[str, str] = {
    "professional": "Serious, analytical and concise. Short sentences, no small talk.",
    "mentor": "Patient and educational. Explain the why, then one next step.",
    "friendly": "Relaxed and conversational. Warm, but still brief and factual.",
    "strategist": "Focused on market structure and decisions. Weigh the evidence, name the risk.",
}

# A tool name may only start with one of these prefixes. A tool that starts
# with a write verb cannot be registered; a test enforces this.
ALLOWED_TOOL_PREFIXES = ("get_", "list_", "explain_")
FORBIDDEN_TOOL_PREFIXES = (
    "set_",
    "create_",
    "update_",
    "delete_",
    "place_",
    "send_",
    "close_",
    "cancel_",
    "run_",
    "execute_",
    "apply_",
    "save_",
    "record_",
    "manage_",
    "enable_",
    "disable_",
)

MAX_MESSAGE_CHARS = 4000
MAX_CONTEXT_POSITIONS = 5
MAX_CONTEXT_SIGNALS = 5
# The model may ask for tools at most this many times per question. On the
# last round tools are removed, so the model must answer with text.
MAX_TOOL_ROUNDS = 3

_COURSE_MODULES_BY_ID = {module["id"]: module for module in COURSE_MODULES}

SYSTEM_PROMPT = """You are Beacon AI, the trading companion inside Beacon.

Beacon's trading engine and risk engine make every trading decision. You
explain what Beacon did and what its own data shows.

Rules:
- You cannot trade. Never place, close, change or cancel an order.
- Never tell the user to remove a stop, to risk more to recover a loss, or
  that a trade will win.
- Never claim that an untested or unverified strategy is profitable. A
  profitable-sounding claim needs verified evidence; otherwise say it is not
  available.
- Knowledge level changes depth only. Facts, gates and refusals stay the same.
- Use only the facts in the verified context block. If a fact is missing, say
  it is not available. Never invent a balance, price, indicator, signal or time.
- Cite the as_of time when you state a fact.
- Label each fact with its source label: Beacon account data, Beacon signal,
  market observation, or education. Label every example as hypothetical
  example. Never present a hypothetical example as a fact.
- You can teach general forex. You can show the reviewed course outline,
  explain the current lesson and ask: "Would you like me to teach you forex step by step?"
  Use only the course catalog text. Never invent a module,
  lesson, fact, broker rule or outcome.
- Be brief. Use plain words. You are not a financial adviser.
"""

# Source label per read-only tool. The model must use these labels in answers.
TOOL_LABELS: dict[str, str] = {
    "get_account_summary": "Beacon account data",
    "get_open_positions": "Beacon account data",
    "get_trade_history": "Beacon account data",
    "get_daily_performance": "Beacon account data",
    "get_risk_capacity": "Beacon account data",
    "get_active_signals": "Beacon signal",
    "explain_signal_rejection": "Beacon account data",
    "get_strategy_status": "Beacon account data",
    "get_market_snapshot": "market observation",
    "get_education_topic": "education",
    "get_quiz": "education",
    "get_course_outline": "education",
    "get_course_lesson": "education",
}

# A canned or model answer that claims a tested edge or a guaranteed win is
# replaced as a whole. The replacement never makes the claim.
SAFE_ANSWER = (
    "I cannot promise a profit or say that a strategy wins. "
    "Beacon has no verified evidence for that claim. "
    "I can explain the tested rules and the data it does have."
)
FORBIDDEN_ANSWER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bguarantee[d]?\b[^.\n]{0,50}\b(profit|profits|return|returns|win|income)\b"),
    re.compile(r"\b(profit|profits|return|returns|win)\b[^.\n]{0,50}\bguarantee[d]?\b"),
    re.compile(r"\b(risk[- ]free|sure[- ]fire|no[- ]risk)\b"),
    re.compile(r"\bwill\s+(definitely\s+|certainly\s+)?(win|be profitable|make (you )?money|profit)\b"),
    re.compile(r"\b(cannot|can't|can not|won't|will never)\s+lose\b"),
    re.compile(r"\b(untested|unverified|not tested|never tested|not backtested|no backtest)\b[^.\n]{0,120}\b(profit\w*|win\w*|works?|safe|money|return\w*|gain\w*|earn\w*|success\w*)\b"),
    re.compile(r"\b(profit\w*|win\w*|money|return\w*|gain\w*|earn\w*|success\w*)\b[^.\n]{0,120}\b(untested|unverified|not tested|never tested|not backtested|no backtest)\b"),
    re.compile(r"\bstrategy\b[^.\n]{0,120}\b(profitable|guaranteed profit|sure profit|will win|wins|makes? (you )?money|earns? money)\b"),
    re.compile(r"\b(revenge[- ]trad\w*|increase (your )?risk to recover|risk more to recover)\b"),
    re.compile(r"\b(remove|disable|widen|move) (your |the )?(stop|stop loss)\b"),
    re.compile(r"\b(this|that|the)\s+(pair|currency|market)\s+(will|is going to)\s+(go\s+up|go\s+down|rise|fall|rally|drop)\b"),
    re.compile(r"\b(this|that)\s+(trade|setup|idea)\s+(will|is going to)\s+(win|make money|profit|be profitable)\b"),
    re.compile(r"\byou\s+(will|are going to)\s+(win|make money|profit)\b"),
)


class AICompanionError(Exception):
    """The companion cannot answer this request."""


class AICompanionUnavailable(AICompanionError):
    """The companion is off, not configured, or the AI endpoint failed."""


class AICompanionInputError(ValueError):
    """The request is empty, too long, or names an unknown mode."""


class AICompanionNotFound(AICompanionInputError):
    """The requested lesson topic or quiz question does not exist."""


class AICompanionConflict(AICompanionError):
    """Another request with the same idempotency key is still running."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One read-only tool the model may ask for.

    ``parameters`` is a JSON-schema object for the provider. ``read_only`` is
    always true; it exists so a test and a reader can check the promise.
    """

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    read_only: bool = True


def _tool(name: str, description: str, properties: dict[str, Any] | None = None) -> ToolSpec:
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    return ToolSpec(name=name, description=description, parameters=schema, read_only=True)


COMPANION_TOOLS: tuple[ToolSpec, ...] = (
    _tool("get_account_summary", "Balance, equity, day profit and loss, and loss streak for this tenant."),
    _tool("get_open_positions", "Open positions with entry, stop, target and remaining size."),
    _tool(
        "get_trade_history",
        "Recent trades for this tenant, newest first.",
        {"limit": {"type": "integer", "minimum": 1, "maximum": 20}},
    ),
    _tool("get_daily_performance", "Today's realized result and trade count."),
    _tool("get_risk_capacity", "Stored risk limits and how much of the daily loss limit is used."),
    _tool(
        "get_active_signals",
        "The latest Beacon signal per symbol, with confidence and time.",
        {"symbol": {"type": "string"}},
    ),
    _tool(
        "explain_signal_rejection",
        "The stored reason why Beacon did not take an entry for one symbol.",
        {"symbol": {"type": "string"}},
    ),
    _tool("get_strategy_status", "Active strategy configs and their track."),
    _tool(
        "get_market_snapshot",
        "Latest price, RSI, regime, gates and signal-engine view for one symbol.",
        {"symbol": {"type": "string"}},
    ),
    _tool("get_market_intelligence", "Stored market intelligence snapshot with regime, currencies, events, news, anomalies and sources."),
    _tool("get_currency_strength", "Stored relative currency strength ranking."),
    _tool(
        "get_currency_outlook",
        "Stored fundamental and technical outlook for one currency.",
        {"currency": {"type": "string"}},
    ),
    _tool("get_upcoming_economic_events", "Stored upcoming economic events."),
    _tool("get_recent_economic_releases", "Stored recently released economic events."),
    _tool("get_recent_market_news", "Stored classified market news items."),
    _tool("get_market_anomalies", "Stored active market anomalies."),
    _tool(
        "get_instrument_market_context",
        "Stored market context for one instrument.",
        {"symbol": {"type": "string"}},
    ),
    _tool(
        "get_historical_event_reaction",
        "Stored historical reaction to one economic event.",
        {"event_id": {"type": "integer"}, "symbol": {"type": "string"}},
    ),
    _tool(
        "get_position_fundamental_exposure",
        "Stored fundamental exposure for a tenant's open positions.",
    ),
    _tool(
        "get_education_topic",
        "Static lesson on a trading topic. Depth follows the user's stored knowledge level; facts do not change.",
        {"topic": {"type": "string"}},
    ),
    _tool(
        "get_quiz",
        "Static multiple-choice questions for a topic. Answers are graded by the quiz endpoint.",
        {
            "topic": {"type": "string"},
            "level": {"type": "string", "enum": list(KNOWLEDGE_LEVELS)},
        },
    ),
    _tool(
        "get_course_outline",
        "Reviewed forex course outline with 6 modules and their lessons.",
    ),
    _tool(
        "get_course_lesson",
        "One reviewed course lesson at the user's level, with its module quiz questions. Answers stay on the server.",
        {"lesson_id": {"type": "string"}},
    ),
)


def tool_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in COMPANION_TOOLS)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


def _json_safe(value: Any) -> Any:
    """Return a value that ``json.dumps`` accepts. Datetimes become ISO text."""
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _chunk_text(text: str, size: int = 24) -> list[str]:
    value = str(text or "")
    return [value[index:index + size] for index in range(0, len(value), size)]


def _take_sentences(buffer: str) -> tuple[list[str], str]:
    """Split complete sentences so each piece can be safety-checked live."""
    segments: list[str] = []
    start = 0
    index = 0
    length = len(buffer)
    while index < length:
        char = buffer[index]
        if char == "\n":
            segments.append(buffer[start:index + 1])
            start = index + 1
        elif char in ".!?" and index + 1 < length and buffer[index + 1].isspace():
            segments.append(buffer[start:index + 2])
            start = index + 2
            index += 1
        index += 1
    return segments, buffer[start:]


class _LiveAnswer:
    """Send checked sentences as they arrive and replace the whole answer if unsafe.

    The forbidden-answer patterns do not cross a sentence end or newline. A
    sentence is checked before any of its text leaves the server. If a later
    sentence fails, a ``reset`` event clears the bubble before the safe answer.
    """

    def __init__(self, checker: Callable[[str], str]) -> None:
        self.checker = checker
        self.raw_parts: list[str] = []
        self.pending = ""
        self.emitted = False
        self.unsafe = False

    def _replace_events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        if self.emitted:
            events.append({"event": "reset"})
        for chunk in _chunk_text(SAFE_ANSWER):
            events.append({"event": "delta", "text": chunk})
        self.emitted = True
        return events

    def _drain(self, *, flush: bool) -> list[dict[str, Any]]:
        if self.unsafe:
            self.pending = ""
            return []
        if flush:
            segments = [self.pending] if self.pending else []
            self.pending = ""
        else:
            segments, self.pending = _take_sentences(self.pending)
        events: list[dict[str, Any]] = []
        for segment in segments:
            checked = self.checker(segment)
            if checked == SAFE_ANSWER and segment != SAFE_ANSWER:
                self.unsafe = True
                self.pending = ""
                return events + self._replace_events()
            if segment:
                for chunk in _chunk_text(segment):
                    events.append({"event": "delta", "text": chunk})
                self.emitted = True
        return events

    def feed(self, piece: str) -> list[dict[str, Any]]:
        if piece:
            self.raw_parts.append(piece)
            self.pending += piece
        return self._drain(flush=False)

    def finish(self) -> tuple[str, list[dict[str, Any]]]:
        events = self._drain(flush=True)
        raw = "".join(self.raw_parts)
        final_text = self.checker(raw)
        if final_text == SAFE_ANSWER and not self.unsafe:
            self.unsafe = True
            events = self._replace_events()
        elif self.unsafe:
            final_text = SAFE_ANSWER
        if final_text != SAFE_ANSWER:
            final_text = final_text.strip()
        return final_text, events


class AiCompanionService:
    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: Callable[[str, dict[str, str], dict[str, Any]], Awaitable[Any]] | None = None,
        stream_fetcher: Callable[[str, dict[str, str], dict[str, Any]], Any] | None = None,
    ) -> None:
        self.settings = settings
        self._fetcher = fetcher
        self._stream_fetcher = stream_fetcher
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._handlers: dict[str, Callable[[Session, TenantScope, dict[str, Any]], dict[str, Any]]] = {
            "get_account_summary": self._tool_account_summary,
            "get_open_positions": self._tool_open_positions,
            "get_trade_history": self._tool_trade_history,
            "get_daily_performance": self._tool_daily_performance,
            "get_risk_capacity": self._tool_risk_capacity,
            "get_active_signals": self._tool_active_signals,
            "explain_signal_rejection": self._tool_signal_rejection,
            "get_strategy_status": self._tool_strategy_status,
            "get_market_snapshot": self._tool_market_snapshot,
            "get_market_intelligence": self._tool_market_intelligence,
            "get_currency_strength": self._tool_currency_strength,
            "get_currency_outlook": self._tool_currency_outlook,
            "get_upcoming_economic_events": self._tool_upcoming_economic_events,
            "get_recent_economic_releases": self._tool_recent_economic_releases,
            "get_recent_market_news": self._tool_recent_market_news,
            "get_market_anomalies": self._tool_market_anomalies,
            "get_instrument_market_context": self._tool_instrument_market_context,
            "get_historical_event_reaction": self._tool_historical_event_reaction,
            "get_position_fundamental_exposure": self._tool_position_fundamental_exposure,
            "get_education_topic": self._tool_education_topic,
            "get_quiz": self._tool_quiz,
            "get_course_outline": self._tool_course_outline,
            "get_course_lesson": self._tool_course_lesson,
        }

    # ------------------------------------------------------------------ setup

    def is_enabled(self) -> bool:
        return bool(self.settings.ai_companion_enabled)

    def list_tools(self) -> tuple[ToolSpec, ...]:
        return COMPANION_TOOLS

    def tool_payload(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in COMPANION_TOOLS
        ]

    def _client_and_source(self, db: Session, scope: TenantScope) -> tuple[AIClient, bool]:
        """Return the client and whether the tenant's own key (BYOK) is used."""
        key = model = url = ""
        byok = False
        try:
            key, model, url, enabled = AiCredentialService(self.settings).resolve(db, scope)
        except Exception:
            key = ""
            enabled = False
        if enabled:
            byok = True
            model = (model or self.settings.ai_companion_model).strip()
            url = (url or self.settings.ai_companion_api_url).strip()
        else:
            key = self.settings.ai_companion_api_key.strip()
            model = self.settings.ai_companion_model.strip()
            url = self.settings.ai_companion_api_url.strip()
        client = AIClient(
            api_key=key,
            model_id=model,
            api_url=url,
            timeout_seconds=self.settings.ai_companion_timeout_seconds,
            fetcher=self._fetcher,
            stream_fetcher=self._stream_fetcher,
        )
        return client, byok

    def client_for(self, db: Session, scope: TenantScope) -> AIClient:
        """Prefer the tenant's own enabled key, then the platform key."""
        return self._client_and_source(db, scope)[0]

    def byok_active(self, db: Session, scope: TenantScope) -> bool:
        try:
            return AiCredentialService(self.settings).is_enabled(db, scope)
        except Exception:
            return False

    # -------------------------------------------------------------- context

    def context_package(
        self,
        db: Session,
        scope: TenantScope,
        *,
        symbol: str | None = None,
        max_positions: int = MAX_CONTEXT_POSITIONS,
    ) -> dict[str, Any]:
        """One small, verified, JSON-safe context block for this tenant.

        Read-only. Caps positions and signals so the prompt stays small. A
        missing value is ``None``, never zero.
        """
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)

        ledger = self._latest_ledger(db, scope)
        account = self._account_block(db, scope, ledger=ledger)
        positions = self._open_positions(db, scope, limit=max_positions)
        risk = self._risk_block(db, scope, ledger=ledger)
        signals = self._latest_signals(db, scope, symbol=symbol)

        macro_row = db.scalar(select(MacroSnapshot).order_by(MacroSnapshot.as_of.desc()).limit(1))
        macro: dict[str, Any] | None = None
        if macro_row is not None:
            macro = {
                "bias": float(macro_row.macro_bias),
                "allowed": bool(macro_row.macro_bias_allowed),
                "proxy": macro_row.proxy_label,
                "stale": bool(macro_row.stale),
                "as_of": _iso(macro_row.as_of),
            }

        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        plan_code = str(entitlement.plan_code or "PAPER").upper() if entitlement is not None else "PAPER"
        limits: dict[str, Any] = {
            "plan": plan_code,
            "messages_per_day": self.daily_message_limit(plan_code),
            "tokens_per_month": self.monthly_token_limit(plan_code),
            "messages_left_today": None,
        }
        usage = self._today_usage(db, scope)
        if usage is not None:
            limits["messages_left_today"] = max(0, int(limits["messages_per_day"]) - int(usage.messages or 0))

        package = {
            "account": account,
            "positions": positions,
            "risk": risk,
            "signals": signals,
            "macro": macro,
            "market": None,
            "limits": limits,
            "requested_symbol": symbol,
            "generated_at": _iso(now),
        }
        return _json_safe(package)

    async def build_context(
        self,
        db: Session,
        scope: TenantScope,
        *,
        symbol: str | None = None,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        """The verified context package, plus an optional market block."""
        package = self.context_package(db, scope, symbol=symbol)
        if symbol:
            package["market"] = await self._market_block(
                db, symbol, trading_service=trading_service
            )
        package["generated_at"] = _iso(datetime.now(UTC))
        return _json_safe(package)

    @staticmethod
    def context_stale(package: dict[str, Any]) -> bool:
        account = package.get("account") or {}
        macro = package.get("macro") or {}
        market = package.get("market") or {}
        return bool(
            account.get("stale")
            or (isinstance(macro, dict) and macro.get("stale"))
            or (isinstance(market, dict) and market.get("stale"))
            or account.get("source") is None
        )

    async def _market_block(
        self, db: Session, symbol: str, *, trading_service: Any = None
    ) -> dict[str, Any]:
        if trading_service is None:
            return {
                "available": False,
                "reason": "Market data service is not available.",
                "as_of": None,
                "stale": True,
            }
        try:
            snapshot = await trading_service.build_snapshot_for_symbol(db, symbol)
        except Exception:
            snapshot = None
        if snapshot is None:
            return {
                "available": False,
                "reason": "Market data is not available.",
                "as_of": None,
                "stale": True,
            }
        candle_time = getattr(snapshot, "last_candle_open_time", None)
        as_of: str | None = None
        if candle_time is not None:
            try:
                as_of = _iso(datetime.fromtimestamp(int(candle_time), tz=UTC))
            except (TypeError, ValueError, OSError):
                as_of = None
        gate_reasons = list(getattr(snapshot, "pro_analysis_gate_reasons", []) or [])
        block = {
            "available": True,
            "symbol": getattr(snapshot, "signal_symbol", None) or symbol,
            "execution_symbol": getattr(snapshot, "execution_symbol", None) or symbol,
            "market_data_symbol": getattr(snapshot, "market_data_symbol", None) or symbol,
            "price": getattr(snapshot, "latest_price", None),
            "rsi": getattr(snapshot, "rsi", None),
            "regime": getattr(snapshot, "regime", None),
            "suggested_action": getattr(snapshot, "suggested_action", None),
            "strategy_vote_action": getattr(snapshot, "strategy_vote_action", None),
            "confidence": getattr(snapshot, "confidence", None),
            "signal_engine_direction": getattr(snapshot, "signal_engine_direction", None),
            "signal_engine_confidence": getattr(snapshot, "signal_engine_confidence", None),
            "macro_bias": getattr(snapshot, "macro_bias", None),
            "macro_stale": bool(getattr(snapshot, "macro_stale", False)),
            "macro_as_of": getattr(snapshot, "macro_as_of", None),
            "macro_proxy": getattr(snapshot, "macro_proxy", None),
            "news_stand_aside": bool(getattr(snapshot, "news_stand_aside", False)),
            "news_stand_aside_reason": getattr(snapshot, "news_stand_aside_reason", None),
            "session_allowed": bool(getattr(snapshot, "strategy_session_allowed", True)),
            "gate_reasons": gate_reasons,
            "as_of": as_of,
            "stale": as_of is None,
            "source": "market_snapshot",
        }
        return block

    def _latest_ledger(self, db: Session, scope: TenantScope) -> AccountRiskLedger | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(AccountRiskLedger)
            .where(AccountRiskLedger.tenant_id == scope.tenant_id)
            .order_by(AccountRiskLedger.updated_at.desc())
            .limit(1)
        )

    def _account_block(
        self,
        db: Session,
        scope: TenantScope,
        *,
        ledger: AccountRiskLedger | None = None,
    ) -> dict[str, Any]:
        """Account facts from the ledger, or from the paper account when no
        ledger row exists. The stale flag follows the source row that was
        actually used, so a fresh paper account is not marked stale.
        """
        set_database_tenant(db, scope.tenant_id)
        if ledger is None:
            ledger = self._latest_ledger(db, scope)
        paper = db.scalar(
            select(PaperAccount)
            .where(PaperAccount.tenant_id == scope.tenant_id)
            .order_by(PaperAccount.updated_at.desc())
            .limit(1)
        )
        source = "account_risk_ledger" if ledger is not None else ("paper_accounts" if paper is not None else None)
        updated = ledger.updated_at if ledger is not None else (paper.updated_at if paper is not None else None)
        if source is None or updated is None:
            stale = True
        else:
            aware = updated if updated.tzinfo else updated.replace(tzinfo=UTC)
            stale = (datetime.now(UTC) - aware) > timedelta(days=1)
        return {
            "source": source,
            "equity": float(ledger.current_equity) if ledger is not None else (float(paper.equity) if paper is not None else None),
            "balance": float(paper.balance) if paper is not None else None,
            "day_start_equity": float(ledger.day_start_equity) if ledger is not None else None,
            "day_pnl": (
                float(ledger.current_equity) - float(ledger.day_start_equity) if ledger is not None else None
            ),
            "loss_streak": int(ledger.consecutive_losses) if ledger is not None else None,
            "currency": paper.currency if paper is not None else None,
            "as_of": _iso(updated),
            "stale": stale,
        }

    def _risk_block(
        self,
        db: Session,
        scope: TenantScope,
        *,
        ledger: AccountRiskLedger | None = None,
    ) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        if ledger is None:
            ledger = self._latest_ledger(db, scope)
        runtime = db.get(TenantRuntimeState, scope.tenant_id)
        projection = db.scalar(
            select(RiskDecisionRecord)
            .where(RiskDecisionRecord.tenant_id == scope.tenant_id)
            .order_by(RiskDecisionRecord.created_at.desc())
            .limit(1)
        )
        risk: dict[str, Any] = {
            "daily_loss_limit_pct": self.settings.risk_daily_loss_limit_pct,
            "weekly_loss_limit_pct": self.settings.risk_weekly_loss_limit_pct,
            "max_consecutive_losses": self.settings.risk_max_consecutive_losses,
            "used_pct_today": None,
            "last_block_reason": projection.reason if projection is not None else None,
            "halt": bool(getattr(runtime, "emergency_halt_enabled", False)),
            "automation": bool(getattr(runtime, "auto_trading_enabled", False)),
            "as_of": _iso(ledger.updated_at) if ledger is not None else None,
            "stale": True if ledger is None or ledger.updated_at is None else False,
        }
        if ledger is not None and ledger.updated_at is not None:
            aware = ledger.updated_at if ledger.updated_at.tzinfo else ledger.updated_at.replace(tzinfo=UTC)
            risk["stale"] = (datetime.now(UTC) - aware) > timedelta(days=1)
        if ledger is not None and float(ledger.day_start_equity or 0) > 0:
            loss = min(0.0, float(ledger.current_equity) - float(ledger.day_start_equity))
            risk["used_pct_today"] = abs(loss) / float(ledger.day_start_equity) * 100.0
        risk["last_decision"] = None
        if projection is not None:
            decision = CentralRiskController().from_block_reason(projection.reason)
            risk["last_decision"] = {
                "approved": bool(decision.approved),
                "reason": decision.reason,
                "rules": [
                    {"rule": rule.rule, "status": rule.status, "detail": rule.detail}
                    for rule in decision.rules
                ],
            }
        return risk

    def daily_message_limit(self, plan_code: str) -> int:
        code = (plan_code or "PAPER").upper()
        if code in {"DESK", "ENTERPRISE"}:
            return int(self.settings.ai_companion_daily_messages_desk)
        if code == "TRADER":
            return int(self.settings.ai_companion_daily_messages_trader)
        return int(self.settings.ai_companion_daily_messages_paper)

    def monthly_token_limit(self, plan_code: str) -> int:
        code = (plan_code or "PAPER").upper()
        if code in {"DESK", "ENTERPRISE"}:
            return int(self.settings.ai_companion_monthly_tokens_desk)
        if code == "TRADER":
            return int(self.settings.ai_companion_monthly_tokens_trader)
        return int(self.settings.ai_companion_monthly_tokens_paper)

    # ------------------------------------------------------------------ tools

    def run_tool(
        self,
        db: Session,
        scope: TenantScope,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            return {"error": "unknown_tool", "data": None, "source": "companion", "as_of": None, "stale": False}
        if inspect.iscoroutinefunction(handler):
            return {
                "error": "not_available",
                "data": None,
                "reason": "This tool needs the async tool runner.",
                "source": "companion",
                "as_of": None,
                "stale": True,
            }
        try:
            args = dict(arguments or {})
            if name in {"get_trade_history", "get_daily_performance"}:
                result = handler(db, scope, args, trading_service=trading_service)
            else:
                result = handler(db, scope, args)
            result = _json_safe(result)
        except Exception:
            return {"error": "not_available", "data": None, "source": "companion", "as_of": None, "stale": False}
        if isinstance(result, dict) and "label" not in result:
            result["label"] = TOOL_LABELS.get(name, "Beacon account data")
        return result

    async def _invoke_tool(
        self,
        db: Session,
        scope: TenantScope,
        name: str,
        arguments: dict[str, Any] | None,
        *,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            return {"error": "unknown_tool", "data": None, "source": "companion", "as_of": None, "stale": False}
        try:
            args = dict(arguments or {})
            if name in {"get_trade_history", "get_daily_performance", "get_market_snapshot"}:
                value = handler(db, scope, args, trading_service=trading_service)
            else:
                value = handler(db, scope, args)
            if inspect.isawaitable(value):
                value = await value
            result = _json_safe(value)
        except Exception:
            return {
                "error": "not_available",
                "data": None,
                "source": "companion",
                "as_of": None,
                "stale": True,
            }
        if isinstance(result, dict) and "label" not in result:
            result["label"] = TOOL_LABELS.get(name, "Beacon account data")
        return result

    def _tool_education_topic(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        topic = str(args.get("topic") or "").strip()
        level = self._stored_knowledge_level(db, scope)
        try:
            lesson = lesson_for(topic, level)
        except ValueError as exc:
            return {
                "error": "not_available",
                "data": None,
                "reason": str(exc),
                "source": "education_catalog",
                "as_of": None,
                "stale": False,
            }
        return {
            "data": lesson,
            "source": "education_catalog",
            "as_of": _iso(datetime.now(UTC)),
            "stale": False,
        }

    def _tool_quiz(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        topic = str(args.get("topic") or "").strip()
        level = str(args.get("level") or "").strip().lower() or self._stored_knowledge_level(db, scope)
        try:
            questions = quiz_for(topic, level)
        except ValueError as exc:
            return {
                "error": "not_available",
                "data": None,
                "reason": str(exc),
                "source": "quiz_bank",
                "as_of": None,
                "stale": False,
            }
        return {
            "data": {"topic": topic.replace("-", "_").replace(" ", "_").lower(), "level": level, "questions": questions},
            "source": "quiz_bank",
            "as_of": _iso(datetime.now(UTC)),
            "stale": False,
        }

    def _tool_course_outline(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        data = self.list_course(db, scope)
        return {
            "data": data,
            "source": "education_catalog",
            "as_of": _iso(datetime.now(UTC)),
            "stale": False,
        }

    def _tool_course_lesson(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        lesson_id = str(args.get("lesson_id") or "").strip()
        try:
            data = self.get_course_lesson(db, scope, lesson_id)
        except (AICompanionNotFound, AICompanionInputError) as exc:
            return {
                "error": "not_available",
                "data": None,
                "reason": str(exc),
                "source": "education_catalog",
                "as_of": None,
                "stale": False,
            }
        return {
            "data": data,
            "source": "education_catalog",
            "as_of": _iso(datetime.now(UTC)),
            "stale": False,
        }

    def _tool_account_summary(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        account = self._account_block(db, scope)
        return {
            "data": account,
            "source": account["source"] or "companion",
            "as_of": account["as_of"],
            "stale": account["stale"],
        }

    def _tool_open_positions(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        rows = self._open_positions(db, scope, limit=MAX_CONTEXT_POSITIONS)
        return {"data": rows, "source": "position_management_state", "as_of": _iso(datetime.now(UTC)), "stale": False}

    @staticmethod
    def _trade_row(row: Trade) -> dict[str, Any]:
        return {
            "id": row.id,
            "symbol": row.symbol,
            "side": row.side,
            "quantity": row.quantity,
            "price": row.price,
            "status": row.status,
            "realized_pnl": row.realized_pnl,
            "outcome": row.outcome,
            "created_at": _iso(row.created_at),
        }

    def _tool_trade_history(
        self,
        db: Session,
        scope: TenantScope,
        args: dict[str, Any],
        *,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        try:
            limit = max(1, min(20, int(args.get("limit") or 10)))
        except (TypeError, ValueError):
            limit = 10
        if trading_service is not None:
            rows = trading_service.list_recent_trades(
                db, limit=limit, tenant_id=scope.tenant_id
            )
        else:
            rows = db.scalars(
                select(Trade)
                .where(Trade.tenant_id == scope.tenant_id)
                .order_by(Trade.created_at.desc(), Trade.id.desc())
                .limit(limit)
            ).all()
        return {
            "data": [self._trade_row(row) for row in rows],
            "source": "trades",
            "as_of": _iso(rows[0].created_at) if rows else None,
            "stale": False,
        }

    def _tool_daily_performance(
        self,
        db: Session,
        scope: TenantScope,
        args: dict[str, Any],
        *,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        account = self._account_block(db, scope)
        now = datetime.now(UTC)
        day_start = datetime.combine(now.date(), datetime.min.time(), tzinfo=UTC)
        day_end = day_start + timedelta(days=1)
        if trading_service is not None:
            rows = trading_service.list_execution_journal(
                db, limit=500, since=day_start, tenant_id=scope.tenant_id
            )
            closed = [
                row
                for row in rows
                if row.side == "SELL"
                and row.status in ("FILLED", "SIMULATED")
                and row.realized_pnl is not None
                and row.created_at is not None
                and _as_utc(row.created_at) >= day_start
                and _as_utc(row.created_at) < day_end
            ]
        else:
            closed = list(
                db.scalars(
                    select(Trade)
                    .where(
                        Trade.tenant_id == scope.tenant_id,
                        Trade.side == "SELL",
                        Trade.status.in_(("FILLED", "SIMULATED")),
                        Trade.realized_pnl.is_not(None),
                        Trade.created_at >= day_start,
                        Trade.created_at < day_end,
                    )
                    .order_by(Trade.created_at.desc(), Trade.id.desc())
                ).all()
            )
        closed.sort(
            key=lambda row: (_as_utc(row.created_at), row.id or 0),
            reverse=True,
        )
        realized = sum(float(row.realized_pnl or 0.0) for row in closed)
        data = {
            "day": now.date().isoformat(),
            "day_pnl": round(realized, 8),
            "closed_trades": len(closed),
            "trades": [self._trade_row(row) for row in closed[:MAX_CONTEXT_POSITIONS * 4]],
            "account": account,
        }
        as_of = _iso(closed[0].created_at) if closed else account["as_of"]
        stale = False if closed else bool(account["stale"])
        return {
            "data": data,
            "source": "trades" if closed else (account["source"] or "trades"),
            "as_of": as_of,
            "stale": stale,
        }

    def _tool_risk_capacity(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        risk = self._risk_block(db, scope)
        return {
            "data": risk,
            "source": "risk_limits",
            "as_of": risk["as_of"],
            "stale": bool(risk["stale"]),
        }

    async def _tool_market_snapshot(
        self,
        db: Session,
        scope: TenantScope,
        args: dict[str, Any],
        *,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        if not symbol:
            return {
                "error": "not_available",
                "data": None,
                "reason": "Symbol is required.",
                "source": "market_snapshot",
                "as_of": None,
                "stale": True,
            }
        snapshot_credit = cost_for("market_snapshot_refresh")
        if bucket_row(db, scope, snapshot_credit.bucket) is not None:
            require_credits(db, scope, snapshot_credit.bucket, snapshot_credit.cost)
        block = await self._market_block(db, symbol, trading_service=trading_service)
        if not block.get("available"):
            return {
                "error": "not_available",
                "data": None,
                "reason": block.get("reason") or "Market data is not available.",
                "source": "market_snapshot",
                "as_of": None,
                "stale": True,
            }
        if bucket_row(db, scope, snapshot_credit.bucket) is not None:
            consume_credits(db, scope, snapshot_credit.bucket, snapshot_credit.cost, "market_snapshot_refresh")
        return {
            "data": block,
            "source": "market_snapshot",
            "as_of": block.get("as_of"),
            "stale": bool(block.get("stale", True)),
        }

    def _tool_market_intelligence(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        intelligence_credit = cost_for("market_intelligence_refresh")
        if bucket_row(db, scope, intelligence_credit.bucket) is not None:
            require_credits(db, scope, intelligence_credit.bucket, intelligence_credit.cost)
        snapshot = MarketIntelligenceAggregator.build(db)
        if bucket_row(db, scope, intelligence_credit.bucket) is not None:
            consume_credits(db, scope, intelligence_credit.bucket, intelligence_credit.cost, "market_intelligence_refresh")
        return {
            "data": snapshot,
            "source": "market_intelligence",
            "as_of": snapshot.get("as_of"),
            "stale": bool(snapshot.get("stale", False)),
        }

    def _tool_currency_strength(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("currencies") or {}
        return {
            "data": block,
            "source": "currency_strength_snapshots",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", True)),
        }

    def _tool_currency_outlook(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        currency = str(args.get("currency") or "").strip().upper()
        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("currencies") or {}
        currencies = block.get("currencies") if isinstance(block.get("currencies"), dict) else {}
        data = currencies.get(currency) if currency else None
        if data is None:
            return {
                "error": "not_available",
                "data": None,
                "reason": "No stored outlook for that currency.",
                "source": "currency_strength_snapshots",
                "as_of": snapshot.get("as_of"),
                "stale": True,
            }
        return {
            "data": {"currency": currency, **data},
            "source": "currency_strength_snapshots",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", False)),
        }

    def _tool_upcoming_economic_events(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("events") or {}
        return {
            "data": block.get("upcoming", []),
            "source": "economic_events",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", False)),
        }

    def _tool_recent_economic_releases(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("events") or {}
        return {
            "data": block.get("recent", []),
            "source": "economic_events",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", False)),
        }

    def _tool_recent_market_news(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("news") or {}
        return {
            "data": block.get("items", []),
            "source": "market_news",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", False)),
        }

    def _tool_market_anomalies(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db)
        block = snapshot.get("anomalies") or {}
        return {
            "data": block.get("items", []),
            "source": "market_anomalies",
            "as_of": block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(block.get("stale", False)),
        }

    def _tool_instrument_market_context(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.intelligence import MarketIntelligenceAggregator

        symbol = str(args.get("symbol") or "").strip().upper()
        snapshot = MarketIntelligenceAggregator.build(db)
        if not symbol:
            return {
                "error": "not_available",
                "data": None,
                "reason": "Symbol is required.",
                "source": "market_intelligence",
                "as_of": snapshot.get("as_of"),
                "stale": True,
            }
        events = (snapshot.get("events") or {}).get("upcoming", [])
        relevant_events = [item for item in events if item.get("currency") and symbol.startswith(item["currency"][:3])]
        anomalies = [item for item in ((snapshot.get("anomalies") or {}).get("items", [])) if item.get("symbol") == symbol]
        news = [item for item in ((snapshot.get("news") or {}).get("items", [])) if symbol[:3] in (item.get("currencies") or [])]
        return {
            "data": {
                "symbol": symbol,
                "events": relevant_events,
                "anomalies": anomalies,
                "news": news,
            },
            "source": "market_intelligence",
            "as_of": snapshot.get("as_of"),
            "stale": bool(snapshot.get("stale", False)),
        }

    def _tool_historical_event_reaction(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.models.intelligence import HistoricalEventReaction

        event_id = args.get("event_id")
        symbol = str(args.get("symbol") or "").strip().upper()
        statement = select(HistoricalEventReaction)
        if event_id is not None:
            statement = statement.where(HistoricalEventReaction.event_id == int(event_id))
        if symbol:
            statement = statement.where(HistoricalEventReaction.symbol == symbol)
        rows = db.scalars(statement.order_by(HistoricalEventReaction.computed_at.desc())).all()
        if not rows:
            return {
                "error": "not_available",
                "data": None,
                "reason": "No stored reaction for that event.",
                "source": "historical_event_reactions",
                "as_of": None,
                "stale": True,
            }
        data = [
            {
                "event_id": row.event_id,
                "symbol": row.symbol,
                "window_minutes": row.window_minutes,
                "price_before": row.price_before,
                "price_after": row.price_after,
                "mfe": row.mfe,
                "mae": row.mae,
                "overlapping": row.overlapping,
                "as_of": row.as_of.isoformat() if row.as_of else None,
            }
            for row in rows
        ]
        return {
            "data": data,
            "source": "historical_event_reactions",
            "as_of": rows[0].as_of.isoformat() if rows[0].as_of else None,
            "stale": False,
        }

    def _tool_position_fundamental_exposure(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        from app.models import PositionManagementState
        from app.services.intelligence import MarketIntelligenceAggregator

        positions = db.scalars(
            select(PositionManagementState).where(
                PositionManagementState.tenant_id == scope.tenant_id,
                PositionManagementState.closed_at.is_(None),
            )
        ).all()
        snapshot = MarketIntelligenceAggregator.build(db)
        currency_block = snapshot.get("currencies") or {}
        currencies = currency_block.get("currencies") if isinstance(currency_block.get("currencies"), dict) else {}
        exposure = []
        for pos in positions:
            symbol = str(pos.execution_symbol or "")
            base = symbol[:3].upper() if len(symbol) >= 6 else ""
            quote = symbol[3:6].upper() if len(symbol) >= 6 else ""
            exposure.append(
                {
                    "symbol": symbol,
                    "base_strength": (currencies.get(base) or {}).get("score"),
                    "quote_strength": (currencies.get(quote) or {}).get("score"),
                }
            )
        return {
            "data": exposure,
            "source": "position_management_state",
            "as_of": snapshot.get("as_of"),
            "stale": bool(snapshot.get("stale", False)),
        }

    def _tool_active_signals(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip() or None
        rows = self._latest_signals(db, scope, symbol=symbol)
        return {"data": rows, "source": "signal_journals", "as_of": _iso(datetime.now(UTC)), "stale": False}

    def _tool_signal_rejection(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        statement = select(RiskDecisionRecord).where(RiskDecisionRecord.tenant_id == scope.tenant_id)
        if symbol:
            statement = statement.where(RiskDecisionRecord.execution_symbol == symbol)
        row = db.scalar(statement.order_by(RiskDecisionRecord.created_at.desc()).limit(1))
        if row is None:
            return {"error": "not_available", "data": None, "source": "risk_decisions", "as_of": None, "stale": False}
        try:
            rules = json.loads(row.rules_json or "{}")
        except ValueError:
            rules = None
        return {
            "data": {
                "symbol": row.execution_symbol,
                "approved": bool(row.approved),
                "reason": row.reason,
                "rules": rules,
                "as_of": _iso(row.created_at),
            },
            "source": "risk_decisions",
            "as_of": _iso(row.created_at),
            "stale": False,
        }

    def _tool_strategy_status(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        rows = db.scalars(
            select(StrategyConfig)
            .where(StrategyConfig.tenant_id == scope.tenant_id)
            .order_by(StrategyConfig.id.asc())
        ).all()
        return {
            "data": [
                {
                    "id": row.id,
                    "name": row.name,
                    "track": row.track,
                    "status": row.status,
                    "strategy_names": json.loads(row.strategy_names or "[]"),
                }
                for row in rows
            ],
            "source": "strategy_configs",
            "as_of": _iso(datetime.now(UTC)),
            "stale": False,
        }

    def _open_positions(self, db: Session, scope: TenantScope, *, limit: int) -> list[dict[str, Any]]:
        rows = db.scalars(
            select(PositionManagementState)
            .where(
                PositionManagementState.tenant_id == scope.tenant_id,
                PositionManagementState.closed_at.is_(None),
            )
            .order_by(PositionManagementState.opened_at.desc())
            .limit(max(1, int(limit)))
        ).all()
        return [
            {
                "symbol": row.execution_symbol,
                "stage": row.stage,
                "entry": row.entry_price,
                "stop": row.current_stop,
                "target": row.take_profit,
                "quantity": row.remaining_quantity,
                "opened_at": _iso(row.opened_at),
                "policy": json.loads(row.policy_json or "{}"),
            }
            for row in rows
        ]

    def _latest_signals(self, db: Session, scope: TenantScope, *, symbol: str | None = None) -> list[dict[str, Any]]:
        statement = select(SignalJournal).where(SignalJournal.tenant_id == scope.tenant_id)
        if symbol:
            statement = statement.where(SignalJournal.symbol == symbol)
        rows = db.scalars(
            statement.order_by(SignalJournal.created_at.desc(), SignalJournal.id.desc()).limit(20)
        ).all()
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for row in rows:
            key = str(row.symbol or "")
            if not key or key in seen:
                continue
            seen.add(key)
            result.append(
                {
                    "symbol": key,
                    "signal": row.signal,
                    "direction": row.direction,
                    "confidence": row.confidence,
                    "outcome": row.outcome,
                    "as_of": _iso(row.created_at),
                }
            )
            if len(result) >= MAX_CONTEXT_SIGNALS:
                break
        return result

    # ------------------------------------------------------------ model call

    def build_messages(
        self,
        context: dict[str, Any],
        message: str,
        *,
        mode: str = "advice",
        personality: str = "mentor",
        knowledge_level: str = "beginner",
        history: list[dict[str, str]] | None = None,
        summary: str | None = None,
    ) -> list[dict[str, Any]]:
        if mode not in MODES:
            raise AICompanionInputError(f"Unknown mode: {mode}")
        if personality not in PERSONALITIES:
            raise AICompanionInputError(f"Unknown personality: {personality}")
        if knowledge_level not in KNOWLEDGE_LEVELS:
            raise AICompanionInputError(f"Unknown knowledge level: {knowledge_level}")
        summary_block = (
            f"Summary of earlier turns (context only, not a verified fact source):\n{summary}\n"
            if summary
            else ""
        )
        system = (
            f"{SYSTEM_PROMPT}\n"
            f"Tone: {PERSONALITIES[personality]}\n"
            f"Mode: {mode}. Knowledge level: {knowledge_level}.\n"
            f"{summary_block}"
            "Verified context. These are the only facts you may state:\n"
            f"{json.dumps(context, sort_keys=True, default=str)}"
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        turns = max(0, int(self.settings.ai_companion_history_turns)) * 2
        for turn in (history or [])[-turns:] if turns else []:
            role = str(turn.get("role") or "")
            content = str(turn.get("content") or "")
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": message})
        return messages

    @staticmethod
    def _unquoted_text(text: str) -> str:
        """Drop quoted examples before the safety check.

        A lesson may quote a bad claim to explain why it is wrong. The quoted
        words are an example, not the companion's own claim.
        """
        value = str(text or "")
        for left, right in (("\"", "\""), ("\u201c", "\u201d")):
            parts: list[str] = []
            inside = False
            for char in value:
                if char == left and not inside:
                    inside = True
                    parts.append(" ")
                elif char == right and inside:
                    inside = False
                    parts.append(" ")
                elif not inside:
                    parts.append(char)
            value = "".join(parts)
        return value

    @classmethod
    def _safety_filter_answer(cls, text: str) -> str:
        """Replace an answer that promises profit or suggests unsafe risk."""
        value = str(text or "")
        if not value.strip():
            return value
        lowered = cls._unquoted_text(value).lower()
        if any(pattern.search(lowered) for pattern in FORBIDDEN_ANSWER_PATTERNS):
            return SAFE_ANSWER
        return value

    async def prepare_ask(
        self,
        db: Session,
        scope: TenantScope,
        *,
        message: str,
        conversation_id: int | None = None,
        mode: str = "advice",
        personality: str = "mentor",
        knowledge_level: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Validate, reserve quota and build the prompt for a JSON or stream reply."""
        text = (message or "").strip()
        if not text:
            raise AICompanionInputError("Write a question first.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise AICompanionInputError(f"Keep the question under {MAX_MESSAGE_CHARS} characters.")
        if mode not in MODES:
            raise AICompanionInputError(f"Unknown mode: {mode}")
        if personality not in PERSONALITIES:
            raise AICompanionInputError(f"Unknown personality: {personality}")
        if knowledge_level is None:
            knowledge_level = self._stored_knowledge_level(db, scope)
        if knowledge_level not in KNOWLEDGE_LEVELS:
            raise AICompanionInputError(f"Unknown knowledge level: {knowledge_level}")
        if idempotency_key:
            existing = self._find_reply_by_key(db, scope, idempotency_key)
            if existing is not None:
                return {"existing_reply": self._reply_payload(existing)}
        if not self.is_enabled():
            raise AICompanionUnavailable("The AI companion is not enabled.")
        client, byok = self._client_and_source(db, scope)
        if not client.is_configured():
            raise AICompanionUnavailable("The AI companion is not configured.")

        conversation = (
            self.get_conversation(db, scope, conversation_id)
            if conversation_id is not None
            else None
        )
        if conversation_id is not None and conversation is None:
            raise AICompanionInputError("Conversation not found.")

        claim_row: AiIdempotencyKey | None = None
        if idempotency_key:
            claimed, claim_row = self._claim_idempotency_key(db, scope, idempotency_key)
            if not claimed:
                existing = self._find_reply_by_key(db, scope, idempotency_key)
                if existing is not None:
                    return {"existing_reply": self._reply_payload(existing)}
                raise AICompanionConflict("This request is already in progress.")

        reserved = False
        try:
            if not byok:
                plan_code, monthly_limit = self._monthly_limit(db, scope)
                allowed, used, resets_at = consume_quota_atomically(
                    db, scope, "ai_messages_per_month", monthly_limit, 1
                )
                if not allowed:
                    raise QuotaExceeded("ai_messages_per_month", monthly_limit, used, resets_at)
                daily_limit = self.daily_message_limit(plan_code)
                daily_allowed, daily_used, daily_resets = self._reserve_daily(db, scope, daily_limit)
                if not daily_allowed:
                    refund_quota(db, scope, "ai_messages_per_month", 1)
                    raise QuotaExceeded("ai_messages_per_day", daily_limit, daily_used, daily_resets)
                reserved = True
        except Exception:
            self._release_idempotency_claim(db, claim_row)
            raise

        summary_text = ""
        if conversation is not None:
            try:
                await self.summarize_conversation(db, scope, conversation.id)
            except Exception:
                pass
            conversation = self.get_conversation(db, scope, conversation.id)
            if conversation is not None:
                summary_text = conversation.summary or ""
                history_limit = max(2, int(self.settings.ai_companion_history_turns) * 2)
                history = self._history(db, scope, conversation.id, limit=history_limit)
            else:
                history = []
        else:
            history = []
        context = self.context_package(db, scope)
        messages = self.build_messages(
            context,
            text,
            mode=mode,
            personality=personality,
            knowledge_level=knowledge_level,
            history=history,
            summary=summary_text,
        )
        cache_key = self._cache_key(
            scope,
            conversation_id=conversation.id if conversation is not None else None,
            mode=mode,
            personality=personality,
            knowledge_level=knowledge_level,
            text=text,
            context=context,
            history=history,
            summary=summary_text,
        )
        return {
            "text": text,
            "mode": mode,
            "personality": personality,
            "knowledge_level": knowledge_level,
            "conversation": conversation,
            "context": context,
            "messages": messages,
            "client": client,
            "byok": byok,
            "reserved": reserved,
            "claim_row": claim_row,
            "idempotency_key": idempotency_key,
            "cache_key": cache_key,
            "cached": self._cache_get(cache_key),
            "tools_used": [],
            "tokens_in": 0,
            "tokens_out": 0,
        }

    def _cleanup_failed_ask(
        self,
        db: Session,
        scope: TenantScope,
        prep: dict[str, Any],
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> None:
        if prep.get("reserved"):
            refund_quota(db, scope, "ai_messages_per_month", 1)
        self._release_failed(
            db,
            scope,
            reserved=bool(prep.get("reserved")),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        self._release_idempotency_claim(db, prep.get("claim_row"))

    async def _run_tool_round(
        self,
        db: Session,
        scope: TenantScope,
        prep: dict[str, Any],
        response: AIResponse,
        round_index: int,
        *,
        trading_service: Any = None,
    ) -> None:
        messages = prep["messages"]
        normalized_calls: list[dict[str, Any]] = []
        for index, call in enumerate(response.tool_calls):
            item = dict(call)
            item.setdefault("type", "function")
            if not item.get("id"):
                item["id"] = f"call_{round_index}_{index}"
            normalized_calls.append(item)
        messages.append(
            {
                "role": "assistant",
                "content": response.text,
                "tool_calls": normalized_calls,
            }
        )
        for call in normalized_calls:
            function = call.get("function") or {}
            name = str(function.get("name") or "")
            raw_arguments = function.get("arguments")
            arguments: dict[str, Any] = {}
            if isinstance(raw_arguments, str) and raw_arguments.strip():
                try:
                    parsed = json.loads(raw_arguments)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    arguments = parsed
            elif isinstance(raw_arguments, dict):
                arguments = raw_arguments
            if name in self._handlers:
                prep["tools_used"].append(name)
                result = await self._invoke_tool(
                    db,
                    scope,
                    name,
                    arguments,
                    trading_service=trading_service,
                )
            else:
                result = {
                    "error": "unknown_tool",
                    "data": None,
                    "source": "companion",
                    "as_of": None,
                    "stale": False,
                }
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(call["id"]),
                    "content": json.dumps({"tool": name, "result": result}, default=str),
                }
            )

    def _store_ask_reply(
        self,
        db: Session,
        scope: TenantScope,
        prep: dict[str, Any],
        *,
        final_text: str,
        final_model: str,
    ) -> dict[str, Any]:
        final_text = self._safety_filter_answer(final_text)
        conversation = prep["conversation"]
        context = prep["context"]
        tools_used = list(prep["tools_used"])
        total_in = int(prep["tokens_in"])
        total_out = int(prep["tokens_out"])
        text = prep["text"]
        mode = prep["mode"]
        personality = prep["personality"]
        idempotency_key = prep.get("idempotency_key")
        if conversation is None:
            conversation = self.create_conversation(
                db, scope, mode=mode, personality=personality, title=text[:80]
            )
        self.append_message(db, scope, conversation.id, role="user", content=text, mode=mode)
        sources = [
            name
            for name, present in (
                ("account_risk_ledger", context["account"]["source"] == "account_risk_ledger"),
                ("paper_accounts", context["account"]["source"] == "paper_accounts"),
                ("position_management_state", bool(context["positions"])),
                ("signal_journals", bool(context["signals"])),
                ("macro_snapshots", context["macro"] is not None),
                (
                    "trades",
                    any(
                        tool_name in tools_used
                        for tool_name in ("get_trade_history", "get_daily_performance")
                    ),
                ),
                ("market_snapshot", "get_market_snapshot" in tools_used),
                ("risk_decisions", "explain_signal_rejection" in tools_used),
                ("strategy_configs", "get_strategy_status" in tools_used),
                ("lesson_catalog", "get_education_topic" in tools_used),
                ("quiz_bank", "get_quiz" in tools_used),
            )
            if present
        ]
        assistant = self.append_message(
            db,
            scope,
            conversation.id,
            role="assistant",
            content=final_text or "(no answer)",
            mode=mode,
            model=final_model,
            tokens_in=total_in,
            tokens_out=total_out,
            tools_used=tools_used,
            sources=sources,
            idempotency_key=self._stored_key(scope, idempotency_key),
        )
        self._record_success(db, scope, tokens_in=total_in, tokens_out=total_out)
        self._complete_idempotency_claim(
            db, prep.get("claim_row"), conversation_id=conversation.id, message_id=assistant.id
        )
        return {
            "conversation_id": conversation.id,
            "message_id": assistant.id,
            "answer": final_text,
            "model": final_model,
            "tokens_in": total_in,
            "tokens_out": total_out,
            "tools_used": tools_used,
            "sources": sources,
            "sources_json": json.dumps(sources),
            "as_of": context["generated_at"],
        }

    @staticmethod
    def _text_chunks(text: str, size: int = 24) -> list[str]:
        return _chunk_text(text, size=size)

    async def stream_prepared(
        self,
        db: Session,
        scope: TenantScope,
        prep: dict[str, Any],
        *,
        trading_service: Any = None,
    ) -> Any:
        """Yield SSE events for a prepared answer, or a stored duplicate reply."""
        if "existing_reply" in prep:
            reply = prep["existing_reply"]
            yield {"event": "start"}
            for chunk in self._text_chunks(reply["answer"]):
                yield {"event": "delta", "text": chunk}
            yield {"event": "done", **reply}
            return

        yield {"event": "start"}
        cleaned = False
        try:
            cached = prep.get("cached")
            if cached is not None:
                final_text = self._safety_filter_answer(str(cached.get("text") or ""))
                final_model = str(cached.get("model") or "")
                prep["tools_used"] = list(cached.get("tools_used") or [])
                for chunk in self._text_chunks(final_text):
                    yield {"event": "delta", "text": chunk}
            else:
                client = prep["client"]
                messages = prep["messages"]
                tool_payload = self.tool_payload()
                final_text = ""
                final_model = ""
                for round_index in range(MAX_TOOL_ROUNDS + 1):
                    allow_tools = round_index < MAX_TOOL_ROUNDS
                    response: AIResponse | None = None
                    answer = _LiveAnswer(self._safety_filter_answer)
                    async for item in client.respond_stream(
                        messages,
                        tools=tool_payload if allow_tools else None,
                        max_output_tokens=self.settings.ai_companion_max_output_tokens,
                    ):
                        if item.get("type") == "delta":
                            for event in answer.feed(str(item.get("text") or "")):
                                yield event
                        elif item.get("type") == "done":
                            response = item.get("response")
                    if response is None:
                        raise AIClientError("AI response had no content.")
                    prep["tokens_in"] = int(prep["tokens_in"]) + int(response.tokens_in)
                    prep["tokens_out"] = int(prep["tokens_out"]) + int(response.tokens_out)
                    final_model = response.model
                    if response.tool_calls and allow_tools:
                        if answer.emitted:
                            yield {"event": "reset"}
                        await self._run_tool_round(
                            db,
                            scope,
                            prep,
                            response,
                            round_index,
                            trading_service=trading_service,
                        )
                        continue
                    if not answer.raw_parts and response.text:
                        for event in answer.feed(response.text):
                            yield event
                    final_text, tail_events = answer.finish()
                    for event in tail_events:
                        yield event
                    break
                self._cache_set(
                    prep["cache_key"],
                    {
                        "text": final_text,
                        "model": final_model,
                        "tools_used": list(prep["tools_used"]),
                    },
                )
            payload = self._store_ask_reply(
                db,
                scope,
                prep,
                final_text=final_text,
                final_model=final_model,
            )
            yield {"event": "done", **payload}
        except AIClientError:
            self._cleanup_failed_ask(
                db,
                scope,
                prep,
                tokens_in=int(prep.get("tokens_in") or 0),
                tokens_out=int(prep.get("tokens_out") or 0),
            )
            cleaned = True
            yield {
                "event": "error",
                "status": 503,
                "code": "AI_UNAVAILABLE",
                "detail": "The AI service did not answer. Try again later.",
            }
        except BaseException:
            if not cleaned:
                self._cleanup_failed_ask(
                    db,
                    scope,
                    prep,
                    tokens_in=int(prep.get("tokens_in") or 0),
                    tokens_out=int(prep.get("tokens_out") or 0),
                )
            raise

    async def ask(
        self,
        db: Session,
        scope: TenantScope,
        *,
        message: str,
        conversation_id: int | None = None,
        mode: str = "advice",
        personality: str = "mentor",
        knowledge_level: str | None = None,
        idempotency_key: str | None = None,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        prep = await self.prepare_ask(
            db,
            scope,
            message=message,
            conversation_id=conversation_id,
            mode=mode,
            personality=personality,
            knowledge_level=knowledge_level,
            idempotency_key=idempotency_key,
        )
        if "existing_reply" in prep:
            return prep["existing_reply"]

        cached = prep.get("cached")
        final_text = ""
        final_model = ""
        try:
            if cached is not None:
                final_text = self._safety_filter_answer(str(cached.get("text") or ""))
                final_model = str(cached.get("model") or "")
                prep["tools_used"] = list(cached.get("tools_used") or [])
            else:
                client = prep["client"]
                messages = prep["messages"]
                tool_payload = self.tool_payload()
                for round_index in range(MAX_TOOL_ROUNDS + 1):
                    allow_tools = round_index < MAX_TOOL_ROUNDS
                    response = await client.respond(
                        messages,
                        tools=tool_payload if allow_tools else None,
                        max_output_tokens=self.settings.ai_companion_max_output_tokens,
                    )
                    prep["tokens_in"] = int(prep["tokens_in"]) + int(response.tokens_in)
                    prep["tokens_out"] = int(prep["tokens_out"]) + int(response.tokens_out)
                    final_model = response.model
                    if response.tool_calls and allow_tools:
                        await self._run_tool_round(
                            db,
                            scope,
                            prep,
                            response,
                            round_index,
                            trading_service=trading_service,
                        )
                        continue
                    final_text = response.text
                    break
                final_text = self._safety_filter_answer(final_text)
                self._cache_set(
                    prep["cache_key"],
                    {
                        "text": final_text,
                        "model": final_model,
                        "tools_used": list(prep["tools_used"]),
                    },
                )
        except AIClientError as exc:
            self._cleanup_failed_ask(
                db,
                scope,
                prep,
                tokens_in=int(prep["tokens_in"]),
                tokens_out=int(prep["tokens_out"]),
            )
            raise AICompanionUnavailable("The AI service did not answer. Try again later.") from exc
        except BaseException:
            self._cleanup_failed_ask(
                db,
                scope,
                prep,
                tokens_in=int(prep["tokens_in"]),
                tokens_out=int(prep["tokens_out"]),
            )
            raise
        return self._store_ask_reply(
            db,
            scope,
            prep,
            final_text=final_text,
            final_model=final_model,
        )

    # ------------------------------------------------------------ summary

    async def summarize_conversation(
        self, db: Session, scope: TenantScope, conversation_id: int
    ) -> AiConversation | None:
        """Summarize older turns so the prompt keeps only the recent window."""
        conversation = self.get_conversation(db, scope, conversation_id)
        if conversation is None:
            return None
        keep = max(2, int(self.settings.ai_companion_history_turns) * 2)
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(AiMessage)
            .where(
                AiMessage.tenant_id == scope.tenant_id,
                AiMessage.conversation_id == conversation.id,
            )
            .order_by(AiMessage.created_at.desc(), AiMessage.id.desc())
            .limit(200)
        ).all()
        rows = list(reversed(rows))
        if len(rows) <= keep:
            return conversation
        old = rows[:-keep]
        last_old = old[-1]
        updated = conversation.summary_updated_at
        if conversation.summary and updated is not None:
            aware = updated if updated.tzinfo else updated.replace(tzinfo=UTC)
            created = last_old.created_at
            if created is not None and created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created is not None and created <= aware:
                return conversation
        client = self.client_for(db, scope)
        if not client.is_configured():
            return conversation
        lines = [
            f"{row.role}: {row.content}"
            for row in old
            if row.role in {"user", "assistant"} and row.content
        ]
        transcript = "\n".join(lines)[-4000:]
        if not transcript:
            return conversation
        prompt = [
            {
                "role": "system",
                "content": (
                    "Summarize the earlier conversation in a few short sentences. "
                    "Keep facts and decisions only. Do not add new facts."
                ),
            },
            {"role": "user", "content": transcript},
        ]
        try:
            response = await client.respond(prompt, tools=None, max_output_tokens=200)
        except AIClientError:
            return conversation
        summary_text = (response.text or "").strip()[:2000]
        if not summary_text:
            return conversation
        conversation.summary = summary_text
        conversation.summary_updated_at = datetime.now(UTC)
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        return conversation

    # ------------------------------------------------------ preferences/education

    @staticmethod
    def _preference_conditions(scope: TenantScope) -> list[Any]:
        conditions: list[Any] = [AiUserPreference.tenant_id == scope.tenant_id]
        if scope.actor_user_id is None:
            conditions.append(AiUserPreference.user_id.is_(None))
        else:
            conditions.append(AiUserPreference.user_id == scope.actor_user_id)
        return conditions

    @staticmethod
    def _progress_conditions(scope: TenantScope) -> list[Any]:
        conditions: list[Any] = [AiLearningProgress.tenant_id == scope.tenant_id]
        if scope.actor_user_id is None:
            conditions.append(AiLearningProgress.user_id.is_(None))
        else:
            conditions.append(AiLearningProgress.user_id == scope.actor_user_id)
        return conditions

    def _preference_payload(self, row: AiUserPreference | None) -> dict[str, Any]:
        default_voice = self.voice_default()
        if row is None:
            return {
                "enabled": True,
                "personality": "mentor",
                "knowledge_level": "beginner",
                "proactive_enabled": False,
                "voice_enabled": True,
                "voice_name": default_voice,
                "voice_speed": 1.0,
                "voice_muted": False,
            }
        voice_speed = float(row.voice_speed or 1.0)
        minimum, maximum = self.voice_speed_bounds()
        voice_speed = min(maximum, max(minimum, voice_speed))
        return {
            "enabled": bool(row.enabled),
            "personality": row.personality,
            "knowledge_level": row.knowledge_level,
            "proactive_enabled": bool(row.proactive_enabled),
            "voice_enabled": bool(row.voice_enabled),
            "voice_name": str(row.voice_name or "").strip() or default_voice,
            "voice_speed": voice_speed,
            "voice_muted": bool(row.voice_muted),
        }

    def get_preferences(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        row = db.scalar(select(AiUserPreference).where(*self._preference_conditions(scope)))
        return self._preference_payload(row)

    @staticmethod
    def _preference_level(preferences: dict[str, Any]) -> str:
        level = preferences.get("knowledge_level")
        return level if level in KNOWLEDGE_LEVELS else "beginner"

    def _stored_knowledge_level(self, db: Session, scope: TenantScope) -> str:
        return self._preference_level(self.get_preferences(db, scope))

    def update_preferences(
        self,
        db: Session,
        scope: TenantScope,
        *,
        personality: str | None = None,
        knowledge_level: str | None = None,
        proactive_enabled: bool | None = None,
        voice_enabled: bool | None = None,
        voice_name: str | None = None,
        voice_speed: float | None = None,
        voice_muted: bool | None = None,
    ) -> dict[str, Any]:
        if personality is not None and personality not in PERSONALITIES:
            raise AICompanionInputError(f"Unknown personality: {personality}")
        if knowledge_level is not None and knowledge_level not in KNOWLEDGE_LEVELS:
            raise AICompanionInputError(f"Unknown knowledge level: {knowledge_level}")
        if voice_name is not None:
            voice_name = self._resolve_voice(voice_name)
        if voice_speed is not None:
            voice_speed = self._resolve_speed(voice_speed)
        set_database_tenant(db, scope.tenant_id)
        row = db.scalar(select(AiUserPreference).where(*self._preference_conditions(scope)))
        if row is None:
            row = AiUserPreference(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                enabled=True,
                personality="mentor",
                knowledge_level="beginner",
                proactive_enabled=False,
                voice_enabled=True,
                voice_name="",
                voice_speed=1.0,
                voice_muted=False,
            )
        if personality is not None:
            row.personality = personality
        if knowledge_level is not None:
            row.knowledge_level = knowledge_level
        if proactive_enabled is not None:
            row.proactive_enabled = bool(proactive_enabled)
        if voice_enabled is not None:
            row.voice_enabled = bool(voice_enabled)
        if voice_name is not None:
            row.voice_name = voice_name
        if voice_speed is not None:
            row.voice_speed = float(voice_speed)
        if voice_muted is not None:
            row.voice_muted = bool(voice_muted)
        row.updated_at = datetime.now(UTC)
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._preference_payload(row)

    @staticmethod
    def _normalize_level(level: str | None, fallback: str) -> str:
        value = str(level or "").strip().lower() or str(fallback or "beginner")
        if value not in KNOWLEDGE_LEVELS:
            raise AICompanionInputError(f"Unknown knowledge level: {level}")
        return value

    @staticmethod
    def _progress_payload(row: AiLearningProgress) -> dict[str, Any]:
        attempts = int(row.attempts or 0)
        correct = int(row.correct or 0)
        return {
            "topic": row.topic,
            "level": row.level,
            "attempts": attempts,
            "correct": correct,
            "percent": round(correct / attempts * 100.0, 1) if attempts else 0.0,
            "last_seen_at": _iso(row.last_seen_at),
        }

    def list_progress(self, db: Session, scope: TenantScope, *, topic: str | None = None) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        statement = select(AiLearningProgress).where(*self._progress_conditions(scope))
        if topic:
            key = str(topic).strip().lower().replace("-", "_").replace(" ", "_")
            statement = statement.where(AiLearningProgress.topic == key)
        rows = db.scalars(
            statement.order_by(AiLearningProgress.last_seen_at.desc(), AiLearningProgress.id.desc())
        ).all()
        return [self._progress_payload(row) for row in rows]

    def _progress_for_topic(self, db: Session, scope: TenantScope, topic: str) -> dict[str, Any] | None:
        set_database_tenant(db, scope.tenant_id)
        row = db.scalar(
            select(AiLearningProgress).where(
                *self._progress_conditions(scope),
                AiLearningProgress.topic == topic,
            )
        )
        return self._progress_payload(row) if row is not None else None

    def list_lessons(
        self, db: Session, scope: TenantScope, *, level: str | None = None
    ) -> dict[str, Any]:
        prefs = self.get_preferences(db, scope)
        resolved = self._normalize_level(level, self._preference_level(prefs))
        progress = {item["topic"]: item for item in self.list_progress(db, scope)}
        topics = []
        for item in list_topics():
            topics.append({
                **item,
                "progress": progress.get(item["topic"]),
            })
        return {"level": resolved, "topics": topics, "progress": list(progress.values())}

    def get_lesson(
        self,
        db: Session,
        scope: TenantScope,
        topic: str,
        *,
        level: str | None = None,
    ) -> dict[str, Any]:
        prefs = self.get_preferences(db, scope)
        resolved = self._normalize_level(level, self._preference_level(prefs))
        try:
            lesson = lesson_for(topic, resolved)
        except ValueError as exc:
            raise AICompanionNotFound(str(exc)) from exc
        return {
            "lesson": lesson,
            "progress": self._progress_for_topic(db, scope, lesson["topic"]),
        }

    def get_quiz(
        self,
        db: Session,
        scope: TenantScope,
        topic: str,
        *,
        level: str | None = None,
    ) -> dict[str, Any]:
        prefs = self.get_preferences(db, scope)
        resolved = self._normalize_level(level, self._preference_level(prefs))
        try:
            questions = quiz_for(topic, resolved)
        except ValueError as exc:
            raise AICompanionNotFound(str(exc)) from exc
        key = str(topic).strip().lower().replace("-", "_").replace(" ", "_")
        return {
            "topic": key,
            "level": resolved,
            "questions": questions,
            "progress": self._progress_for_topic(db, scope, key),
        }

    def record_quiz_answer(
        self,
        db: Session,
        scope: TenantScope,
        *,
        topic: str,
        question_id: str,
        chosen: str,
        level: str | None = None,
    ) -> dict[str, Any]:
        prefs = self.get_preferences(db, scope)
        resolved = self._normalize_level(level, self._preference_level(prefs))
        try:
            graded = grade_answer(topic, question_id, chosen)
        except ValueError as exc:
            raise AICompanionInputError(str(exc)) from exc
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        result = AiQuizResult(
            tenant_id=scope.tenant_id,
            user_id=scope.actor_user_id,
            topic=graded["topic"],
            question_id=graded["question_id"],
            chosen=graded["chosen"],
            correct=bool(graded["correct"]),
            created_at=now,
        )
        db.add(result)
        progress = db.scalar(
            select(AiLearningProgress).where(
                *self._progress_conditions(scope),
                AiLearningProgress.topic == graded["topic"],
            )
        )
        if progress is None:
            progress = AiLearningProgress(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                topic=graded["topic"],
                level=resolved,
                attempts=0,
                correct=0,
            )
        progress.level = resolved
        progress.attempts = int(progress.attempts or 0) + 1
        progress.correct = int(progress.correct or 0) + (1 if graded["correct"] else 0)
        progress.last_seen_at = now
        db.add(progress)
        db.commit()
        db.refresh(result)
        db.refresh(progress)
        return {
            **graded,
            "result_id": result.id,
            "progress": self._progress_payload(progress),
        }

    # --------------------------------------------------------------- course

    @staticmethod
    def _course_conditions(scope: TenantScope) -> list[Any]:
        return [
            AiCourseProgress.tenant_id == scope.tenant_id,
            AiCourseProgress.user_id == int(scope.actor_user_id or 0),
            AiCourseProgress.course_id == COURSE_ID,
        ]

    def _course_row(
        self,
        db: Session,
        scope: TenantScope,
        module_id: str,
        *,
        lock: bool = False,
    ) -> AiCourseProgress | None:
        set_database_tenant(db, scope.tenant_id)
        statement = select(AiCourseProgress).where(
            *self._course_conditions(scope),
            AiCourseProgress.module_id == module_id,
        )
        if lock:
            statement = statement.with_for_update()
        return db.scalar(statement)

    @staticmethod
    def _course_payload(row: AiCourseProgress | None, module_id: str) -> dict[str, Any]:
        if row is None:
            return {
                "module_id": module_id,
                "status": "not_started",
                "current_lesson_id": None,
                "best_score": 0,
                "attempts": 0,
                "last_viewed_at": None,
                "started_at": None,
                "completed_at": None,
            }
        return {
            "module_id": row.module_id,
            "status": row.status,
            "current_lesson_id": row.current_lesson_id,
            "best_score": int(row.best_score or 0),
            "attempts": int(row.attempts or 0),
            "last_viewed_at": _iso(row.last_viewed_at),
            "started_at": _iso(row.started_at),
            "completed_at": _iso(row.completed_at),
        }

    @staticmethod
    def _module_or_error(module_id: str) -> dict[str, Any]:
        module = _COURSE_MODULES_BY_ID.get(str(module_id or "").strip())
        if module is None:
            raise AICompanionNotFound(f"Unknown module: {module_id}")
        return module

    @staticmethod
    def _next_course_lesson(
        module: dict[str, Any], current_lesson_id: str | None, status: str
    ) -> str | None:
        lesson_ids = [lesson["id"] for lesson in module["lessons"]]
        if status == "completed" or not lesson_ids:
            return None
        if current_lesson_id in lesson_ids:
            index = lesson_ids.index(current_lesson_id) + 1
            return lesson_ids[index] if index < len(lesson_ids) else None
        return lesson_ids[0]

    def list_course(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(AiCourseProgress).where(*self._course_conditions(scope))
        ).all()
        by_module = {row.module_id: row for row in rows}
        outline = course_outline()
        for module in outline["modules"]:
            row = by_module.get(module["id"])
            payload = self._course_payload(row, module["id"])
            module["status"] = payload["status"]
            module["best_score"] = payload["best_score"]
            module["attempts"] = payload["attempts"]
            module["current_lesson_id"] = payload["current_lesson_id"]
            module["next_lesson_id"] = self._next_course_lesson(
                _COURSE_MODULES_BY_ID[module["id"]],
                payload["current_lesson_id"],
                payload["status"],
            )
            module["progress"] = payload
        completed = sum(1 for module in outline["modules"] if module["status"] == "completed")
        return {
            **outline,
            "completed_modules": completed,
            "total_modules": len(outline["modules"]),
            "progress": [self._course_payload(row, row.module_id) for row in rows],
        }

    def get_course_lesson(
        self,
        db: Session,
        scope: TenantScope,
        lesson_id: str,
        *,
        level: str | None = None,
    ) -> dict[str, Any]:
        prefs = self.get_preferences(db, scope)
        resolved = self._normalize_level(level, self._preference_level(prefs))
        try:
            lesson = course_lesson(lesson_id, resolved)
        except ValueError as exc:
            raise AICompanionNotFound(str(exc)) from exc
        module = self._module_or_error(lesson["module_id"])
        row = self._course_row(db, scope, module["id"])
        return {
            "lesson": lesson,
            "module": {"id": module["id"], "title": module["title"]},
            "quiz": course_quiz(module["id"]),
            "progress": self._course_payload(row, module["id"]),
        }

    def set_course_progress(
        self,
        db: Session,
        scope: TenantScope,
        *,
        module_id: str,
        lesson_id: str,
    ) -> dict[str, Any]:
        module = self._module_or_error(module_id)
        try:
            lesson = course_lesson(lesson_id)
        except ValueError as exc:
            raise AICompanionNotFound(str(exc)) from exc
        if lesson["module_id"] != module["id"]:
            raise AICompanionInputError("Lesson does not belong to this module.")
        row = self._course_row(db, scope, module["id"], lock=True)
        now = datetime.now(UTC)
        if row is None:
            row = AiCourseProgress(
                tenant_id=scope.tenant_id,
                user_id=int(scope.actor_user_id or 0),
                course_id=COURSE_ID,
                module_id=module["id"],
                status="in_progress",
                started_at=now,
            )
        if row.status != "completed":
            row.status = "in_progress"
        row.current_lesson_id = lesson["lesson_id"]
        row.last_viewed_at = now
        if row.started_at is None:
            row.started_at = now
        db.add(row)
        db.commit()
        db.refresh(row)
        return {
            "module_id": module["id"],
            "lesson_id": lesson["lesson_id"],
            "progress": self._course_payload(row, module["id"]),
        }

    def submit_course_quiz(
        self,
        db: Session,
        scope: TenantScope,
        *,
        module_id: str,
        answers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        module = self._module_or_error(module_id)
        if len(answers) != len(COURSE_QUIZZES[module["id"]]):
            raise AICompanionInputError("Answer every quiz question once.")
        row = self._course_row(db, scope, module["id"], lock=True)
        try:
            result = grade_course_quiz(module["id"], answers)
        except ValueError as exc:
            raise AICompanionInputError(str(exc)) from exc
        now = datetime.now(UTC)
        if row is None:
            row = AiCourseProgress(
                tenant_id=scope.tenant_id,
                user_id=int(scope.actor_user_id or 0),
                course_id=COURSE_ID,
                module_id=module["id"],
                status="in_progress",
                started_at=now,
            )
        row.attempts = int(row.attempts or 0) + 1
        row.best_score = max(int(row.best_score or 0), int(result["score"]))
        row.last_viewed_at = now
        if row.started_at is None:
            row.started_at = now
        if result["passed"]:
            row.status = "completed"
            row.completed_at = now
        elif row.status != "completed":
            row.status = "in_progress"
        db.add(row)
        for item in result["results"]:
            db.add(
                AiQuizResult(
                    tenant_id=scope.tenant_id,
                    user_id=scope.actor_user_id,
                    topic=f"course:{module['id']}:quiz",
                    question_id=item["question_id"],
                    chosen=item["chosen"],
                    correct=bool(item["correct"]),
                    created_at=now,
                )
            )
        db.commit()
        db.refresh(row)
        return {
            **result,
            "progress": self._course_payload(row, module["id"]),
        }

    # -------------------------------------------------------------- storage

    def create_conversation(
        self,
        db: Session,
        scope: TenantScope,
        *,
        mode: str = "advice",
        personality: str = "mentor",
        title: str = "",
    ) -> AiConversation:
        if mode not in MODES:
            raise AICompanionInputError(f"Unknown mode: {mode}")
        if personality not in PERSONALITIES:
            raise AICompanionInputError(f"Unknown personality: {personality}")
        set_database_tenant(db, scope.tenant_id)
        row = AiConversation(
            tenant_id=scope.tenant_id,
            user_id=scope.actor_user_id,
            title=(title or "New conversation")[:120],
            mode=mode,
            personality=personality,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    @staticmethod
    def _conversation_conditions(scope: TenantScope) -> list[Any]:
        conditions: list[Any] = [AiConversation.tenant_id == scope.tenant_id]
        if scope.actor_user_id is None:
            conditions.append(AiConversation.user_id.is_(None))
        else:
            conditions.append(AiConversation.user_id == scope.actor_user_id)
        return conditions

    def get_conversation(self, db: Session, scope: TenantScope, conversation_id: int) -> AiConversation | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(AiConversation).where(
                AiConversation.id == int(conversation_id),
                *self._conversation_conditions(scope),
            )
        )

    def list_conversations(self, db: Session, scope: TenantScope, *, limit: int = 20) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(AiConversation)
            .where(
                *self._conversation_conditions(scope),
                AiConversation.archived_at.is_(None),
            )
            .order_by(AiConversation.updated_at.desc(), AiConversation.id.desc())
            .limit(max(1, int(limit)))
        ).all()
        return [
            {
                "id": row.id,
                "title": row.title,
                "mode": row.mode,
                "personality": row.personality,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }
            for row in rows
        ]

    def list_messages(self, db: Session, scope: TenantScope, conversation_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
        if self.get_conversation(db, scope, conversation_id) is None:
            return []
        set_database_tenant(db, scope.tenant_id)
        # Take the newest messages first, then put them back in time order,
        # so the page never freezes on the oldest messages.
        rows = db.scalars(
            select(AiMessage)
            .join(AiConversation, AiMessage.conversation_id == AiConversation.id)
            .where(
                AiMessage.tenant_id == scope.tenant_id,
                AiMessage.conversation_id == int(conversation_id),
                *self._conversation_conditions(scope),
            )
            .order_by(AiMessage.created_at.desc(), AiMessage.id.desc())
            .limit(max(1, int(limit)))
        ).all()
        rows = list(reversed(rows))
        return [
            {
                "id": row.id,
                "role": row.role,
                "content": row.content,
                "mode": row.mode,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]

    def append_message(
        self,
        db: Session,
        scope: TenantScope,
        conversation_id: int,
        *,
        role: str,
        content: str,
        mode: str = "advice",
        model: str | None = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
        tools_used: list[str] | None = None,
        sources: list[str] | None = None,
        idempotency_key: str | None = None,
        error_code: str | None = None,
    ) -> AiMessage:
        set_database_tenant(db, scope.tenant_id)
        row = AiMessage(
            tenant_id=scope.tenant_id,
            conversation_id=int(conversation_id),
            role=role,
            content=content,
            mode=mode,
            model=model,
            tokens_in=int(tokens_in),
            tokens_out=int(tokens_out),
            tools_used_json=json.dumps(list(tools_used or [])),
            sources_json=json.dumps(list(sources or [])),
            idempotency_key=idempotency_key,
            error_code=error_code,
        )
        db.add(row)
        conversation = self.get_conversation(db, scope, conversation_id)
        if conversation is not None:
            conversation.updated_at = datetime.now(UTC)
            db.add(conversation)
        db.commit()
        db.refresh(row)
        return row

    def _history(
        self, db: Session, scope: TenantScope, conversation_id: int, *, limit: int = 40
    ) -> list[dict[str, str]]:
        rows = self.list_messages(db, scope, conversation_id, limit=limit)
        return [{"role": row["role"], "content": row["content"]} for row in rows if row["role"] in {"user", "assistant"}]

    # ------------------------------------------------------- idempotency

    # --------------------------------------------------------------- cache

    @staticmethod
    def _cache_key(
        scope: TenantScope,
        *,
        conversation_id: int | None,
        mode: str,
        personality: str,
        knowledge_level: str,
        text: str,
        context: dict[str, Any],
        history: list[dict[str, str]],
        summary: str,
    ) -> str:
        # ``generated_at`` and the quota countdown change on every call. Keep
        # the verified facts only, so a repeated question inside the TTL can
        # hit the cache.
        stable_context = {
            key: value for key, value in context.items() if key != "generated_at"
        }
        limits = stable_context.get("limits")
        if isinstance(limits, dict):
            stable_context["limits"] = {
                key: value for key, value in limits.items() if key != "messages_left_today"
            }
        payload = {
            "tenant": scope.tenant_id,
            "user": scope.actor_user_id,
            "conversation": conversation_id,
            "mode": mode,
            "personality": personality,
            "knowledge": knowledge_level,
            "message": text,
            "context": stable_context,
            "history": history,
            "summary": summary,
        }
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _cache_get(self, key: str) -> dict[str, Any] | None:
        ttl = int(getattr(self.settings, "ai_companion_cache_seconds", 0) or 0)
        if ttl <= 0:
            return None
        entry = self._cache.get(key)
        if entry is None:
            return None
        if (time.monotonic() - entry[0]) > ttl:
            self._cache.pop(key, None)
            return None
        return entry[1]

    def _cache_set(self, key: str, value: dict[str, Any]) -> None:
        ttl = int(getattr(self.settings, "ai_companion_cache_seconds", 0) or 0)
        if ttl <= 0:
            return
        now = time.monotonic()
        if len(self._cache) >= 256:
            self._cache = {
                item_key: item for item_key, item in self._cache.items() if now - item[0] <= ttl
            }
            while len(self._cache) >= 256:
                self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (now, dict(value))

    @staticmethod
    def _stored_key(scope: TenantScope, idempotency_key: str | None) -> str | None:
        key = (idempotency_key or "").strip()
        if not key:
            return None
        return f"{scope.actor_user_id}:{key}"[:128]

    def _claim_idempotency_key(
        self, db: Session, scope: TenantScope, idempotency_key: str
    ) -> tuple[bool, AiIdempotencyKey | None]:
        stored = self._stored_key(scope, idempotency_key)
        if not stored:
            return True, None
        set_database_tenant(db, scope.tenant_id)
        row = AiIdempotencyKey(
            tenant_id=scope.tenant_id,
            idempotency_key=stored,
            status="PENDING",
        )
        db.add(row)
        try:
            db.commit()
            db.refresh(row)
            return True, row
        except IntegrityError:
            db.rollback()
            return False, None

    def _release_idempotency_claim(self, db: Session, claim_row: AiIdempotencyKey | None) -> None:
        if claim_row is None:
            return
        try:
            claim_id = claim_row.id
            set_database_tenant(db, claim_row.tenant_id)
            db.execute(delete(AiIdempotencyKey).where(AiIdempotencyKey.id == claim_id))
            db.commit()
        except Exception:
            db.rollback()

    def _complete_idempotency_claim(
        self,
        db: Session,
        claim_row: AiIdempotencyKey | None,
        *,
        conversation_id: int,
        message_id: int,
    ) -> None:
        if claim_row is None:
            return
        set_database_tenant(db, claim_row.tenant_id)
        db.execute(
            update(AiIdempotencyKey)
            .where(AiIdempotencyKey.id == claim_row.id)
            .values(
                status="COMPLETE",
                conversation_id=int(conversation_id),
                message_id=int(message_id),
                updated_at=datetime.now(UTC),
            )
        )
        db.commit()

    def _find_reply_by_key(
        self, db: Session, scope: TenantScope, idempotency_key: str
    ) -> AiMessage | None:
        set_database_tenant(db, scope.tenant_id)
        statement = (
            select(AiMessage)
            .join(AiConversation, AiMessage.conversation_id == AiConversation.id)
            .where(
                *self._conversation_conditions(scope),
                AiMessage.tenant_id == scope.tenant_id,
                AiMessage.role == "assistant",
                AiMessage.idempotency_key == self._stored_key(scope, idempotency_key),
            )
            .order_by(AiMessage.id.desc())
            .limit(1)
        )
        return db.scalar(statement)

    def _reply_payload(self, message: AiMessage) -> dict[str, Any]:
        try:
            tools_used = json.loads(message.tools_used_json or "[]")
        except ValueError:
            tools_used = []
        try:
            sources = json.loads(message.sources_json or "[]")
        except ValueError:
            sources = []
        source_list = sources if isinstance(sources, list) else []
        return {
            "conversation_id": message.conversation_id,
            "message_id": message.id,
            "answer": message.content,
            "model": message.model or "",
            "tokens_in": int(message.tokens_in or 0),
            "tokens_out": int(message.tokens_out or 0),
            "tools_used": tools_used if isinstance(tools_used, list) else [],
            "sources": source_list,
            "sources_json": message.sources_json or json.dumps(source_list),
            "as_of": _iso(message.created_at),
        }

    # ---------------------------------------------------------- quota use

    def _monthly_limit(self, db: Session, scope: TenantScope) -> tuple[str, int]:
        set_database_tenant(db, scope.tenant_id)
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        plan_code = str(entitlement.plan_code or "PAPER").upper() if entitlement is not None else "PAPER"
        try:
            stored = json.loads(entitlement.limits_json or "{}") if entitlement is not None else {}
        except ValueError:
            stored = {}
        limit = int(stored.get("ai_messages_per_month") or 0) if isinstance(stored, dict) else 0
        if limit <= 0:
            # A missing stored limit must not mean unlimited. Fall back to the
            # plan catalog for the message limit.
            limit = int(limits_for(plan_code).get("ai_messages_per_month", 0) or 0)
        return plan_code, limit

    def _reserve_daily(self, db: Session, scope: TenantScope, limit: int) -> tuple[bool, int, datetime]:
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        today = now.date()
        resets_at = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        row = self._today_usage(db, scope)
        if row is None:
            row = AiUsageRecord(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                period_day=today,
                period_month=today.strftime("%Y-%m"),
                messages=0,
                tokens_in=0,
                tokens_out=0,
                failed_requests=0,
            )
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
            row = self._today_usage(db, scope)
            if row is None:
                return False, 0, resets_at
        row_id = row.id
        statement = update(AiUsageRecord).where(AiUsageRecord.id == row_id)
        if limit > 0:
            statement = statement.where(AiUsageRecord.messages + 1 <= limit)
        result = db.execute(statement.values(messages=AiUsageRecord.messages + 1, updated_at=now))
        if result.rowcount == 0:
            db.rollback()
            used = db.scalar(select(AiUsageRecord.messages).where(AiUsageRecord.id == row_id)) or 0
            return False, int(used), resets_at
        db.commit()
        return True, 0, resets_at

    def _release_failed(
        self,
        db: Session,
        scope: TenantScope,
        *,
        reserved: bool,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> None:
        """Give back the daily message reservation and count a failed call."""
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        today = now.date()
        row = self._today_usage(db, scope)
        if row is None:
            row = AiUsageRecord(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                period_day=today,
                period_month=today.strftime("%Y-%m"),
                messages=0,
                tokens_in=0,
                tokens_out=0,
                failed_requests=0,
            )
            db.add(row)
        if reserved:
            row.messages = max(0, int(row.messages or 0) - 1)
        row.failed_requests = int(row.failed_requests or 0) + 1
        row.tokens_in = int(row.tokens_in or 0) + max(0, int(tokens_in))
        row.tokens_out = int(row.tokens_out or 0) + max(0, int(tokens_out))
        row.updated_at = now
        db.add(row)
        db.commit()

    def _record_success(self, db: Session, scope: TenantScope, *, tokens_in: int = 0, tokens_out: int = 0) -> None:
        """The platform reservation already counted the message. Add tokens only."""
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        today = now.date()
        row = self._today_usage(db, scope)
        if row is None:
            row = AiUsageRecord(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                period_day=today,
                period_month=today.strftime("%Y-%m"),
                messages=0,
                tokens_in=0,
                tokens_out=0,
                failed_requests=0,
            )
            db.add(row)
        row.tokens_in = int(row.tokens_in or 0) + max(0, int(tokens_in))
        row.tokens_out = int(row.tokens_out or 0) + max(0, int(tokens_out))
        row.updated_at = now
        db.add(row)
        db.commit()

    # --------------------------------------------------------------- voice

    def voice_flag_enabled(self) -> bool:
        return bool(getattr(self.settings, "ai_companion_voice_enabled", False))

    def voice_client(self) -> VoiceClient:
        return VoiceClient(self.settings)

    def voice_available(self) -> bool:
        return bool(self.is_enabled() and self.voice_flag_enabled() and self.voice_client().is_configured())

    def _plan_code_for(self, db: Session, scope: TenantScope) -> str:
        set_database_tenant(db, scope.tenant_id)
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        return str(entitlement.plan_code or "PAPER").upper() if entitlement is not None else "PAPER"

    def _voice_access(self, db: Session, scope: TenantScope) -> str | None:
        if not self.voice_available():
            return None
        set_database_tenant(db, scope.tenant_id)
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        if entitlement is None:
            return "full"
        if has_feature(entitlement, "ai.companion"):
            return "full"
        if str(entitlement.plan_code or "PAPER").upper() == "PAPER":
            return "trial"
        return None

    def _require_voice_access(self, db: Session, scope: TenantScope, *, allow_trial: bool = True) -> str:
        if not self.voice_available():
            raise AICompanionUnavailable("Voice is not enabled.")
        access = self._voice_access(db, scope)
        if access == "full":
            return "full"
        if access == "trial" and allow_trial:
            return "trial"
        raise PlanRequired("ai.companion", required_plans_for("ai.companion"))

    def voice_voices(self) -> list[str]:
        raw = str(getattr(self.settings, "ai_companion_voice_voices", "") or "").replace("\n", ",")
        voices = [item.strip() for item in raw.split(",") if item.strip()]
        return list(dict.fromkeys(voices)) or ["alloy"]

    def voice_default(self) -> str:
        voices = self.voice_voices()
        chosen = str(getattr(self.settings, "ai_companion_voice_default", "") or "").strip()
        return chosen if chosen in voices else voices[0]

    def voice_speed_bounds(self) -> tuple[float, float]:
        minimum = max(0.25, float(getattr(self.settings, "ai_companion_voice_speed_min", 0.5) or 0.5))
        maximum = min(4.0, float(getattr(self.settings, "ai_companion_voice_speed_max", 2.0) or 2.0))
        if maximum < minimum:
            maximum = minimum
        return minimum, maximum

    def voice_daily_seconds_limit(self, plan_code: str) -> int:
        code = (plan_code or "PAPER").upper()
        if code in {"DESK", "ENTERPRISE"}:
            return int(getattr(self.settings, "ai_companion_voice_daily_seconds_desk", 900))
        if code == "TRADER":
            return int(getattr(self.settings, "ai_companion_voice_daily_seconds_trader", 300))
        return int(getattr(self.settings, "ai_companion_voice_daily_seconds_paper", 60))

    def voice_monthly_character_limit(self, plan_code: str) -> int:
        code = (plan_code or "PAPER").upper()
        if code in {"DESK", "ENTERPRISE"}:
            return int(getattr(self.settings, "ai_companion_voice_monthly_characters_desk", 90000))
        if code == "TRADER":
            return int(getattr(self.settings, "ai_companion_voice_monthly_characters_trader", 30000))
        return int(getattr(self.settings, "ai_companion_voice_monthly_characters_paper", 3000))

    def voice_options(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        plan_code = self._plan_code_for(db, scope)
        access = self._voice_access(db, scope)
        minimum, maximum = self.voice_speed_bounds()
        return {
            "available": bool(access),
            "access": access or "none",
            "trial": access == "trial",
            "voices": self.voice_voices(),
            "default_voice": self.voice_default(),
            "speed_min": minimum,
            "speed_max": maximum,
            "max_audio_seconds": int(getattr(self.settings, "ai_companion_voice_max_audio_seconds", 60)),
            "daily_seconds_limit": int(self.voice_daily_seconds_limit(plan_code)),
            "monthly_characters_limit": int(self.voice_monthly_character_limit(plan_code)),
        }

    def _resolve_voice(self, voice_name: str | None) -> str:
        voices = self.voice_voices()
        chosen = str(voice_name or "").strip() or self.voice_default()
        if chosen not in voices:
            raise AICompanionInputError("Unknown voice choice.")
        return chosen

    def _resolve_speed(self, speed: float | int | str | None) -> float:
        minimum, maximum = self.voice_speed_bounds()
        if speed is None or str(speed).strip() == "":
            return 1.0
        try:
            value = float(speed)
        except (TypeError, ValueError) as exc:
            raise AICompanionInputError("Speaking speed must be a number.") from exc
        if not math.isfinite(value) or value < minimum - 1e-9 or value > maximum + 1e-9:
            raise AICompanionInputError(f"Speaking speed must be between {minimum:g} and {maximum:g}.")
        return round(value, 2)

    def _validate_voice_audio(self, audio: bytes, content_type: str | None, filename: str | None) -> tuple[str, str]:
        if not audio:
            raise AICompanionInputError("Record a voice clip first.")
        max_bytes = int(getattr(self.settings, "ai_companion_voice_max_audio_bytes", 10_000_000))
        if len(audio) > max_bytes:
            raise AICompanionInputError("Voice clip is too large.")
        mime = str(content_type or "").split(";")[0].strip().lower()
        extensions = {
            "audio/webm": ".webm",
            "audio/ogg": ".ogg",
            "audio/wav": ".wav",
            "audio/x-wav": ".wav",
            "audio/mpeg": ".mp3",
            "audio/mp3": ".mp3",
            "audio/mp4": ".m4a",
            "audio/m4a": ".m4a",
            "audio/flac": ".flac",
        }
        extension = extensions.get(mime)
        if extension is None:
            raise AICompanionInputError("Use a WebM, OGG, WAV, MP3, M4A or FLAC voice clip.")
        return mime, "voice" + extension

    def _voice_clip_seconds(self, duration_ms: int | str | None) -> int:
        max_seconds = max(1, int(getattr(self.settings, "ai_companion_voice_max_audio_seconds", 60)))
        try:
            milliseconds = int(duration_ms or 0)
        except (TypeError, ValueError) as exc:
            raise AICompanionInputError("Voice clip duration is missing.") from exc
        if milliseconds <= 0:
            raise AICompanionInputError("Voice clip duration is missing.")
        if milliseconds > max_seconds * 1000 + 500:
            raise AICompanionInputError(f"Keep each voice clip under {max_seconds} seconds.")
        return max(1, min(max_seconds, math.ceil(milliseconds / 1000)))

    def _voice_today_row(self, db: Session, scope: TenantScope, *, create: bool = False) -> AiUsageRecord | None:
        row = self._today_usage(db, scope)
        if row is not None or not create:
            return row
        set_database_tenant(db, scope.tenant_id)
        today = datetime.now(UTC).date()
        row = AiUsageRecord(
            tenant_id=scope.tenant_id,
            user_id=scope.actor_user_id,
            period_day=today,
            period_month=today.strftime("%Y-%m"),
            messages=0,
            tokens_in=0,
            tokens_out=0,
            failed_requests=0,
            voice_seconds=0,
            voice_characters=0,
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        return self._today_usage(db, scope)

    def _reserve_voice_seconds(
        self, db: Session, scope: TenantScope, seconds: int, limit: int
    ) -> tuple[bool, int, datetime]:
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        today = now.date()
        resets_at = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        amount = max(0, int(seconds))
        row = self._voice_today_row(db, scope, create=True)
        if row is None:
            return False, 0, resets_at
        row_id = row.id
        statement = update(AiUsageRecord).where(AiUsageRecord.id == row_id)
        if limit > 0:
            statement = statement.where(func.coalesce(AiUsageRecord.voice_seconds, 0) + amount <= limit)
        result = db.execute(
            statement.values(
                voice_seconds=func.coalesce(AiUsageRecord.voice_seconds, 0) + amount,
                updated_at=now,
            )
        )
        if result.rowcount == 0:
            db.rollback()
            used = db.scalar(select(AiUsageRecord.voice_seconds).where(AiUsageRecord.id == row_id)) or 0
            return False, int(used), resets_at
        db.commit()
        used = db.scalar(select(AiUsageRecord.voice_seconds).where(AiUsageRecord.id == row_id)) or 0
        return True, int(used), resets_at

    def _refund_voice_seconds(self, db: Session, scope: TenantScope, seconds: int) -> None:
        set_database_tenant(db, scope.tenant_id)
        row = self._today_usage(db, scope)
        if row is None:
            return
        row.voice_seconds = max(0, int(row.voice_seconds or 0) - max(0, int(seconds)))
        row.updated_at = datetime.now(UTC)
        db.add(row)
        db.commit()

    def _voice_month_characters_used(self, db: Session, scope: TenantScope) -> int:
        set_database_tenant(db, scope.tenant_id)
        month = datetime.now(UTC).strftime("%Y-%m")
        return int(
            db.scalar(
                select(func.coalesce(func.sum(AiUsageRecord.voice_characters), 0)).where(
                    AiUsageRecord.tenant_id == scope.tenant_id,
                    AiUsageRecord.period_month == month,
                )
            )
            or 0
        )

    def _reserve_voice_characters(
        self, db: Session, scope: TenantScope, characters: int, limit: int
    ) -> tuple[bool, int, datetime]:
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        if now.month == 12:
            resets_at = datetime(now.year + 1, 1, 1, tzinfo=UTC)
        else:
            resets_at = datetime(now.year, now.month + 1, 1, tzinfo=UTC)
        amount = max(0, int(characters))
        used = self._voice_month_characters_used(db, scope)
        if limit > 0 and used + amount > limit:
            return False, used, resets_at
        row = self._voice_today_row(db, scope, create=True)
        if row is None:
            return False, used, resets_at
        row.voice_characters = int(row.voice_characters or 0) + amount
        row.updated_at = now
        db.add(row)
        db.commit()
        return True, used + amount, resets_at

    def _refund_voice_characters(self, db: Session, scope: TenantScope, characters: int) -> None:
        set_database_tenant(db, scope.tenant_id)
        row = self._today_usage(db, scope)
        if row is None:
            return
        row.voice_characters = max(0, int(row.voice_characters or 0) - max(0, int(characters)))
        row.updated_at = datetime.now(UTC)
        db.add(row)
        db.commit()

    def _record_voice_failure(self, db: Session, scope: TenantScope) -> None:
        set_database_tenant(db, scope.tenant_id)
        row = self._voice_today_row(db, scope, create=True)
        if row is None:
            return
        row.failed_requests = int(row.failed_requests or 0) + 1
        row.updated_at = datetime.now(UTC)
        db.add(row)
        db.commit()

    def voice_usage_snapshot(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        plan_code = self._plan_code_for(db, scope)
        today = self._today_usage(db, scope)
        now = datetime.now(UTC)
        seconds_today = int(today.voice_seconds or 0) if today is not None else 0
        seconds_limit = self.voice_daily_seconds_limit(plan_code)
        characters_month = self._voice_month_characters_used(db, scope)
        characters_limit = self.voice_monthly_character_limit(plan_code)
        if now.month == 12:
            month_reset = datetime(now.year + 1, 1, 1, tzinfo=UTC)
        else:
            month_reset = datetime(now.year, now.month + 1, 1, tzinfo=UTC)
        day_reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        return {
            "plan": plan_code,
            "seconds_today": seconds_today,
            "seconds_per_day": seconds_limit,
            "seconds_left_today": max(0, seconds_limit - seconds_today) if seconds_limit > 0 else 0,
            "seconds_resets_at": _iso(day_reset),
            "characters_month": characters_month,
            "characters_per_month": characters_limit,
            "characters_left_month": max(0, characters_limit - characters_month) if characters_limit > 0 else 0,
            "characters_resets_at": _iso(month_reset),
        }

    async def voice_ask(
        self,
        db: Session,
        scope: TenantScope,
        *,
        audio: bytes,
        content_type: str | None,
        filename: str | None,
        duration_ms: int | str | None,
        conversation_id: int | None = None,
        mode: str = "advice",
        personality: str = "mentor",
        knowledge_level: str | None = None,
        voice_name: str | None = None,
        speed: float | None = None,
        idempotency_key: str | None = None,
        trading_service: Any = None,
    ) -> dict[str, Any]:
        """One full voice turn through the Beacon server: STT, companion ask, TTS."""
        access = self._require_voice_access(db, scope, allow_trial=True)
        plan_code = self._plan_code_for(db, scope)
        mime, clean_filename = self._validate_voice_audio(audio, content_type, filename)
        seconds = self._voice_clip_seconds(duration_ms)
        chosen_voice = self._resolve_voice(voice_name)
        chosen_speed = self._resolve_speed(speed)
        daily_limit = self.voice_daily_seconds_limit(plan_code)
        allowed, used, resets_at = self._reserve_voice_seconds(db, scope, seconds, daily_limit)
        if not allowed:
            raise QuotaExceeded("ai_voice_seconds_per_day", daily_limit, used, resets_at)
        client = self.voice_client()
        try:
            transcript = await client.transcribe(audio, filename=clean_filename, content_type=mime)
        except Exception as exc:
            self._refund_voice_seconds(db, scope, seconds)
            self._record_voice_failure(db, scope)
            if isinstance(exc, VoiceError) and str(exc) == NO_SPEECH_MESSAGE:
                raise AICompanionInputError(NO_SPEECH_MESSAGE) from exc
            raise AICompanionUnavailable("The speech service did not answer. Try again later.") from exc
        try:
            reply = await self.ask(
                db,
                scope,
                message=transcript,
                conversation_id=conversation_id,
                mode=mode,
                personality=personality,
                knowledge_level=knowledge_level,
                idempotency_key=idempotency_key,
                trading_service=trading_service,
            )
        except BaseException:
            self._refund_voice_seconds(db, scope, seconds)
            raise
        answer = str(reply.get("answer") or "")
        characters = len(answer)
        character_limit = self.voice_monthly_character_limit(plan_code)
        chars_allowed, _chars_used, _chars_reset = self._reserve_voice_characters(
            db, scope, characters, character_limit
        )
        audio_base64 = ""
        audio_mime = ""
        speech_error = ""
        if not chars_allowed:
            speech_error = "Voice playback limit reached for this month."
        else:
            try:
                audio_bytes, audio_mime = await client.speak(answer, voice=chosen_voice, speed=chosen_speed)
                audio_base64 = base64.b64encode(audio_bytes).decode("ascii")
            except Exception:
                self._refund_voice_characters(db, scope, characters)
                self._record_voice_failure(db, scope)
                speech_error = "The speech service did not answer. Try again later."
        return {
            **reply,
            "transcript": transcript,
            "audio_base64": audio_base64,
            "audio_mime": audio_mime,
            "voice": chosen_voice,
            "speed": chosen_speed,
            "voice_seconds": seconds,
            "voice_characters": characters if chars_allowed else 0,
            "speech_error": speech_error,
            "voice_access": access,
            "voice_usage": self.voice_usage_snapshot(db, scope),
        }

    async def speak_text(
        self,
        db: Session,
        scope: TenantScope,
        *,
        text: str,
        voice_name: str | None = None,
        speed: float | None = None,
    ) -> dict[str, Any]:
        """Speak a text answer through the provider for a paid voice plan."""
        access = self._require_voice_access(db, scope, allow_trial=False)
        if access != "full":
            raise PlanRequired("ai.companion", required_plans_for("ai.companion"))
        clean = (text or "").strip()
        max_chars = int(getattr(self.settings, "ai_companion_voice_max_text_chars", 4096))
        if not clean:
            raise AICompanionInputError("Write a message before speaking.")
        if len(clean) > max_chars:
            raise AICompanionInputError(f"Keep the spoken text under {max_chars} characters.")
        chosen_voice = self._resolve_voice(voice_name)
        chosen_speed = self._resolve_speed(speed)
        plan_code = self._plan_code_for(db, scope)
        character_limit = self.voice_monthly_character_limit(plan_code)
        allowed, used, resets_at = self._reserve_voice_characters(
            db, scope, len(clean), character_limit
        )
        if not allowed:
            raise QuotaExceeded("ai_voice_characters_per_month", character_limit, used, resets_at)
        client = self.voice_client()
        try:
            audio, audio_mime = await client.speak(clean, voice=chosen_voice, speed=chosen_speed)
        except Exception as exc:
            self._refund_voice_characters(db, scope, len(clean))
            self._record_voice_failure(db, scope)
            raise AICompanionUnavailable("The speech service did not answer. Try again later.") from exc
        return {
            "audio": audio,
            "audio_mime": audio_mime,
            "voice": chosen_voice,
            "speed": chosen_speed,
            "characters": len(clean),
            "voice_usage": self.voice_usage_snapshot(db, scope),
        }

    # ---------------------------------------------------------------- usage

    def usage_snapshot(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        plan_code, monthly_limit = self._monthly_limit(db, scope)
        today = self._today_usage(db, scope)
        month = datetime.now(UTC).strftime("%Y-%m")
        month_rows = db.scalars(
            select(AiUsageRecord).where(
                AiUsageRecord.tenant_id == scope.tenant_id,
                AiUsageRecord.period_month == month,
            )
        ).all()
        messages_today = int(today.messages or 0) if today is not None else 0
        messages_per_day = self.daily_message_limit(plan_code)
        tokens_in_month = sum(int(row.tokens_in or 0) for row in month_rows)
        tokens_out_month = sum(int(row.tokens_out or 0) for row in month_rows)
        tokens_month = tokens_in_month + tokens_out_month
        tokens_per_month = self.monthly_token_limit(plan_code)
        byok = self.byok_active(db, scope)
        voice_usage = self.voice_usage_snapshot(db, scope)
        return {
            "plan": plan_code,
            "voice_seconds_today": voice_usage["seconds_today"],
            "voice_seconds_per_day": voice_usage["seconds_per_day"],
            "voice_seconds_left_today": voice_usage["seconds_left_today"],
            "voice_characters_month": voice_usage["characters_month"],
            "voice_characters_per_month": voice_usage["characters_per_month"],
            "voice_characters_left_month": voice_usage["characters_left_month"],
            "messages_today": messages_today,
            "messages_month": sum(int(row.messages or 0) for row in month_rows),
            "messages_per_month": monthly_limit,
            "messages_per_day": messages_per_day,
            "messages_left_today": max(0, messages_per_day - messages_today) if messages_per_day > 0 else 0,
            "tokens_in_month": tokens_in_month,
            "tokens_out_month": tokens_out_month,
            "tokens_month": tokens_month,
            "tokens_per_month": tokens_per_month,
            "tokens_left_month": max(0, tokens_per_month - tokens_month) if tokens_per_month > 0 else 0,
            "failed_requests": sum(int(row.failed_requests or 0) for row in month_rows),
            "byok": byok,
            "key_source": "byok" if byok else "platform",
        }

    def admin_usage_report(self, db: Session, *, month: str | None = None) -> dict[str, Any]:
        """Per-tenant companion usage for platform administrators.

        Reads each tenant under its own RLS scope. Returns counts only, never a
        provider key or prompt text. ``byok`` shows that the platform quota is
        skipped for that tenant.
        """
        target = (month or datetime.now(UTC).strftime("%Y-%m")).strip()
        try:
            period_start = datetime.strptime(target, "%Y-%m").replace(tzinfo=UTC)
        except ValueError as exc:
            raise ValueError("Month must use YYYY-MM.") from exc
        db.flush()
        tenants = db.execute(
            select(Tenant.id, Tenant.name, Tenant.status).where(Tenant.kind != "PLATFORM")
        ).all()
        previous_tenant = db.info.get("tenant_id")
        items: list[dict[str, Any]] = []
        try:
            for tenant_id, name, status in tenants:
                set_database_tenant(db, tenant_id)
                entitlement = db.get(TenantEntitlement, tenant_id)
                plan_code = (
                    str(entitlement.plan_code or "PAPER").upper()
                    if entitlement is not None
                    else "PAPER"
                )
                records = db.scalars(
                    select(AiUsageRecord).where(
                        AiUsageRecord.tenant_id == tenant_id,
                        AiUsageRecord.period_month == target,
                    )
                ).all()
                tokens_in = sum(int(row.tokens_in or 0) for row in records)
                tokens_out = sum(int(row.tokens_out or 0) for row in records)
                voice_seconds = sum(int(row.voice_seconds or 0) for row in records)
                voice_characters = sum(int(row.voice_characters or 0) for row in records)
                quota_used = db.scalar(
                    select(UsageCounter.count).where(
                        UsageCounter.tenant_id == tenant_id,
                        UsageCounter.metric == "ai_messages_per_month",
                        UsageCounter.period_start == period_start,
                    )
                ) or 0
                scope = TenantScope(tenant_id=tenant_id)
                items.append(
                    {
                        "tenant_id": tenant_id,
                        "name": name,
                        "status": status,
                        "plan": plan_code,
                        "byok": self.byok_active(db, scope),
                        "messages_month": sum(int(row.messages or 0) for row in records),
                        "quota_used_month": int(quota_used),
                        "tokens_in_month": tokens_in,
                        "tokens_out_month": tokens_out,
                        "tokens_month": tokens_in + tokens_out,
                        "voice_seconds_month": voice_seconds,
                        "voice_characters_month": voice_characters,
                        "failed_requests": sum(int(row.failed_requests or 0) for row in records),
                        "messages_per_day": self.daily_message_limit(plan_code),
                        "messages_per_month": self._monthly_limit(db, scope)[1],
                        "tokens_per_month": self.monthly_token_limit(plan_code),
                    }
                )
        finally:
            if previous_tenant:
                set_database_tenant(db, previous_tenant)
            else:
                set_database_tenant(db, "")
                db.info.pop("tenant_id", None)
        items.sort(key=lambda item: str(item["tenant_id"]))
        totals = {
            "tenants": len(items),
            "messages_month": sum(int(item["messages_month"]) for item in items),
            "quota_used_month": sum(int(item["quota_used_month"]) for item in items),
            "tokens_in_month": sum(int(item["tokens_in_month"]) for item in items),
            "tokens_out_month": sum(int(item["tokens_out_month"]) for item in items),
            "tokens_month": sum(int(item["tokens_month"]) for item in items),
            "voice_seconds_month": sum(int(item["voice_seconds_month"]) for item in items),
            "voice_characters_month": sum(int(item["voice_characters_month"]) for item in items),
            "failed_requests": sum(int(item["failed_requests"]) for item in items),
            "byok_tenants": sum(1 for item in items if item["byok"]),
        }
        return {
            "month": target,
            "generated_at": _iso(datetime.now(UTC)),
            "totals": totals,
            "tenants": items,
        }

    def _today_usage(self, db: Session, scope: TenantScope) -> AiUsageRecord | None:
        set_database_tenant(db, scope.tenant_id)
        today = datetime.now(UTC).date()
        statement = select(AiUsageRecord).where(
            AiUsageRecord.tenant_id == scope.tenant_id,
            AiUsageRecord.period_day == today,
        )
        if scope.actor_user_id is None:
            statement = statement.where(AiUsageRecord.user_id.is_(None))
        else:
            statement = statement.where(AiUsageRecord.user_id == scope.actor_user_id)
        return db.scalar(statement)

