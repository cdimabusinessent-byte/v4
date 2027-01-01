"""Tests for per-symbol controls (disable + volume application)."""

from __future__ import annotations

from copy import deepcopy

from app.config import get_settings
from app.services.risk_overrides import RiskOverrideService


def test_disable_removes_symbol_from_effective_list():
    settings = get_settings().model_copy(update={"mt5_symbols": "A,B,C", "mt5_symbol": "A", "mt5_volume_lots": 0.01})
    before_symbols = list(settings.effective_mt5_symbols)
    RiskOverrideService.apply_symbol_controls(settings, '{"B": 0}')
    assert "B" not in settings.effective_mt5_symbols
    assert settings.effective_mt5_symbols == ["A", "C"]
    # A disabled symbol cannot run.
    assert "B" not in settings.mt5_symbols


def test_disable_all_symbols_clears_run_list():
    settings = get_settings().model_copy(update={"mt5_symbols": "A,B", "mt5_symbol": "A", "mt5_volume_lots": 0.01})
    RiskOverrideService.apply_symbol_controls(settings, '{"A": 0, "B": 0}')
    assert settings.effective_mt5_symbols == []
    assert settings.mt5_symbols == ""


def test_null_keeps_symbol_enabled_with_default_volume():
    settings = get_settings().model_copy(update={"mt5_symbols": "A,B", "mt5_symbol": "A", "mt5_volume_lots": 0.01})
    RiskOverrideService.apply_symbol_controls(settings, '{"B": null}')
    assert settings.effective_mt5_symbols == ["A", "B"]
    assert settings.effective_mt5_symbol_volumes == {}


def test_volume_is_applied_to_settings():
    settings = get_settings().model_copy(update={"mt5_symbols": "A", "mt5_symbol": "A", "mt5_volume_lots": 0.01})
    RiskOverrideService.apply_symbol_controls(settings, '{"A": 0.05}')
    assert settings.mt5_volume_lots == 0.05
    assert settings.effective_mt5_symbol_volumes == {"A": 0.05}


def test_base_settings_not_mutated_by_runtime_overlay():
    from app.models import Tenant, Mt5Profile, TenantEntitlement
    from app.services.mt5_profiles import Mt5ProfileService
    from app.services.tenancy import TenantScope

    def _db():
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.models import Base
        engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        return factory(), factory

    db, _ = _db()
    tenant_id = "sym-rt"
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()
    ent = TenantEntitlement(tenant_id=tenant_id)
    db.add(ent)
    ent.plan_code = "TRADER"
    ent.status = "ACTIVE"
    ent.live_execution_allowed = True
    ent.features_json = "[]"
    db.commit()

    from cryptography.fernet import Fernet
    key = Fernet.generate_key().decode()
    profile = Mt5Profile(
        tenant_id=tenant_id, owner_id=tenant_id, label="P", login=1,
        password_encrypted=Fernet(key.encode()).encrypt(b"pw").decode(),
        server="D", symbols_csv="A,B", volume_lots=0.01,
        verified_trade_mode=0, verified_login=1, verified_server="D", last_connection_ok=True,
    )
    db.add(profile)
    db.commit()

    scope = TenantScope(tenant_id=tenant_id)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, profile.id, {"symbol_volume_json": '{"B": 0}'})
    svc.update_profile_overrides(db, scope, profile.id, {"symbol_volume_json": '{"A": 0.07}'})

    # Re-set to combined map for this test.
    svc.update_profile_overrides(db, scope, profile.id, {"symbol_volume_json": '{"B": 0, "A": 0.07}'})

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": key, "mt5_symbols": "A,B", "mt5_symbol": "A", "mt5_volume_lots": 0.01})
    before = settings.effective_mt5_symbols
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, profile.id, scope)
    assert "B" not in preview_settings.effective_mt5_symbols
    assert preview_settings.mt5_volume_lots == 0.07
    # Base settings unchanged.
    assert settings.effective_mt5_symbols == before
    db.close()
