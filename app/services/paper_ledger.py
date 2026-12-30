"""Paper ledger core (TODO item 19).

A paper account is a simulated account that belongs to one user paper strategy
config (``user_paper`` track of item 14). It has its own balance and its own
ledger entries. This module never talks to a broker: it has no MT5 client and
no order path. Live orders go through the Beacon default track only.

All amounts are signed changes to the account balance. The entries of an
account add up to its balance.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PaperAccount, PaperLedgerEntry, StrategyConfig, Trade
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

PAPER_DISCLAIMER = "Simulated results. Not real trading results."
DEFAULT_CURRENCY = "USD"
DEFAULT_INITIAL_BALANCE = 10_000.0
DEFAULT_LEVERAGE = 100
ENTRY_KINDS = frozenset({"DEPOSIT", "WITHDRAWAL", "REALIZED_PNL", "COMMISSION", "SWAP", "ADJUSTMENT"})
PNL_KINDS = frozenset({"REALIZED_PNL", "COMMISSION", "SWAP"})
TAG_LIMIT = 8
TAG_LENGTH = 24


def parse_tags(raw: Any) -> list[str]:
    """Normalise a tag input to a short lowercase list without duplicates."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = str(raw).replace(";", ",").split(",")
    cleaned: list[str] = []
    for item in items:
        text = str(item).strip().lower()[:TAG_LENGTH]
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:TAG_LIMIT]


def tags_text(tags: Any) -> str | None:
    joined = ",".join(parse_tags(tags))
    return joined[:200] or None


class PaperLedgerError(ValueError):
    """A paper ledger request cannot be done."""


