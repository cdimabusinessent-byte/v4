"""Paper ledger core (TODO item 19).

A paper account is a simulated account that belongs to one user paper strategy
config (``user_paper`` track of item 14). It has its own balance and its own
ledger entries. This module never talks to a broker: it has no MT5 client and
no order path. Live orders go through the Beacon default track only.

All amounts are signed changes to the account balance. The entries of an
account add up to its balance.
"""

from __future__ import annotations

from datetime import UTC, datetime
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
    ) -> dict[str, Any]:
        account = self.get_account(db, scope, account_id)
        entry = self._apply_entry(db, account, kind=kind, amount=amount, trade_id=trade_id, note=note)
        db.commit()
        db.refresh(entry)
        return self.serialize_entry(entry)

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
            "created_at": entry.created_at.isoformat() if entry.created_at else None,
        }
