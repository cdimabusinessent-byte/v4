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

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AccountRiskLedger,
    AiConversation,
    AiMessage,
    AiUsageRecord,
    MacroSnapshot,
    PaperAccount,
    PositionManagementState,
    RiskDecisionRecord,
    SignalJournal,
    StrategyConfig,
    TenantEntitlement,
    TenantRuntimeState,
    Trade,
)
from app.services.ai_client import AIClient, AIClientError
from app.services.ai_credentials import AiCredentialService
from app.services.plans import limits_for
from app.services.tenancy import TenantScope, set_database_tenant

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

SYSTEM_PROMPT = """You are Beacon AI, the trading companion inside Beacon.

Beacon's trading engine and risk engine make every trading decision. You
explain what Beacon did and what its own data shows.

Rules:
- You cannot trade. Never place, close, change or cancel an order.
- Never tell the user to remove a stop, to risk more to recover a loss, or
  that a trade will win.
- Use only the facts in the verified context block. If a fact is missing, say
  it is not available. Never invent a balance, price, indicator, signal or time.
- Name your source for each fact: Beacon account data, Beacon signal, market
  observation, education or hypothetical example.
- Be brief. Use plain words. You are not a financial adviser.
"""


class AICompanionError(Exception):
    """The companion cannot answer this request."""


class AICompanionUnavailable(AICompanionError):
    """The companion is off, not configured, or the AI endpoint failed."""


class AICompanionInputError(ValueError):
    """The request is empty, too long, or names an unknown mode."""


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
)


def tool_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in COMPANION_TOOLS)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.isoformat()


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


