"""Contract guard for the professional analysis service.

The service now lives only in ``app.domain.analysis``. This test keeps the report
shape and the broker load honest: every timeframe must be fetched exactly once.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import Settings
from app.domain.analysis import ProfessionalAnalysisService
from app.domain.analysis.timeframes.base import TimeframeAnalysis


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


async def run(mt5: FakeMt5Client) -> dict:
    service = ProfessionalAnalysisService(SETTINGS, mt5, FakeStrategyEngine())
    payload = await service.generate_report(
        symbols=["GBPUSD+"],
        account_size=20000,
        risk_tolerance="MEDIUM",
        trading_style="DAY TRADING",
    )
    payload.pop("generated_at")
    return payload


def test_legacy_import_path_points_at_the_domain_service() -> None:
    from app.services.pro_analysis import ProfessionalAnalysisService as LegacyService
    from app.services.pro_analysis import TimeframeAnalysis as LegacyTimeframeAnalysis

    assert LegacyService is ProfessionalAnalysisService
    assert LegacyTimeframeAnalysis is TimeframeAnalysis


@pytest.mark.asyncio
async def test_report_contract_and_one_fetch_per_timeframe() -> None:
    mt5 = FakeMt5Client()

    payload = await run(mt5)

    assert sorted(mt5.kline_calls) == ["15m", "1d", "1h", "1m", "4h", "5m"]

    report = payload["reports"][0]
    assert report["market_overview"]["headline"] == "GBPUSD+ weighted vote is BUY with 75.0% conviction."
    assert report["strategy_logic"]["weighted_vote"]["action"] == "BUY"
    assert report["strategy_logic"]["weighted_vote"]["confidence"] == pytest.approx(0.7501)

    idea = report["trade_ideas"][0]
    assert idea["direction"] == "BUY"
    assert idea["entry"] == pytest.approx(1.1349)
    assert idea["stop_loss"] == pytest.approx(1.1326)
    assert idea["take_profit_2"] == pytest.approx(1.1418)
    assert idea["recommended_lots"] == pytest.approx(1.3)
    assert report["risk_notes"]["account_size"] == pytest.approx(20000.0)

    formatted = report["formatted_report"]
    for section in ("Market Overview", "Trade Ideas", "Strategy Logic", "Bot Code / Pseudocode", "Risk Notes", "Deployment Guide"):
        assert section in formatted
