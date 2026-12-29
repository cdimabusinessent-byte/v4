"""Shared feature extraction for the signal engine and training.

This module is the single source of truth for the validated feature vector.
Both ``signal_engine.extract_features`` / ``features_for_bar`` and the
training scripts (``scratchpad/learned_model_v3.py``) build features through
``compute_feature_matrix`` / ``features_for_bar``, so the two cannot drift
apart.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

MIN_BARS = 210

# Zero-lag trend feature settings (same as the AlgoAlpha script defaults).
ZLEMA_LENGTH = 70
ZLEMA_MULT = 1.2
# The band needs the full ATR(length) window over length * 3 bars, so the
# trend and distance stay neutral until this many bars are in the history.
ZLEMA_WARMUP = ZLEMA_LENGTH * 4

FEATURE_NAMES: tuple[str, ...] = (
    "dist_ema20", "ema5-ema20", "ema20-ema50", "ema20_slope5", "ema200_dist",
    "macd_hist", "hist_change", "rsi", "rsi_change3", "vol_ratio", "vol_change5",
    "ret1", "ret3", "ret5", "body", "upper_wick", "lower_wick", "dist_vwap", "trend_str",
    "htf4h_slope", "htf1d_slope", "efficiency10", "swing_hh10", "price_pct20", "bb_width20",
    "rsi_div", "consec_dir", "hour_sin", "hour_cos", "vol_ratio20", "ret_sign_consistency5",
    "hour_num", "hour_sin2", "hour_cos2", "dow",
    "atr_pct100", "rv20", "range_pos50", "atr_over_atr20", "ema200_slope5",
    "hour_sin3", "hour_cos3", "hour_sin4", "hour_cos4",
    "zlema_trend", "zlema_dist_atr",
)


# ---------------------------------------------------------------------------
# Vectorized (causal, O(N)) batch computation shared by training + inference.
# ---------------------------------------------------------------------------


def _ema_full(values, period: int) -> list[float]:
    n = len(values)
    out = [0.0] * n
    if n == 0:
        return out
    out[0] = float(values[0])
    alpha = 2.0 / (period + 1)
    for i in range(1, n):
        out[i] = float(values[i]) * alpha + out[i - 1] * (1 - alpha)
    return out


def _atr_full(highs, lows, closes, period: int) -> list[float]:
    n = len(closes)
    trs = [0.0] * n
    if n == 0:
        return trs
    trs[0] = float(highs[0]) - float(lows[0])
    for i in range(1, n):
        trs[i] = max(
            float(highs[i]) - float(lows[i]),
            abs(float(highs[i]) - float(closes[i - 1])),
            abs(float(lows[i]) - float(closes[i - 1])),
        )
    out = [0.0] * n
    if n >= period:
        out[period - 1] = sum(trs[:period]) / period
        for i in range(period, n):
            out[i] = (out[i - 1] * (period - 1) + trs[i]) / period
    return out


def _rsi_full(closes, period: int = 14) -> list[float]:
    n = len(closes)
    out = [50.0] * n
    if n <= period:
        return out
    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        diff = float(closes[i]) - float(closes[i - 1])
        gains[i] = diff if diff > 0 else 0.0
        losses[i] = -diff if diff < 0 else 0.0
    avg_gain = sum(gains[1 : period + 1]) / period
    avg_loss = sum(losses[1 : period + 1]) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def _ema_sma_seeded(values, period: int) -> list[float]:
    """EMA that seeds from the SMA of the first ``period`` values (Pine style)."""
    n = len(values)
    out = [0.0] * n
    if n == 0:
        return out
    seed = min(period, n)
    out[seed - 1] = sum(float(v) for v in values[:seed]) / seed
    alpha = 2.0 / (period + 1)
    for i in range(seed, n):
        out[i] = float(values[i]) * alpha + out[i - 1] * (1 - alpha)
    for i in range(seed - 1):
        out[i] = out[seed - 1]
    return out


def _zlema_trend_series(closes, highs, lows, atr14, length: int = ZLEMA_LENGTH, mult: float = ZLEMA_MULT):
    """Causal zero-lag trend state and distance, one value per bar.

    Rules copied from the AlgoAlpha script:
    - zero-lag EMA: EMA(close + (close - close[lag]), length), lag = (length - 1) // 2
    - band: highest(ATR(length), length * 3) * mult
    - trend: 1 on a close cross above basis + band, -1 on a close cross below
      basis - band, else keeps the last state (0 before the first cross).

    Returns ``(trend, dist_atr)``. Both stay neutral (0 and 0.0) until
    ``ZLEMA_WARMUP`` bars of history exist. Only bars at or before ``i`` are
    read, so the value for bar ``i`` is the same in a full series and in a
    live prefix.
    """
    n = len(closes)
    trend = [0] * n
    dist = [0.0] * n
    if n == 0:
        return trend, dist
    C = [float(x) for x in closes]
    lag = (length - 1) // 2
    de_lagged = [C[i] + (C[i] - C[i - lag] if i >= lag else 0.0) for i in range(n)]
    basis = _ema_sma_seeded(de_lagged, length)
    atr_long = _atr_full(highs, lows, C, length)
    volatility = [0.0] * n
    window = length * 3
    for i in range(n):
        if i < length - 1:
            continue
        lo = max(0, i - window + 1)
        volatility[i] = max(atr_long[lo : i + 1]) * mult
    state = 0
    start = ZLEMA_WARMUP
    for i in range(start, n):
        upper = basis[i] + volatility[i]
        lower = basis[i] - volatility[i]
        prev_upper = basis[i - 1] + volatility[i - 1]
        prev_lower = basis[i - 1] - volatility[i - 1]
        if C[i - 1] <= prev_upper and C[i] > upper:
            state = 1
        if C[i - 1] >= prev_lower and C[i] < lower:
            state = -1
        trend[i] = state
        a = atr14[i] if atr14[i] > 0 else 1e-9
        dist[i] = (C[i] - basis[i]) / a
    return trend, dist


def _htf_slope_series(times, closes, atr, bars_per_bucket: int) -> list[float]:
    """Causal higher-timeframe EMA slope for every bar.

    The current bucket uses the current bar close only. It never uses a later
    close from the same bucket, so full-series features match the live prefix
    features that SignalEngine sees.
    """
    n = len(closes)
    out = [0.0] * n
    if n == 0:
        return out
    bucket_sec = 3600 * bars_per_bucket
    alpha = 2.0 / (10 + 1)
    # EMA value at the end of each completed bucket, indexed by bucket number.
    completed_ema: list[float] = []
    current_bucket: int | None = None
    current_close = 0.0
    ema_completed = 0.0
    for i in range(n):
        b = int(float(times[i]) // bucket_sec)
        if current_bucket is None:
            current_bucket = b
            current_close = float(closes[i])
            m = 0
            ema_m = current_close
        elif b != current_bucket:
            if not completed_ema:
                ema_completed = current_close
            else:
                ema_completed = current_close * alpha + ema_completed * (1 - alpha)
            completed_ema.append(ema_completed)
            current_bucket = b
            current_close = float(closes[i])
            m = len(completed_ema)
            ema_m = current_close * alpha + ema_completed * (1 - alpha)
        else:
            current_close = float(closes[i])
            m = len(completed_ema)
            ema_m = current_close if m == 0 else current_close * alpha + ema_completed * (1 - alpha)
        a = atr[i] if atr[i] > 0 else 1e-9
        if m + 1 >= 14:
            out[i] = (ema_m - completed_ema[m - 3]) / (a + 1e-9)
    return out


def compute_feature_matrix(
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    volumes: Sequence[float],
    times: Sequence[float],
) -> list:
    """Return one feature vector per bar (``None`` for bars before MIN_BARS)."""
    n = len(closes)
    O = [float(x) for x in opens]
    H = [float(x) for x in highs]
    L = [float(x) for x in lows]
    C = [float(x) for x in closes]
    V = [float(x) for x in volumes]
    T = [float(x) for x in times]

    ema5 = _ema_full(C, 5)
    ema20 = _ema_full(C, 20)
    ema50 = _ema_full(C, 50)
    ema200 = _ema_full(C, 200)
    macd_line = [a - b for a, b in zip(_ema_full(C, 12), _ema_full(C, 26))]
    signal_line = _ema_full(macd_line, 9)
    macd_hist = [a - b for a, b in zip(macd_line, signal_line)]
    rsi = _rsi_full(C, 14)
    atr14 = _atr_full(H, L, C, 14)
    atr20 = _atr_full(H, L, C, 20)
    vwap = [0.0] * n
    for i in range(n):
        s = max(0, i - 19)
        cnt = i - s + 1
        vwap[i] = sum((H[k] + L[k] + C[k]) / 3.0 for k in range(s, i + 1)) / cnt
    htf4h = _htf_slope_series(T, C, atr14, 4)
    htf1d = _htf_slope_series(T, C, atr14, 24)
    zlema_trend, zlema_dist = _zlema_trend_series(C, H, L, atr14)

    out = [None] * n
    for i in range(n):
        if i < MIN_BARS - 1:
            continue
        a = atr14[i] if atr14[i] > 0 else 1e-9
        price = C[i]
        # Skip bars with negligible volatility: normalized features would blow up
        # and the symbol is not tradeable on H1 anyway.
        if price == 0 or a < abs(price) * 1e-6:
            out[i] = None
            continue
        r5 = C[i] - C[i - 5] if i >= 5 else 0.0
        signs = [1 if C[j] > C[j - 1] else (-1 if C[j] < C[j - 1] else 0) for j in range(i - 4, i + 1)]
        consistency = abs(sum(signs)) / len(signs) if signs else 0.0
        hour = int(T[i] % 86400) // 3600
        dow = int(T[i] // 86400) % 7

        lo100 = max(0, i - 99)
        atr_win = atr14[lo100 : i + 1]
        atr_pct = sum(1 for x in atr_win if x <= atr14[i]) / len(atr_win)

        rets = [(C[k] - C[k - 1]) / C[k - 1] for k in range(i - 19, i + 1)]
        ret_mean = sum(rets) / len(rets)
        rv = (sum((x - ret_mean) ** 2 for x in rets) / len(rets)) ** 0.5 / (a / price + 1e-9)

        lo50 = max(0, i - 49)
        hi50v = max(H[lo50 : i + 1])
        lo50v = min(L[lo50 : i + 1])
        rpos = (price - lo50v) / (hi50v - lo50v) if hi50v > lo50v else 0.5

        swing_hh = sum(1 for j in range(i - 9, i + 1) if H[j] > H[j - 1]) / 10.0

        net = abs(C[i] - C[i - 10])
        path = sum(abs(C[k] - C[k - 1]) for k in range(i - 9, i + 1))
        er = net / path if path > 0 else 0.0

        window = C[i - 19 : i + 1]
        m_bb = sum(window) / len(window)
        var_bb = sum((x - m_bb) ** 2 for x in window) / len(window)
        bbw = math.sqrt(var_bb) / (m_bb + 1e-9)

        consec = sum(1 for j in range(i - 4, i + 1) if C[j] > C[j - 1]) - 2

        rsi_div = 1.0 if (rsi[i] < rsi[i - 1] and price > C[i - 1]) or (rsi[i] > rsi[i - 1] and price < C[i - 1]) else 0.0

        features = [
            (price - ema20[i]) / a,            # dist_ema20
            (ema5[i] - ema20[i]) / a,        # ema5-ema20
            (ema20[i] - ema50[i]) / a,       # ema20-ema50
            (ema20[i] - ema20[i - 5]) / a if i >= 5 else 0.0,  # ema20_slope5
            (price - ema200[i]) / a,           # ema200_dist
            macd_hist[i],                      # macd_hist
            macd_hist[i] - macd_hist[i - 1] if i >= 1 else 0.0,  # hist_change
            rsi[i],                            # rsi
            rsi[i] - rsi[i - 3] if i >= 3 else 0.0,  # rsi_change3
            a / price,                         # vol_ratio
            (atr14[i] - atr14[i - 5]) / a if i >= 5 else 0.0,  # vol_change5
            (price - C[i - 1]) / a,            # ret1
            (price - C[i - 3]) / a if i >= 3 else 0.0,  # ret3
            r5 / a,                            # ret5
            (price - O[i]) / a,                # body
            (H[i] - max(O[i], price)) / a,    # upper_wick
            (min(O[i], price) - L[i]) / a,     # lower_wick
            (price - vwap[i]) / a,             # dist_vwap
            abs(ema5[i] - ema20[i]) / a,      # trend_str
            htf4h[i],                          # htf4h_slope
            htf1d[i],                          # htf1d_slope
            er,                                # efficiency10
            swing_hh,                          # swing_hh10
            rpos,                              # price_pct20
            bbw,                               # bb_width20
            rsi_div,                           # rsi_div
            consec,                            # consec_dir
            math.sin(2 * math.pi * hour / 24),  # hour_sin
            math.cos(2 * math.pi * hour / 24),  # hour_cos
            V[i] / (sum(V[i - 19 : i + 1]) / 20.0 + 1e-9),  # vol_ratio20
            consistency,                       # ret_sign_consistency5
            float(hour),                       # hour_num
            math.sin(4 * math.pi * hour / 24),  # hour_sin2
            math.cos(4 * math.pi * hour / 24),  # hour_cos2
            float(dow),                        # dow
            atr_pct,                           # atr_pct100
            rv,                                # rv20
            rpos,                              # range_pos50
            atr14[i] / (atr20[i] + 1e-9),     # atr_over_atr20
            (ema200[i] - ema200[i - 5]) / a if i >= 5 else 0.0,  # ema200_slope5
            math.sin(6 * math.pi * hour / 24),  # hour_sin3
            math.cos(6 * math.pi * hour / 24),  # hour_cos3
            math.sin(8 * math.pi * hour / 24),  # hour_sin4
            math.cos(8 * math.pi * hour / 24),  # hour_cos4
            float(zlema_trend[i]),             # zlema_trend
            zlema_dist[i],                     # zlema_dist_atr
        ]
        if len(features) != len(FEATURE_NAMES):
            raise ValueError(f"Feature vector has {len(features)} values, expected {len(FEATURE_NAMES)}.")
        out[i] = features
    return out


def features_for_bar(
    i: int,
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    volumes: Sequence[float],
    times: Sequence[float],
    asset_class: str | None = None,
    symbol: str | None = None,
    **kwargs: Any,
) -> list[float] | None:
    """Build the feature vector for bar index ``i``. Returns None when too early."""

    # Optional asset-class one-hot flags. Appended only when an asset class is
    # supplied, so the base 44-feature vector (and old models) stay intact.
    if asset_class is None and "asset" in kwargs:
        asset_class = kwargs.get("asset")
    if asset_class is None and "ac" in kwargs:
        asset_class = kwargs.get("ac")
    if symbol is None:
        symbol = kwargs.get("symbol")
    if asset_class is None and symbol is not None:
        asset_class = infer_asset_class(symbol)

    matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    if i < 0 or i >= len(closes):
        return None
    base = matrix[i]
    if base is None:
        return None
    if asset_class is None:
        return list(base)
    ac = str(asset_class).strip().lower()
    one_hot = [1.0 if c == ac else 0.0 for c in ASSET_CLASSES]
    return list(base) + one_hot


# ---------------------------------------------------------------------------
# Asset classes and inference (used by the multi-asset v2 signal model).
# ---------------------------------------------------------------------------

ASSET_CLASSES: tuple[str, ...] = ("crypto", "energy", "fx", "indices", "metals", "stocks")

ASSET_CLASS_FEATURE_NAMES: tuple[str, ...] = tuple(f"ac_{c}" for c in ASSET_CLASSES)

EXTENDED_FEATURE_NAMES: tuple[str, ...] = FEATURE_NAMES + ASSET_CLASS_FEATURE_NAMES

# Feature set before the zero-lag features were added (44 base / 50 extended).
# Old model files without saved feature names use this older input order.
LEGACY_FEATURE_NAMES: tuple[str, ...] = tuple(
    name for name in FEATURE_NAMES if name not in ("zlema_trend", "zlema_dist_atr")
)
LEGACY_EXTENDED_FEATURE_NAMES: tuple[str, ...] = LEGACY_FEATURE_NAMES + ASSET_CLASS_FEATURE_NAMES

# Backward-friendly aliases.
ALL_FEATURE_NAMES = EXTENDED_FEATURE_NAMES
FEATURE_NAMES_EXTENDED = EXTENDED_FEATURE_NAMES
FEATURE_NAMES_ALL = EXTENDED_FEATURE_NAMES
EXTENDED_NAMES = EXTENDED_FEATURE_NAMES


def _name_based_asset_class(name: str) -> str:
    s = (name or "").upper()
    path_l = ""
    # path is only available when an MT5 symbol_info is passed; handled by caller.
    low = s.lower()
    # Metals
    if s.startswith(("XAU", "XAG", "XPT", "XPD")) or "GOLD" in s or "SILVER" in s or "PLATINUM" in s or "PALLADIUM" in s:
        return "metals"
    # Energy
    if "OIL" in s or "BRENT" in s or "WTI" in s or "NGAS" in s or "NATGAS" in s or "GAS" in s and "NAT" in s:
        return "energy"
    # Indices
    index_tokens = ("US30", "US500", "NAS100", "GER40", "UK100", "JP225", "AUS200", "HK50", "FRA40", "SPA35", "EU50", "CHINA50", "VIX", "DAX", "DOW", "SPX", "NDX", "RUSSELL", "FTSE", "NIKKEI")
    if any(tok in s for tok in index_tokens):
        return "indices"
    # Crypto
    if "USDT" in s or "USDC" in s or "BUSD" in s or "USDP" in s:
        return "crypto"
    if s.endswith(("BTC", "ETH")) and len(s) <= 12:
        return "crypto"
    crypto_bases = {
        "BTC", "ETH", "ADA", "XRP", "SOL", "DOGE", "LTC", "DOT", "LINK", "AVAX",
        "MATIC", "SHIB", "UNI", "AAVE", "ATOM", "XLM", "ALGO", "NEAR", "FTM",
        "SAND", "MANA", "AXS", "GALA", "APE", "CRV", "MKR", "COMP", "SNX",
        "YFI", "SUSHI", "1INCH", "BAT", "ZEC", "DASH", "XMR", "ETC", "BCH",
        "EOS", "TRX", "XTZ", "ICP", "FIL", "THETA", "VET", "HBAR", "EGLD",
        "FLOW", "MINA", "KLAY", "WAVES", "NEO", "QTUM", "ONT", "ZIL", "IOST",
        "CELO", "KSM", "KAVA", "BAND", "RLC", "OCEAN", "NMR", "STORJ", "SKL",
        "GRT", "LPT", "ENS", "IMX", "OP", "ARB", "SUI", "APT", "SEI", "TIA",
        "INJ", "RUNE", "CAKE", "DYDX", "GMX", "LDO", "RPL", "FXS", "CVX",
        "BAL", "BNB", "CAKE",
    }
    # strip trailing quote currency / z suffix for base detection
    base = s
    for suf in ("USDZ", "USD", "USDT", "USDC", "EUR", "GBP", "JPY", "Z"):
        if base.endswith(suf) and len(base) > len(suf):
            base = base[: -len(suf)]
            break
    if base in crypto_bases:
        return "crypto"
    # Crypto base as a prefix (e.g. BTCXAGz -> BTC).
    if any(s.startswith(cb) for cb in crypto_bases):
        return "crypto"
    # Stocks heuristic: uppercase letters only, no FX pair pattern
    if len(s) <= 6 and s.isalpha() and not any(ch.isdigit() for ch in s):
        # Could be stock ticker; but many FX too. Default fx unless known.
        pass
    return "fx"


def infer_asset_class(symbol=None, mt5_info=None, info=None, path=None, **kwargs):
    """Infer an asset class string from a symbol name (and optional MT5 info)."""
    obj = mt5_info if mt5_info is not None else info
    if obj is not None:
        p = (getattr(obj, "path", None) if not isinstance(obj, dict) else obj.get("path")) or ""
        p = str(p).lower()
        nm = (getattr(obj, "name", None) if not isinstance(obj, dict) else obj.get("name")) or symbol
        nm = str(nm or "").upper()
        if "crypto" in p:
            return "crypto"
        if "metal" in p:
            return "metals"
        if "index" in p or "indices" in p:
            return "indices"
        if "stock" in p or "share" in p:
            return "stocks"
        if "energy" in p or "oil" in p:
            return "energy"
        # fall through to name-based
        symbol = nm
    if path is not None:
        pl = str(path).lower()
        if "crypto" in pl:
            return "crypto"
        if "metal" in pl:
            return "metals"
        if "index" in pl or "indices" in pl:
            return "indices"
        if "stock" in pl or "share" in pl:
            return "stocks"
        if "energy" in pl or "oil" in pl:
            return "energy"
    if symbol is None and kwargs:
        symbol = kwargs.get("symbol") or kwargs.get("name")
    if symbol is None:
        return "fx"
    # name overrides for metals/indices/energy even without path
    s = str(symbol).upper()
    if s in ("XAUUSDZ", "XAGUSDZ", "XPTUSDZ", "XPDUSDZ", "XAUUSD", "XAGUSD"):
        return "metals"
    return _name_based_asset_class(s)


# Aliases for callers/tests that use different names.
asset_class_from_symbol = infer_asset_class
asset_class_for_symbol = infer_asset_class
classify_asset = infer_asset_class
get_asset_class = infer_asset_class


def asset_class_one_hot(asset_class) -> list[float]:
    ac = str(asset_class).strip().lower() if asset_class is not None else None
    return [1.0 if c == ac else 0.0 for c in ASSET_CLASSES]
