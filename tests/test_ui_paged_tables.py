"""UI-3: server-paged journals and card lists below 768 px."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, Trade
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def register_and_login(db: Session) -> tuple[dict[str, str], str]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="owner@example.com", password=PASSWORD, display_name="owner", device_name="test"
        ),
    )
    result = auth.login_user(
        db, MobileAuthLoginRequest(email="owner@example.com", password=PASSWORD)
    )
    user = db.scalar(select(AppUser).where(AppUser.email == "owner@example.com"))
    assert user is not None
    return {"Authorization": f"Bearer {result['session']['token']}"}, user.tenant_id


def seed_executions(db: Session, tenant_id: str, count: int) -> None:
    for index in range(count):
        db.add(
            Trade(
                tenant_id=tenant_id,
                symbol=f"SYM{index:03d}USD",
                execution_symbol=f"SYM{index:03d}USD",
                side="BUY" if index % 2 == 0 else "SELL",
                quantity=1.0,
                price=100.0 + index,
                intended_price=100.0 + index,
                quote_amount=100.0 + index,
                rsi_value=50.0,
                signal="BUY",
                status="FILLED" if index % 3 else "QUEUED",
                confidence=0.5,
                is_dry_run=True,
                created_at=datetime.now(UTC),
            )
        )
    db.commit()


def test_journal_endpoint_pages_and_searches():
    db, _ = make_db()
    headers, tenant_id = register_and_login(db)
    seed_executions(db, tenant_id, 60)
    client = make_client(db)

    first = client.get("/api/ui/journals/executions?limit=25&offset=0", headers=headers)
    assert first.status_code == 200, first.text[:300]
    body = first.json()
    assert body["total"] == 60
    assert len(body["items"]) == 25

    second = client.get("/api/ui/journals/executions?limit=25&offset=25", headers=headers)
    assert second.status_code == 200
    assert len(second.json()["items"]) == 25
    assert second.json()["items"][0]["trade_id"] != body["items"][0]["trade_id"]

    third = client.get("/api/ui/journals/executions?limit=25&offset=50", headers=headers)
    assert len(third.json()["items"]) == 10

    search = client.get("/api/ui/journals/executions?q=SYM007USD", headers=headers)
    assert search.status_code == 200
    assert search.json()["total"] == 1
    assert search.json()["items"][0]["symbol"] == "SYM007USD"


def test_workspace_summary_reports_list_totals():
    db, _ = make_db()
    headers, tenant_id = register_and_login(db)
    seed_executions(db, tenant_id, 60)
    client = make_client(db)

    positions = client.get("/api/ui/workspaces/positions-execution", headers=headers)
    assert positions.status_code == 200, positions.text[:300]
    body = positions.json()
    assert body["total"]["executions"] == 60
    assert body["total"]["positions"] == 0
    assert len(body["executions"]) == 60

    admin = client.get("/api/ui/workspaces/administration", headers=headers)
    assert admin.status_code == 200, admin.text[:300]
    assert admin.json()["total"] == {}


def test_paged_table_markup_on_pages():
    db, _ = make_db()
    headers, _tenant = register_and_login(db)
    client = make_client(db)

    cases = [
        ("/ui/positions-execution", 'data-journal="executions"'),
        ("/ui/portfolio-risk", 'data-journal="risk_decisions"'),
        ("/ui/operations", 'data-journal="incidents"'),
        ("/ui/research-lab", 'data-journal="experiments"'),
    ]
    for path, needle in cases:
        page = client.get(path, headers=headers)
        assert page.status_code == 200, (path, page.text[:300])
        assert needle in page.text, path
        assert "data-journal-table" in page.text, path
        assert "data-journal-prev" in page.text, path
        assert "data-journal-next" in page.text, path
        assert "data-journal-filter" in page.text, path

    # The old client-side row-hide filter must not own a paged table.
    positions = client.get("/ui/positions-execution", headers=headers).text
    assert 'data-table-filter="#execution-table"' not in positions

    script = client.get("/static/js/tables.js").text
    assert "/api/ui/journals/" in script
    assert "PAGE_SIZE = 25" in script
    assert "data-label" in script
    assert "row.hidden" not in script.split("Client-side filters")[0]

    css = client.get("/static/css/components.css").text
    assert "journal-pager" in css
    assert "max-width: 767px" in css
