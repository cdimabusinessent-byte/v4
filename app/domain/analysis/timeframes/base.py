from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(slots=True)
class TimeframeAnalysis:
    """Immutable analysis result for a single timeframe."""
    timeframe: str
    price: float
    structure: str
    vote: str
    confidence: float
    ema_fast: float
    ema_slow: float
    rsi: float
    macd_hist: float
    vwap: float
    support: float
    resistance: float
    atr_pct: float
    volume_ratio: float


class TimeframeAnalyzer(ABC):
    """Abstract base class for timeframe-specific analyzers."""

    def __init__(self, settings: Any, mt5_client: Any, strategy_engine: Any):
        self.settings = settings
        self.mt5 = mt5_client
        self.strategy_engine = strategy_engine

    @property
    @abstractmethod
    def timeframe(self) -> str:
        """Return the timeframe identifier (e.g., '1m', '5m', '1h')."""
        pass

    @property
    @abstractmethod
    def weight(self) -> float:
        """Return the weight for this timeframe in weighted voting."""
        pass

    @abstractmethod
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        """Analyze the symbol for this timeframe."""
        pass

    async def _fetch_klines(self, symbol: str, limit: int = 300) -> list[list[Any]]:
        """Fetch and filter confirmed klines for this timeframe."""
        klines = await self.mt5.get_klines(symbol=symbol, interval=self.timeframe, limit=limit)
        klines = self._confirmed_klines(klines)
        if len(klines) < 60:
            raise ValueError(f"At least 60 confirmed {self.timeframe} candles are required.")
        return klines

    def _confirmed_klines(self, klines: list[list[Any]], as_of: datetime | None = None) -> list[list[Any]]:
        """Filter out unconfirmed (currently forming) candle."""
        if not klines:
            raise ValueError(f"No {self.timeframe} candles were returned.")
        from datetime import UTC, datetime
        now = (as_of or datetime.now(UTC)).timestamp()
        last_open = float(klines[-1][0])
        if last_open > 10_000_000_000:
            last_open /= 1000.0
        duration = self._get_timeframe_seconds()
        confirmed = klines[:-1] if last_open + duration > now else klines
        if len(confirmed) < 60:
            raise ValueError(f"At least 60 confirmed {self.timeframe} candles are required.")
        return confirmed

    def analyze_series(self, series: dict[str, list[float]]) -> TimeframeAnalysis:
        """Build the timeframe analysis from an already fetched and confirmed series."""
        decision = self.strategy_engine.evaluate(
            {
                "closes": series["closes"],
                "highs": series["highs"],
                "lows": series["lows"],
                "volumes": series["volumes"],
            },
            self.timeframe,
        )
        return self._build_analysis(series, decision)

    @abstractmethod
    def _get_timeframe_seconds(self) -> int:
        """Return the timeframe duration in seconds."""
        pass

    def _extract_series(self, klines: list[list[Any]]) -> dict[str, list[float]]:
        """Extract OHLCV series from klines."""
        return {
            "timestamps": [int(item[0]) for item in klines],
            "opens": [float(item[1]) for item in klines],
            "highs": [float(item[2]) for item in klines],
            "lows": [float(item[3]) for item in klines],
            "closes": [float(item[4]) for item in klines],
            "volumes": [float(item[5]) for item in klines],
        }

    def _build_analysis(
        self,
        series: dict[str, list[float]],
        decision: Any,
    ) -> TimeframeAnalysis:
        """Build TimeframeAnalysis from series and strategy decision."""
        import numpy as np
        from app.services.indicators import calculate_rsi

        closes = series["closes"]
        highs = series["highs"]
        lows = series["lows"]
        volumes = series["volumes"]

        price = closes[-1]
        ema_fast = self._ema(closes, 20)
        ema_slow = self._ema(closes, 50)
        rsi = self._calculate_rsi(closes)
        macd_hist = self._macd_histogram(closes)
        vwap = self._vwap(highs, lows, closes, volumes)
        support = min(lows[-20:])
        resistance = max(highs[-20:])
        atr_pct = self._atr_pct(highs, lows, closes)
        avg_volume = max(float(np.mean(volumes[-20:])), 1e-9)
        volume_ratio = volumes[-1] / avg_volume
        structure = self._structure_label(price, ema_fast, ema_slow, support, resistance, atr_pct)

        return TimeframeAnalysis(
            timeframe=self.timeframe,
            price=price,
            structure=structure,
            vote=decision.action,
            confidence=float(decision.confidence),
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            rsi=rsi,
            macd_hist=macd_hist,
            vwap=vwap,
            support=support,
            resistance=resistance,
            atr_pct=atr_pct,
            volume_ratio=volume_ratio,
        )

    def _calculate_rsi(self, closes: list[float]) -> float:
        from app.services.indicators import calculate_rsi
        if len(closes) <= 14:
            return 50.0
        return float(calculate_rsi(closes, 14))

    def _ema(self, values: list[float], period: int) -> float:
        if not values:
            return 0.0
        array = np.asarray(values[-max(period * 4, period):], dtype=float)
        alpha = 2.0 / (period + 1)
        result = array[0]
        for item in array[1:]:
            result = (alpha * item) + ((1 - alpha) * result)
        return float(result)

    def _macd_histogram(self, closes: list[float]) -> float:
        if len(closes) < 35:
            return 0.0
        macd_series: list[float] = []
        for index in range(26, len(closes) + 1):
            window = closes[:index]
            macd_series.append(self._ema(window, 12) - self._ema(window, 26))
        signal = self._ema(macd_series, 9)
        return macd_series[-1] - signal

    def _vwap(self, highs: list[float], lows: list[float], closes: list[float], volumes: list[float]) -> float:
        import numpy as np
        typical = np.asarray([(h + l + c) / 3 for h, l, c in zip(highs, lows, closes)], dtype=float)
        volume = np.asarray(volumes, dtype=float)
        denominator = float(np.sum(volume))
        if denominator <= 0:
            return float(closes[-1])
        return float(np.sum(typical * volume) / denominator)

    def _atr_pct(self, highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float:
        import numpy as np
        if len(closes) < 2:
            return 0.0
        trs: list[float] = []
        for index in range(1, len(closes)):
            high = highs[index]
            low = lows[index]
            prev_close = closes[index - 1]
            trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
        atr = float(np.mean(trs[-period:])) if trs else 0.0
        return atr / max(closes[-1], 1e-9)

    def _structure_label(
        self,
        price: float,
        ema_fast: float,
        ema_slow: float,
        support: float,
        resistance: float,
        atr_pct: float,
    ) -> str:
        if price > resistance * 0.998:
            return "breakout-pressure"
        if price < support * 1.002:
            return "breakdown-pressure"
        if abs(ema_fast - ema_slow) / max(price, 1e-9) < 0.0015 and atr_pct < 0.003:
            return "consolidation"
        if ema_fast > ema_slow:
            return "bullish-trend"
        if ema_fast < ema_slow:
            return "bearish-trend"
        return "range"


class TimeframeAnalyzerFactory:
    """Factory for creating timeframe analyzers."""
    
    TIMEFRAMES: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    
    TIMEFRAME_SECONDS: dict[str, int] = {
        "1m": 60,
        "5m": 300,
        "15m": 900,
        "1h": 3600,
        "4h": 14400,
        "1d": 86400,
    }
    
    TIMEFRAME_WEIGHTS: dict[str, float] = {
        "1m": 0.35,
        "5m": 0.55,
        "15m": 0.9,
        "1h": 1.35,
        "4h": 1.8,
        "1d": 2.2,
    }

    @classmethod
    def create_analyzer(cls, timeframe: str, settings: Any, mt5_client: Any, strategy_engine: Any) -> TimeframeAnalyzer:
        analyzer_map = {
            "1m": TimeframeAnalyzer1m,
            "5m": TimeframeAnalyzer5m,
            "15m": TimeframeAnalyzer15m,
            "1h": TimeframeAnalyzer1h,
            "4h": TimeframeAnalyzer4h,
            "1d": TimeframeAnalyzer1d,
        }
        analyzer_class = analyzer_map.get(timeframe)
        if not analyzer_class:
            raise ValueError(f"Unknown timeframe: {timeframe}")
        return analyzer_class(settings, mt5_client, strategy_engine)


class TimeframeAnalyzer1m(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "1m"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["1m"]
    
    def _get_timeframe_seconds(self) -> int:
        return 60
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "1m",
        )
        return self._build_analysis(series, decision)


class TimeframeAnalyzer5m(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "5m"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["5m"]
    
    def _get_timeframe_seconds(self) -> int:
        return 300
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "5m",
        )
        return self._build_analysis(series, decision)


class TimeframeAnalyzer15m(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "15m"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["15m"]
    
    def _get_timeframe_seconds(self) -> int:
        return 900
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "15m",
        )
        return self._build_analysis(series, decision)


class TimeframeAnalyzer1h(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "1h"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["1h"]
    
    def _get_timeframe_seconds(self) -> int:
        return 3600
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "1h",
        )
        return self._build_analysis(series, decision)


class TimeframeAnalyzer4h(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "4h"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["4h"]
    
    def _get_timeframe_seconds(self) -> int:
        return 14400
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "4h",
        )
        return self._build_analysis(series, decision)


class TimeframeAnalyzer1d(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "1d"
    
    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS["1d"]
    
    def _get_timeframe_seconds(self) -> int:
        return 86400
    
    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        series = self._extract_series(klines)
        decision = self.strategy_engine.evaluate(
            {"closes": series["closes"], "highs": series["highs"], "lows": series["lows"], "volumes": series["volumes"]},
            "1d",
        )
        return self._build_analysis(series, decision)