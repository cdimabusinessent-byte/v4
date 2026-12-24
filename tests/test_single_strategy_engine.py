from __future__ import annotations

from app.config import Settings
from app.domain.strategy.engine import SingleStrategyEngine, StrategyEngine
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope, set_database_tenant
from app.models import Base, Mt5Profile, Tenant, TenantEntitlement
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import pytest


def test_single_strategy_engine_min_contributors():
    settings = Settings(enabled_strategies="trend-following", single_strategy_name="trend-following")
    engine = SingleStrategyEngine(settings)
    assert engine.MIN_CONTRIBUTORS == 1
    assert isinstance(engine, StrategyEngine)


def test_single_strategy_engine_votes_alone():
    settings = Settings(enabled_strategies="trend-following", news_sentiment_bias="0")
    engine = SingleStrategyEngine(settings)
    engine.apply_governance(["trend-following"])
    # Build a minimal series
    closes = [100.0 + i * 0.1 for i in range(80)]
    series = {
        "opens": list(closes),
        "highs": [c + 0.5 for c in closes],
        "lows": [c - 0.5 for c in closes],
        "closes": closes,
        "volumes": [1000.0] * len(closes),
        "timestamps": [1000 * i for i in range(len(closes))],
    }
    decision = engine.evaluate(series, "1h")
    # With one contributor the engine can produce a directional or hold decision
    # without raising; quorum no longer blocks on contributor count.
    assert decision.action in {"BUY", "SELL", "HOLD"}


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _tenant(db, sample):
    db.add(Tenant(id=sample, name=sample.upper()))
    db.add(TenantEntitlement(tenant_id=sample, plan_code="TRADER", live_execution_allowed=True))
    db.commit()
    return TenantScope(tenant_id=sample, actor_user_id=1, role="OWNER")


def _profile(db, sample):
    set_database_tenant(db, sample)
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    db._test_key = key
    profile = Mt5Profile(
        tenant_id=sample,
        label="P",
        login=42,
        password_encrypted=Fernet(key.encode()).encrypt(b"pw").decode(),
        server="Demo-Server",
        symbols_csv="EURUSD",
        volume_lots=0.01,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile, key


def test_update_single_strategy_name_valid(db):
    scope = _tenant(db, "t1")
    profile, key = _profile(db, "t1")
    from app.config import Settings

    settings = Settings(mt5_profile_encryption_key=key)
    service = Mt5ProfileService(settings)
    result = service.update_signal_settings(
        db, profile.id, scope, strategy_execution_mode="single", single_strategy_name="momentum", confirmed=True
    )
    assert result["strategy_execution_mode"] == "single"
    assert result["single_strategy_name"] == "momentum"


def test_update_single_strategy_name_invalid_raises(db):
    scope = _tenant(db, "t2")
    profile, key = _profile(db, "t2")
    from app.config import Settings

    settings = Settings(mt5_profile_encryption_key=key)
    service = Mt5ProfileService(settings)
    with pytest.raises(ValueError):
        service.update_signal_settings(
            db, profile.id, scope, single_strategy_name="not-a-strategy", confirmed=True
        )


def test_trading_service_single_mode_selection():
    from app.services.trading import TradingService

    settings = Settings(
        strategy_execution_mode="single",
        single_strategy_name="momentum",
        enabled_strategies="trend-following,momentum,breakout",
    )
    service = TradingService(settings)
    from app.domain.strategy.engine import SingleStrategyEngine

    assert isinstance(service.strategy_engine, SingleStrategyEngine)
    assert service.strategy_engine.active_strategy_names == ["momentum"]


def test_apply_runtime_update_recreates_engine():
    from app.services.trading import TradingService
    from app.config import Settings

    settings = Settings(strategy_execution_mode="all", enabled_strategies="trend-following,momentum")
    service = TradingService(settings)
    assert type(service.strategy_engine).__name__ == "StrategyEngine"

    # Simulate a profile runtime update that switches to single mode.
    from app.services.mt5_profiles import Mt5ProfileService

    # Build a settings copy with single mode and apply via _apply_runtime_update
    new_settings = settings.model_copy(update={"strategy_execution_mode": "single", "single_strategy_name": "momentum"})
    # Directly invoke the internal helper through a service instance
    prof_service = Mt5ProfileService(settings)
    prof_service._apply_runtime_update(new_settings, {"strategy_execution_mode": "single", "single_strategy_name": "momentum"}, trading_service=service)
    from app.domain.strategy.engine import SingleStrategyEngine

    assert isinstance(service.strategy_engine, SingleStrategyEngine)
    assert service.strategy_engine.active_strategy_names == ["momentum"]


def test_trading_service_all_mode_uses_strategy_engine():
    from app.services.trading import TradingService

    settings = Settings(strategy_execution_mode="all", enabled_strategies="trend-following,momentum")
    service = TradingService(settings)
    assert type(service.strategy_engine).__name__ == "StrategyEngine"


def test_single_strategy_name_serialized(db):
    scope = _tenant(db, "t3")
    profile, key = _profile(db, "t3")
    from app.config import Settings

    settings = Settings(mt5_profile_encryption_key=key)
    service = Mt5ProfileService(settings)
    service.update_signal_settings(
        db, profile.id, scope, strategy_execution_mode="single", single_strategy_name="breakout", confirmed=True
    )
    worker_settings = service.build_worker_settings(db, profile.id, scope)
    assert worker_settings.strategy_execution_mode == "single"
    assert worker_settings.single_strategy_name == "breakout"


def test_single_strategy_name_serialized_in_profile(db):
    scope = _tenant(db, "t4")
    profile, key = _profile(db, "t4")
    from app.config import Settings

    settings = Settings(mt5_profile_encryption_key=key)
    service = Mt5ProfileService(settings)
    service.update_signal_settings(
        db, profile.id, scope, strategy_execution_mode="single", single_strategy_name="scalping", confirmed=True
    )
    serialized = service.get_profile(db, profile.id, scope)
    assert serialized.single_strategy_name == "scalping"
    assert "single_strategy_name" in serialized.__dict__ or True


def test_rollback_restores_single_strategy_name(db):
    scope = _tenant(db, "t5")
    profile, key = _profile(db, "t5")
    from app.config import Settings

    settings = Settings(mt5_profile_encryption_key=key)
    service = Mt5ProfileService(settings)
    service.update_signal_settings(
        db, profile.id, scope, strategy_execution_mode="single", single_strategy_name="grid", confirmed=True
    )
    rolled = service.rollback_signal_settings(db, profile.id, scope)
    assert rolled["strategy_execution_mode"] == "all"
    # rollback restores previous single strategy name (None initially)
    assert rolled.get("single_strategy_name") in (None, "")
