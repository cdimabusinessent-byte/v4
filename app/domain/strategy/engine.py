from __future__ import annotations

from typing import Any

from app.config import Settings
from app.services.indicators import calculate_rsi
from app.domain.strategy.types import StrategyDecision, StrategySignal

from .modules.base import CallableStrategyModule, StrategyContext
from .modules.utils import (
    _atr_pct,
    _build_signal,
    _combine_risk_levels,
    _detect_regime,
    _safe_rsi,
    _weight_by_regime,
)


class StrategyEngine:
    # Net directional agreement needed before the engine returns BUY or SELL.
    # 0.35 means roughly two thirds of the weighted vote must point one way.
    DIRECTIONAL_AGREEMENT_THRESHOLD: float = 0.35
    # Directional actions need this many contributing strategies, unless one
    # strategy is strong enough to stand alone.
    MIN_DIRECTIONAL_CONTRIBUTORS: int = 2
    SINGLE_CONTRIBUTOR_MIN_CONFIDENCE: float = 0.6

    LEGACY_STRATEGY_ALIASES: dict[str, str] = {
        "news-trading": "sentiment-bias",
        "ai-pattern-recognition": "pattern-heuristic",
    }

    STRATEGY_DEFINITIONS: tuple[dict[str, Any], ...] = (
        {"name": "trend-following", "description": "EMA20/EMA50 trend alignment.", "supported_timeframes": ["1h", "4h", "1d"], "suitable_regimes": ["trend"]},
        {"name": "breakout", "description": "Support and resistance breakout detection.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout", "volatile"]},
        {"name": "scalping", "description": "Fast EMA momentum with volume confirmation.", "supported_timeframes": ["1m", "5m", "15m"], "suitable_regimes": ["trend", "balanced"]},
        {"name": "mean-reversion", "description": "RSI plus Bollinger-style reversion setup.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["range"]},
        {"name": "momentum", "description": "MACD histogram and volume spike momentum.", "supported_timeframes": ["5m", "15m", "1h", "4h"], "suitable_regimes": ["trend", "breakout"]},
        {"name": "smart-money-concepts", "description": "Liquidity grab and rejection logic.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout", "volatile", "transitional"]},
        {"name": "grid", "description": "Grid boundary entries around fair value.", "supported_timeframes": ["5m", "15m", "1h"], "suitable_regimes": ["range", "low-volatility"]},
        {"name": "sentiment-bias", "description": "Manual sentiment-bias directional filter.", "supported_timeframes": ["1h", "4h", "1d"], "suitable_regimes": ["all"]},
        {"name": "pattern-heuristic", "description": "Heuristic pattern score from drift, volatility, and volume.", "supported_timeframes": ["15m", "1h"], "suitable_regimes": ["experimental"]},
        {"name": "multi-timeframe-confluence", "description": "Legacy single-series EMA stack retained for research only.", "supported_timeframes": ["1h", "4h"], "suitable_regimes": ["experimental"]},
        {"name": "pivot-breakout", "description": "Confirmed pivot S/R breakout with volume oscillator gate.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout"]},
    )

    def __init__(self, settings: Settings):
        self.settings = settings
        self._strategy_modules: dict[str, Any] = self._build_strategy_modules(settings)
        configured = [self.LEGACY_STRATEGY_ALIASES.get(name, name) for name in self.settings.effective_enabled_strategies]
        self._active_strategy_names = configured
        self._governed_strategy_names: list[str] | None = None
        invalid = [name for name in self._active_strategy_names if name not in self._strategy_modules]
        if invalid:
            raise ValueError(f"Unsupported strategy names configured: {', '.join(invalid)}")

    def _build_strategy_modules(self, settings: Settings) -> dict[str, Any]:
        from app.domain.strategy.modules.trend_following import create_module as create_trend_following
        from app.domain.strategy.modules.breakout import create_module as create_breakout
        from app.domain.strategy.modules.scalping import create_module as create_scalping
        from app.domain.strategy.modules.mean_reversion import create_module as create_mean_reversion
        from app.domain.strategy.modules.momentum import create_module as create_momentum
        from app.domain.strategy.modules.smart_money_concepts import create_module as create_smart_money_concepts
        from app.domain.strategy.modules.grid import create_module as create_grid
        from app.domain.strategy.modules.sentiment_bias import create_module as create_sentiment_bias
        from app.domain.strategy.modules.pattern_heuristic import create_module as create_pattern_heuristic
        from app.domain.strategy.modules.multi_timeframe_confluence import create_module as create_multi_timeframe_confluence
        from app.domain.strategy.modules.pivot_breakout import create_module as create_pivot_breakout

        # Sentiment bias needs settings
        sentiment_module = None
        try:
            from app.domain.strategy.modules.sentiment_bias import create_module as create_sentiment_bias
            sentiment_module = create_sentiment_bias(settings)
        except Exception:
            pass

        modules = {
            "trend-following": create_trend_following(),
            "breakout": create_breakout(),
            "scalping": create_scalping(),
            "mean-reversion": create_mean_reversion(),
            "momentum": create_momentum(),
            "smart-money-concepts": create_smart_money_concepts(),
            "grid": create_grid(),
            "pattern-heuristic": create_pattern_heuristic(),
            "multi-timeframe-confluence": create_multi_timeframe_confluence(),
            "pivot-breakout": create_pivot_breakout(),
        }
        if sentiment_module:
            modules["sentiment-bias"] = sentiment_module
        return modules

    def strategy_catalog(self) -> list[dict[str, Any]]:
        enabled = set(self.active_strategy_names)
        return [
            {
                "name": item["name"],
                "description": item["description"],
                "supported_timeframes": item.get("supported_timeframes", []),
                "suitable_regimes": item.get("suitable_regimes", []),
                "enabled": item["name"] in enabled,
            }
            for item in self.STRATEGY_DEFINITIONS
        ]

    @property
    def active_strategy_names(self) -> list[str]:
        if self._governed_strategy_names is not None:
            return list(self._governed_strategy_names)
        configured = self._active_strategy_names
        if configured:
            return configured
        return [item["name"] for item in self.STRATEGY_DEFINITIONS]

    def apply_governance(self, active_strategy_names: list[str]) -> None:
        invalid = [name for name in active_strategy_names if name not in self._strategy_modules]
        if invalid:
            raise ValueError(f"Governance activated unsupported strategies: {', '.join(invalid)}")
        configured = set(self._active_strategy_names)
        self._governed_strategy_names = [name for name in active_strategy_names if name in configured]

    def evaluate(self, series: dict[str, list[float]], timeframe: str) -> StrategyDecision:
        closes = series["closes"]
        highs = series["highs"]
        lows = series["lows"]
        volumes = series["volumes"]

        if not self.active_strategy_names:
            atr_pct = _atr_pct(highs, lows, closes)
            signal = self._build_signal(
                name="strategy-governance",
                action="HOLD",
                confidence=0.0,
                price=closes[-1],
                atr_pct=atr_pct,
                entry_rule="No strategy has completed the lifecycle gates required for activation.",
                exit_rule="Remain flat until an approved strategy is active.",
            )
            return StrategyDecision("HOLD", 0.0, None, None, [signal], [signal], "governance-hold")

        if len(closes) < 60:
            atr_pct = _atr_pct(highs, lows, closes)
            signal = self._build_signal(
                name="fallback-rsi",
                action="HOLD",
                confidence=0.2,
                price=closes[-1],
                atr_pct=atr_pct,
                entry_rule="Need at least 60 candles for full strategy stack.",
                exit_rule="Wait for enough history.",
            )
            return StrategyDecision(
                action="HOLD",
                confidence=signal.confidence,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                selected_strategies=[signal],
                all_strategies=[signal],
                regime="insufficient-data",
            )

        price = closes[-1]
        atr_pct = _atr_pct(highs, lows, closes)
        regime = _detect_regime(closes, highs, lows, volumes)

        from app.domain.strategy.modules.base import StrategyContext
        context = StrategyContext(
            closes, highs, lows, volumes, timeframe, atr_pct, price, series.get("opens")
        )
        eligible_names = [
            name for name in self.active_strategy_names if self.is_eligible(name, timeframe, regime)
        ]
        strategy_signals = [self._strategy_modules[name].evaluate(context) for name in eligible_names]

        if not strategy_signals:
            signal = self._build_signal(
                name="regime-filter",
                action="HOLD",
                confidence=0.0,
                price=price,
                atr_pct=atr_pct,
                entry_rule="No active strategy is eligible for this timeframe and regime.",
                exit_rule="Remain flat until a strategy is eligible again.",
            )
            return StrategyDecision("HOLD", 0.0, None, None, [signal], [signal], regime)

        weighted_signals = _weight_by_regime(strategy_signals, regime)
        total_weight = sum(abs(value) for value in weighted_signals)
        agreement = sum(weighted_signals) / total_weight if total_weight else 0.0
        directional = [signal for signal in strategy_signals if signal.action in {"BUY", "SELL"}]
        mean_directional_confidence = (
            sum(signal.confidence for signal in directional) / len(directional) if directional else 0.0
        )

        # A directional action needs two contributors. When only one strategy is
        # eligible for the timeframe and regime, it may act alone, but only with
        # a strong reading.
        required = min(self.MIN_DIRECTIONAL_CONTRIBUTORS, len(strategy_signals))
        has_quorum = len(directional) >= required
        if required == 1 and directional:
            has_quorum = directional[0].confidence >= self.SINGLE_CONTRIBUTOR_MIN_CONFIDENCE
        if has_quorum and abs(agreement) >= self.DIRECTIONAL_AGREEMENT_THRESHOLD:
            action = "BUY" if agreement > 0 else "SELL"
        else:
            action = "HOLD"

        selected = sorted(
            strategy_signals,
            key=lambda item: item.confidence,
            reverse=True,
        )[:4]

        # Share of the weighted vote that points one way, scaled by how sure the
        # directional voters are. No 0.5 floor: a weak reading must be able to
        # block the entry gate.
        confidence = round(min(0.99, abs(agreement) * mean_directional_confidence), 4)
        stop_loss, take_profit = _combine_risk_levels(selected, action, price, atr_pct)

        return StrategyDecision(
            action=action,
            confidence=confidence,
            stop_loss=stop_loss,
            take_profit=take_profit,
            selected_strategies=selected,
            all_strategies=strategy_signals,
            regime=regime,
        )

    def is_eligible(self, name: str, timeframe: str, regime: str) -> bool:
        """A strategy may only vote inside its declared timeframe and regime."""
        definition = next((item for item in self.STRATEGY_DEFINITIONS if item["name"] == name), None)
        if definition is None:
            return True
        supported = definition.get("supported_timeframes") or []
        regimes = definition.get("suitable_regimes") or []
        if supported and timeframe not in supported:
            return False
        if regimes and "all" not in regimes and regime not in regimes:
            return False
        return True

    def _build_signal(
        self,
        name: str,
        action: str,
        confidence: float,
        price: float,
        atr_pct: float,
        entry_rule: str,
        exit_rule: str,
    ) -> StrategySignal:
        from app.domain.strategy.modules.utils import _build_signal
        return _build_signal(name, action, confidence, price, atr_pct, entry_rule, exit_rule)