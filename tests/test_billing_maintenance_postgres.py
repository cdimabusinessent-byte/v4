"""Billing maintenance must run once, even with two web processes.

The first process holds the database lock. The second process must find the
lock taken, skip its pass, and leave the finished trial alone. When the
first process ends, the next pass runs and ends the trial.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.main import (
    _BILLING_MAINTENANCE_LOCK_KEY,
    _billing_maintenance_run_lock,
    run_billing_maintenance_once,
)
from app.models import Subscription, Tenant, TenantEntitlement
from app.services.plans import apply_plan
from app.services.tenancy import set_database_tenant


def _settings(**overrides) -> SimpleNamespace:
    values = {
        "billing_enabled": True,
        "billing_dunning_grace_days": 7,
        "billing_trial_days": 14,
        "billing_maintenance_interval_seconds": 3600,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.postgres
def test_second_web_process_cannot_take_the_lock(postgres_engine) -> None:
    SessionLocal = sessionmaker(bind=postgres_engine, expire_on_commit=False)
    config = _settings()

    # First web process: one tenant with a finished trial.
    with SessionLocal() as first_db:
        tenant = Tenant(id=str(uuid4()), name="Lock tenant")
        first_db.add(tenant)
        first_db.commit()
        tenant_id = tenant.id

        set_database_tenant(first_db, tenant_id)
        apply_plan(first_db, tenant_id, "TRADER", status="ACTIVE", source="TRIAL")
        subscription = first_db.get(Subscription, tenant_id)
        assert subscription is not None
        subscription.trial_used = True
        subscription.status = "TRIALING"
        subscription.trial_ends_at = datetime.now(UTC) - timedelta(minutes=1)
        first_db.add(subscription)
        first_db.commit()
        set_database_tenant(first_db, "")
        first_db.commit()

    # The first process holds the lock on its own connection for its whole pass.
    first_connection = postgres_engine.connect()
    try:
        acquired = first_connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"),
            {"key": _BILLING_MAINTENANCE_LOCK_KEY},
        ).scalar()
        assert acquired is True

        # A different connection stands for the second web process. It keeps
        # its own process lock free, so only the database lock can stop it.
        assert _billing_maintenance_run_lock.acquire(blocking=False) is True
        try:
            second_factory = sessionmaker(bind=postgres_engine, expire_on_commit=False)
            skipped = asyncio.run(run_billing_maintenance_once(config, second_factory))
        finally:
            _billing_maintenance_run_lock.release()

        assert skipped["skipped"] == 1, skipped
        assert skipped["trials_ended"] == 0, skipped

        # The blocked pass changed nothing.
        with SessionLocal() as check_db:
            set_database_tenant(check_db, tenant_id)
            assert check_db.get(Subscription, tenant_id).status == "TRIALING"  # type: ignore[union-attr]
            assert check_db.get(TenantEntitlement, tenant_id).status == "ACTIVE"  # type: ignore[union-attr]
            set_database_tenant(check_db, "")

        # The first process ends. Unlock, then the next pass runs.
        first_connection.execute(
            text("SELECT pg_advisory_unlock(:key)"),
            {"key": _BILLING_MAINTENANCE_LOCK_KEY},
        )
    finally:
        first_connection.close()

    result_factory = sessionmaker(bind=postgres_engine, expire_on_commit=False)
    result = asyncio.run(run_billing_maintenance_once(config, result_factory))
    assert result["skipped"] == 0, result
    assert result["trials_ended"] == 1, result

    with SessionLocal() as check_db:
        set_database_tenant(check_db, tenant_id)
        assert check_db.get(Subscription, tenant_id).status == "TRIAL_ENDED"  # type: ignore[union-attr]
        entitlement = check_db.get(TenantEntitlement, tenant_id)
        assert entitlement is not None
        assert entitlement.plan_code == "PAPER"
        assert entitlement.status == "READ_ONLY"
        set_database_tenant(check_db, "")
