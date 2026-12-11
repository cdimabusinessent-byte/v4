from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Tenant
from app.services.execution_costs import ExecutionCostService
from app.services.tenancy import TenantScope


def test_empirical_profile_uses_session_medians_and_sample_floor() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        timestamp = datetime(2026, 1, 1, 9, tzinfo=UTC)
        for spread, slippage, fee in [(2.0, 1.0, 4.0), (4.0, 3.0, 6.0), (100.0, 5.0, 8.0)]:
            profile = ExecutionCostService.record(
                db,
                provider="MT5",
                execution_symbol="EURUSD",
                spread_bps=spread,
                slippage_bps=slippage,
                fee_bps=fee,
                observed_at=timestamp,
            )
        db.commit()

        assert profile.sample_size == 3
        assert profile.median_spread_bps == 4.0
        assert profile.median_slippage_bps == 3.0
        assert profile.median_fee_bps == 6.0
        assert ExecutionCostService.resolve(
            db, provider="mt5", execution_symbol="EURUSD", session_label="LONDON", minimum_samples=4
        ) is None
        resolved = ExecutionCostService.resolve(
            db, provider="mt5", execution_symbol="EURUSD", session_label="LONDON", minimum_samples=3
        )
        assert resolved is not None
        assert resolved.id == profile.id


def test_cost_profiles_are_tenant_scoped_and_aggregates_are_anonymous() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    timestamp = datetime(2026, 1, 1, 9, tzinfo=UTC)
    with Session(engine) as db:
        db.add_all(
            [
                Tenant(id="tenant-a", name="Tenant A", kind="PERSONAL", status="ACTIVE"),
                Tenant(id="tenant-b", name="Tenant B", kind="PERSONAL", status="ACTIVE"),
            ]
        )
        db.commit()

        ExecutionCostService.record(
            db,
            scope=TenantScope(tenant_id="tenant-a"),
            provider="mt5",
            execution_symbol="EURUSD",
            spread_bps=2.0,
            slippage_bps=1.0,
            fee_bps=4.0,
            observed_at=timestamp,
        )
        ExecutionCostService.record(
            db,
            scope=TenantScope(tenant_id="tenant-b"),
            provider="mt5",
            execution_symbol="EURUSD",
            spread_bps=6.0,
            slippage_bps=3.0,
            fee_bps=8.0,
            observed_at=timestamp,
        )
        db.commit()

        profiles_a = ExecutionCostService.list_profiles(db, TenantScope(tenant_id="tenant-a"))
        profiles_b = ExecutionCostService.list_profiles(db, TenantScope(tenant_id="tenant-b"))
        assert [profile.tenant_id for profile in profiles_a] == ["tenant-a"]
        assert [profile.tenant_id for profile in profiles_b] == ["tenant-b"]
        assert profiles_a[0].median_spread_bps == 2.0
        assert profiles_b[0].median_spread_bps == 6.0

        # A tenant cannot resolve another tenant's profile.
        assert (
            ExecutionCostService.resolve(
                db,
                scope=TenantScope(tenant_id="tenant-a"),
                provider="mt5",
                execution_symbol="EURUSD",
                session_label="LONDON",
                minimum_samples=1,
            ).tenant_id
            == "tenant-a"
        )

        # Platform reporting is cohort-gated and carries no tenant identifiers.
        assert ExecutionCostService.platform_aggregates(db, minimum_tenants=3) == []
        aggregates = ExecutionCostService.platform_aggregates(db, minimum_tenants=2)
        assert len(aggregates) == 1
        assert aggregates[0]["tenant_count"] == 2
        assert "tenant_id" not in aggregates[0]
        assert aggregates[0]["median_spread_bps"] == 4.0
