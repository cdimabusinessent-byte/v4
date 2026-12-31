"""Grounded weekly recap for the AI companion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PaperAccount, PaperLedgerEntry
from app.services.paper_ledger import PNL_KINDS
from app.services.tenancy import TenantScope, set_database_tenant


def weekly_recap(db: Session, scope: TenantScope) -> dict[str, Any]:
    """Return a short paper-only recap from stored rows. Never calls the AI."""
    set_database_tenant(db, scope.tenant_id)
    since = datetime.now(UTC) - timedelta(days=7)
    accounts = db.scalars(
        select(PaperAccount).where(PaperAccount.tenant_id == scope.tenant_id)
    ).all()
    entries = db.scalars(
        select(PaperLedgerEntry).where(
            PaperLedgerEntry.tenant_id == scope.tenant_id,
            PaperLedgerEntry.created_at >= since,
            PaperLedgerEntry.kind.in_(tuple(PNL_KINDS)),
        )
    ).all()
    net = round(sum(float(item.amount or 0.0) for item in entries), 2)
    closed = sum(1 for item in entries if item.kind == "REALIZED_PNL")
    return {
        "simulated": True,
        "grounded": True,
        "window_days": 7,
        "paper_accounts": len(accounts),
        "closed_trades": closed,
        "net_simulated_pnl": net,
        "summary": (
            f"Paper recap: {closed} closed trade(s) and net simulated P&L {net:+.2f} "
            f"across {len(accounts)} account(s) in the last 7 days. Simulated results."
            if accounts
            else "Paper recap: no paper accounts yet. Open a paper account to start."
        ),
        "generated_at": datetime.now(UTC).isoformat(),
    }
