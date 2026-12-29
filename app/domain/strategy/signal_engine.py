"""Signal engine: direction and confidence, with abstention.

This is a separate layer from the strategy modules and the quorum engine. It
does not open or close trades. It reads candle history, builds the validated
feature vector (via the shared ``feature_engineering`` module), asks a scorer
for class probabilities, and returns:

- ``long`` or ``short`` with a confidence, when the best direction is at or
  above ``min_confidence``;
- ``flat`` (abstain) when history is short, no scorer is loaded, or the best
  confidence is below ``min_confidence``.

Entry and exit rules are a later layer. This module never returns stop-loss or
take-profit levels.
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from app.domain.strategy.feature_engineering import (
    ASSET_CLASSES,
    ASSET_CLASS_FEATURE_NAMES,
    EXTENDED_FEATURE_NAMES,
    FEATURE_NAMES,
    LEGACY_EXTENDED_FEATURE_NAMES,
    LEGACY_FEATURE_NAMES,
    MIN_BARS,
    features_for_bar,
    infer_asset_class,
)

# Tuned on 3y live MT5 EURUSDz H1 walk-forward (see signal_model_tune2.py /
# signal_tune3.py). 0.45 gives more signals and higher out-of-sample accuracy
# than the old 0.55 with the retrained causal model.
MIN_CONFIDENCE = 0.45

Scorer = Callable[[Mapping[str, float]], Mapping[str, float]]


@dataclass(frozen=True, slots=True)
class SignalCandles:
    """OHLCV bars with their unix timestamps, oldest first."""

    opens: list[float]
    highs: list[float]
    lows: list[float]
    closes: list[float]
    volumes: list[float]
    times: list[float]


@dataclass(frozen=True, slots=True)
class SignalResult:
    direction: str  # "long", "short" or "flat"
    confidence: float
    reason: str


def signal_candles_from_series(series: Mapping[str, Any] | None) -> SignalCandles | None:
    """Build SignalCandles from a market-data series dict, or None."""
    if not isinstance(series, dict):
        return None
    closes = series.get("closes") or []
    if len(closes) < MIN_BARS:
        return None
    times = series.get("timestamps") or []
    norm_times = [ (t / 1000.0 if t > 10_000_000_000 else t) for t in times ]
    return SignalCandles(
        opens=[float(x) for x in (series.get("opens") or closes)],
        highs=[float(x) for x in (series.get("highs") or closes)],
        lows=[float(x) for x in (series.get("lows") or closes)],
        closes=[float(x) for x in closes],
        volumes=[float(x) for x in (series.get("volumes") or [0.0] * len(closes))],
        times=[float(x) for x in norm_times],
    )


def extract_features(
    candles: SignalCandles,
    asset_class: str | None = None,
    symbol: str | None = None,
    **kwargs: Any,
) -> list[float] | None:
    """Return the validated feature vector, or None when history is too short.

    When ``asset_class`` (or ``symbol``) is given, the multi-asset one-hot
    flags are appended so the v2 model can use them.
    """
    if asset_class is None:
        asset_class = kwargs.get("asset_class") or kwargs.get("asset") or kwargs.get("ac")
    if symbol is None:
        symbol = kwargs.get("symbol")
    if asset_class is None and symbol is not None:
        asset_class = infer_asset_class(symbol)
    n = len(candles.closes)
    return features_for_bar(
        n - 1,
        candles.opens,
        candles.highs,
        candles.lows,
        candles.closes,
        candles.volumes,
        candles.times,
        asset_class=asset_class,
        symbol=symbol,
    )


def load_signal_scorer(model_path: str | Path | None) -> Scorer | None:
    """Load a trained model file and return a scorer callable, or None.

    Supports a pickled scikit-learn estimator/pipeline, or a dict bundle with
    ``model`` (and optional ``scaler``, ``classes``, ``feature_names`` keys).
    Returns None when the file is missing or cannot be loaded.
    """
    if model_path is None:
        return None
    path = Path(model_path)
    if not path.exists():
        return None
    obj = None
    try:
        with path.open("rb") as handle:
            obj = pickle.load(handle)
    except Exception:
        try:
            import joblib

            obj = joblib.load(path)
        except Exception:
            return None
    if obj is None:
        return None

    if isinstance(obj, dict):
        model = obj.get("model")
        scaler = obj.get("scaler")
        classes = obj.get("classes")
        feature_names = obj.get("feature_names")
        calibrators = obj.get("calibrators")
        asset_classes = obj.get("asset_classes")
    else:
        model = obj
        scaler = None
        classes = getattr(obj, "classes_", None)
        feature_names = None
        calibrators = None
        asset_classes = None

    if model is None or not hasattr(model, "predict_proba"):
        return None
    if classes is None:
        classes = getattr(model, "classes_", None)
    if classes is None:
        return None
    classes = [str(c) for c in classes]
    if feature_names is None:
        # Old model files have no saved feature names. Match the input size
        # the model was trained on so an old 44-feature model keeps working.
        count = getattr(model, "n_features_in_", None)
        if count is None and scaler is not None:
            count = getattr(scaler, "n_features_in_", None)
        if count == len(FEATURE_NAMES):
            feature_names = list(FEATURE_NAMES)
        elif count == len(EXTENDED_FEATURE_NAMES):
            feature_names = list(EXTENDED_FEATURE_NAMES)
        elif count == len(LEGACY_EXTENDED_FEATURE_NAMES):
            feature_names = list(LEGACY_EXTENDED_FEATURE_NAMES)
        else:
            # 44 (legacy base), unknown count, or no count: old default.
            feature_names = list(LEGACY_FEATURE_NAMES)
    else:
        feature_names = [str(n) for n in feature_names]

    def _infer_asset_class_from_features(features: Mapping[str, float]) -> str | None:
        # Detect the one-hot asset-class flags produced by extract_features.
        best = None
        best_val = 0.5
        for c in ASSET_CLASSES:
            key = f"ac_{c}"
            val = float(features.get(key, 0.0))
            if val > best_val:
                best_val = val
                best = c
        if best is not None:
            return best
        # Fall back: explicit asset_class key if a caller put one in the dict.
        ac = features.get("asset_class")
        if isinstance(ac, str) and ac.strip():
            return ac.strip().lower()
        return None

    def scorer(features: Mapping[str, float]) -> Mapping[str, float]:
        vector = [[float(features.get(name, 0.0)) for name in feature_names]]
        if scaler is not None:
            try:
                import numpy as np

                arr = scaler.transform(np.asarray(vector, dtype=float))
            except Exception:
                arr = vector
        else:
            arr = vector
        try:
            proba = model.predict_proba(arr)[0]
        except Exception:
            return {"long": 0.0, "short": 0.0}
        result: dict[str, float] = {}
        for cls, p in zip(classes, proba):
            result[cls] = float(p)
        long_p = float(result.get("long", 0.0))
        short_p = float(result.get("short", 0.0))
        # Fall back for numeric/binary labels: treat the last class as "short".
        if "long" not in result or "short" not in result:
            if len(classes) == 2:
                long_p = float(proba[0])
                short_p = float(proba[1])
            elif len(classes) == 1:
                only = classes[0].lower()
                if only == "long":
                    long_p = float(proba[0])
                elif only == "short":
                    short_p = float(proba[0])
        # Per-asset-class calibration (v2). Applied to the winning side and
        # propagated to both sides so direction is preserved.
        if isinstance(calibrators, dict) and calibrators:
            ac = _infer_asset_class_from_features(features)
            cal = calibrators.get(ac) if ac is not None else None
            if cal is not None and hasattr(cal, "predict"):
                try:
                    raw_conf = max(long_p, short_p)
                    if raw_conf > 0:
                        cal_conf = float(cal.predict([raw_conf])[0])
                        scale = cal_conf / raw_conf
                        long_p = long_p * scale
                        short_p = short_p * scale
                except Exception:
                    pass
        return {"long": long_p, "short": short_p}

    return scorer


class SignalEngine:
    """Direction + confidence with abstention. No entry or exit logic."""

    def __init__(
        self,
        scorer: Scorer | None = None,
        min_confidence: float = MIN_CONFIDENCE,
        model_path: str | Path | None = None,
        engine_key: str = "v2",
    ) -> None:
        if not 0.0 < min_confidence <= 1.0:
            raise ValueError("min_confidence must be in (0, 1].")
        self._engine_key = (engine_key or "v2").strip().lower()
        if self._engine_key not in {"v2", "rsi", "ema", "beacon_v3"}:
            raise ValueError(f"Unsupported signal engine key: {engine_key!r}.")
        if scorer is None and self._engine_key == "v2" and model_path is not None:
            scorer = load_signal_scorer(model_path)
        self._scorer = scorer
        self._min_confidence = min_confidence
        self._model_path = None if model_path is None else Path(model_path)

    @property
    def min_confidence(self) -> float:
        return self._min_confidence

    @property
    def model_path(self) -> Path | None:
        return self._model_path

    @property
    def is_loaded(self) -> bool:
        return self._scorer is not None or self._engine_key in {"rsi", "ema", "beacon_v3"}

    def _eval_rsi(self, candles: SignalCandles) -> SignalResult:
        closes = candles.closes
        if len(closes) < MIN_BARS:
            return SignalResult("flat", 0.0, f"Not enough history: need at least {MIN_BARS} bars.")
        # Simple RSI over last 14 bars.
        period = 14
        gains = 0.0
        losses = 0.0
        for i in range(len(closes) - period, len(closes)):
            diff = closes[i] - closes[i - 1]
            if diff > 0:
                gains += diff
            else:
                losses += abs(diff)
        avg_gain = gains / period
        avg_loss = losses / period
        if avg_loss == 0:
            rsi = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi = 100.0 - (100.0 / (1.0 + rs))
        if rsi < 30:
            conf = (30.0 - rsi) / 30.0
            conf = max(self._min_confidence, min(0.95, conf))
            return SignalResult("long", round(conf, 4), f"RSI oversold at {rsi:.2f}.")
        if rsi > 70:
            conf = (rsi - 70.0) / 30.0
            conf = max(self._min_confidence, min(0.95, conf))
            return SignalResult("short", round(conf, 4), f"RSI overbought at {rsi:.2f}.")
        return SignalResult("flat", round(rsi / 100.0, 4), f"RSI neutral at {rsi:.2f}.")

    def _eval_ema(self, candles: SignalCandles) -> SignalResult:
        closes = candles.closes
        if len(closes) < MIN_BARS:
            return SignalResult("flat", 0.0, f"Not enough history: need at least {MIN_BARS} bars.")
        fast = sum(closes[-9:]) / 9.0
        slow = sum(closes[-21:]) / 21.0
        if fast > slow:
            conf = min(0.95, (fast - slow) / slow * 10.0 + self._min_confidence)
            conf = max(self._min_confidence, conf)
            return SignalResult("long", round(conf, 4), "EMA fast above slow.")
        if fast < slow:
            conf = min(0.95, (slow - fast) / slow * 10.0 + self._min_confidence)
            conf = max(self._min_confidence, conf)
            return SignalResult("short", round(conf, 4), "EMA fast below slow.")
        return SignalResult("flat", self._min_confidence, "EMA flat.")

    def _eval_beacon_v3(self, candles: SignalCandles) -> SignalResult:
        # Beacon v3: short-biased RSI rule derived from measured accuracy on
        # EURUSD H1. Overbought (RSI>70) shorts were the accurate subset, so
        # shorts fire at the standard threshold. Longs only fire at extreme
        # oversold (RSI<25) to avoid the coin-flip oversold bucket.
        closes = candles.closes
        if len(closes) < MIN_BARS:
            return SignalResult("flat", 0.0, f"Not enough history: need at least {MIN_BARS} bars.")
        period = 14
        gains = 0.0
        losses = 0.0
        for i in range(len(closes) - period, len(closes)):
            diff = closes[i] - closes[i - 1]
            if diff > 0:
                gains += diff
            else:
                losses += abs(diff)
        avg_gain = gains / period
        avg_loss = losses / period
        if avg_loss == 0:
            rsi = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi = 100.0 - (100.0 / (1.0 + rs))
        if rsi > 70:
            conf = (rsi - 70.0) / 30.0
            conf = max(self._min_confidence, min(0.95, conf))
            return SignalResult("short", round(conf, 4), f"Beacon v3 short: RSI overbought at {rsi:.2f}.")
        if rsi < 25:
            conf = (25.0 - rsi) / 25.0
            conf = max(self._min_confidence, min(0.95, conf))
            return SignalResult("long", round(conf, 4), f"Beacon v3 long: RSI extreme oversold at {rsi:.2f}.")
        return SignalResult("flat", round(rsi / 100.0, 4), f"Beacon v3 neutral at {rsi:.2f}.")

    @classmethod
    def from_model_file(
        cls,
        model_path: str | Path,
        min_confidence: float = MIN_CONFIDENCE,
    ) -> "SignalEngine":
        return cls(model_path=model_path, min_confidence=min_confidence)

    @classmethod
    def from_model_path(cls, model_path: str | Path, min_confidence: float = MIN_CONFIDENCE) -> "SignalEngine":
        return cls(model_path=model_path, min_confidence=min_confidence)

    def evaluate(
        self,
        candles: SignalCandles,
        asset_class: str | None = None,
        symbol: str | None = None,
        **kwargs: Any,
    ) -> SignalResult:
        if asset_class is None:
            asset_class = kwargs.get("asset_class") or kwargs.get("asset") or kwargs.get("ac")
        if symbol is None:
            symbol = kwargs.get("symbol")
        if asset_class is None and symbol is not None:
            asset_class = infer_asset_class(symbol)
        if self._engine_key == "rsi":
            return self._eval_rsi(candles)
        if self._engine_key == "ema":
            return self._eval_ema(candles)
        if self._engine_key == "beacon_v3":
            return self._eval_beacon_v3(candles)
        features = extract_features(candles, asset_class=asset_class, symbol=symbol)
        if features is None:
            return SignalResult("flat", 0.0, f"Not enough history: need at least {MIN_BARS} bars.")
        if self._scorer is None:
            return SignalResult("flat", 0.0, "No signal scorer is loaded.")

        if len(features) == len(EXTENDED_FEATURE_NAMES):
            names = EXTENDED_FEATURE_NAMES
        elif len(features) == len(FEATURE_NAMES):
            names = FEATURE_NAMES
        else:
            names = FEATURE_NAMES if len(features) <= len(FEATURE_NAMES) else EXTENDED_FEATURE_NAMES
        probabilities = self._scorer(dict(zip(names, features)))
        long_p = float(probabilities.get("long", 0.0))
        short_p = float(probabilities.get("short", 0.0))
        direction = "long" if long_p >= short_p else "short"
        confidence = max(long_p, short_p)

        if confidence < self._min_confidence:
            return SignalResult(
                "flat",
                round(confidence, 4),
                f"Abstain: best confidence {confidence:.2f} is below {self._min_confidence:.2f}.",
            )
        return SignalResult(direction, round(confidence, 4), f"{direction} at confidence {confidence:.2f}.")
