"""P0.7 production-configuration fail-closed tests."""

from __future__ import annotations

import pytest

from app.config import Settings

CSRF_KEY = "x" * 32


def production_settings(**overrides) -> Settings:
    values = {
        "environment": "production",
        "saas_auth_required": True,
        "saas_cookie_secure": True,
        "saas_csrf_signing_key": CSRF_KEY,
        "database_url": "postgresql+psycopg://beacon:secret@db:5432/beacon",
        "mt5_execution_mode": "queue",
        "legacy_control_api_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def test_valid_production_configuration_is_accepted() -> None:
    production_settings().validate_saas_configuration()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"saas_auth_required": False}, "session authentication"),
        ({"saas_cookie_secure": False}, "Secure"),
        ({"saas_csrf_signing_key": "too-short"}, "CSRF signing key"),
        ({"database_url": "sqlite:///:memory:"}, "PostgreSQL"),
        ({"mt5_execution_mode": "direct"}, "queued MT5 execution"),
        ({"legacy_control_api_enabled": True}, "LEGACY_CONTROL_API_ENABLED=false"),
    ],
)
def test_production_configuration_rejects_unsafe_settings(overrides: dict, message: str) -> None:
    settings = production_settings(**overrides)
    with pytest.raises(ValueError) as excinfo:
        settings.validate_saas_configuration()
    assert message in str(excinfo.value)


def test_development_configuration_keeps_legacy_controls() -> None:
    settings = Settings(
        environment="development",
        database_url="sqlite:///:memory:",
        mt5_execution_mode="direct",
        legacy_control_api_enabled=True,
        saas_cookie_secure=False,
        saas_csrf_signing_key="",
    )
    settings.validate_saas_configuration()
