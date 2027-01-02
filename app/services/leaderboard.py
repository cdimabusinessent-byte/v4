"""Opt-in paper leaderboard (TODO item 16).

Rules:

* Paper scorecards only. A config must be on the ``user_paper`` track.
* Opt-in starts off. A row is created only after explicit consent.
* The public view shows a pseudonym, strategy name and paper metrics only.
  It never shows tenant id, user id, email, account size or live results.
* Withdrawal hides the entry from the public board at once.
* Snapshots are monthly. An old month stays frozen. Refresh works only in the
  current month.
* The board hides until at least ``leaderboard_min_entries`` entries have
  enough closed paper trades (``leaderboard_min_closed_trades``).
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import LeaderboardEntry, StrategyConfig
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.tenant_scorecards import TenantScorecardService
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

CONSENT_VERSION = "2027-01-v1"
CONSENT_TEXT = (
    "I agree to show my paper scorecard on the public leaderboard. "
    "Beacon shows only my pseudonym, strategy name, and paper metrics. "
    "It never shows my email, account size, or live results. "
    "I can withdraw at any time."
)
PSEUDONYM_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,24}$")
PERIOD_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
PUBLIC_LIMIT = 100


class LeaderboardError(ValueError):
    pass


class LeaderboardNotFound(LookupError):
    pass


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _current_period() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _clean_pseudonym(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return f"Trader-{secrets.token_hex(3).upper()}"
    if "@" in raw or not PSEUDONYM_PATTERN.match(raw):
        raise LeaderboardError(
            "Use a pseudonym of 3 to 24 letters, numbers, hyphens or underscores. Do not use an email."
        )
    return raw


def _first_strategy_name(config: StrategyConfig) -> str:
    try:
        names = json.loads(config.strategy_names or "[]")
    except ValueError:
        names = []
    if isinstance(names, list) and names:
        return str(names[0])[:80]
    return "unknown"


class LeaderboardService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings
        self.min_closed_trades = max(
            1, int(getattr(settings, "leaderboard_min_closed_trades", 30) or 30)
        )
        self.min_entries = max(1, int(getattr(settings, "leaderboard_min_entries", 5) or 5))

    def consent_info(self) -> dict[str, Any]:
        return {
            "consent_version": CONSENT_VERSION,
            "consent_text": CONSENT_TEXT,
            "opt_in_default": False,
            "paper_only": True,
            "withdrawal": "Withdraw at any time. The entry leaves the public board at once.",
            "data_shown": ["pseudonym", "strategy_name", "paper_metrics"],
            "data_hidden": ["email", "display_name", "tenant_id", "account_size", "live_results"],
        }

    # ------------------------------------------------------------------ opt-in

    def opt_in(
        self,
        db: Session,
        scope: TenantScope,
        *,
        strategy_config_id: int,
        pseudonym: str | None,
        consent_version: str,
    ) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        if (consent_version or "").strip() != CONSENT_VERSION:
            raise LeaderboardError("Read and accept the leaderboard consent first.")
        config = self._get_paper_config(db, scope, strategy_config_id)
        clean_name = _clean_pseudonym(pseudonym)
        scorecard = TenantScorecardService(self.settings).refresh_scorecard(
            db, scope, int(config.id)
        )
        if scorecard.get("track") != StrategyConfig.TRACK_USER_PAPER:
            raise LeaderboardError("Only paper strategies can join the leaderboard.")
        period = _current_period()
        now = datetime.now(UTC)
        row = db.scalar(
            select(LeaderboardEntry).where(
                LeaderboardEntry.tenant_id == scope.tenant_id,
                LeaderboardEntry.strategy_config_id == config.id,
                LeaderboardEntry.period == period,
            )
        )
        if row is None:
            row = LeaderboardEntry(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_user_id,
                strategy_config_id=int(config.id),
                config_version=int(config.version or 1),
                track=StrategyConfig.TRACK_USER_PAPER,
                period=period,
                pseudonym=clean_name,
                strategy_name=_first_strategy_name(config),
            )
            db.add(row)
        else:
            row.user_id = scope.actor_user_id or row.user_id
            row.pseudonym = clean_name
            row.strategy_name = _first_strategy_name(config)
        self._apply_scorecard(row, config, scorecard)
        row.opted_in = True
        row.consent_version = CONSENT_VERSION
        row.consented_at = now
        row.withdrawn_at = None
        row.updated_at = now
        db.add(row)
        db.commit()
        db.refresh(row)
        record_tenant_audit(
            db,
            scope,
            action="LEADERBOARD_OPT_IN",
            resource_type="LEADERBOARD_ENTRY",
            resource_id=row.id,
            details={
                "strategy_config_id": int(config.id),
                "period": period,
                "sample_size": row.sample_size,
                "consent_version": CONSENT_VERSION,
            },
        )
        return self._mine_payload(row)

    def refresh_entry(self, db: Session, scope: TenantScope, entry_id: int) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        row = self._get_own_entry(db, scope, entry_id)
        if not row.opted_in or row.withdrawn_at is not None:
            raise LeaderboardError("This entry is withdrawn. Opt in again to refresh it.")
        if row.period != _current_period():
            raise LeaderboardError("Old leaderboard periods are frozen.")
        config = self._get_paper_config(db, scope, int(row.strategy_config_id))
        scorecard = TenantScorecardService(self.settings).refresh_scorecard(
            db, scope, int(config.id)
        )
        self._apply_scorecard(row, config, scorecard)
        row.strategy_name = _first_strategy_name(config)
        row.updated_at = datetime.now(UTC)
        db.add(row)
        db.commit()
        db.refresh(row)
        record_tenant_audit(
            db,
            scope,
            action="LEADERBOARD_REFRESH",
            resource_type="LEADERBOARD_ENTRY",
            resource_id=row.id,
            details={"period": row.period, "sample_size": row.sample_size},
        )
        return self._mine_payload(row)

    def withdraw(self, db: Session, scope: TenantScope, entry_id: int) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        row = self._get_own_entry(db, scope, entry_id)
        now = datetime.now(UTC)
        row.opted_in = False
        row.withdrawn_at = now
        row.updated_at = now
        db.add(row)
        db.commit()
        db.refresh(row)
        record_tenant_audit(
            db,
            scope,
            action="LEADERBOARD_WITHDRAW",
            resource_type="LEADERBOARD_ENTRY",
            resource_id=row.id,
            details={"period": row.period},
        )
        return self._mine_payload(row)

    def list_mine(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        statement = select(LeaderboardEntry).where(LeaderboardEntry.tenant_id == scope.tenant_id)
        if scope.actor_user_id is not None:
            statement = statement.where(
                (LeaderboardEntry.user_id == scope.actor_user_id)
                | (LeaderboardEntry.user_id.is_(None))
            )
        rows = db.scalars(
            statement.order_by(LeaderboardEntry.period.desc(), LeaderboardEntry.id.desc())
        ).all()
        return [self._mine_payload(row) for row in rows]

    # --------------------------------------------------------------- public read

    def public_board(self, db: Session, *, period: str | None = None) -> dict[str, Any]:
        chosen = (period or "").strip() or _current_period()
        if not PERIOD_PATTERN.match(chosen):
            raise LeaderboardError("Use a period in YYYY-MM format.")
        eligible_conditions = (
            LeaderboardEntry.opted_in.is_(True),
            LeaderboardEntry.withdrawn_at.is_(None),
            LeaderboardEntry.track == StrategyConfig.TRACK_USER_PAPER,
            LeaderboardEntry.period == chosen,
            LeaderboardEntry.sample_size >= self.min_closed_trades,
        )
        count = int(
            db.scalar(
                select(func.count(LeaderboardEntry.id)).where(*eligible_conditions)
            )
            or 0
        )
        rows: list[LeaderboardEntry] = []
        if count >= self.min_entries:
            rows = list(
                db.scalars(
                    select(LeaderboardEntry)
                    .where(*eligible_conditions)
                    .order_by(
                        LeaderboardEntry.total_return_pct.desc(),
                        LeaderboardEntry.max_drawdown_pct.asc(),
                        LeaderboardEntry.sample_size.desc(),
                        LeaderboardEntry.id.asc(),
                    )
                    .limit(PUBLIC_LIMIT)
                ).all()
            )
        entries = [
            {
                "rank": index,
                "pseudonym": row.pseudonym,
                "strategy_name": row.strategy_name,
                "sample_size": int(row.sample_size),
                "total_return_pct": row.total_return_pct,
                "win_rate_pct": row.win_rate_pct,
                "profit_factor": row.profit_factor,
                "sharpe_ratio": row.sharpe_ratio,
                "max_drawdown_pct": row.max_drawdown_pct,
            }
            for index, row in enumerate(rows, start=1)
        ]
        return {
            "schema_version": "1.0",
            "simulated": True,
            "disclaimer": PAPER_DISCLAIMER,
            "period": chosen,
            "entry_count": count,
            "minimum_entries": self.min_entries,
            "minimum_closed_trades": self.min_closed_trades,
            "hidden_reason": None
            if entries
            else "Not enough opted-in paper entries with enough closed trades yet.",
            "entries": entries,
            "generated_at": datetime.now(UTC).isoformat(),
        }

    # ----------------------------------------------------------------- helpers

    def _get_paper_config(
        self, db: Session, scope: TenantScope, strategy_config_id: int
    ) -> StrategyConfig:
        config = db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.id == int(strategy_config_id),
                StrategyConfig.tenant_id == scope.tenant_id,
            )
        )
        if config is None:
            raise LeaderboardError("Strategy config not found.")
        if config.track != StrategyConfig.TRACK_USER_PAPER:
            raise LeaderboardError("Only paper strategies can join the leaderboard.")
        return config

    def _get_own_entry(
        self, db: Session, scope: TenantScope, entry_id: int
    ) -> LeaderboardEntry:
        row = db.scalar(
            select(LeaderboardEntry).where(
                LeaderboardEntry.id == int(entry_id),
                LeaderboardEntry.tenant_id == scope.tenant_id,
            )
        )
        if row is None:
            raise LeaderboardNotFound("Leaderboard entry not found.")
        if scope.actor_user_id is not None and row.user_id not in (None, scope.actor_user_id):
            raise LeaderboardNotFound("Leaderboard entry not found.")
        return row

    def _apply_scorecard(
        self,
        row: LeaderboardEntry,
        config: StrategyConfig,
        scorecard: dict[str, Any],
    ) -> None:
        row.config_version = int(config.version or 1)
        row.sample_size = int(scorecard.get("sample_size") or 0)
        row.total_return_pct = float(scorecard.get("total_return_pct") or 0.0)
        row.win_rate_pct = float(scorecard.get("win_rate_pct") or 0.0)
        row.profit_factor = float(scorecard.get("profit_factor") or 0.0)
        row.sharpe_ratio = float(scorecard.get("sharpe_ratio") or 0.0)
        row.max_drawdown_pct = float(scorecard.get("max_drawdown_pct") or 0.0)
        evaluated = scorecard.get("evaluated_at")
        if evaluated:
            try:
                row.evaluated_at = datetime.fromisoformat(str(evaluated))
            except ValueError:
                row.evaluated_at = datetime.now(UTC)
        else:
            row.evaluated_at = datetime.now(UTC)

    def _mine_payload(self, row: LeaderboardEntry) -> dict[str, Any]:
        visible = (
            bool(row.opted_in)
            and row.withdrawn_at is None
            and int(row.sample_size) >= self.min_closed_trades
        )
        return {
            "id": row.id,
            "strategy_config_id": row.strategy_config_id,
            "config_version": row.config_version,
            "period": row.period,
            "pseudonym": row.pseudonym,
            "strategy_name": row.strategy_name,
            "sample_size": int(row.sample_size),
            "total_return_pct": row.total_return_pct,
            "win_rate_pct": row.win_rate_pct,
            "profit_factor": row.profit_factor,
            "sharpe_ratio": row.sharpe_ratio,
            "max_drawdown_pct": row.max_drawdown_pct,
            "opted_in": bool(row.opted_in),
            "withdrawn_at": _iso(row.withdrawn_at),
            "consented_at": _iso(row.consented_at),
            "consent_version": row.consent_version,
            "public_visible": visible,
            "simulated": True,
            "disclaimer": PAPER_DISCLAIMER,
            "evaluated_at": _iso(row.evaluated_at),
        }
