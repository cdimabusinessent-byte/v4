"""Revocable public share links for simulated paper track records."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import PaperAccount, PaperShareLink
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant


class PaperShareError(Exception):
    pass


class PaperShareService:
    def get_active(self, db: Session, scope: TenantScope) -> dict[str, Any] | None:
        set_database_tenant(db, scope.tenant_id)
        link = db.scalar(
            select(PaperShareLink)
            .where(PaperShareLink.tenant_id == scope.tenant_id, PaperShareLink.enabled.is_(True))
            .order_by(PaperShareLink.id.desc())
        )
        if link is None:
            return None
        return {"enabled": True, "token": link.token, "path": f"/share/track-record/{link.token}"}

    def create_or_rotate(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        for old in db.scalars(
            select(PaperShareLink).where(
                PaperShareLink.tenant_id == scope.tenant_id,
                PaperShareLink.enabled.is_(True),
            )
        ).all():
            old.enabled = False
            old.revoked_at = now
        link = PaperShareLink(
            tenant_id=scope.tenant_id,
            token=secrets.token_urlsafe(24),
            enabled=True,
        )
        db.add(link)
        db.commit()
        db.refresh(link)
        record_tenant_audit(db, scope.tenant_id, "paper.share_link.create", "paper_share_link", str(link.id))
        db.commit()
        return {"enabled": True, "token": link.token, "path": f"/share/track-record/{link.token}"}

    def revoke(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        now = datetime.now(UTC)
        rows = db.scalars(
            select(PaperShareLink).where(
                PaperShareLink.tenant_id == scope.tenant_id,
                PaperShareLink.enabled.is_(True),
            )
        ).all()
        for link in rows:
            link.enabled = False
            link.revoked_at = now
        db.commit()
        if rows:
            record_tenant_audit(db, scope.tenant_id, "paper.share_link.revoke", "paper_share_link", str(rows[0].id))
            db.commit()
        return {"enabled": False}

    def public_track_record(self, db: Session, token: str) -> dict[str, Any] | None:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(text("SET LOCAL app.share_token = :token"), {"token": token})
        link = db.scalar(
            select(PaperShareLink).where(
                PaperShareLink.token == token,
                PaperShareLink.enabled.is_(True),
            )
        )
        if link is None:
            return None
        set_database_tenant(db, link.tenant_id)
        accounts = db.scalars(
            select(PaperAccount).where(PaperAccount.tenant_id == link.tenant_id)
        ).all()
        total_pnl = sum(float(item.balance) - float(item.initial_balance) for item in accounts)
        return {
            "simulated": True,
            "disclaimer": PAPER_DISCLAIMER,
            "accounts": len(accounts),
            "total_simulated_pnl": round(total_pnl, 2),
            "total_balance": round(sum(float(item.balance) for item in accounts), 2),
            "label": "Verified track record",
            "generated_at": datetime.now(UTC).isoformat(),
        }
