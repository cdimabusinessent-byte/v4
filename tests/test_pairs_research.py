from __future__ import annotations

import math

import numpy as np

from tools.pairs_research import (
    adf_t_stat,
    align,
    cost_payback_bars,
    half_life,
    verdict,
)


def test_align_keeps_only_common_timestamps_in_order() -> None:
    left = {1: 1.0, 2: 2.0, 3: 3.0}
    right = {2: 20.0, 3: 30.0, 4: 40.0}

    stamps, left_values, right_values = align(left, right)

    assert stamps.tolist() == [2, 3]
    assert left_values.tolist() == [2.0, 3.0]
    assert right_values.tolist() == [20.0, 30.0]


def test_half_life_recovers_a_known_ar1_speed() -> None:
    rng = np.random.default_rng(7)
    n = 5000
    rho = 0.5
    spread = np.zeros(n)
    for index in range(1, n):
        spread[index] = rho * spread[index - 1] + rng.normal(0.0, 0.1)

    estimated = half_life(spread)
    expected = -math.log(2.0) / (rho - 1.0)

    assert abs(estimated - expected) < 0.2


def test_adf_rejects_a_random_walk_and_accepts_mean_reversion() -> None:
    rng = np.random.default_rng(11)
    n = 1000
    random_walk = np.cumsum(rng.normal(0.0, 1.0, n))
    mean_reverting = np.zeros(n)
    for index in range(1, n):
        mean_reverting[index] = 0.4 * mean_reverting[index - 1] + rng.normal(0.0, 1.0)

    assert adf_t_stat(random_walk) > -2.86
    assert adf_t_stat(mean_reverting) < -2.86


def test_cost_payback_and_verdict_rules() -> None:
    assert cost_payback_bars(4.0, 16.0) == 4.0
    assert cost_payback_bars(0.0, 16.0) == float("inf")

    assert verdict(False, 10.0, 4.0) == "reject: not cointegrated at 5%"
    assert verdict(True, float("inf"), 4.0) == "reject: no mean reversion"
    assert verdict(True, 2.0, 4.0) == "reject: half-life shorter than cost payback"
    assert verdict(True, 10.0, 4.0).startswith("keep")
