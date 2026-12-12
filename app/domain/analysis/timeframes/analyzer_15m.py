"""15-minute timeframe analyzer."""

from __future__ import annotations

from .base import TimeframeAnalysis, TimeframeAnalyzer


class TimeframeAnalyzer15m(TimeframeAnalyzer):
    @property
    def timeframe(self) -> str:
        return "15m"

    @property
    def weight(self) -> float:
        return self.TIMEFRAME_WEIGHTS[self.timeframe]

    def _get_timeframe_seconds(self) -> int:
        return self.TIMEFRAME_SECONDS[self.timeframe]

    async def analyze(self, symbol: str) -> TimeframeAnalysis:
        klines = await self._fetch_klines(symbol)
        return self.analyze_series(self._extract_series(klines))
