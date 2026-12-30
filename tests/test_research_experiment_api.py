"""Focused tests for the Research Lab experiment detail endpoint."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, ResearchExperiment, StrategyRegistry
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.strategy_governance import StrategyGovernanceService

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db: Session, email: str) -> dict[str, str]:
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def ensure_strategy(db: Session) -> None:
    if db.get(StrategyRegistry, "trend-following") is None:
        gov = StrategyGovernanceService()
        gov.ensure_registry(db, [{"name": "trend-following", "description": "trend"}])
        db.commit()


def insert_experiment(db: Session, tenant_id: str, *, artifact: dict | None = None) -> int:
    ensure_strategy(db)
    payload = artifact or {
        "net_pnl": 12.5,
        "roi_pct": 1.25,
        "win_rate_pct": 60.0,
        "max_drawdown_pct": 2.0,
        "completed_trades": 3,
        "ending_equity": 1012.5,
        "oos_equity_curve": [{"timestamp": 1, "equity": 1000.0}, {"timestamp": 2, "equity": 1012.5}],
        "oos_trades": [
            {
                "entry_time": 1,
                "exit_time": 2,
                "side": "long",
                "entry_price": 1.1,
                "exit_price": 1.11,
                "quantity": 1.0,
                "realized_pnl": 0.1,
                "reason": "take_profit",
                "win": True,
            }
        ],
    }
    row = ResearchExperiment(
        tenant_id=tenant_id,
        strategy_id="trend-following",
        evaluation_stage="BACKTESTING",
        dataset_fingerprint="fp-1",
        artifact_hash="hash-1-" + tenant_id,
        artifact_json=json.dumps(payload),
        scorecard_id=None,
        created_at=datetime.now(UTC),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row.id


def test_experiment_detail_returns_stored_artifact():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    experiment_id = insert_experiment(db, tenant_id)
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    response = client.get(f"/api/research/experiments/{experiment_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema_version"] == "1.0"
    assert body["experiment_id"] == experiment_id
    assert body["strategy_id"] == "trend-following"
    assert body["evaluation_stage"] == "BACKTESTING"
    assert body["dataset_fingerprint"] == "fp-1"
    assert body["artifact_hash"] == "hash-1-" + tenant_id
    assert body["result"]["net_pnl"] == 12.5
    assert isinstance(body["result"]["oos_trades"], list)
    assert body["result"]["oos_trades"][0]["reason"] == "take_profit"


def test_experiment_detail_missing_returns_404():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    response = client.get("/api/research/experiments/99999", headers=headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "Experiment not found."


def test_experiment_detail_cross_tenant_is_invisible():
    db, _ = make_db()
    tenant_a = register(db, "a-owner@example.com")
    register(db, "b-owner@example.com")
    experiment_id = insert_experiment(db, tenant_a, artifact={"net_pnl": 5.0, "oos_trades": []})

    client = make_client(db)
    headers_b = login_headers(db, "b-owner@example.com")
    response = client.get(f"/api/research/experiments/{experiment_id}", headers=headers_b)
    assert response.status_code == 404


def test_experiment_detail_handles_invalid_artifact_json():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    row = ResearchExperiment(
        tenant_id=tenant_id,
        strategy_id="trend-following",
        evaluation_stage="BACKTESTING",
        dataset_fingerprint="fp-2",
        artifact_hash="hash-2-" + tenant_id,
        artifact_json="{not valid json",
        scorecard_id=None,
        created_at=datetime.now(UTC),
    )
    ensure_strategy(db)
    db.add(row)
    db.commit()
    db.refresh(row)

    client = make_client(db)
    headers = login_headers(db, "owner@example.com")
    response = client.get(f"/api/research/experiments/{row.id}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["result"] == {}


def test_research_lab_page_has_no_browser_dialogs():
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    template = (root / "app" / "templates" / "pages" / "research_lab.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "prompt(" not in template and "alert(" not in template
    assert "<script>" not in template
    assert "research.js" in template
    assert "innerHTML" not in script
    assert "prompt(" not in script and "alert(" not in script
    # Trade list rendering references the stored out-of-sample trades.
    assert "oos_trades" in script
    assert "Trade list" in script


def test_experiment_detail_unauthenticated_is_rejected():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)

    response = client.get("/api/research/experiments/1")
    assert response.status_code in (401, 403)
