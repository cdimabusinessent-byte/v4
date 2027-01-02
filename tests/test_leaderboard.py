"""Opt-in paper leaderboard tests (TODO item 16)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.main import create_app, get_db
from app.models import (
    AppUser,
    Base,
    LeaderboardEntry,
    StrategyConfig,
    TenantAuditEvent,
    TenantPrivacyRequest,
    Trade,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.leaderboard import CONSENT_VERSION, LeaderboardService
from app.services.privacy import PrivacyService
from app.services.tenancy import TenantScope

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode())
get_settings.cache_clear()

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(auth: MobileAuthService, db: Session, email: str) -> AppUser:
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=email, password=PASSWORD, display_name="Name " + email, device_name="test"),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user


def _account(client: TestClient, db: Session, auth: MobileAuthService, app, email: str) -> tuple[AppUser, dict[str, str]]:
    user = _register(auth, db, email)
    login = auth.login_user(db, MobileAuthLoginRequest(email=email, password=PASSWORD))
    return user, {"Authorization": f"Bearer {login['session']['token']}"}


def _paper_config(db: Session, tenant_id: str, name: str, strategy: str = "breakout") -> StrategyConfig:
    config = StrategyConfig(
        tenant_id=tenant_id,
        name=name,
        track=StrategyConfig.TRACK_USER_PAPER,
        status=StrategyConfig.STATUS_ACTIVE,
        strategy_names=json.dumps([strategy]),
        version=1,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def _sell(db: Session, *, tenant_id: str, config_id: int, pnl: float, is_dry_run: bool = True) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol="EURUSD",
        side="SELL",
        quantity=0.1,
        price=1.1,
        quote_amount=100.0,
        rsi_value=50.0,
        signal="SELL",
        status="SIMULATED" if is_dry_run else "FILLED",
        is_dry_run=is_dry_run,
        strategy_config_id=config_id,
        realized_pnl=pnl,
        realized_pnl_pct=pnl / 10.0,
        fee_amount=0.1,
    )
    db.add(trade)
    db.commit()
    return trade


def _setup(monkeypatch):
    db, _ = make_db()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    monkeypatch.setattr(app.state.settings, "leaderboard_min_closed_trades", 2)
    monkeypatch.setattr(app.state.settings, "leaderboard_min_entries", 2)
    auth = MobileAuthService()
    return db, app, client, auth


def _teardown(client: TestClient, db: Session) -> None:
    client.__exit__(None, None, None)
    db.close()


def _opt_in(client, headers, config_id: int, consent: str = CONSENT_VERSION, pseudonym: str | None = None):
    body: dict[str, object] = {"strategy_config_id": config_id, "consent_version": consent}
    if pseudonym is not None:
        body["pseudonym"] = pseudonym
    return client.post("/api/leaderboard/opt-in", json=body, headers=headers)


def test_default_off_requires_consent_and_is_paper_only(monkeypatch):
    db, app, client, auth = _setup(monkeypatch)
    try:
        alice, headers = _account(client, db, auth, app, "alice-lb@example.com")
        paper = _paper_config(db, alice.tenant_id, "Alice paper")
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=12.0)

        # Default: no rows and an empty public board before opt-in.
        assert db.scalar(select(LeaderboardEntry).where(LeaderboardEntry.tenant_id == alice.tenant_id)) is None
        board = client.get("/api/leaderboard")
        assert board.status_code == 200, board.text
        assert board.json()["entries"] == []
        assert board.json()["simulated"] is True
        assert board.json()["hidden_reason"]

        # Consent must be explicitly accepted.
        missing = _opt_in(client, headers, paper.id, consent="wrong")
        assert missing.status_code == 400, missing.text
        assert "consent" in missing.json()["detail"].lower()

        # A live or Beacon default config is refused.
        live = StrategyConfig(
            tenant_id=alice.tenant_id,
            name="Alice live",
            track=StrategyConfig.TRACK_USER_LIVE,
            status=StrategyConfig.STATUS_INACTIVE,
            strategy_names=json.dumps(["breakout"]),
        )
        db.add(live)
        db.commit()
        db.refresh(live)
        refused = _opt_in(client, headers, live.id)
        assert refused.status_code == 400, refused.text
        assert "paper" in refused.json()["detail"].lower()

        # A bad pseudonym that looks like an email is refused.
        bad = _opt_in(client, headers, paper.id, pseudonym="alice@example.com")
        assert bad.status_code == 400, bad.text

        # Explicit consent works and generates a pseudonym by default.
        accepted = _opt_in(client, headers, paper.id)
        assert accepted.status_code == 200, accepted.text
        entry = accepted.json()["entry"]
        assert entry["pseudonym"].startswith("Trader-")
        assert entry["opted_in"] is True
        assert entry["simulated"] is True
        assert entry["sample_size"] == 2

        # The board still hides until the minimum number of entries is met.
        board = client.get("/api/leaderboard")
        assert board.json()["entries"] == []
        assert board.json()["hidden_reason"]
    finally:
        _teardown(client, db)


def test_public_board_shows_only_pseudonym_and_paper_metrics(monkeypatch):
    db, app, client, auth = _setup(monkeypatch)
    try:
        alice, headers_a = _account(client, db, auth, app, "alice-board@example.com")
        bob, headers_b = _account(client, db, auth, app, "bob-board@example.com")
        paper_a = _paper_config(db, alice.tenant_id, "Alice paper")
        paper_b = _paper_config(db, bob.tenant_id, "Bob paper")
        # Paper closed trades count. Live trades must not enter a paper scorecard.
        _sell(db, tenant_id=alice.tenant_id, config_id=paper_a.id, pnl=15.0, is_dry_run=True)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper_a.id, pnl=15.0, is_dry_run=True)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper_a.id, pnl=999.0, is_dry_run=False)
        _sell(db, tenant_id=bob.tenant_id, config_id=paper_b.id, pnl=5.0, is_dry_run=True)
        _sell(db, tenant_id=bob.tenant_id, config_id=paper_b.id, pnl=5.0, is_dry_run=True)

        assert _opt_in(client, headers_a, paper_a.id, pseudonym="PaperFox").status_code == 200
        assert _opt_in(client, headers_b, paper_b.id, pseudonym="QuietOwl").status_code == 200

        board = client.get("/api/leaderboard")
        assert board.status_code == 200, board.text
        body = board.json()
        assert body["simulated"] is True
        assert body["entry_count"] == 2
        assert [e["pseudonym"] for e in body["entries"]] == ["PaperFox", "QuietOwl"]
        assert body["entries"][0]["rank"] == 1
        assert body["entries"][0]["strategy_name"] == "breakout"

        allowed_keys = {
            "rank",
            "pseudonym",
            "strategy_name",
            "sample_size",
            "total_return_pct",
            "win_rate_pct",
            "profit_factor",
            "sharpe_ratio",
            "max_drawdown_pct",
        }
        for entry in body["entries"]:
            assert set(entry) <= allowed_keys
            assert "tenant_id" not in entry
            assert "user_id" not in entry
            assert "email" not in entry
        assert "alice-board@example.com" not in board.text
        assert "bob-board@example.com" not in board.text
        assert alice.tenant_id not in board.text
        assert bob.tenant_id not in board.text
        # Paper metrics exclude the live trade for Alice.
        fox = body["entries"][0]
        assert fox["sample_size"] == 2
        assert fox["total_return_pct"] < 100.0
    finally:
        _teardown(client, db)


def test_withdraw_hides_entry_and_writes_audit(monkeypatch):
    db, app, client, auth = _setup(monkeypatch)
    try:
        alice, headers = _account(client, db, auth, app, "alice-withdraw@example.com")
        paper = _paper_config(db, alice.tenant_id, "Alice paper")
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        opt = _opt_in(client, headers, paper.id, pseudonym="PaperFox")
        entry_id = opt.json()["entry"]["id"]

        mine = client.get("/api/leaderboard/me", headers=headers)
        assert mine.status_code == 200
        assert mine.json()["entries"][0]["opted_in"] is True
        assert mine.json()["consent"]["consent_version"] == CONSENT_VERSION

        withdrawn = client.post(f"/api/leaderboard/{entry_id}/withdraw", headers=headers)
        assert withdrawn.status_code == 200, withdrawn.text
        assert withdrawn.json()["entry"]["opted_in"] is False
        assert withdrawn.json()["entry"]["withdrawn_at"]

        mine = client.get("/api/leaderboard/me", headers=headers)
        assert mine.json()["entries"][0]["public_visible"] is False
        board = client.get("/api/leaderboard")
        assert board.json()["entries"] == []

        actions = [
            row.action
            for row in db.scalars(
                select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == alice.tenant_id)
            ).all()
        ]
        assert "LEADERBOARD_OPT_IN" in actions
        assert "LEADERBOARD_WITHDRAW" in actions
        assert all(
            "alice-withdraw@example.com" not in row.details_json
            for row in db.scalars(
                select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == alice.tenant_id)
            ).all()
        )
    finally:
        _teardown(client, db)


def test_old_period_is_frozen(monkeypatch):
    db, app, client, auth = _setup(monkeypatch)
    try:
        alice, headers = _account(client, db, auth, app, "alice-freeze@example.com")
        paper = _paper_config(db, alice.tenant_id, "Alice paper")
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        entry_id = _opt_in(client, headers, paper.id, pseudonym="PaperFox").json()["entry"]["id"]
        row = db.get(LeaderboardEntry, entry_id)
        row.period = "2026-01"
        db.add(row)
        db.commit()

        response = client.post(f"/api/leaderboard/{entry_id}/refresh", headers=headers)
        assert response.status_code == 400, response.text
        assert "frozen" in response.json()["detail"].lower()
    finally:
        _teardown(client, db)


def test_privacy_export_and_delete_cover_leaderboard_entries(monkeypatch, tmp_path: Path):
    db, app, client, auth = _setup(monkeypatch)
    try:
        alice, headers = _account(client, db, auth, app, "alice-privacy-lb@example.com")
        paper = _paper_config(db, alice.tenant_id, "Alice paper")
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        _sell(db, tenant_id=alice.tenant_id, config_id=paper.id, pnl=10.0)
        entry_id = _opt_in(client, headers, paper.id, pseudonym="PrivacyFox").json()["entry"]["id"]

        scope = TenantScope(tenant_id=alice.tenant_id, actor_user_id=alice.id)
        export_request = TenantPrivacyRequest(
            tenant_id=alice.tenant_id,
            requested_by_user_id=alice.id,
            request_type="EXPORT",
            status="PENDING",
        )
        db.add(export_request)
        db.commit()
        db.refresh(export_request)
        state = PrivacyService(export_dir=tmp_path).process_request(db, export_request.id, scope)
        assert state["status"] == "COMPLETED"
        filename = state["artifact_reference"].split(":")[1]
        payload = (tmp_path / filename).read_text(encoding="utf-8")
        assert "PrivacyFox" in payload
        assert "leaderboard_entries" in payload

        delete_request = TenantPrivacyRequest(
            tenant_id=alice.tenant_id,
            requested_by_user_id=alice.id,
            request_type="DELETE",
            status="PENDING",
        )
        db.add(delete_request)
        db.commit()
        db.refresh(delete_request)
        state = PrivacyService().process_request(db, delete_request.id, scope)
        assert state["status"] == "COMPLETED"
        assert db.get(LeaderboardEntry, entry_id) is None
    finally:
        _teardown(client, db)
