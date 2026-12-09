from datetime import UTC, datetime
from statistics import median
from typing import Any, Union

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import ExecutionCostObservation, ExecutionCostProfile
from app.services.tenancy import PlatformScope, TenantScope


Scope = Union[TenantScope, PlatformScope]


class ExecutionCostService:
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
    def list_profiles(db: Session, scope: Scope) -> list[ExecutionCostProfile]:
        """List execution cost profiles scoped to the tenant."""
        if isinstance(scope, PlatformScope):
            # Platform scope sees all profiles
            return list(db.scalars(select(ExecutionCostProfile).order_by(ExecutionCostProfile.provider, ExecutionCostProfile.execution_symbol)))
        # Tenant scope sees only their own profiles
        return list(db.scalars(select(ExecutionCostProfile).where(ExecutionCostProfile.tenant_id == scope.tenant_id).order_by(ExecutionCostProfile.provider, ExecutionCostProfile.execution_symbol)))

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
        timestamp = observed_at or datetime.now(UTC)
        session = (session_label or ExecutionCostService.session_for(timestamp)).upper()
        observation = ExecutionCostObservation(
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
            provider=provider,
            execution_symbol=execution_symbol,
            session_label=session,
            window_size=window_size,
        )

    @staticmethod
    def rebuild_profile(
        db: Session,
        *,
        provider: str,
        execution_symbol: str,
        session_label: str,
        window_size: int = 500,
    ) -> ExecutionCostProfile:
        provider_key = provider.lower()
        symbol_key = execution_symbol.upper()
        session_key = session_label.upper()
        observations = list(
            db.scalars(
                select(ExecutionCostObservation)
                .where(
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
                ExecutionCostProfile.provider == provider_key,
                ExecutionCostProfile.execution_symbol == symbol_key,
                ExecutionCostProfile.session_label == session_key,
            )
        )
        if profile is None:
            profile = ExecutionCostProfile(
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
        provider: str,
        execution_symbol: str,
        session_label: str | None = None,
        minimum_samples: int = 20,
    ) -> ExecutionCostProfile | None:
        session = (session_label or ExecutionCostService.session_for()).upper()
        profile = db.scalar(
            select(ExecutionCostProfile).where(
                ExecutionCostProfile.provider == provider.lower(),
                ExecutionCostProfile.execution_symbol == execution_symbol.upper(),
                ExecutionCostProfile.session_label.in_([session, "ALL"]),
                ExecutionCostProfile.sample_size >= max(1, minimum_samples),
            ).order_by(desc(ExecutionCostProfile.session_label == session), desc(ExecutionCostProfile.sample_size))
        )
        return profile
