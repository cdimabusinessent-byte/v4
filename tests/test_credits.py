"""C3: credit service enforcement tests."""

from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import CreditBucket, CreditTransaction, TenantEntitlement
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.credits import (
    CreditsExhausted,
    balance,
    balances,
    consume_credits,
    grant_monthly_credits,
    grant_referral_bonus,
    grant_topup,
    monthly_credits_for,
    refund_credits,
    require_credits,
)
from app.services.tenancy import TenantScope

EMAIL = "credits@example.com"
PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    from app.models import Base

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
    from app.models import AppUser

    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def scope_for(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def test_monthly_credits_split_matches_plan() -> None:
    assert monthly_credits_for("TRADER") == 1000
    assert monthly_credits_for("PAPER") == 100


def test_grant_monthly_credits_creates_buckets() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()

    result = grant_monthly_credits(db, tenant_id, "TRADER")
    db.commit()

    assert result == {"trading": 440, "companion": 330, "learning": 220, "research": 110}
    scope = scope_for(tenant_id)
    assert balances(db, scope) == result
    db.close()


def test_consume_credits_decrements_and_records_transaction() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    grant_monthly_credits(db, tenant_id, "TRADER")
    db.commit()
    scope = scope_for(tenant_id)

    new_balance = consume_credits(db, scope, "trading", 5, "paper_cycle_run")
    db.commit()

    assert new_balance == 435
    assert balance(db, scope, "trading") == 435
    rows = db.scalars(
        select(CreditTransaction).where(CreditTransaction.tenant_id == tenant_id)
    ).all()
    assert any(r.amount == -5 and r.reason == "paper_cycle_run" for r in rows)
    db.close()


def test_consume_credits_insufficient_raises_and_does_not_change_balance() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    grant_monthly_credits(db, tenant_id, "PAPER")
    db.commit()
    scope = scope_for(tenant_id)

    before = balance(db, scope, "trading")
    try:
        consume_credits(db, scope, "trading", 1000, "paper_cycle_run")
        raised = False
    except CreditsExhausted as exc:
        raised = True
        assert exc.bucket == "trading"
        assert exc.balance == before
    assert raised
    assert balance(db, scope, "trading") == before
    db.close()


def test_require_credits_raises_when_insufficient() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    grant_monthly_credits(db, tenant_id, "PAPER")
    db.commit()
    scope = scope_for(tenant_id)

    try:
        require_credits(db, scope, "trading", 1000)
        raised = False
    except CreditsExhausted:
        raised = True
    assert raised
    db.close()


def test_refund_credits_increments_balance() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    grant_monthly_credits(db, tenant_id, "TRADER")
    db.commit()
    scope = scope_for(tenant_id)

    consume_credits(db, scope, "trading", 5, "paper_cycle_run")
    db.commit()
    refund_credits(db, scope, "trading", 5, "paper_cycle_failed")
    db.commit()

    assert balance(db, scope, "trading") == 440
    db.close()


def test_zero_cost_consume_does_not_change_balance() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    grant_monthly_credits(db, tenant_id, "TRADER")
    db.commit()
    scope = scope_for(tenant_id)

    before = balance(db, scope, "trading")
    new = consume_credits(db, scope, "trading", 0, "read_request")
    assert new == before
    db.close()


def test_grant_topup_and_referral_bonus() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    db.commit()
    scope = scope_for(tenant_id)

    grant_topup(db, tenant_id, "trading", 250, pack_id="pack-1")
    db.commit()
    grant_referral_bonus(db, tenant_id, "companion", 100, ref_id="ref-1")
    db.commit()

    assert balance(db, scope, "trading") == 290
    assert balance(db, scope, "companion") == 130
    rows = db.scalars(
        select(CreditTransaction).where(CreditTransaction.tenant_id == tenant_id)
    ).all()
    assert any(r.reason == "topup" and r.ref_id == "pack-1" for r in rows)
    assert any(r.reason == "referral" and r.ref_id == "ref-1" for r in rows)
    db.close()
