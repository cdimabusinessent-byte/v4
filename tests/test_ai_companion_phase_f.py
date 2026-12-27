"""Phase F tests for event companion and proactive messages.

Covers: no proactive message during halt; one per hour maximum; opt-out makes
zero; quiet hours; notification and push reuse; stored-event API; and an orb
event pulse only when a stored event is returned.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AppUser,
    Base,
    PushNotification,
    PushSubscription,
    RiskControlState,
    TenantNotification,
    TenantRuntimeState,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_companion import AiCompanionService
from app.services import ai_proactive
from app.services import push as push_service
from app.services.ai_proactive import AiProactiveService, ProactiveDispatchQueue
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.risk_ledger import RiskLedgerService
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"
SECRET = "sk-phase-f-secret"
EMAIL_A = "phase-f-a@example.com"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "app" / "static" / "js" / "companion.js"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def make_settings(**overrides) -> Settings:
    values = {
        "ai_companion_enabled": True,
        "ai_companion_model": MODEL,
        "ai_companion_api_url": URL,
        "ai_companion_api_key": SECRET,
        "ai_companion_proactive_enabled": True,
        "ai_companion_proactive_min_seconds": 3600,
    }
    values.update(overrides)
    return Settings(**values)


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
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


def set_plan(db: Session, tenant_id: str, plan: str) -> None:
    apply_plan(db, tenant_id, plan)
    db.commit()


def headers_for(app, db: Session, email: str) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


def test_no_proactive_message_during_halt() -> None:
    db = make_db()
    settings = make_settings()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
    db.add(
        TenantRuntimeState(
            tenant_id="tenant-a",
            auto_trading_enabled=True,
            emergency_halt_enabled=True,
            selected_symbols_json="[]",
            symbol_volumes_json="{}",
            version=1,
        )
    )
    db.commit()

    result = AiProactiveService(settings).emit_event(
        db,
        scope,
        "position_opened",
        symbol="EURUSD",
        now=datetime(2026, 12, 27, 10, 0),
    )
    assert result["sent"] is False
    assert result["reason"] == "halted"
    assert db.scalars(select(TenantNotification)).all() == []
    assert db.scalars(select(PushNotification)).all() == []

    # A risk-control emergency stop also counts as a halt.
    db.query(TenantRuntimeState).delete()
    db.add(
        RiskControlState(
            scope="tenant-a",
            tenant_id="tenant-a",
            emergency_stop_enabled=True,
            reason="test halt",
            changed_by="test",
        )
    )
    db.commit()
    stopped = AiProactiveService(settings).emit_event(
        db,
        scope,
        "position_opened",
        now=datetime(2026, 12, 27, 10, 0),
    )
    assert stopped["sent"] is False
    assert stopped["reason"] == "halted"
    assert db.scalars(select(TenantNotification)).all() == []


def test_one_proactive_message_per_hour_maximum() -> None:
    db = make_db()
    settings = make_settings()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
    service = AiProactiveService(settings)
    start = datetime(2026, 12, 27, 10, 0)

    first = service.emit_event(
        db,
        scope,
        "position_opened",
        symbol="EURUSD",
        now=start,
    )
    assert first["sent"] is True
    assert first["notification_id"]
    assert len(first["push_ids"]) == 1

    stored = db.scalars(select(TenantNotification)).all()
    assert len(stored) == 1
    assert stored[0].kind == "AI_EVENT_position_opened"
    assert stored[0].title == "Position opened"
    assert "EURUSD" in stored[0].body
    pushes = db.scalars(select(PushNotification)).all()
    assert len(pushes) == 1
    assert pushes[0].category == "AI_EVENT"
    assert pushes[0].user_id == 1
    assert pushes[0].url_path == "/ui/companion"
    assert pushes[0].message == stored[0].body

    blocked = service.emit_event(
        db,
        scope,
        "target_hit",
        symbol="EURUSD",
        now=start + timedelta(minutes=30),
    )
    assert blocked["sent"] is False
    assert blocked["reason"] == "throttled"
    assert len(db.scalars(select(TenantNotification)).all()) == 1
    assert len(db.scalars(select(PushNotification)).all()) == 1

    later = service.emit_event(
        db,
        scope,
        "target_hit",
        symbol="EURUSD",
        now=start + timedelta(seconds=3601),
    )
    assert later["sent"] is True
    assert len(db.scalars(select(TenantNotification)).all()) == 2
    assert len(db.scalars(select(PushNotification)).all()) == 2


def test_opt_out_makes_zero() -> None:
    db = make_db()
    settings = make_settings()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    service = AiProactiveService(settings)

    # No preference row means no opt-in.
    missing = service.emit_event(
        db, scope, "position_opened", symbol="EURUSD", now=datetime(2026, 12, 27, 10, 0)
    )
    assert missing["sent"] is False
    assert missing["reason"] == "opt_out"

    companion = AiCompanionService(settings)
    companion.update_preferences(db, scope, proactive_enabled=True)
    companion.update_preferences(db, scope, proactive_enabled=False)
    opted_out = service.emit_event(
        db, scope, "position_opened", symbol="EURUSD", now=datetime(2026, 12, 27, 10, 0)
    )
    assert opted_out["sent"] is False
    assert opted_out["reason"] == "opt_out"

    companion.update_preferences(db, scope, proactive_enabled=True)
    global_off = AiProactiveService(
        make_settings(ai_companion_proactive_enabled=False)
    ).emit_event(
        db, scope, "position_opened", symbol="EURUSD", now=datetime(2026, 12, 27, 10, 0)
    )
    assert global_off["sent"] is False
    assert global_off["reason"] == "proactive_disabled"
    assert db.scalars(select(TenantNotification)).all() == []
    assert db.scalars(select(PushNotification)).all() == []


def test_quiet_hours_make_zero_until_seven() -> None:
    db = make_db()
    settings = make_settings()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
    service = AiProactiveService(settings)

    for hour, minute in ((23, 0), (6, 30)):
        skipped = service.emit_event(
            db,
            scope,
            "target_hit",
            now=datetime(2026, 12, 27, hour, minute),
        )
        assert skipped["sent"] is False
        assert skipped["reason"] == "quiet_hours"
    assert db.scalars(select(TenantNotification)).all() == []

    allowed = service.emit_event(
        db,
        scope,
        "target_hit",
        now=datetime(2026, 12, 27, 7, 0),
    )
    assert allowed["sent"] is True
    assert len(db.scalars(select(TenantNotification)).all()) == 1


def test_event_pulse_fires_only_with_stored_event() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        page = client.get("/ui/companion", headers=headers)
        assert page.status_code == 200, page.text
        assert 'id="companion-proactive-enabled"' in page.text
        assert 'for="companion-proactive-enabled"' in page.text

        initial = client.get("/api/companion/preferences", headers=headers)
        assert initial.status_code == 200, initial.text
        assert initial.json()["proactive_enabled"] is False

        empty = client.get("/api/companion/events", headers=headers)
        assert empty.status_code == 200, empty.text
        assert empty.json()["events"] == []

        opted_in = client.put(
            "/api/companion/preferences",
            json={"proactive_enabled": True},
            headers=headers,
        )
        assert opted_in.status_code == 200, opted_in.text
        assert opted_in.json()["proactive_enabled"] is True

        previous_proactive = app.state.settings.ai_companion_proactive_enabled
        previous_min_seconds = app.state.settings.ai_companion_proactive_min_seconds
        app.state.settings.ai_companion_proactive_enabled = True
        app.state.settings.ai_companion_proactive_min_seconds = 3600
        user = db.scalar(select(AppUser).where(AppUser.email == EMAIL_A))
        assert user is not None
        result = AiProactiveService(app.state.settings).emit_event(
            db,
            TenantScope(tenant_id=tenant_id, actor_user_id=user.id),
            "position_opened",
            symbol="EURUSD",
            now=datetime(2026, 12, 27, 10, 0),
        )
        assert result["sent"] is True
        assert result["notification_id"]

        listed = client.get("/api/companion/events", headers=headers)
        assert listed.status_code == 200, listed.text
        events = listed.json()["events"]
        assert len(events) == 1
        assert events[0]["id"] == result["notification_id"]
        assert events[0]["event_type"] == "position_opened"
        assert events[0]["title"] == "Position opened"
        assert "EURUSD" in events[0]["body"]

        after = client.get(
            f"/api/companion/events?after_id={events[0]['id']}", headers=headers
        )
        assert after.status_code == 200, after.text
        assert after.json()["events"] == []

        opted_out = client.put(
            "/api/companion/preferences",
            json={"proactive_enabled": False},
            headers=headers,
        )
        assert opted_out.status_code == 200, opted_out.text
        hidden = client.get("/api/companion/events", headers=headers)
        assert hidden.status_code == 200, hidden.text
        assert hidden.json()["events"] == []

        script = SCRIPT_PATH.read_text(encoding="utf-8")
        assert "loadEvents" in script
        assert "/api/companion/events" in script
        assert 'setStatus(text, "", "event")' in script
        assert "lastEventId" in script
        orb = (PROJECT_ROOT / "app" / "static" / "js" / "companion-orb.js").read_text(
            encoding="utf-8"
        )
        assert 'Set(["idle", "listening", "thinking", "speaking", "error", "event"])' in orb
        app.state.settings.ai_companion_proactive_enabled = previous_proactive
        app.state.settings.ai_companion_proactive_min_seconds = previous_min_seconds


def test_proactive_push_reaches_opted_in_device(tmp_path: Path, monkeypatch) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'phase-f-push.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    try:
        settings = make_settings()
        scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
        AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
        db.add(
            PushSubscription(
                tenant_id="tenant-a",
                user_id=1,
                endpoint="https://push.example/device",
                endpoint_hash="phase-f-device-hash",
                p256dh="phase-f-key",
                auth_secret="phase-f-secret",
                created_at=datetime(2020, 1, 1, tzinfo=UTC),
                last_seen_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        db.commit()
        calls: list[str] = []

        class FakeResponse:
            status_code = 201

        def fake_post(url, **kwargs):
            calls.append(url)
            return FakeResponse()

        monkeypatch.setattr(push_service.httpx, "post", fake_post)
        dispatcher = ProactiveDispatchQueue(session_factory=factory)
        result = AiProactiveService(settings, dispatcher=dispatcher).emit_event(
            db,
            scope,
            "target_hit",
            symbol="EURUSD",
            now=datetime(2026, 12, 27, 10, 0),
        )
        assert result["sent"] is True
        assert result["push_ids"]
        assert result["dispatch_scheduled"] is True
        assert db.scalar(select(PushNotification)) is not None
        assert dispatcher.wait(timeout=5), "background push did not finish"
        assert calls == ["https://push.example/device"]
        check = factory()
        try:
            row = check.scalar(select(PushSubscription))
            assert row is not None
            assert row.last_seen_at.replace(tzinfo=UTC) > datetime(2021, 1, 1, tzinfo=UTC)
        finally:
            check.close()
    finally:
        db.close()
        engine.dispose()


def test_slow_proactive_push_does_not_delay_risk_check(tmp_path: Path, monkeypatch) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'phase-f-slow-push.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    try:
        settings = make_settings(
            risk_daily_loss_limit_pct=3.0,
            risk_daily_loss_kill_switch_pct=4.0,
        )
        scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
        AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
        db.add(
            PushSubscription(
                tenant_id="tenant-a",
                user_id=1,
                endpoint="https://push.example/device",
                endpoint_hash="phase-f-slow-device-hash",
                p256dh="phase-f-key",
                auth_secret="phase-f-secret",
                created_at=datetime(2020, 1, 1, tzinfo=UTC),
                last_seen_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        db.commit()
        ledger = RiskLedgerService()
        now = datetime(2026, 12, 27, 10, 0)
        assert (
            ledger.evaluate_entry(
                db,
                scope,
                account_scope="A-EURUSD",
                equity=1000.0,
                settings=settings,
                now=now,
            )
            is None
        )

        dispatcher = ProactiveDispatchQueue(session_factory=factory)
        monkeypatch.setattr(ai_proactive, "DEFAULT_DISPATCHER", dispatcher)
        entered = threading.Event()
        release = threading.Event()
        calls: list[str] = []

        class FakeResponse:
            status_code = 201

        def slow_post(url, **kwargs):
            calls.append(url)
            entered.set()
            release.wait(timeout=5)
            return FakeResponse()

        monkeypatch.setattr(push_service.httpx, "post", slow_post)
        started = time.monotonic()
        blocked = ledger.evaluate_entry(
            db,
            scope,
            account_scope="A-EURUSD",
            equity=965.0,
            settings=settings,
            now=now,
        )
        elapsed = time.monotonic() - started
        assert blocked is not None
        assert "daily loss" in blocked.lower()
        assert elapsed < 0.5, f"risk check waited for push: {elapsed:.3f}s"
        assert entered.wait(timeout=2), "background push worker did not start"
        assert calls == ["https://push.example/device"]
        release.set()
        assert dispatcher.wait(timeout=5), "background push did not finish"

        check = factory()
        try:
            notices = check.scalars(select(TenantNotification)).all()
            assert len(notices) == 1
            assert notices[0].kind == "AI_EVENT_daily_loss_limit"
            pushes = check.scalars(select(PushNotification)).all()
            assert len(pushes) == 1
            assert pushes[0].category == "AI_EVENT"
            row = check.scalar(select(PushSubscription))
            assert row is not None
            assert row.last_seen_at.replace(tzinfo=UTC) > datetime(2021, 1, 1, tzinfo=UTC)
        finally:
            check.close()
    finally:
        db.close()
        engine.dispose()


def test_simultaneous_events_allow_only_one_notice(tmp_path: Path, monkeypatch) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'phase-f-parallel.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = make_settings()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    setup = factory()
    try:
        AiCompanionService(settings).update_preferences(setup, scope, proactive_enabled=True)
    finally:
        setup.close()

    service = AiProactiveService(settings)
    barrier = threading.Barrier(2)
    original_last_time = service._last_event_time

    def synchronized_last_time(db, event_scope):
        value = original_last_time(db, event_scope)
        barrier.wait(timeout=5)
        return value

    monkeypatch.setattr(service, "_last_event_time", synchronized_last_time)
    results: list[dict] = []
    errors: list[Exception] = []

    def worker() -> None:
        session = factory()
        try:
            results.append(
                service.emit_event(
                    session,
                    scope,
                    "position_opened",
                    symbol="EURUSD",
                    now=datetime(2026, 12, 27, 10, 0),
                )
            )
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    try:
        assert errors == []
        assert len(results) == 2
        assert sum(1 for item in results if item["sent"]) == 1
        assert sum(1 for item in results if item["reason"] == "throttled") == 1
        check = factory()
        try:
            assert len(check.scalars(select(TenantNotification)).all()) == 1
            assert len(check.scalars(select(PushNotification)).all()) == 1
        finally:
            check.close()
    finally:
        engine.dispose()


def test_daily_loss_limit_hook_emits_event() -> None:
    db = make_db()
    settings = make_settings(
        risk_daily_loss_limit_pct=3.0,
        risk_daily_loss_kill_switch_pct=4.0,
    )
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    AiCompanionService(settings).update_preferences(db, scope, proactive_enabled=True)
    ledger = RiskLedgerService()
    now = datetime(2026, 12, 27, 10, 0)
    assert (
        ledger.evaluate_entry(
            db,
            scope,
            account_scope="A-EURUSD",
            equity=1000.0,
            settings=settings,
            now=now,
        )
        is None
    )

    blocked = ledger.evaluate_entry(
        db,
        scope,
        account_scope="A-EURUSD",
        equity=965.0,
        settings=settings,
        now=now,
    )
    assert blocked is not None
    assert "daily loss" in blocked.lower()
    notices = db.scalars(select(TenantNotification)).all()
    assert len(notices) == 1
    assert notices[0].kind == "AI_EVENT_daily_loss_limit"
    pushes = db.scalars(select(PushNotification)).all()
    assert len(pushes) == 1
    assert pushes[0].category == "AI_EVENT"

    # The same risk block is evaluated again in the same hour: no second notice.
    ledger.evaluate_entry(
        db,
        scope,
        account_scope="A-EURUSD",
        equity=965.0,
        settings=settings,
        now=now,
    )
    assert len(db.scalars(select(TenantNotification)).all()) == 1


def test_event_pulse_dom_test_runs() -> None:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    if not (PROJECT_ROOT / "node_modules" / "jsdom").exists():
        pytest.skip("run npm install first to enable the jsdom orb test")
    result = subprocess.run(
        ["node", "--test", "tests/companion_orb.test.mjs"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
