"""Focused tests for TradingService.get_market_candles."""

from __future__ import annotations

import asyncio

import pytest

from app.config import Settings
from app.services.trading import TradingService


class FakeClient:
    def __init__(self, klines=None, error=None):
        self._klines = klines if klines is not None else []
        self._error = error

    async def get_klines(self, symbol, interval, limit):
        if self._error is not None:
            raise self._error
        return self._klines


def _service_with_candidate(provider, client):
    settings = Settings()
    service = TradingService(settings)
    service._market_data_candidates = lambda symbol_override=None, provider_aware=False: [
        (provider, "SYM", client)
    ]
    return service


def test_binance_kline_ordering():
    client = FakeClient(klines=[[1700000000000, 1.0, 1.2, 0.9, 1.1, 10.5]])
    service = _service_with_candidate("binance", client)
    result = asyncio.run(service.get_market_candles("SYM", "1h", 10))
    assert len(result) == 1
    c = result[0]
    assert c["time"] == 1700000000
    assert c["open"] == 1.0
    assert c["high"] == 1.2
    assert c["low"] == 0.9
    assert c["close"] == 1.1
    assert c["volume"] == 10.5


def test_coinbase_kline_ordering():
    # coinbase: [time, low, high, open, close, volume]
    client = FakeClient(klines=[[1700000000, 0.9, 1.2, 1.0, 1.1, 10.5]])
    service = _service_with_candidate("coinbase", client)
    result = asyncio.run(service.get_market_candles("SYM", "1h", 10))
    assert len(result) == 1
    c = result[0]
    assert c["time"] == 1700000000
    assert c["open"] == 1.0
    assert c["high"] == 1.2
    assert c["low"] == 0.9
    assert c["close"] == 1.1
    assert c["volume"] == 10.5


def test_empty_result_raises():
    client = FakeClient(klines=[])
    service = _service_with_candidate("binance", client)
    with pytest.raises(RuntimeError):
        asyncio.run(service.get_market_candles("SYM", "1h", 10))


def test_provider_error_raises():
    client = FakeClient(error=RuntimeError("boom"))
    service = _service_with_candidate("binance", client)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(service.get_market_candles("SYM", "1h", 10))
    assert "boom" in str(exc.value)


def test_provider_aware_maps_requested_pair_not_mt5_symbol():
    settings = Settings()
    settings.mt5_symbol = "EURUSDz"
    settings.trading_symbol = "BTCUSDT"
    service = TradingService(settings)

    # The requested pair stays BTCUSDT on each provider.
    assert service._get_market_data_symbol_for_provider("mt5", "BTCUSDT", True) == "BTCUSDT"
    assert service._get_market_data_symbol_for_provider("binance", "BTCUSDT", True) == "BTCUSDT"
    assert service._get_market_data_symbol_for_provider("coinbase", "BTCUSDT", True) == "BTC-USDT"
    assert service._get_market_data_symbol_for_provider("kraken", "BTCUSDT", True) == "XBTUSDT"
    assert service._get_market_data_symbol_for_provider("okx", "BTCUSDT", True) == "BTC-USDT"

    # The chart pair keeps its broker name on MT5.
    assert service._get_market_data_symbol_for_provider("mt5", "EURUSDz", True) == "EURUSDz"
    # Other providers get the plain pair name without the broker suffix.
    assert service._get_market_data_symbol_for_provider("kraken", "EURUSDz", True) == "EURUSD"
    assert service._get_market_data_symbol_for_provider("coinbase", "EURUSDz", True) == "EUR-USD"


def test_non_provider_aware_keeps_requested_name():
    settings = Settings()
    settings.mt5_symbol = "EURUSDz"
    settings.trading_symbol = "BTCUSDT"
    service = TradingService(settings)

    assert service._get_market_data_symbol_for_provider("coinbase", "BTCUSDT", False) == "BTCUSDT"
    assert service._get_market_data_symbol_for_provider("mt5", "BTCUSDT", False) == "BTCUSDT"
