"""Market data licence gate tests (TODO item 9)."""

from __future__ import annotations

import os

from cryptography.fernet import Fernet

from app.config import get_settings
from app.services.market_data_licence import (
    MarketDataLicenceError,
    MarketDataLicenceService,
)

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode())
get_settings.cache_clear()


def test_single_tenant_allows_unconfirmed_provider():
    settings = get_settings()
    assert settings.is_market_data_provider_allowed("binance") is True
    settings.require_market_data_licence("binance")  # no error


def test_multi_tenant_fails_closed_for_unconfirmed_provider():
    settings = get_settings()
    # Mutate the cached singleton for this test, then restore by cache clear.
    original = settings.saas_multi_tenant
    settings.saas_multi_tenant = True
    settings.market_data_licence_confirmed_binance = False
    try:
        assert settings.is_market_data_provider_allowed("binance", multi_tenant=True) is False
        service = MarketDataLicenceService(settings)
        assert service.allowed("binance") is False
        try:
            service.assert_allowed("binance")
        except MarketDataLicenceError:
            pass
        else:
            raise AssertionError("Expected MarketDataLicenceError")
        try:
            settings.require_market_data_licence("binance")
        except (MarketDataLicenceError, ValueError):
            pass
        else:
            raise AssertionError("Expected a licence error")
    finally:
        settings.saas_multi_tenant = original
        settings.market_data_licence_confirmed_binance = False
        get_settings.cache_clear()


def test_confirmed_provider_is_allowed_in_multi_tenant_use():
    settings = get_settings()
    settings.saas_multi_tenant = True
    settings.market_data_licence_confirmed_binance = True
    try:
        assert settings.market_data_licence_confirmed("binance") is True
        assert settings.is_market_data_provider_allowed("binance") is True
        MarketDataLicenceService(settings).assert_allowed("binance")
    finally:
        settings.saas_multi_tenant = False
        settings.market_data_licence_confirmed_binance = False
        get_settings.cache_clear()


def test_unknown_provider_fails_closed():
    settings = get_settings()
    settings.saas_multi_tenant = True
    try:
        assert settings.is_market_data_provider_allowed("unknown-provider") is False
    finally:
        settings.saas_multi_tenant = False
        get_settings.cache_clear()


def test_setting_per_provider_is_independent():
    settings = get_settings()
    settings.saas_multi_tenant = True
    settings.market_data_licence_confirmed_binance = True
    settings.market_data_licence_confirmed_coinbase = False
    try:
        assert settings.is_market_data_provider_allowed("binance") is True
        assert settings.is_market_data_provider_allowed("coinbase") is False
    finally:
        settings.market_data_licence_confirmed_binance = False
        settings.saas_multi_tenant = False
        get_settings.cache_clear()
