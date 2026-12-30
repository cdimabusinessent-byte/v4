"""M1: plan catalog, subscriptions, and the entitlement snapshot."""

from __future__ import annotations

import json
from pathlib import Path

from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.main import create_app, get_db
from app.models import AppUser, Base, Plan, Subscription, TenantEntitlement
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import (
    PLAN_CATALOG,
    apply_plan,
    has_feature,
    seed_plans,
    tenant_plan_payload,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EMAIL = "plans@example.com"
PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session, email: str = EMAIL) -> str:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def test_seed_plans_is_idempotent_and_matches_the_catalog() -> None:
    db, _ = make_db()
    assert seed_plans(db) == len(PLAN_CATALOG)
    db.commit()
    assert seed_plans(db) == len(PLAN_CATALOG)
    db.commit()

    rows = {row.code: row for row in db.scalars(select(Plan)).all()}
    assert set(rows) == set(PLAN_CATALOG)
    for code, spec in PLAN_CATALOG.items():
        row = rows[code]
        assert json.loads(row.features_json) == list(spec.features)
        assert json.loads(row.limits_json) == spec.limits
        assert row.price_cents == spec.price_cents
        assert row.currency == "USD"
    db.close()


def test_registration_creates_free_plan_snapshot_and_subscription() -> None:
    db, _ = make_db()
    tenant_id = register(db)

    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    assert entitlement.plan_code == "PAPER"
    assert entitlement.status == "ACTIVE"
    assert entitlement.source == "PLAN"
    assert entitlement.live_execution_allowed is False
    assert entitlement.max_profiles == PLAN_CATALOG["PAPER"].limits["max_profiles"]
    assert has_feature(entitlement, "exec.paper") is True
    assert has_feature(entitlement, "exec.live") is False

    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    assert subscription.plan_code == "PAPER"
    assert subscription.status == "ACTIVE"
    assert subscription.provider == "internal"
    assert subscription.seats == 1
    db.close()


def test_apply_plan_moves_the_snapshot_and_falls_back_to_free() -> None:
    db, _ = make_db()
    tenant_id = register(db)

    apply_plan(db, tenant_id, "TRADER")
    db.commit()
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    assert entitlement.plan_code == "TRADER"
    assert entitlement.live_execution_allowed is True
    assert has_feature(entitlement, "exec.live") is True
    assert entitlement.max_profiles == PLAN_CATALOG["TRADER"].limits["max_profiles"]
    assert db.get(Subscription, tenant_id).plan_code == "TRADER"

    # An unknown plan code never grants paid features.
    apply_plan(db, tenant_id, "NOT-A-PLAN")
    db.commit()
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement.plan_code == "PAPER"
    assert entitlement.live_execution_allowed is False
    db.close()


def test_tenant_plan_payload_reads_the_stored_snapshot() -> None:
    db, _ = make_db()
    seed_plans(db)
    tenant_id = register(db)
    db.commit()

    payload = tenant_plan_payload(db, tenant_id)
    assert payload["plan"]["code"] == "PAPER"
    assert payload["plan"]["name"] == "Paper"
    assert payload["status"] == "ACTIVE"
    assert "exec.paper" in payload["features"]
    assert "exec.live" not in payload["features"]
    assert payload["limits"]["max_profiles"] == PLAN_CATALOG["PAPER"].limits["max_profiles"]
    assert payload["subscription"]["status"] == "ACTIVE"
    db.close()


def test_billing_endpoints_return_catalog_and_tenant_plan() -> None:
    db, _ = make_db()
    seed_plans(db)
    tenant_id = register(db)
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        public = client.get("/api/plans")
        assert public.status_code == 200, public.text
        codes = [item["code"] for item in public.json()["plans"]]
        assert codes == ["PAPER", "TRADER", "DESK", "ENTERPRISE"]

        anonymous = client.get("/api/billing/plan")
        assert anonymous.status_code == 401, anonymous.text

        login = app.state.mobile_auth_service.login_user(
            db,
            __import__("app.schemas", fromlist=["MobileAuthLoginRequest"]).MobileAuthLoginRequest(
                email=EMAIL, password=PASSWORD
            ),
        )
        headers = {"Authorization": f"Bearer {login['session']['token']}"}
        plan = client.get("/api/billing/plan", headers=headers)
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert body["tenant_id"] == tenant_id
        assert body["plan"]["code"] == "PAPER"
        assert body["features"] == list(PLAN_CATALOG["PAPER"].features)
    db.close()


def test_migration_seeds_plans_and_backfills_existing_tenants(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_saas_plans.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261212_000026_password_reset_and_invites")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('tenant-legacy', 'Legacy', 'PERSONAL', 'ACTIVE', datetime('now'), datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO tenant_entitlements "
                "(tenant_id, plan_code, max_profiles, max_active_workers, live_execution_allowed, updated_at) "
                "VALUES ('tenant-legacy', 'TRADER', 3, 1, 0, datetime('now'))"
            )
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        codes = {row[0] for row in connection.execute(text("SELECT code FROM plans"))}
        entitlement = connection.execute(
            text(
                "SELECT plan_code, max_profiles, features_json, status, source "
                "FROM tenant_entitlements WHERE tenant_id = 'tenant-legacy'"
            )
        ).one()
        subscription = connection.execute(
            text("SELECT plan_code, status, provider FROM subscriptions WHERE tenant_id = 'tenant-legacy'")
        ).one()

    assert codes == {"PAPER", "TRADER", "TRADER_ANNUAL", "DESK", "DESK_ANNUAL", "ENTERPRISE"}
    assert entitlement[0] == "TRADER"
    assert entitlement[1] == PLAN_CATALOG["TRADER"].limits["max_profiles"]
    assert "exec.live" in json.loads(entitlement[2])
    assert entitlement[3] == "ACTIVE"
    assert entitlement[4] == "PLAN"
    assert tuple(subscription) == ("TRADER", "ACTIVE", "internal")

    # The seeded rows must equal the catalog the application reads, or a
    # migrated database and a fresh one would sell different plans.
    with engine.connect() as connection:
        seeded = {
            row[0]: row
            for row in connection.execute(
                text(
                    "SELECT code, name, price_cents, currency, interval, features_json, limits_json "
                    "FROM plans"
                )
            )
        }
    assert set(seeded) == set(PLAN_CATALOG)
    for code, spec in PLAN_CATALOG.items():
        row = seeded[code]
        assert row[1] == spec.name, f"{code} name drifted"
        assert row[2] == spec.price_cents, f"{code} price drifted"
        assert row[3] == spec.currency, f"{code} currency drifted"
        assert row[4] == spec.interval, f"{code} interval drifted"
        assert json.loads(row[5]) == list(spec.features), f"{code} features drifted"
        assert json.loads(row[6]) == spec.limits, f"{code} limits drifted"

    command.downgrade(config, "20261212_000026_password_reset_and_invites")
    inspector = inspect(engine)
    assert "plans" not in inspector.get_table_names()
    assert "subscriptions" not in inspector.get_table_names()
    remaining = {column["name"] for column in inspector.get_columns("tenant_entitlements")}
    assert "features_json" not in remaining
    assert "status" not in remaining
