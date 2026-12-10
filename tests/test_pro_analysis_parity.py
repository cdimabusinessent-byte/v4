"""Parity guard while ``services/pro_analysis.py`` is retired.

Both implementations must return the same report for the same market data.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.domain.analysis import ProfessionalAnalysisService as DomainService
from app.services.pro_analysis import ProfessionalAnalysisService as LegacyService


class FakeMt5Client:
    def __init__(self) -> None:
        self.kline_calls: list[str] = []

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[float]]:
        self.kline_calls.append(interval)
        base_price = {
            "1m": 1.1000,
            "5m": 1.1010,
            "15m": 1.1025,
            "1h": 1.1050,
            "4h": 1.1100,
            "1d": 1.1150,
        }[interval]
        rows: list[list[float]] = []
        for index in range(limit):
            close = base_price + (index * 0.0001)
            rows.append([index, close - 0.0002, close + 0.0004, close - 0.0004, close, 1000 + index])
        return rows

    async def get_symbol_market_state(self, symbol: str) -> dict[str, float]:
        return {"bid": 1.1298, "ask": 1.1300, "point": 0.0001, "digits": 5.0, "spread_points": 2.0, "spread_pips": 0.2}

    async def get_symbol_specifications(self, symbol: str) -> dict[str, float | int | str]:
        return {
            "symbol": symbol,
            "point": 0.0001,
            "digits": 5,
            "volume_min": 0.01,
            "volume_max": 10.0,
            "volume_step": 0.01,
            "trade_contract_size": 100000.0,
            "trade_tick_size": 0.0001,
            "trade_tick_value": 10.0,
            "trade_tick_value_profit": 10.0,
            "trade_tick_value_loss": 10.0,
            "currency_profit": "USD",
        }

    async def get_account_info(self) -> dict[str, float]:
        return {"equity": 12500.0, "balance": 12000.0}


class FakeStrategyEngine:
    ACTIONS = {"1m": "HOLD", "5m": "BUY", "15m": "BUY", "1h": "BUY", "4h": "BUY", "1d": "BUY"}
    CONFIDENCE = {"1m": 0.40, "5m": 0.62, "15m": 0.71, "1h": 0.79, "4h": 0.82, "1d": 0.77}

    def evaluate(self, series: dict[str, list[float]], timeframe: str) -> SimpleNamespace:
        return SimpleNamespace(
            action=self.ACTIONS[timeframe],
            confidence=self.CONFIDENCE[timeframe],
            stop_loss=series["closes"][-1] * 0.995,
            take_profit=series["closes"][-1] * 1.015,
            regime="trend",
            selected_strategies=[],
            all_strategies=[],
        )


SETTINGS = Settings(
    mt5_symbol="GBPUSD+",
    mt5_symbols="EURUSD+,GBPUSD+,XAUUSD+",
    enabled_strategies="trend-following,breakout",
)


async def run(cls, mt5: FakeMt5Client) -> dict:
    service = cls(SETTINGS, mt5, FakeStrategyEngine())
    payload = await service.generate_report(
        symbols=["GBPUSD+"],
        account_size=20000,
        risk_tolerance="MEDIUM",
        trading_style="DAY TRADING",
    )
    payload.pop("generated_at")
    return payload


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, default=str)


@pytest.mark.asyncio
async def test_both_services_return_the_same_report() -> None:
    legacy_mt5 = FakeMt5Client()
    domain_mt5 = FakeMt5Client()

    legacy_payload = await run(LegacyService, legacy_mt5)
    domain_payload = await run(DomainService, domain_mt5)

    assert canonical(legacy_payload) == canonical(domain_payload)
    intervals = ["15m", "1d", "1h", "1m", "4h", "5m"]
    assert sorted(legacy_mt5.kline_calls) == intervals
    # The domain service fetches every interval again inside the analyzer
    # (12 calls today). Step 4 of the dedupe plan must bring this to one call
    # per interval; tighten this assertion then.
    assert set(domain_mt5.kline_calls) == set(intervals)
    assert len(domain_mt5.kline_calls) >= len(intervals)
