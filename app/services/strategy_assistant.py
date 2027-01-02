"""Strategy assistant chat service.

The assistant keeps tenant-scoped chat history, uses the tenant's own BYOK
key when enabled (else the server AI settings), enforces a daily message
limit and a short-window rate limit, and writes an audit event for each
message. It can propose a paper strategy draft, but it never saves a config
and never places an order.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import normalize_strategy_parameters, strategy_catalog_names
from app.models import StrategyAssistantConversation, StrategyAssistantMessage
from app.services.ai_client import AIClient, AIClientError
from app.services.ai_credentials import AiCredentialService
from app.services.entitlements import QuotaExceeded
from app.services.rate_limit import AuthRateLimiter
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant
from app.services.strategy_draft import draft_paper_strategy

ASSISTANT_ACTION = "STRATEGY_ASSISTANT_MESSAGE"
LIST_LIMIT = 50


class StrategyAssistantUnavailable(ValueError):
    """Raised when the AI provider is not configured or the call fails."""


class StrategyAssistantRateLimited(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many strategy assistant messages. Wait a moment and try again.")
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class StrategyAssistantNotFound(LookupError):
    pass


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_json_object(text: str) -> dict[str, Any] | None:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _clean_draft(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    catalog = strategy_catalog_names()
    names = [str(item) for item in data.get("strategy_names", []) if str(item) in catalog]
    if not names:
        return None
    raw_params = data.get("parameters", {})
    if not isinstance(raw_params, dict):
        raw_params = {}
    parameters = {names[0]: raw_params.get(names[0], {})}
    if not isinstance(parameters[names[0]], dict):
        parameters[names[0]] = {}
    try:
        normalize_strategy_parameters(parameters)
    except ValueError:
        return None
    name = str(data.get("name") or names[0]).strip(" .")[:80]
    if len(name) < 3:
        name = f"Paper {names[0]}"
    return {
        "validated": True,
        "saved": False,
        "name": name,
        "strategy_names": names,
        "parameters": parameters,
        "notice": "Draft only. Review it, then save it explicitly as a paper strategy.",
    }


class StrategyAssistantService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._rate_limiter = AuthRateLimiter(
            max_attempts=int(getattr(settings, "strategy_assistant_rate_limit_per_minute", 10) or 10),
            window_seconds=60,
        )

    # ------------------------------------------------------------------ limits

    @property
    def daily_limit(self) -> int:
        return int(getattr(self.settings, "strategy_assistant_daily_messages", 50) or 0)

    def _today_window(self) -> tuple[datetime, datetime]:
        now = datetime.now(UTC)
        today = now.date()
        start = datetime.combine(today, time.min, tzinfo=UTC)
        resets_at = datetime.combine(today + timedelta(days=1), time.min, tzinfo=UTC)
        return start, resets_at

    def _today_count(self, db: Session, scope: TenantScope) -> int:
        start, _ = self._today_window()
        return int(
            db.scalar(
                select(func.count(StrategyAssistantMessage.id)).where(
                    StrategyAssistantMessage.tenant_id == scope.tenant_id,
                    StrategyAssistantMessage.role == "user",
                    StrategyAssistantMessage.created_at >= start,
                )
            )
            or 0
        )

    def usage_snapshot(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        _, resets_at = self._today_window()
        used = self._today_count(db, scope)
        limit = self.daily_limit
        client, byok = self._client_and_source(db, scope)
        return {
            "configured": client.is_configured(),
            "daily_limit": limit,
            "daily_used": used,
            "daily_left": max(0, limit - used) if limit > 0 else None,
            "resets_at": resets_at.isoformat(),
            "byok_active": byok,
        }

    def _check_rate_limit(self, db: Session, scope: TenantScope) -> None:
        key = f"strategy-assistant:{scope.tenant_id}:{scope.actor_user_id or 0}"
        retry_after = self._rate_limiter.retry_after_seconds(db, key)
        if retry_after is not None:
            raise StrategyAssistantRateLimited(retry_after)
        self._rate_limiter.record_failure(db, key)

    # --------------------------------------------------------------------- BYOK

    def byok_active(self, db: Session, scope: TenantScope) -> bool:
        try:
            return AiCredentialService(self.settings).is_enabled(db, scope)
        except Exception:
            return False

    def _client_and_source(self, db: Session, scope: TenantScope) -> tuple[AIClient, bool]:
        key = model = url = ""
        byok = False
        try:
            key, model, url, enabled = AiCredentialService(self.settings).resolve(db, scope)
        except Exception:
            key = ""
            enabled = False
        if enabled:
            byok = True
            model = (model or getattr(self.settings, "ai_model_id", "")).strip()
            url = (url or getattr(self.settings, "ai_api_url", "")).strip()
        else:
            key = getattr(self.settings, "ai_api_key", "").strip()
            model = getattr(self.settings, "ai_model_id", "").strip()
            url = getattr(self.settings, "ai_api_url", "").strip()
        client = AIClient(api_key=key, model_id=model, api_url=url)
        return client, byok

    # -------------------------------------------------------------- conversations

    def _conversation_conditions(self, scope: TenantScope) -> list[Any]:
        conditions: list[Any] = [
            StrategyAssistantConversation.tenant_id == scope.tenant_id,
            StrategyAssistantConversation.archived_at.is_(None),
        ]
        if scope.actor_user_id is None:
            conditions.append(StrategyAssistantConversation.user_id.is_(None))
        else:
            conditions.append(StrategyAssistantConversation.user_id == scope.actor_user_id)
        return conditions

    def list_conversations(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(StrategyAssistantConversation)
            .where(*self._conversation_conditions(scope))
            .order_by(StrategyAssistantConversation.updated_at.desc(), StrategyAssistantConversation.id.desc())
            .limit(LIST_LIMIT)
        ).all()
        return [self._conversation_payload(row) for row in rows]

    def get_conversation(self, db: Session, scope: TenantScope, conversation_id: int) -> StrategyAssistantConversation:
        set_database_tenant(db, scope.tenant_id)
        row = db.scalar(
            select(StrategyAssistantConversation).where(
                StrategyAssistantConversation.id == int(conversation_id),
                *self._conversation_conditions(scope),
            )
        )
        if row is None:
            raise StrategyAssistantNotFound("Conversation not found.")
        return row

    def create_conversation(self, db: Session, scope: TenantScope, *, title: str = "") -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        cleaned = " ".join(str(title or "").split())[:120] or "New strategy chat"
        row = StrategyAssistantConversation(
            tenant_id=scope.tenant_id,
            user_id=scope.actor_user_id,
            title=cleaned,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_ASSISTANT_CONVERSATION_CREATED",
            resource_type="strategy_assistant_conversation",
            resource_id=row.id,
        )
        return self._conversation_payload(row)

    def list_messages(
        self, db: Session, scope: TenantScope, conversation_id: int
    ) -> list[dict[str, Any]]:
        conversation = self.get_conversation(db, scope, conversation_id)
        rows = db.scalars(
            select(StrategyAssistantMessage)
            .where(
                StrategyAssistantMessage.tenant_id == scope.tenant_id,
                StrategyAssistantMessage.conversation_id == conversation.id,
            )
            .order_by(StrategyAssistantMessage.created_at.asc(), StrategyAssistantMessage.id.asc())
        ).all()
        return [self._message_payload(row) for row in rows]

    def archive_conversation(self, db: Session, scope: TenantScope, conversation_id: int) -> None:
        row = self.get_conversation(db, scope, conversation_id)
        row.archived_at = datetime.now(UTC)
        db.add(row)
        db.commit()
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_ASSISTANT_CONVERSATION_ARCHIVED",
            resource_type="strategy_assistant_conversation",
            resource_id=row.id,
        )

    # ------------------------------------------------------------------ messages

    def _history_for_prompt(
        self, db: Session, scope: TenantScope, conversation_id: int
    ) -> list[dict[str, str]]:
        turns = max(1, int(getattr(self.settings, "strategy_assistant_history_turns", 10) or 10))
        rows = db.scalars(
            select(StrategyAssistantMessage)
            .where(
                StrategyAssistantMessage.tenant_id == scope.tenant_id,
                StrategyAssistantMessage.conversation_id == conversation_id,
                StrategyAssistantMessage.error_code.is_(None),
            )
            .order_by(StrategyAssistantMessage.created_at.desc(), StrategyAssistantMessage.id.desc())
            .limit(turns * 2)
        ).all()
        return [{"role": row.role, "content": row.content} for row in reversed(rows)]

    def _system_prompt(self) -> str:
        catalog = strategy_catalog_names()
        return (
            "You are a trading strategy assistant for paper strategy drafts. "
            "Never place orders, never change live settings, and never claim a trade was made. "
            "Answer in short, plain English. "
            f"Valid catalog strategy names: {catalog}. "
            'Return only JSON: {"reply": "<text>", "draft": null or '
            '{"name": "<name>", "strategy_names": ["<catalog name>"], "parameters": {}}}.'
        )

    async def send_message(
        self,
        db: Session,
        scope: TenantScope,
        conversation_id: int | None,
        text: str,
    ) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        cleaned = " ".join(str(text or "").split())
        max_chars = int(getattr(self.settings, "strategy_assistant_max_chars", 2000) or 2000)
        if not cleaned:
            raise ValueError("Write a message first.")
        if len(cleaned) > max_chars:
            raise ValueError(f"Keep the message under {max_chars} characters.")

        self._check_rate_limit(db, scope)
        limit = self.daily_limit
        if limit > 0:
            used = self._today_count(db, scope)
            if used >= limit:
                _, resets_at = self._today_window()
                raise QuotaExceeded("strategy_assistant_messages_per_day", limit, used, resets_at)

        if conversation_id is None:
            created = self.create_conversation(db, scope, title=cleaned[:80])
            conversation = self.get_conversation(db, scope, int(created["id"]))
        else:
            conversation = self.get_conversation(db, scope, conversation_id)

        user_row = StrategyAssistantMessage(
            tenant_id=scope.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content=cleaned,
        )
        db.add(user_row)
        if conversation.title in {"", "New strategy chat"}:
            conversation.title = cleaned[:80]
        conversation.updated_at = datetime.now(UTC)
        db.add(conversation)
        db.commit()
        db.refresh(user_row)

        client, byok = self._client_and_source(db, scope)
        model = client.model_id or None
        draft: dict[str, Any] | None = None
        error_code: str | None = None

        if not client.is_configured():
            try:
                draft = draft_paper_strategy(cleaned[:500])
                reply = draft["notice"]
            except ValueError:
                reply = "The strategy assistant is not configured. Add an AI key in settings and try again."
                error_code = "AI_NOT_CONFIGURED"
        else:
            history = self._history_for_prompt(db, scope, conversation.id)
            messages = [{"role": "system", "content": self._system_prompt()}, *history]
            try:
                raw = await client.chat(messages, temperature=0.2, max_tokens=450)
            except AIClientError as exc:
                error_code = "AI_REQUEST_FAILED"
                reply = "The AI request failed. Check the key, URL, and model, then try again."
                raw = str(exc)
            else:
                parsed = _parse_json_object(raw)
                if parsed is not None:
                    reply = str(parsed.get("reply") or "").strip() or "Here is a paper strategy draft."
                    draft = _clean_draft(parsed.get("draft"))
                else:
                    reply = raw.strip() or "No reply from the AI model."
                    draft = _clean_draft(_parse_json_object(raw))

        assistant_row = StrategyAssistantMessage(
            tenant_id=scope.tenant_id,
            conversation_id=conversation.id,
            role="assistant",
            content=reply[:4000],
            draft_json=json.dumps(draft, sort_keys=True) if draft is not None else None,
            model=model,
            error_code=error_code,
        )
        db.add(assistant_row)
        conversation.updated_at = datetime.now(UTC)
        db.add(conversation)
        db.commit()
        db.refresh(assistant_row)

        record_tenant_audit(
            db,
            scope,
            action=ASSISTANT_ACTION,
            resource_type="strategy_assistant_conversation",
            resource_id=conversation.id,
            result="FAILURE" if error_code else "SUCCESS",
            details={
                "byok": byok,
                "model": model,
                "draft": draft is not None,
                "error_code": error_code,
                "chars": len(cleaned),
            },
        )
        if error_code == "AI_REQUEST_FAILED":
            raise StrategyAssistantUnavailable("AI request failed. Check the key, URL, and model.")

        return {
            "conversation_id": conversation.id,
            "conversation": self._conversation_payload(conversation),
            "user_message": self._message_payload(user_row),
            "message": self._message_payload(assistant_row),
            "draft": draft,
            "byok_active": byok,
            "usage": self.usage_snapshot(db, scope),
        }

    # ------------------------------------------------------------------ payloads

    def _conversation_payload(self, row: StrategyAssistantConversation) -> dict[str, Any]:
        return {
            "id": row.id,
            "title": row.title,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    def _message_payload(self, row: StrategyAssistantMessage) -> dict[str, Any]:
        draft = None
        if row.draft_json:
            try:
                draft = json.loads(row.draft_json)
            except json.JSONDecodeError:
                draft = None
        return {
            "id": row.id,
            "conversation_id": row.conversation_id,
            "role": row.role,
            "content": row.content,
            "draft": draft,
            "model": row.model,
            "error_code": row.error_code,
            "created_at": _iso(row.created_at),
        }
