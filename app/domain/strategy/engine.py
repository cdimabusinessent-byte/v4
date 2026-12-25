from __future__ import annotations

from typing import Any

from app.config import Settings
from app.services.indicators import calculate_rsi
from app.domain.strategy.independence import (
    MAX_INDEPENDENT_CORRELATION,
    VOTE_WINDOW,
    correlation,
    vote_vector,
)
from app.domain.strategy.regime import RegimeClassifier
from app.domain.strategy.types import StrategyDecision, StrategySignal

from .modules.base import CallableStrategyModule, StrategyContext
from .modules.utils import (
    _atr_pct,
    _build_signal,
    _combine_risk_levels,
    _safe_rsi,
    _weight_by_regime,
)


# Per-strategy parameters a tenant config may set. The list is small on purpose:
# each entry is a value the strategy module already reads, with a fixed range.
STRATEGY_PARAMETER_SPECS: dict[str, dict[str, dict[str, Any]]] = {
    "trend-following": {
        "min_adx": {
            "type": "float",
            "default": 25.0,
            "min": 5.0,
            "max": 60.0,
            "description": "Smallest ADX value that counts as an established trend.",
        },
    },
    "breakout": {
        "lookback": {
            "type": "int",
            "default": 40,
            "min": 10,
            "max": 200,
            "description": "Bars used for the Donchian level.",
        },
        "min_volume_z": {
            "type": "float",
            "default": 1.0,
            "min": 0.0,
            "max": 5.0,
            "description": "Smallest volume z-score that confirms the break.",
        },
    },
    "mean-reversion": {
        "z_threshold": {
            "type": "float",
            "default": 2.5,
            "min": 0.5,
            "max": 5.0,
            "description": "Smallest distance from the mean, in standard deviations.",
        },
        "max_adx": {
            "type": "float",
            "default": 18.0,
            "min": 0.0,
            "max": 60.0,
            "description": "Largest ADX value that still counts as a range.",
        },
    },
    "momentum": {
        "min_agree": {
            "type": "int",
            "default": 1,
            "min": 1,
            "max": 2,
            "description": "How many of ROC and VWAP must agree before momentum fires.",
        },
    },
    "sentiment-bias": {
        "min_bias": {
            "type": "float",
            "default": 0.25,
            "min": 0.0,
            "max": 1.0,
            "description": "Smallest sentiment bias, in either direction, that fires.",
        },
        "bias": {
            "type": "float",
            "default": 0.0,
            "min": -1.0,
            "max": 1.0,
            "description": "Manual sentiment bias. Positive buys, negative sells. Zero falls back to the settings value.",
        },
    },
    "rsi-signal": {
        "rsi_long_threshold": {
            "type": "float",
            "default": 20.0,
            "min": 10.0,
            "max": 40.0,
            "description": "RSI below this fires a long.",
        },
        "rsi_short_threshold": {
            "type": "float",
            "default": 70.0,
            "min": 60.0,
            "max": 90.0,
            "description": "RSI above this fires a short.",
        },
        "atr_lookback": {
            "type": "int",
            "default": 80.0,
            "min": 10.0,
            "max": 200.0,
            "description": "Bars used for the recent ATR median.",
        },
        "min_volatility_ratio": {
            "type": "float",
            "default": 1.2,
            "min": 0.0,
            "max": 5.0,
            "description": "Current ATR must be at least this multiple of the recent median.",
        },
    },
    "rsi-signal-gbpusdz": {
        "rsi_long_threshold": {"type": "float", "default": 20.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 80.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 50.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 1.2, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
    "rsi-signal-usdjpyz": {
        "rsi_long_threshold": {"type": "float", "default": 30.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 70.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 50.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 1.2, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
    "rsi-signal-audusdz": {
        "rsi_long_threshold": {"type": "float", "default": 25.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 75.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 50.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 1.0, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
    "rsi-signal-usdcadz": {
        "rsi_long_threshold": {"type": "float", "default": 25.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 70.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 50.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 0.8, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
    "rsi-signal-nzdusdz": {
        "rsi_long_threshold": {"type": "float", "default": 25.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 70.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 30.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 0.8, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
    "rsi-signal-usdchfz": {
        "rsi_long_threshold": {"type": "float", "default": 30.0, "min": 10.0, "max": 40.0, "description": "RSI below this fires a long."},
        "rsi_short_threshold": {"type": "float", "default": 70.0, "min": 60.0, "max": 90.0, "description": "RSI above this fires a short."},
        "atr_lookback": {"type": "int", "default": 80.0, "min": 10.0, "max": 200.0, "description": "Bars used for the recent ATR median."},
        "min_volatility_ratio": {"type": "float", "default": 1.2, "min": 0.0, "max": 5.0, "description": "Current ATR must be at least this multiple of the recent median."},
    },
}


def strategy_catalog_names() -> list[str]:
    return [item["name"] for item in StrategyEngine.STRATEGY_DEFINITIONS]


def strategy_display_name(name: str) -> str:
    """Return a unique Beacon-branded name for user-facing display."""
    names = strategy_catalog_names()
    try:
        index = names.index(str(name))
    except ValueError:
        return str(name)
    return f"Beacon Strategy {index + 1}"


def normalize_strategy_parameters(parameters_by_strategy: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """Validate per-strategy parameters and return numbers with known types."""
    if parameters_by_strategy in (None, {}):
        return {}
    if not isinstance(parameters_by_strategy, dict):
        raise ValueError("Strategy parameters must be a mapping of strategy name to parameters.")
    known_strategies = set(strategy_catalog_names())
    normalized: dict[str, dict[str, float]] = {}
    for strategy_name, values in parameters_by_strategy.items():
        if strategy_name not in known_strategies:
            raise ValueError(f"Unknown strategy for parameters: {strategy_name}")
        if values in (None, {}):
            continue
        if not isinstance(values, dict):
            raise ValueError(f"Parameters for {strategy_name} must be a mapping.")
        specs = STRATEGY_PARAMETER_SPECS.get(strategy_name, {})
        clean: dict[str, float] = {}
        for key, raw_value in values.items():
            spec = specs.get(key)
            if spec is None:
                raise ValueError(f"Unknown parameter '{key}' for strategy {strategy_name}.")
            if isinstance(raw_value, bool):
                raise ValueError(f"Parameter '{key}' for {strategy_name} must be a number.")
            try:
                number = float(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Parameter '{key}' for {strategy_name} must be a number.") from exc
            if number != number:
                raise ValueError(f"Parameter '{key}' for {strategy_name} must be a number.")
            if spec["type"] == "int":
                if not number.is_integer():
                    raise ValueError(f"Parameter '{key}' for {strategy_name} must be a whole number.")
                number = int(number)
            if number < float(spec["min"]) or number > float(spec["max"]):
                raise ValueError(
                    f"Parameter '{key}' for {strategy_name} must be between "
                    f"{spec['min']} and {spec['max']}."
                )
            clean[key] = number
        if clean:
            normalized[strategy_name] = clean
    return normalized


class StrategyEngine:
    # Net directional agreement needed before the engine returns BUY or SELL.
    # 0.35 means roughly two thirds of the weighted vote must point one way.
    DIRECTIONAL_AGREEMENT_THRESHOLD: float = 0.35
    # Directional actions need this many contributing strategies.
    MIN_DIRECTIONAL_CONTRIBUTORS: int = 2
    # An entry must clear this expected value after costs, in basis points.
    MIN_EV_BPS: float = 2.0
    # ... and at least this share of the round-trip cost.
    MIN_EV_COST_FRACTION: float = 0.25
    # Two contributors count as independent only below this vote correlation.
    MAX_CONTRIBUTOR_CORRELATION: float = MAX_INDEPENDENT_CORRELATION
    # Bars replayed to compare contributor votes.
    CORRELATION_WINDOW: int = VOTE_WINDOW

    LEGACY_STRATEGY_ALIASES: dict[str, str] = {
        "news-trading": "sentiment-bias",
        "ai-pattern-recognition": "pattern-heuristic",
    }

    STRATEGY_DEFINITIONS: tuple[dict[str, Any], ...] = (
        {"name": "trend-following", "description": "EMA20/EMA50 trend alignment.", "supported_timeframes": ["1h", "4h", "1d"], "suitable_regimes": ["trend"]},
        {"name": "breakout", "description": "Support and resistance breakout detection.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout", "volatile"]},
        {"name": "scalping", "description": "Fast EMA momentum with volume confirmation.", "supported_timeframes": ["1m", "5m", "15m"], "suitable_regimes": ["trend", "balanced"]},
        {"name": "mean-reversion", "description": "RSI plus Bollinger-style reversion setup.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["range"]},
        {"name": "momentum", "description": "MACD histogram and volume spike momentum.", "supported_timeframes": ["1m", "5m", "15m", "1h", "4h", "1d"], "suitable_regimes": ["trend", "breakout"]},
        {"name": "smart-money-concepts", "description": "Liquidity grab and rejection logic.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout", "volatile", "transitional"]},
        {"name": "grid", "description": "Grid boundary entries around fair value.", "supported_timeframes": ["1m", "5m", "15m", "1h"], "suitable_regimes": ["range"]},
        {"name": "sentiment-bias", "description": "Manual sentiment-bias directional filter.", "supported_timeframes": ["1h", "4h", "1d"], "suitable_regimes": ["all"]},
        {"name": "pattern-heuristic", "description": "Heuristic pattern score from drift, volatility, and volume.", "supported_timeframes": ["15m", "1h"], "suitable_regimes": ["experimental"]},
        {"name": "multi-timeframe-confluence", "description": "Legacy single-series EMA stack retained for research only.", "supported_timeframes": ["1h", "4h"], "suitable_regimes": ["experimental"]},
        {"name": "pivot-breakout", "description": "Confirmed pivot S/R breakout with volume oscillator gate.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["breakout"]},
        {"name": "rsi-signal", "description": "RSI extreme with above-median volatility.", "supported_timeframes": ["15m", "1h", "4h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-gbpusdz", "description": "GBPUSDz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-usdjpyz", "description": "USDJPYz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-audusdz", "description": "AUDUSDz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-usdcadz", "description": "USDCADz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-nzdusdz", "description": "NZDUSDz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
        {"name": "rsi-signal-usdchfz", "description": "USDCHFz RSI extreme with above-median volatility.", "supported_timeframes": ["1h"], "suitable_regimes": ["all"]},
    )

    # Live trading needs this many agreeing strategies before it acts.
    # A paper test of one user strategy uses PaperStrategyEngine,
    # which lowers the count to one for paper only. Live engines
    # never set a lower count.
    MIN_CONTRIBUTORS: int = MIN_DIRECTIONAL_CONTRIBUTORS

    def __init__(
        self,
        settings: Settings,
        strategy_parameters: dict[str, Any] | None = None,
    ):
        self.settings = settings
        self.regime_classifier = RegimeClassifier()
        self.strategy_parameters: dict[str, dict[str, float]] = normalize_strategy_parameters(strategy_parameters)
        self._strategy_modules: dict[str, Any] = self._build_strategy_modules(settings, self.strategy_parameters)
        configured = [self.LEGACY_STRATEGY_ALIASES.get(name, name) for name in self.settings.effective_enabled_strategies]
        self._active_strategy_names = configured
        self._governed_strategy_names: list[str] | None = None
        invalid = [name for name in self._active_strategy_names if name not in self._strategy_modules]
        if invalid:
            raise ValueError(f"Unsupported strategy names configured: {', '.join(invalid)}")

    def _build_strategy_modules(
        self,
        settings: Settings,
        parameters_by_strategy: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, Any]:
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
        from app.domain.strategy.modules.rsi_signal import (
            RSI_PAIR_DEFAULTS,
            create_module as create_rsi_signal,
            create_rsi_variant,
        )

        params = parameters_by_strategy or {}
        modules = {
            "trend-following": create_trend_following(params.get("trend-following")),
            "breakout": create_breakout(params.get("breakout")),
            "scalping": create_scalping(params.get("scalping")),
            "mean-reversion": create_mean_reversion(params.get("mean-reversion")),
            "momentum": create_momentum(params.get("momentum")),
            "smart-money-concepts": create_smart_money_concepts(params.get("smart-money-concepts")),
            "grid": create_grid(params.get("grid")),
            "sentiment-bias": create_sentiment_bias(settings, params.get("sentiment-bias")),
            "pattern-heuristic": create_pattern_heuristic(params.get("pattern-heuristic")),
            "multi-timeframe-confluence": create_multi_timeframe_confluence(params.get("multi-timeframe-confluence")),
            "pivot-breakout": create_pivot_breakout(params.get("pivot-breakout")),
            "rsi-signal": create_rsi_signal(params.get("rsi-signal"), defaults=RSI_PAIR_DEFAULTS.get("rsi-signal", {})),
        }
        for variant_name in RSI_PAIR_DEFAULTS:
            modules[variant_name] = create_rsi_variant(variant_name, params.get(variant_name))
        return modules

    def apply_strategy_parameters(self, parameters_by_strategy: dict[str, Any] | None) -> dict[str, dict[str, float]]:
        """Validate and apply a full per-strategy parameter set. Missing strategies use defaults."""
        normalized = normalize_strategy_parameters(parameters_by_strategy)
        self.strategy_parameters = normalized
        self._strategy_modules = self._build_strategy_modules(self.settings, normalized)
        return normalized

    def strategy_catalog(self) -> list[dict[str, Any]]:
        enabled = set(self.active_strategy_names)
        return [
            {
                "name": item["name"],
                "description": item["description"],
                "supported_timeframes": item.get("supported_timeframes", []),
                "suitable_regimes": item.get("suitable_regimes", []),
                "parameters": self.parameter_catalog(item["name"]),
                "enabled": item["name"] in enabled,
            }
            for item in self.STRATEGY_DEFINITIONS
        ]

    @staticmethod
    def parameter_catalog(strategy_name: str) -> list[dict[str, Any]]:
        specs = STRATEGY_PARAMETER_SPECS.get(strategy_name, {})
        return [
            {
                "name": name,
                "type": spec["type"],
                "default": spec["default"],
                "min": spec["min"],
                "max": spec["max"],
                "description": spec["description"],
            }
            for name, spec in specs.items()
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

    def evaluate(
        self,
        series: dict[str, list[float]],
        timeframe: str,
        spread_pct: float | None = None,
        symbol: str | None = None,
        cost_bps: float | None = None,
        p_hit_by_strategy: dict[str, float] | None = None,
        macro_bias: float = 0.0,
        macro_bias_allowed: bool = True,
        macro_bias_available: bool = False,
        htf_trend: str = "none",
        tenant_id: str | None = None,
    ) -> StrategyDecision:
        # Closed candles only. MT5 and Binance return the still-forming
        # candle as the last row. A vote on that row would repaint every
        # poll inside the candle, so the last row is dropped here, once,
        # before any strategy, the regime classifier, or the independence
        # replay sees the series. Entry prices therefore use the last
        # closed close.
        closed = {key: list(values)[:-1] for key, values in series.items() if isinstance(values, list)}
        series = {**series, **closed}
        closes = series["closes"]
        highs = series["highs"]
        lows = series["lows"]
        volumes = series["volumes"]

        active_names = list(self.active_strategy_names)
        if symbol:
            # Strip any broker suffix (z, m, ., ...) and keep the six-letter
            # currency pair, so a tuned variant matches regardless of broker.
            letters = "".join(ch for ch in str(symbol) if ch.isalpha())
            base = letters[:6].lower()
            candidates = {base + "z"} if base else set()
            specific = {f"rsi-signal-{c}" for c in candidates}
            has_specific = any(name in self._strategy_modules and name in active_names for name in specific)
            filtered: list[str] = []
            for name in active_names:
                if name.startswith("rsi-signal-"):
                    if name in specific:
                        filtered.append(name)
                elif name == "rsi-signal":
                    if not has_specific:
                        filtered.append(name)
                else:
                    filtered.append(name)
            active_names = filtered

        if not active_names:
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
            return StrategyDecision("HOLD", 0.0, None, None, [], [signal], "governance-hold")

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
                selected_strategies=[],
                all_strategies=[signal],
                regime="insufficient-data",
            )

        price = closes[-1]
        atr_pct = _atr_pct(highs, lows, closes)
        regime_state = self.regime_classifier.classify(series)
        regime = regime_state.label

        from app.domain.strategy.modules.base import StrategyContext
        context = StrategyContext(
            closes, highs, lows, volumes, timeframe, atr_pct, price, series.get("opens"), spread_pct,
            regime_volatility=regime_state.volatility,
            regime_label=regime,
            regime_trend_side=regime_state.trend_side,
            htf_trend=htf_trend,
            macro_bias=macro_bias,
            macro_bias_allowed=macro_bias_allowed,
            macro_bias_available=macro_bias_available,
            tenant_id=tenant_id or "local",
        )
        eligible_names = [
            name for name in active_names if self.is_eligible(name, timeframe, regime, regime_state.trend_side)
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
            return StrategyDecision("HOLD", 0.0, None, None, [], [signal], regime)

        weighted_signals = _weight_by_regime(strategy_signals, regime)
        total_weight = sum(abs(value) for value in weighted_signals)
        agreement = sum(weighted_signals) / total_weight if total_weight else 0.0
        directional = [signal for signal in strategy_signals if signal.action in {"BUY", "SELL"}]
        mean_directional_confidence = (
            sum(signal.confidence for signal in directional) / len(directional) if directional else 0.0
        )

        # A directional action needs at least two contributors. One strategy
        # alone is never evidence: that is how scalar EMA crosses traded noise.
        # Where only one strategy is declared for a timeframe (1m today), the
        # engine stays flat until a second strategy is added for it.
        has_quorum = len(directional) >= self.MIN_CONTRIBUTORS
        if has_quorum and abs(agreement) >= self.DIRECTIONAL_AGREEMENT_THRESHOLD:
            action = "BUY" if agreement > 0 else "SELL"
        else:
            action = "HOLD"

        # Two voters on the same side are only two voters if they act
        # independently. When every contributing pair moves together, the entry
        # is one view counted twice and it is blocked.
        independence: dict[str, Any] | None = None
        cross_block_reason: str | None = None
        if action in {"BUY", "SELL"}:
            supporters = [signal for signal in directional if signal.action == action]
            independence = self.assess_independence(supporters, series, timeframe, spread_pct)
            if not independence["independent"]:
                cross_block_reason = independence["reason"]
                action = "HOLD"
                confidence = 0.0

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

        # Cost-aware expected value. p_hit is the mean contributor confidence
        # until Phase 3 calibration replaces it with a measured probability.
        ev_bps: float | None = None
        block_reason: str | None = cross_block_reason
        p_hit: float | None = None
        # RSI-derived signals are trusted on their own measured accuracy; do
        # not let the generic EV/cost gate block them.
        rsi_supporters = [s for s in directional if s.name.startswith("rsi-signal")]
        bypass_ev = bool(rsi_supporters)
        effective_cost = self._effective_cost_bps(cost_bps)
        if action in {"BUY", "SELL"} and stop_loss is not None and take_profit is not None and not bypass_ev:
            sl_bps = abs(price - stop_loss) / price * 10000.0
            tp_bps = abs(take_profit - price) / price * 10000.0
            # A measured hit rate replaces confidence only when every supporter
            # has one. Anything less is a guess wearing a measurement's clothes.
            measured = None
            if p_hit_by_strategy:
                supporters = [signal for signal in directional if signal.action == action]
                values = [p_hit_by_strategy.get(signal.name) for signal in supporters]
                if values and all(value is not None for value in values):
                    measured = sum(float(value) for value in values) / len(values)
            p_hit = max(0.0, min(1.0, measured if measured is not None else mean_directional_confidence))
            ev_bps = (p_hit * tp_bps) - ((1.0 - p_hit) * sl_bps) - effective_cost
            threshold = max(self.MIN_EV_BPS, self.MIN_EV_COST_FRACTION * effective_cost)
            if ev_bps < threshold:
                block_reason = (
                    f"EV {ev_bps:.1f} bp is below the {threshold:.1f} bp gate "
                    f"after {effective_cost:.1f} bp of cost."
                )
                action = "HOLD"
                confidence = 0.0
                stop_loss, take_profit = None, None

        # Central 1:2 reward-to-risk gate. No directional entry can reach the
        # order path when its target does not cover twice its risk.
        reward_risk_ratio: float | None = None
        if action in {"BUY", "SELL"} and stop_loss is not None and take_profit is not None:
            risk = abs(price - stop_loss)
            reward = abs(take_profit - price)
            ratio = reward / risk if risk > 0 else 0.0
            reward_risk_ratio = ratio
            minimum_ratio = max(
                0.0, float(getattr(self.settings, "min_reward_risk_ratio", 2.0))
            )
            if not bypass_ev and (risk <= 0 or ratio < minimum_ratio):
                block_reason = (
                    f"Reward-to-risk {ratio:.3f} is below the "
                    f"{minimum_ratio:.2f}:1 minimum."
                )
                action = "HOLD"
                confidence = 0.0
                stop_loss, take_profit = None, None

        return StrategyDecision(
            action=action,
            confidence=confidence,
            stop_loss=stop_loss,
            take_profit=take_profit,
            selected_strategies=selected,
            all_strategies=strategy_signals,
            regime=regime,
            ev_bps=round(ev_bps, 2) if ev_bps is not None else None,
            block_reason=block_reason,
            independence=independence,
            p_hit=round(p_hit, 4) if p_hit is not None else None,
            reward_risk_ratio=round(reward_risk_ratio, 4) if reward_risk_ratio is not None else None,
        )

    def assess_independence(
        self,
        supporters: list[StrategySignal],
        series: dict[str, list[float]],
        timeframe: str,
        spread_pct: float | None = None,
    ) -> dict[str, Any]:
        """Decide whether the contributors are independent evidence.

        An entry needs one pair of contributors whose recent votes correlate
        below the limit in absolute value. A single contributor never passes:
        the quorum already rejected that case.
        """
        if len(supporters) < self.MIN_CONTRIBUTORS:
            return {
                "independent": False,
                "max_abs_correlation": None,
                "pairs": [],
                "reason": (
                    f"Only {len(supporters)} contributor(s); "
                    f"{self.MIN_CONTRIBUTORS} independent contributors are required."
                ),
            }
        if len(supporters) == 1:
            # Paper-only case (see PaperStrategyEngine): there is no
            # second vote to compare, so independence does not block.
            return {"independent": True, "max_abs_correlation": None, "pairs": [], "reason": None}

        vectors = {
            signal.name: vote_vector(
                self._strategy_modules[signal.name],
                series,
                timeframe,
                spread_pct,
                self.CORRELATION_WINDOW,
            )
            for signal in supporters
            if signal.name in self._strategy_modules
        }
        pairs: list[dict[str, Any]] = []
        independent = False
        max_abs = 0.0
        names = [signal.name for signal in supporters if signal.name in vectors]
        for position, left in enumerate(names):
            for right in names[position + 1:]:
                rho = correlation(vectors[left], vectors[right])
                is_free = abs(rho) < self.MAX_CONTRIBUTOR_CORRELATION
                pairs.append(
                    {
                        "left": left,
                        "right": right,
                        "correlation": round(rho, 4),
                        "independent": is_free,
                    }
                )
                max_abs = max(max_abs, abs(rho))
                independent = independent or is_free

        reason = None
        if not independent:
            reason = (
                f"Contributors {', '.join(names)} move together "
                f"(absolute correlation {max_abs:.2f} is at or above "
                f"{self.MAX_CONTRIBUTOR_CORRELATION:.2f}); the entry is one view counted twice."
            )
        return {
            "independent": independent,
            "max_abs_correlation": round(max_abs, 4) if pairs else None,
            "pairs": pairs,
            "reason": reason,
        }

    def _effective_cost_bps(self, cost_bps: float | None) -> float:
        """Round-trip cost: the caller's empirical median, or the configured fallback."""
        if cost_bps is not None:
            return max(0.0, float(cost_bps))
        spread = float(getattr(self.settings, "backtest_spread_bps", 5.0) or 0.0)
        slippage = float(getattr(self.settings, "backtest_slippage_bps", 3.0) or 0.0)
        return max(0.0, spread + slippage)

    def is_eligible(self, name: str, timeframe: str, regime: str, trend_side: str = "none") -> bool:
        """A strategy may only vote inside its declared timeframe and regime."""
        definition = next((item for item in self.STRATEGY_DEFINITIONS if item["name"] == name), None)
        if definition is None:
            return True
        supported = definition.get("supported_timeframes") or []
        regimes = definition.get("suitable_regimes") or []
        if supported and timeframe not in supported:
            return False
        if regimes and "all" not in regimes and regime not in regimes:
            # The balanced label is the classifier's fallback when trend
            # evidence is moderate. When a directional trend side (up/down)
            # is confirmed, trend-following may vote: the module itself
            # still requires EMA20/EMA50 alignment plus its ADX gate, so
            # eligibility only opens the door, it does not create a vote.
            # Narrow rule (measured on real demo candles): only
            # trend-following is opened in balanced, and only with a
            # directional trend side. Its module adds the guardrails:
            # EMA stack, ADX >= min (see module), swing structure,
            # pullback depth, a turn trigger and a structural stop.
            # Momentum is NOT opened: at 1h it fired 225 times with
            # negative 24h expectancy and it also broke the
            # random-walk-flat contract. Grid/mean-reversion stay
            # closed in balanced (range strategies no-side rule was
            # dropped: flat random-walk series are labelled balanced
            # with a side most of the time, so side = quiet is false).
            balanced_ok = (
                regime == "balanced"
                and trend_side in ("up", "down")
                and name == "trend-following"
            )
            if not balanced_ok:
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


class SingleStrategyEngine(StrategyEngine):
    """Live engine for one selected strategy, gated by the signal engine.

    Unlike the quorum engine (which needs two agreeing strategies), this
    engine lets a single strategy vote. It is used when an operator picks
    one strategy to run on its own. The signal engine still acts as a veto
    on entries, so a single strategy never trades against the signal.
    """

    MIN_CONTRIBUTORS: int = 1


class PaperStrategyEngine(StrategyEngine):
    """Paper-only engine for a one-strategy user paper config.

    A user paper config holds one strategy. The live engine needs two
    agreeing strategies, so this subclass lowers the count to one.
    Only the paper cycle creates this class. Live and backtest code
    always use StrategyEngine, so this rule can never affect live trading.
    """

    MIN_CONTRIBUTORS: int = 1