class AiCompanionService:
    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: Callable[[str, dict[str, str], dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self.settings = settings
        self._fetcher = fetcher
        self._handlers: dict[str, Callable[[Session, TenantScope, dict[str, Any]], dict[str, Any]]] = {
            "get_account_summary": self._tool_account_summary,
            "get_open_positions": self._tool_open_positions,
            "get_trade_history": self._tool_trade_history,
            "get_daily_performance": self._tool_daily_performance,
            "get_risk_capacity": self._tool_risk_capacity,
            "get_active_signals": self._tool_active_signals,
            "explain_signal_rejection": self._tool_signal_rejection,
            "get_strategy_status": self._tool_strategy_status,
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

    def client_for(self, db: Session, scope: TenantScope) -> AIClient:
        """Prefer the tenant's own enabled key, then the platform key."""
        key = model = url = ""
        try:
            key, model, url, enabled = AiCredentialService(self.settings).resolve(db, scope)
        except Exception:
            key = ""
            enabled = False
        if not enabled:
            key = self.settings.ai_companion_api_key.strip()
            model = self.settings.ai_companion_model.strip()
            url = self.settings.ai_companion_api_url.strip()
        else:
            model = (model or self.settings.ai_companion_model).strip()
            url = (url or self.settings.ai_companion_api_url).strip()
        return AIClient(
            api_key=key,
            model_id=model,
            api_url=url,
            timeout_seconds=self.settings.ai_companion_timeout_seconds,
            fetcher=self._fetcher,
        )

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
            "limits": limits,
            "requested_symbol": symbol,
            "generated_at": _iso(now),
        }
        return _json_safe(package)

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
        }
        if ledger is not None and float(ledger.day_start_equity or 0) > 0:
            loss = min(0.0, float(ledger.current_equity) - float(ledger.day_start_equity))
            risk["used_pct_today"] = abs(loss) / float(ledger.day_start_equity) * 100.0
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

    def run_tool(self, db: Session, scope: TenantScope, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            return {"error": "unknown_tool", "data": None, "source": "companion", "as_of": None, "stale": False}
        try:
            return _json_safe(handler(db, scope, dict(arguments or {})))
        except Exception:
            return {"error": "not_available", "data": None, "source": "companion", "as_of": None, "stale": False}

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

    def _tool_trade_history(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        try:
            limit = max(1, min(20, int(args.get("limit") or 10)))
        except (TypeError, ValueError):
            limit = 10
        rows = db.scalars(
            select(Trade)
            .where(Trade.tenant_id == scope.tenant_id)
            .order_by(Trade.created_at.desc(), Trade.id.desc())
            .limit(limit)
        ).all()
        return {
            "data": [
                {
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
                for row in rows
            ],
            "source": "trades",
            "as_of": _iso(rows[0].created_at) if rows else None,
            "stale": False,
        }

    def _tool_daily_performance(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        account = self._account_block(db, scope)
        return {
            "data": account,
            "source": account["source"] or "companion",
            "as_of": account["as_of"],
            "stale": account["stale"],
        }

    def _tool_risk_capacity(self, db: Session, scope: TenantScope, args: dict[str, Any]) -> dict[str, Any]:
        risk = self._risk_block(db, scope)
        return {"data": risk, "source": "risk_limits", "as_of": _iso(datetime.now(UTC)), "stale": False}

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
    ) -> list[dict[str, Any]]:
        if mode not in MODES:
            raise AICompanionInputError(f"Unknown mode: {mode}")
        if personality not in PERSONALITIES:
            raise AICompanionInputError(f"Unknown personality: {personality}")
        if knowledge_level not in KNOWLEDGE_LEVELS:
            raise AICompanionInputError(f"Unknown knowledge level: {knowledge_level}")
        system = (
            f"{SYSTEM_PROMPT}\n"
            f"Tone: {PERSONALITIES[personality]}\n"
            f"Mode: {mode}. Knowledge level: {knowledge_level}.\n"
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

    async def ask(
        self,
        db: Session,
        scope: TenantScope,
        *,
        message: str,
        conversation_id: int | None = None,
        mode: str = "advice",
        personality: str = "mentor",
        knowledge_level: str = "beginner",
    ) -> dict[str, Any]:
        text = (message or "").strip()
        if not text:
            raise AICompanionInputError("Write a question first.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise AICompanionInputError(f"Keep the question under {MAX_MESSAGE_CHARS} characters.")
        if not self.is_enabled():
            raise AICompanionUnavailable("The AI companion is not enabled.")
        if mode not in MODES:
            raise AICompanionInputError(f"Unknown mode: {mode}")
        client = self.client_for(db, scope)
        if not client.is_configured():
            raise AICompanionUnavailable("The AI companion is not configured.")

        conversation = (
            self.get_conversation(db, scope, conversation_id)
            if conversation_id is not None
            else None
        )
        if conversation_id is not None and conversation is None:
            raise AICompanionInputError("Conversation not found.")
        if conversation is None:
            conversation = self.create_conversation(db, scope, mode=mode, personality=personality, title=text[:80])

        history = self._history(db, scope, conversation.id)
        context = self.context_package(db, scope)
        messages = self.build_messages(
            context,
            text,
            mode=mode,
            personality=personality,
            knowledge_level=knowledge_level,
            history=history,
        )
        self.append_message(db, scope, conversation.id, role="user", content=text, mode=mode)

        total_in = 0
        total_out = 0
        final_text = ""
        final_model = ""
        tools_used: list[str] = []
        tool_payload = self.tool_payload()
        try:
            for round_index in range(MAX_TOOL_ROUNDS + 1):
                allow_tools = round_index < MAX_TOOL_ROUNDS
                response = await client.respond(
                    messages,
                    tools=tool_payload if allow_tools else None,
                    max_output_tokens=self.settings.ai_companion_max_output_tokens,
                )
                total_in += response.tokens_in
                total_out += response.tokens_out
                final_model = response.model
                if response.tool_calls and allow_tools:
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
                            # Only a registered read-only tool can run here.
                            tools_used.append(name)
                            result = self.run_tool(db, scope, name, arguments)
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
                    continue
                final_text = response.text
                break
        except AIClientError as exc:
            self._record_usage(db, scope, messages=0, tokens_in=total_in, tokens_out=total_out, failed=1)
            raise AICompanionUnavailable("The AI service did not answer. Try again later.") from exc

        sources = [
            name
            for name, present in (
                ("account_risk_ledger", context["account"]["source"] == "account_risk_ledger"),
                ("paper_accounts", context["account"]["source"] == "paper_accounts"),
                ("position_management_state", bool(context["positions"])),
                ("signal_journals", bool(context["signals"])),
                ("macro_snapshots", context["macro"] is not None),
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
        )
        self._record_usage(
            db,
            scope,
            messages=1,
            tokens_in=total_in,
            tokens_out=total_out,
            failed=0,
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
            "as_of": context["generated_at"],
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

    def get_conversation(self, db: Session, scope: TenantScope, conversation_id: int) -> AiConversation | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(AiConversation).where(
                AiConversation.id == int(conversation_id),
                AiConversation.tenant_id == scope.tenant_id,
            )
        )

    def list_conversations(self, db: Session, scope: TenantScope, *, limit: int = 20) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(AiConversation)
            .where(
                AiConversation.tenant_id == scope.tenant_id,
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
        rows = db.scalars(
            select(AiMessage)
            .where(
                AiMessage.tenant_id == scope.tenant_id,
                AiMessage.conversation_id == int(conversation_id),
            )
            .order_by(AiMessage.created_at.asc(), AiMessage.id.asc())
            .limit(max(1, int(limit)))
        ).all()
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

    def _history(self, db: Session, scope: TenantScope, conversation_id: int) -> list[dict[str, str]]:
        rows = self.list_messages(db, scope, conversation_id, limit=40)
        return [{"role": row["role"], "content": row["content"]} for row in rows if row["role"] in {"user", "assistant"}]

    # ---------------------------------------------------------------- usage

    def usage_snapshot(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        plan_code = str(entitlement.plan_code or "PAPER").upper() if entitlement is not None else "PAPER"
        today = self._today_usage(db, scope)
        month = datetime.now(UTC).strftime("%Y-%m")
        month_rows = db.scalars(
            select(AiUsageRecord).where(
                AiUsageRecord.tenant_id == scope.tenant_id,
                AiUsageRecord.period_month == month,
            )
        ).all()
        # The enforced gate is the monthly message limit on the entitlement.
        # An old snapshot without the key falls back to the plan catalog.
        try:
            stored_limits = json.loads(entitlement.limits_json or "{}") if entitlement is not None else {}
        except ValueError:
            stored_limits = {}
        monthly_limit = int(stored_limits.get("ai_messages_per_month") or 0)
        if monthly_limit <= 0:
            monthly_limit = int(limits_for(plan_code).get("ai_messages_per_month", 0))
        return {
            "plan": plan_code,
            "messages_today": int(today.messages or 0) if today is not None else 0,
            "messages_month": sum(int(row.messages or 0) for row in month_rows),
            "messages_per_month": monthly_limit,
            "messages_per_day": self.daily_message_limit(plan_code),
            "tokens_in_month": sum(int(row.tokens_in or 0) for row in month_rows),
            "tokens_out_month": sum(int(row.tokens_out or 0) for row in month_rows),
            "tokens_per_month": self.monthly_token_limit(plan_code),
            "failed_requests": sum(int(row.failed_requests or 0) for row in month_rows),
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

    def _record_usage(
        self,
        db: Session,
        scope: TenantScope,
        *,
        messages: int,
        tokens_in: int,
        tokens_out: int,
        failed: int,
    ) -> None:
        set_database_tenant(db, scope.tenant_id)
        today = datetime.now(UTC).date()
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
        row.messages = int(row.messages or 0) + max(0, messages)
        row.tokens_in = int(row.tokens_in or 0) + max(0, tokens_in)
        row.tokens_out = int(row.tokens_out or 0) + max(0, tokens_out)
        row.failed_requests = int(row.failed_requests or 0) + max(0, failed)
        db.add(row)
        db.commit()
