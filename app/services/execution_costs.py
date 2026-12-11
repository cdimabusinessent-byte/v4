from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from statistics import median
from typing import Any, Union

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import ExecutionCostObservation, ExecutionCostProfile, Tenant
from app.services.tenancy import PlatformScope, TenantScope, set_database_tenant


Scope = Union[TenantScope, PlatformScope]


class ExecutionCostService:
    @staticmethod
    def _tenant_id(scope: Scope | None) -> str:
        return scope.tenant_id if scope is not None else "local"

    @staticmethod
    def to_dict(profile: ExecutionCostProfile) -> dict[str, object]:
        return {
            "id": profile.id,
            "provider": profile.provider,
            "execution_symbol": profile.execution_symbol,
            "session_label": profile.session_label,
            "sample_size": profile.sample_size,
            "median_spread_bps": profile.median_spread_bps,
            "median_slippage_bps": profile.median_slippage_bps,
            "median_fee_bps": profile.median_fee_bps,
            "observed_from": profile.observed_from.isoformat(),
            "observed_to": profile.observed_to.isoformat(),
            "updated_at": profile.updated_at.isoformat(),
        }

    @staticmethod
    def list_profiles(db: Session, scope: Scope | None = None) -> list[ExecutionCostProfile]:
        """List cost profiles owned by the requesting tenant only.

        PlatformScope intentionally does not become an ambient all-tenant
        list. Use :meth:`platform_aggregates` for anonymized cohorts.
        """
        tenant_id = ExecutionCostService._tenant_id(scope)
        return list(
            db.scalars(
                select(ExecutionCostProfile)
                .where(ExecutionCostProfile.tenant_id == tenant_id)
                .order_by(ExecutionCostProfile.provider, ExecutionCostProfile.execution_symbol)
            )
        )

    @staticmethod
    def platform_aggregates(db: Session, *, minimum_tenants: int = 3) -> list[dict[str, Any]]:
        """Return anonymized cost cohorts without bypassing tenant RLS.

        Each tenant is read under its own transaction-local ``app.tenant_id``
        scope. A cohort is emitted only when at least ``minimum_tenants``
        distinct tenants contributed and no tenant identifier is returned.
        """
        minimum = max(2, int(minimum_tenants))
        db.flush()
        tenant_ids = list(
            db.scalars(
                select(Tenant.id).where(Tenant.kind != "PLATFORM", Tenant.status == "ACTIVE")
            ).all()
        )
        previous_tenant = db.info.get("tenant_id")
        grouped: dict[tuple[str, str, str], list[ExecutionCostProfile]] = defaultdict(list)
        try:
            for tenant_id in tenant_ids:
                set_database_tenant(db, tenant_id)
                rows = db.scalars(
                    select(ExecutionCostProfile).where(ExecutionCostProfile.tenant_id == tenant_id)
                ).all()
                for row in rows:
                    grouped[(row.provider, row.execution_symbol, row.session_label)].append(row)
        finally:
            if previous_tenant:
                set_database_tenant(db, previous_tenant)
            else:
                # Clear both the session marker and PostgreSQL's
                # transaction-local GUC; leaving the last tenant set would
                # make subsequent statements in this transaction read that
                # tenant's rows.
                set_database_tenant(db, "")
                db.info.pop("tenant_id", None)

        aggregates: list[dict[str, Any]] = []
        for (provider, execution_symbol, session_label), rows in grouped.items():
            tenant_count = len({row.tenant_id for row in rows})
            if tenant_count < minimum:
                continue
            aggregates.append(
                {
                    "provider": provider,
                    "execution_symbol": execution_symbol,
                    "session_label": session_label,
                    "tenant_count": tenant_count,
                    "sample_size": sum(int(row.sample_size) for row in rows),
                    "median_spread_bps": median(float(row.median_spread_bps) for row in rows),
                    "median_slippage_bps": median(float(row.median_slippage_bps) for row in rows),
                    "median_fee_bps": median(float(row.median_fee_bps) for row in rows),
                    "observed_from": min(row.observed_from for row in rows).isoformat(),
                    "observed_to": max(row.observed_to for row in rows).isoformat(),
                    "updated_at": max(row.updated_at for row in rows).isoformat(),
                }
            )
        return sorted(aggregates, key=lambda item: (item["provider"], item["execution_symbol"], item["session_label"]))

    @staticmethod
    def session_for(timestamp: datetime | None = None) -> str:
        hour = (timestamp or datetime.now(UTC)).astimezone(UTC).hour
        if hour < 7:
            return "ASIA"
        if hour < 13:
            return "LONDON"
        if hour < 21:
            return "NEW_YORK"
        return "ASIA"

    @staticmethod
    def record(
        db: Session,
        *,
        scope: Scope | None = None,
        provider: str,
        execution_symbol: str,
        spread_bps: float,
        slippage_bps: float,
        fee_bps: float,
        session_label: str | None = None,
        source: str = "EXECUTION_TCA",
        observed_at: datetime | None = None,
        window_size: int = 500,
    ) -> ExecutionCostProfile:
        tenant_id = ExecutionCostService._tenant_id(scope)
        timestamp = observed_at or datetime.now(UTC)
        session = (session_label or ExecutionCostService.session_for(timestamp)).upper()
        observation = ExecutionCostObservation(
            tenant_id=tenant_id,
            provider=provider.lower(),
            execution_symbol=execution_symbol.upper(),
            session_label=session,
            spread_bps=max(0.0, float(spread_bps)),
            slippage_bps=max(0.0, float(slippage_bps)),
            fee_bps=max(0.0, float(fee_bps)),
            source=source,
            observed_at=timestamp,
        )
        db.add(observation)
        db.flush()
        return ExecutionCostService.rebuild_profile(
            db,
            scope=scope,
            provider=provider,
            execution_symbol=execution_symbol,
            session_label=session,
            window_size=window_size,
        )

    @staticmethod
    def rebuild_profile(
        db: Session,
        *,
        scope: Scope | None = None,
        provider: str,
        execution_symbol: str,
        session_label: str,
        window_size: int = 500,
    ) -> ExecutionCostProfile:
        tenant_id = ExecutionCostService._tenant_id(scope)
        provider_key = provider.lower()
        symbol_key = execution_symbol.upper()
        session_key = session_label.upper()
        observations = list(
            db.scalars(
                select(ExecutionCostObservation)
                .where(
                    ExecutionCostObservation.tenant_id == tenant_id,
                    ExecutionCostObservation.provider == provider_key,
                    ExecutionCostObservation.execution_symbol == symbol_key,
                    ExecutionCostObservation.session_label == session_key,
                )
                .order_by(desc(ExecutionCostObservation.observed_at))
                .limit(max(1, window_size))
            )
        )
        if not observations:
            raise ValueError("No execution-cost observations exist for this scope.")
        profile = db.scalar(
            select(ExecutionCostProfile).where(
                ExecutionCostProfile.tenant_id == tenant_id,
                ExecutionCostProfile.provider == provider_key,
                ExecutionCostProfile.execution_symbol == symbol_key,
                ExecutionCostProfile.session_label == session_key,
            )
        )
        if profile is None:
            profile = ExecutionCostProfile(
                tenant_id=tenant_id,
                provider=provider_key,
                execution_symbol=symbol_key,
                session_label=session_key,
                sample_size=0,
                median_spread_bps=0.0,
                median_slippage_bps=0.0,
                median_fee_bps=0.0,
                observed_from=observations[-1].observed_at,
                observed_to=observations[0].observed_at,
            )
            db.add(profile)
        profile.sample_size = len(observations)
        profile.median_spread_bps = median(item.spread_bps for item in observations)
        profile.median_slippage_bps = median(item.slippage_bps for item in observations)
        profile.median_fee_bps = median(item.fee_bps for item in observations)
        timestamp_key = lambda item: item.observed_at.replace(tzinfo=None)
        profile.observed_from = min(observations, key=timestamp_key).observed_at
        profile.observed_to = max(observations, key=timestamp_key).observed_at
        profile.updated_at = datetime.now(UTC)
        db.flush()
        return profile

    @staticmethod
    def resolve(
        db: Session,
        *,
        scope: Scope | None = None,
        provider: str,
        execution_symbol: str,
        session_label: str | None = None,
        minimum_samples: int = 20,
    ) -> ExecutionCostProfile | None:
        tenant_id = ExecutionCostService._tenant_id(scope)
        session = (session_label or ExecutionCostService.session_for()).upper()
        profile = db.scalar(
            select(ExecutionCostProfile).where(
                ExecutionCostProfile.tenant_id == tenant_id,
                ExecutionCostProfile.provider == provider.lower(),
                ExecutionCostProfile.execution_symbol == execution_symbol.upper(),
                ExecutionCostProfile.session_label.in_([session, "ALL"]),
                ExecutionCostProfile.sample_size >= max(1, minimum_samples),
            ).order_by(desc(ExecutionCostProfile.session_label == session), desc(ExecutionCostProfile.sample_size))
        )
        return profile
