"""Research-only pairs study for two synchronized recorded series.

This is not an engine module: the engine evaluates one series at a time.
The study records two instruments, builds a spread, and reports the hedge
ratio, half-life, cointegration test, spread z-score and a cost payback
estimate. A pair is rejected when it is not cointegrated or when its
half-life is shorter than the cost payback, as required by the setup
review.

Run from the repository root:

    python tools/pairs_research.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LEFT_PATH = ROOT / "data" / "recorded" / "eurusdz_1h.json"
RIGHT_PATH = ROOT / "data" / "recorded" / "gbpusdz_1h.json"
LEFT_NAME = "EURUSDz"
RIGHT_NAME = "GBPUSDz"
COST_BP_PER_LEG = 8.0  # spread + slippage for one round trip on one instrument
LEGS = 2
ROLLING = 100
ADF_LAGS = 1


def load_series(path: Path) -> dict[int, float]:
    payload = json.loads(path.read_text())
    rows = payload["bars"]
    return {int(row[0]): float(row[4]) for row in rows}


def align(left: dict[int, float], right: dict[int, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    common = sorted(set(left) & set(right))
    left_values = np.array([left[stamp] for stamp in common], dtype=float)
    right_values = np.array([right[stamp] for stamp in common], dtype=float)
    stamps = np.array(common, dtype=int)
    return stamps, left_values, right_values


def ols(y: np.ndarray, x: np.ndarray) -> tuple[float, float, np.ndarray]:
    design = np.column_stack([np.ones(len(x)), x])
    beta = np.linalg.lstsq(design, y, rcond=None)[0]
    residual = y - design @ beta
    return float(beta[0]), float(beta[1]), residual


def half_life(spread: np.ndarray) -> float:
    lagged = spread[:-1]
    delta = np.diff(spread)
    design = np.column_stack([np.ones(len(lagged)), lagged])
    beta = np.linalg.lstsq(design, delta, rcond=None)[0]
    lam = float(beta[1])
    if lam >= 0:
        return float("inf")
    return float(-math.log(2.0) / lam)


def cost_payback_bars(mean_abs_change_bp: float, cost_bp: float = COST_BP_PER_LEG * LEGS) -> float:
    if mean_abs_change_bp <= 0:
        return float("inf")
    return float(cost_bp / mean_abs_change_bp)


def verdict(cointegrated: bool, half_life_value: float, payback_bars: float) -> str:
    if not cointegrated:
        return "reject: not cointegrated at 5%"
    if not math.isfinite(half_life_value):
        return "reject: no mean reversion"
    if half_life_value < payback_bars:
        return "reject: half-life shorter than cost payback"
    return "keep for further study: cointegrated and cost payback is shorter than half-life"


def adf_t_stat(series: np.ndarray, lags: int = ADF_LAGS) -> float:
    n = len(series)
    targets = []
    rows = []
    for index in range(lags + 1, n):
        row = [1.0, series[index - 1]]
        for lag in range(1, lags + 1):
            row.append(series[index - lag] - series[index - lag - 1])
        rows.append(row)
        targets.append(series[index] - series[index - 1])
    design = np.array(rows, dtype=float)
    target = np.array(targets, dtype=float)
    beta = np.linalg.lstsq(design, target, rcond=None)[0]
    residual = target - design @ beta
    sigma = float(np.sqrt(np.sum(residual**2) / (len(target) - design.shape[1])))
    covariance = sigma**2 * np.linalg.inv(design.T @ design)
    standard_error = float(np.sqrt(covariance[1, 1]))
    return float(beta[1] / standard_error)


def main() -> None:
    stamps, left, right = align(load_series(LEFT_PATH), load_series(RIGHT_PATH))
    if len(stamps) < 200:
        raise ValueError(f"only {len(stamps)} common bars; need at least 200")
    log_left = np.log(left)
    log_right = np.log(right)

    alpha, hedge, residual = ols(log_left, log_right)
    spread = residual
    hl = half_life(spread)

    window = spread[-ROLLING:]
    current_z = float((spread[-1] - np.mean(window)) / np.std(window, ddof=1))

    t_stat = adf_t_stat(spread, ADF_LAGS)
    critical_5 = -2.86
    cointegrated = t_stat < critical_5

    mean_abs_change_bp = float(np.mean(np.abs(np.diff(spread))) * 10000.0)
    cost_bp = COST_BP_PER_LEG * LEGS

    print("# Pairs research")
    print()
    print(f"Pair: {LEFT_NAME} (left) vs {RIGHT_NAME} (right)")
    print(f"Common H1 bars: {len(stamps)} ({stamps[0]} .. {stamps[-1]})")
    print(f"Hedge ratio (log {LEFT_NAME} on log {RIGHT_NAME}): {hedge:.6f}")
    print(f"Intercept: {alpha:.6f}")
    print(f"Spread std: {np.std(spread, ddof=1):.6f}")
    print(f"Half-life: {hl:.2f} bars" if math.isfinite(hl) else "Half-life: infinite")
    print(f"ADF t-statistic (lag {ADF_LAGS}): {t_stat:.3f} (5% critical {critical_5:.2f})")
    print(f"Cointegrated at 5%: {'yes' if cointegrated else 'no'}")
    print(f"Rolling {ROLLING}-bar z-score: {current_z:+.3f}")
    print(f"Mean absolute spread change: {mean_abs_change_bp:.3f} bp per bar")
    print(f"Cost per round trip: {cost_bp:.1f} bp ({LEGS} legs x {COST_BP_PER_LEG:.1f} bp)")
    payback = cost_payback_bars(mean_abs_change_bp, cost_bp)
    print(f"Cost payback: {payback:.2f} bars")
    print()
    result = verdict(cointegrated, hl, payback)
    print(f"Verdict: {result}")


if __name__ == "__main__":
    main()
