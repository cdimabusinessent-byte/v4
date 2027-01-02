"""Market data licence gate (TODO item 9).

A provider may be used in multi-tenant deployments only after its licence is
confirmed. The legal review itself stays a human task. The gate is fail
closed: an unconfirmed provider is disabled when multi-tenant use is on.
"""

from __future__ import annotations

from typing import Any

MARKET_DATA_PROVIDERS = ("binance", "coinbase", "kraken", "okx", "mt5", "exness")


class MarketDataLicenceError(ValueError):
    """Raised when a provider is not licensed for the current use."""


class MarketDataLicenceService:
    def __init__(self, settings: Any) -> None:
        self.settings = settings

    def multi_tenant(self) -> bool:
        return bool(getattr(self.settings, "multi_tenant", getattr(self.settings, "saas_multi_tenant", False)))

    def confirmed(self, provider: str) -> bool:
        key = str(provider or "").strip().lower()
        method = getattr(self.settings, "market_data_licence_confirmed", None)
        if callable(method):
            return bool(method(key))
        field = f"market_data_licence_confirmed_{key}"
        return bool(getattr(self.settings, field, False))

    def allowed(self, provider: str, *, multi_tenant: bool | None = None) -> bool:
        key = str(provider or "").strip().lower()
        if key in {"", "auto", "none"}:
            return True
        if multi_tenant is None:
            multi_tenant = self.multi_tenant()
        if not bool(multi_tenant):
            return True
        if not bool(getattr(self.settings, "market_data_licence_fail_closed", True)):
            return True
        return self.confirmed(key)

    def assert_allowed(self, provider: str, *, multi_tenant: bool | None = None) -> None:
        if self.allowed(provider, multi_tenant=multi_tenant):
            return
        raise MarketDataLicenceError(
            f"Market data provider {provider!r} is not licensed for multi-tenant use. "
            "Confirm its licence before enabling it."
        )

    # Common aliases for callers and tests.
    require = assert_allowed
    require_licensed = assert_allowed
    is_allowed = allowed
    is_licensed = confirmed
    licensed = confirmed


def is_market_data_provider_allowed(settings: Any, provider: str, *, multi_tenant: bool | None = None) -> bool:
    return MarketDataLicenceService(settings).allowed(provider, multi_tenant=multi_tenant)


def require_market_data_licence(settings: Any, provider: str, *, multi_tenant: bool | None = None) -> None:
    MarketDataLicenceService(settings).assert_allowed(provider, multi_tenant=multi_tenant)
