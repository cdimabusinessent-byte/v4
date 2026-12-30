from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CreditTransaction, ReferralAttribution
from app.services import billing as billing_service
from app.services.billing import BillingError
from app.services import referrals as referral_service
from app.services.plans import public_plan_payload, tenant_plan_payload

BILLING_ROLES = {"OWNER", "ADMIN"}


class CheckoutBody(BaseModel):
    plan_code: str = Field(min_length=2, max_length=40)
    provider: str | None = Field(default=None, max_length=20)


class TrialBody(BaseModel):
    plan_code: str = Field(min_length=2, max_length=40)


class TopupBody(BaseModel):
    bucket: str = Field(min_length=3, max_length=20)
    pack_code: str = Field(min_length=3, max_length=20)
    provider: str | None = Field(default=None, max_length=20)


def _billing_actor(principal: Any) -> Any:
    role = str(getattr(principal, "role", "") or "").upper()
    if role not in BILLING_ROLES:
        raise HTTPException(status_code=403, detail="Only the account owner can change billing.")
    return principal


def build_billing_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    """Plan, checkout, portal, invoice and webhook endpoints.

    ``/api/plans`` is public: it is the pricing page data and contains only
    catalog values. ``/api/billing/plan`` is tenant-scoped and returns the
    stored snapshot, so the browser never derives a feature list by itself.
    ``/api/billing/webhook/{provider}`` is the one endpoint without a session:
    the provider signs the raw body with a shared secret.
    """
    router = APIRouter(tags=["billing"])

    @router.get("/api/plans")
    async def list_plans() -> dict[str, Any]:
        return {"schema_version": "1.0", "plans": public_plan_payload()}

    @router.get("/api/billing/plan")
    async def current_plan(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        payload = tenant_plan_payload(db, tenant_id)
        return {"schema_version": "1.0", **payload}

    @router.get("/api/billing/providers")
    async def providers(request: Request) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            **billing_service.provider_options(request.app.state.settings),
        }

    @router.post("/api/billing/checkout")
    async def checkout(
        payload: CheckoutBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = _billing_actor(request.state.principal)
        try:
            result = billing_service.start_checkout(
                db,
                request.app.state.settings,
                tenant_id=principal.tenant_id,
                email=principal.email,
                plan_code=payload.plan_code,
                provider=payload.provider,
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.get("/api/billing/credits")
    async def credits(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        return {"schema_version": "1.0", **billing_service.tenant_credit_summary(db, tenant_id)}

    @router.get("/api/billing/credits/ledger")
    async def credit_ledger(
        request: Request,
        limit: int = Query(50, ge=1, le=200),
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        rows = db.scalars(
            select(CreditTransaction)
            .where(CreditTransaction.tenant_id == tenant_id)
            .order_by(CreditTransaction.created_at.desc(), CreditTransaction.id.desc())
            .limit(limit)
        ).all()
        return {
            "schema_version": "1.0",
            "transactions": [
                {
                    "id": row.id,
                    "bucket": row.bucket,
                    "amount": row.amount,
                    "reason": row.reason,
                    "ref_id": row.ref_id,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ],
        }

    @router.get("/api/billing/referral-code")
    @router.get("/api/referrals/code")
    async def referral_code(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        tenant_id = principal.tenant_id
        code = referral_service.create_referral_code(db, tenant_id, getattr(principal, "user_id", None))
        rows = db.scalars(
            select(ReferralAttribution).where(ReferralAttribution.referrer_tenant_id == tenant_id)
        ).all()
        return {
            "schema_version": "1.0",
            "code": code,
            "referrals": len(rows),
            "pending": sum(1 for row in rows if row.status == "pending"),
            "confirmed": sum(1 for row in rows if row.status == "confirmed"),
        }

    @router.get("/api/referrals/summary")
    async def referral_summary_endpoint(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        code = referral_service.create_referral_code(
            db, principal.tenant_id, getattr(principal, "user_id", None)
        )
        progress = referral_service.referral_progress(db, principal.tenant_id)
        return {
            "schema_version": "1.0",
            "code": code,
            "link": f"/register?ref={code}",
            **progress,
        }

    @router.get("/api/referrals")
    async def referrals_list(
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        items = referral_service.referral_list(db, tenant_id, limit=limit)
        total = referral_service.referral_progress(db, tenant_id)["total"]
        return {"schema_version": "1.0", "items": items, "total": total}

    @router.get("/api/referrals/terms")
    async def referrals_terms(
        _: None = Depends(operator_dependency),
    ) -> dict[str, Any]:
        return {"schema_version": "1.0", **referral_service.referral_terms()}

    @router.post("/api/billing/credits/topup")
    async def topup_checkout(
        payload: TopupBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = _billing_actor(request.state.principal)
        try:
            result = billing_service.start_topup_checkout(
                db,
                request.app.state.settings,
                tenant_id=principal.tenant_id,
                email=principal.email,
                bucket=payload.bucket,
                pack_code=payload.pack_code,
                provider=payload.provider,
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/billing/portal")
    async def portal(
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = _billing_actor(request.state.principal)
        try:
            result = billing_service.start_portal(
                db, request.app.state.settings, tenant_id=principal.tenant_id
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.get("/api/billing/invoices")
    async def invoices(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        items = billing_service.tenant_invoices(db, tenant_id)
        return {"schema_version": "1.0", "items": items, "total": len(items)}

    @router.post("/api/billing/trial")
    async def trial(
        payload: TrialBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = _billing_actor(request.state.principal)
        try:
            result = billing_service.start_trial(
                db,
                request.app.state.settings,
                tenant_id=principal.tenant_id,
                plan_code=payload.plan_code,
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/billing/webhook/{provider}")
    async def webhook(provider: str, request: Request, db: Session = Depends(database_dependency)) -> dict[str, Any]:
        raw = await request.body()
        try:
            result = billing_service.record_webhook(
                db,
                request.app.state.settings,
                provider,
                dict(request.headers),
                raw,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except BillingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/billing/maintenance")
    async def maintenance(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        if str(getattr(principal, "role", "")).upper() != "PLATFORM_ADMIN":
            raise HTTPException(status_code=403, detail="Platform administrator access required.")
        result = billing_service.run_maintenance(db, request.app.state.settings)
        return {"schema_version": "1.0", **result}

    return router