class PaperLedgerService:
    """Create paper accounts and post cash movements to them."""

    def create_account(
        self,
        db: Session,
        scope: TenantScope,
        *,
        strategy_config_id: int,
        label: str | None = None,
        currency: str = DEFAULT_CURRENCY,
        initial_balance: float = DEFAULT_INITIAL_BALANCE,
        leverage: int = DEFAULT_LEVERAGE,
    ) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        config = db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.id == strategy_config_id,
                StrategyConfig.tenant_id == scope.tenant_id,
            )
        )
        if config is None:
            raise PaperLedgerError("Strategy config not found.")
        if config.track != StrategyConfig.TRACK_USER_PAPER:
            raise PaperLedgerError("The paper ledger runs user paper strategy configs only.")
        existing = db.scalar(
            select(PaperAccount).where(PaperAccount.strategy_config_id == config.id)
        )
        if existing is not None:
            raise PaperLedgerError("This strategy config already has a paper account.")
        if float(initial_balance) < 0:
            raise PaperLedgerError("The opening balance cannot be negative.")
        if int(leverage) < 1:
            raise PaperLedgerError("Leverage must be 1 or more.")

        now = datetime.now(UTC)
        account = PaperAccount(
            tenant_id=scope.tenant_id,
            strategy_config_id=config.id,
            label=(label or f"{config.name} paper").strip()[:120],
            currency=(currency or DEFAULT_CURRENCY).strip().upper()[:12],
            leverage=int(leverage),
            initial_balance=float(initial_balance),
            balance=float(initial_balance),
            equity=float(initial_balance),
            status=PaperAccount.STATUS_ACTIVE,
            created_at=now,
            updated_at=now,
        )
        db.add(account)
        db.flush()
        db.add(
            PaperLedgerEntry(
                tenant_id=scope.tenant_id,
                account_id=account.id,
                kind="DEPOSIT",
                amount=float(initial_balance),
                balance_after=float(initial_balance),
                note="Opening balance",
                created_at=now,
            )
        )
        db.commit()
        db.refresh(account)
        record_tenant_audit(
            db,
            scope,
            action="PAPER_ACCOUNT_CREATED",
            resource_type="PAPER_ACCOUNT",
            resource_id=account.id,
            details={"strategy_config_id": config.id, "initial_balance": float(initial_balance)},
        )
        return self.serialize_account(account)

    def list_accounts(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(PaperAccount)
            .where(PaperAccount.tenant_id == scope.tenant_id)
            .order_by(PaperAccount.id.asc())
        ).all()
        return [self.serialize_account(row) for row in rows]

    def get_account(self, db: Session, scope: TenantScope, account_id: int) -> PaperAccount:
        set_database_tenant(db, scope.tenant_id)
        account = db.scalar(
            select(PaperAccount).where(
                PaperAccount.id == account_id,
                PaperAccount.tenant_id == scope.tenant_id,
            )
        )
        if account is None:
            raise PaperLedgerError("Paper account not found.")
        return account

    def get_account_for_config(
        self, db: Session, scope: TenantScope, strategy_config_id: int
    ) -> PaperAccount | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(PaperAccount).where(
                PaperAccount.tenant_id == scope.tenant_id,
                PaperAccount.strategy_config_id == strategy_config_id,
            )
        )

    def list_entries(self, db: Session, scope: TenantScope, account_id: int) -> list[dict[str, Any]]:
        self.get_account(db, scope, account_id)
        rows = db.scalars(
            select(PaperLedgerEntry)
            .where(
                PaperLedgerEntry.tenant_id == scope.tenant_id,
                PaperLedgerEntry.account_id == account_id,
            )
            .order_by(PaperLedgerEntry.id.asc())
        ).all()
        return [self.serialize_entry(row) for row in rows]

    def post_entry(
        self,
        db: Session,
        scope: TenantScope,
        account_id: int,
        *,
        kind: str,
        amount: float,
        trade_id: int | None = None,
        note: str | None = None,
        tags: Any = None,
    ) -> dict[str, Any]:
        account = self.get_account(db, scope, account_id)
        entry = self._apply_entry(
            db, account, kind=kind, amount=amount, trade_id=trade_id, note=note, tags=tags
        )
        db.commit()
        db.refresh(entry)
        return self.serialize_entry(entry)

    def update_entry(
        self,
        db: Session,
        scope: TenantScope,
        account_id: int,
        entry_id: int,
        *,
        note: Any = None,
        tags: Any = None,
    ) -> dict[str, Any]:
        """Update the note and tags of one paper ledger entry."""
        self.get_account(db, scope, account_id)
        entry = db.scalar(
            select(PaperLedgerEntry).where(
                PaperLedgerEntry.id == entry_id,
                PaperLedgerEntry.tenant_id == scope.tenant_id,
                PaperLedgerEntry.account_id == account_id,
            )
        )
        if entry is None:
            raise PaperLedgerError("Paper ledger entry not found.")
        if note is not None:
            entry.note = (str(note) or "").strip()[:255] or None
        if tags is not None:
            entry.tags = tags_text(tags)
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return self.serialize_entry(entry)

    def journal_summary(self, db: Session, scope: TenantScope, account_id: int) -> dict[str, Any]:
        """Build the paper journal view from stored entries only.

        Returns the equity curve (balance after each entry), daily P&L for the
        current month's calendar, and a seven-day weekly review. The browser
        renders these server values and never computes a P&L.
        """
        entries = self.list_entries(db, scope, account_id)
        curve = [
            {
                "time": str(item.get("created_at") or "")[:19],
                "value": float(item.get("balance_after") or 0.0),
            }
            for item in entries
            if item.get("created_at")
        ]
        daily: dict[str, float] = {}
        for item in entries:
            if str(item.get("kind")).upper() not in PNL_KINDS:
                continue
            day = str(item.get("created_at") or "")[:10]
            if day:
                daily[day] = round(daily.get(day, 0.0) + float(item.get("amount") or 0.0), 2)
        now = datetime.now(UTC)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_start.month == 12:
            next_month = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month = month_start.replace(month=month_start.month + 1)
        days_in_month = (next_month - timedelta(days=1)).day
        first_weekday = month_start.weekday()
        calendar_days: list[dict[str, Any]] = [
            {"day": None, "date": None, "pnl": None} for _ in range(first_weekday)
        ]
        for day_number in range(1, days_in_month + 1):
            date_key = f"{month_start.year:04d}-{month_start.month:02d}-{day_number:02d}"
            calendar_days.append(
                {"day": day_number, "date": date_key, "pnl": daily.get(date_key)}
            )
        week_start = (now - timedelta(days=7)).date().isoformat()
        week_entries = [item for item in entries if str(item.get("created_at") or "")[:10] >= week_start]
        closed = [
            item for item in week_entries if str(item.get("kind")).upper() == "REALIZED_PNL"
        ]
        best = max(closed, key=lambda item: float(item.get("amount") or 0.0), default=None)
        worst = min(closed, key=lambda item: float(item.get("amount") or 0.0), default=None)
        tag_counts: dict[str, int] = {}
        for item in week_entries:
            for tag in item.get("tags") or []:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        most_used_tag = (
            max(tag_counts, key=lambda tag: tag_counts[tag]) if tag_counts else None
        )
        week_pnl = round(
            sum(float(item.get("amount") or 0.0) for item in week_entries if str(item.get("kind")).upper() in PNL_KINDS),
            2,
        )
        if not closed:
            focus = "Log a paper trade result to start the weekly review."
        elif worst is not None and best is not None and float(worst.get("amount") or 0.0) < 0:
            focus = "Open the losing trade, add a tag for why it happened, and check the plan next time."
        else:
            focus = "Keep adding a note and a tag to every closed paper trade."
        return {
            "account_id": account_id,
            "simulated": True,
            "disclaimer": PAPER_DISCLAIMER,
            "equity_curve": curve,
            "month": {
                "label": now.strftime("%B %Y"),
                "year": month_start.year,
                "month": month_start.month,
                "first_weekday": first_weekday,
                "days": calendar_days,
            },
            "daily_pnl": [{"date": day, "pnl": value} for day, value in sorted(daily.items())],
            "weekly": {
                "since": week_start,
                "trade_count": len(closed),
                "net_pnl": week_pnl,
                "best_trade": _trade_brief(best),
                "worst_trade": _trade_brief(worst),
                "most_used_tag": most_used_tag,
                "tag_counts": tag_counts,
                "focus": focus,
            },
        }

    def record_trade_result(
        self,
        db: Session,
        scope: TenantScope,
        account_id: int,
        *,
        realized_pnl: float,
        commission: float = 0.0,
        swap: float = 0.0,
        trade_id: int | None = None,
    ) -> dict[str, Any]:
        """Book one closed paper trade: realized profit or loss, commission, swap."""
        account = self.get_account(db, scope, account_id)
        if trade_id is not None:
            trade = db.scalar(
                select(Trade).where(Trade.id == trade_id, Trade.tenant_id == scope.tenant_id)
            )
            if trade is None:
                raise PaperLedgerError("Trade not found.")
            if not trade.is_dry_run:
                raise PaperLedgerError("The paper ledger accepts paper trades only.")
            if trade.strategy_config_id is not None and trade.strategy_config_id != account.strategy_config_id:
                raise PaperLedgerError("The trade belongs to another strategy config.")

        entries: list[PaperLedgerEntry] = []
        if float(realized_pnl) != 0.0:
            entries.append(
                self._apply_entry(db, account, kind="REALIZED_PNL", amount=float(realized_pnl), trade_id=trade_id)
            )
        if float(commission) != 0.0:
            entries.append(
                self._apply_entry(db, account, kind="COMMISSION", amount=-abs(float(commission)), trade_id=trade_id)
            )
        if float(swap) != 0.0:
            entries.append(
                self._apply_entry(db, account, kind="SWAP", amount=float(swap), trade_id=trade_id)
            )
        db.commit()
        for entry in entries:
            db.refresh(entry)
        return {
            "account": self.serialize_account(account),
            "entries": [self.serialize_entry(entry) for entry in entries],
        }

    def reset_account(self, db: Session, scope: TenantScope, account_id: int, *, initial_balance: float | None = None) -> dict[str, Any]:
        """Reset the paper account balance back to the starting balance."""
        account = self.get_account(db, scope, account_id)
        new_balance = float(initial_balance if initial_balance is not None else account.initial_balance)
        if new_balance < 0:
            raise PaperLedgerError("The opening balance cannot be negative.")
        account.initial_balance = new_balance
        account.balance = new_balance
        account.equity = new_balance
        account.updated_at = datetime.now(UTC)
        db.add(account)
        # remove old entries
        db.query(PaperLedgerEntry).filter(
            PaperLedgerEntry.tenant_id == scope.tenant_id,
            PaperLedgerEntry.account_id == account_id,
        ).delete()
        db.add(
            PaperLedgerEntry(
                tenant_id=scope.tenant_id,
                account_id=account.id,
                kind="DEPOSIT",
                amount=new_balance,
                balance_after=new_balance,
                note="Reset to opening balance",
                created_at=datetime.now(UTC),
            )
        )
        db.commit()
        db.refresh(account)
        record_tenant_audit(
            db,
            scope,
            action="PAPER_ACCOUNT_RESET",
            resource_type="PAPER_ACCOUNT",
            resource_id=account.id,
            details={"initial_balance": new_balance},
        )
        return self.serialize_account(account)

    def update_equity(self, db: Session, scope: TenantScope, account_id: int, *, equity: float) -> dict[str, Any]:
        """Set the mark-to-market equity. The cash balance does not change."""
        account = self.get_account(db, scope, account_id)
        account.equity = float(equity)
        account.updated_at = datetime.now(UTC)
        db.add(account)
        db.commit()
        db.refresh(account)
        return self.serialize_account(account)

    def _apply_entry(
        self,
        db: Session,
        account: PaperAccount,
        *,
        kind: str,
        amount: float,
        trade_id: int | None = None,
        note: str | None = None,
        tags: Any = None,
    ) -> PaperLedgerEntry:
        normalized = str(kind or "").strip().upper()
        if normalized not in ENTRY_KINDS:
            raise PaperLedgerError(f"Unknown paper ledger entry kind: {kind}")
        value = float(amount)
        if value == 0.0:
            raise PaperLedgerError("A paper ledger entry cannot be zero.")
        if normalized == "DEPOSIT" and value < 0:
            raise PaperLedgerError("A deposit must be a positive amount.")
        if normalized == "WITHDRAWAL" and value > 0:
            raise PaperLedgerError("A withdrawal must be a negative amount.")
        new_balance = float(account.balance) + value
        if normalized == "WITHDRAWAL" and new_balance < 0:
            raise PaperLedgerError("The withdrawal is larger than the paper balance.")
        now = datetime.now(UTC)
        account.balance = new_balance
        account.equity = float(account.equity) + value
        account.updated_at = now
        db.add(account)
        entry = PaperLedgerEntry(
            tenant_id=account.tenant_id,
            account_id=account.id,
            kind=normalized,
            amount=value,
            balance_after=new_balance,
            trade_id=trade_id,
            note=(note or "")[:255] or None,
            tags=tags_text(tags),
            created_at=now,
        )
        db.add(entry)
        db.flush()
        return entry

    @staticmethod
    def serialize_account(account: PaperAccount) -> dict[str, Any]:
        return {
            "id": account.id,
            "strategy_config_id": account.strategy_config_id,
            "label": account.label,
            "currency": account.currency,
            "leverage": int(account.leverage),
            "initial_balance": float(account.initial_balance),
            "balance": float(account.balance),
            "equity": float(account.equity),
            "status": account.status,
            "simulated": True,
            "disclaimer": PAPER_DISCLAIMER,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "updated_at": account.updated_at.isoformat() if account.updated_at else None,
        }

    @staticmethod
    def serialize_entry(entry: PaperLedgerEntry) -> dict[str, Any]:
        return {
            "id": entry.id,
            "account_id": entry.account_id,
            "kind": entry.kind,
            "amount": float(entry.amount),
            "balance_after": float(entry.balance_after),
            "trade_id": entry.trade_id,
            "note": entry.note,
            "tags": parse_tags(entry.tags),
            "created_at": entry.created_at.isoformat() if entry.created_at else None,
        }


def _trade_brief(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if item is None:
        return None
    return {
        "id": item.get("id"),
        "amount": float(item.get("amount") or 0.0),
        "note": item.get("note"),
        "tags": item.get("tags") or [],
        "created_at": item.get("created_at"),
    }
