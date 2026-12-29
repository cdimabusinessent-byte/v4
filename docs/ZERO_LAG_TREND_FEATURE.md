# Zero Lag Trend Signals (MTF): backtest and feature work

Status: **partly built (reconciled 2026-12-29).** Steps 1–2 are built in
`app/domain/strategy/feature_engineering.py` (`zlema_trend`, `zlema_dist_atr`,
46 base features, 52 extended features) with tests in
`tests/test_signal_engine.py`. Steps 3–7 (retrain, walk-forward compare,
second-pair check) are blocked: this workspace has no training script and no
`artifacts/` directory, so no `signal_model.pkl` exists here. The backtest
verdict below is unchanged: do not use the arrow or MTF table as a live gate.

## Source
AlgoAlpha "Zero Lag Trend Signals (MTF)" Pine Script v5, and a modified copy
that starts with `var trend = -1` instead of `0`. Both use the same default
inputs: length 70, band multiplier 1.2, timeframes 5m, 15m, 1h, 4h, 1D.

Rules copied into the backtest:
- Zero-lag EMA (basis): `ema(close + (close - close[lag]), 70)`, `lag = 34`.
- Band: `highest(atr(70), 210) * 1.2`.
- Trend state: `1` on a close crossover of `basis + band`, `-1` on a close
  crossunder of `basis - band`.
- Long entry arrow: close crosses above basis while trend is `1` on this bar
  and the last bar.
- Short entry arrow: close crosses below basis while trend is `-1` on this
  bar and the last bar.
- Multi-timeframe trend: the same state on 5m, 15m, 1h, 4h and 1D, read from
  closed bars only (same as `lookahead_off`).

## Backtest method
- Harness: `scratchpad/zero_lag_backtest.py` (pure Python, no model file).
  Run with `python3 scratchpad/zero_lag_backtest.py` (initial trend 0) or
  `python3 scratchpad/zero_lag_backtest.py -1` (modified script).
- Data: recorded MT5 bars in `data/recorded/`. EURUSDz H1 21,000 bars,
  GBPUSDz H1 10,000 bars. Evaluation starts at bar 280 (band warmup).
- Label: the same label as `SIGNAL_ENGINE_PLAN.md`. Forward move over 5 bars
  in ATR(14) units. Long is correct at +0.5 ATR or more. Short is correct at
  -0.5 ATR or less. Entry is at the close of the arrow bar.
- Windows: four equal parts of the evaluated range.

## Results
### EURUSDz H1 (20,720 bars evaluated)
| Rule | Signals | Correct | Base rate | Mean 5-bar move |
|---|---|---|---|---|
| Long arrow | 321 (11/mo) | 38.6% | 33.6% | +0.035 ATR |
| Short arrow | 444 (16/mo) | 39.2% | 33.9% | -0.250 ATR |
| All bull-trend bars | 9,666 | 33.6% | 33.6% | +0.009 ATR |
| All bear-trend bars | 11,054 | 33.7% | 33.9% | -0.041 ATR |

Windows, long / short: 41.8 / 34.7, 37.3 / 46.2, 46.2 / 38.8, 30.3 / 36.5.

### GBPUSDz H1 (9,720 bars evaluated)
| Rule | Signals | Correct | Base rate | Mean 5-bar move |
|---|---|---|---|---|
| Long arrow | 177 | 32.8% | 32.7% | +0.027 ATR |
| Short arrow | 190 | 40.0% | 34.0% | -0.228 ATR |

Windows, long / short: 28.9 / 43.2, 39.5 / 34.6, 45.9 / 47.6, 21.2 / 36.5.

### Multi-timeframe table (EURUSDz H1, 1h + 4h + 1D closed bars)
| Filter | Long | Short |
|---|---|---|
| Unfiltered arrows | 38.6% (n=321) | 39.2% (n=444) |
| 2 of 3 timeframes agree | 39.0% (n=182) | 41.7% (n=252) |
| 3 of 3 agree, 0 oppose | 33.3% (n=45) | 35.5% (n=110) |

All 5 timeframes (5m to 1D) overlap covers only 829 H1 bars and 40 arrows.
That sample is too small to judge.

### Modified script (`trend = -1`)
Results are identical to the original. The starting state differs on only 16
bars (EURUSDz) and 17 bars (GBPUSDz), all before the first band cross and
before the bar-280 evaluation start. Entry arrows have 0 differences.

### Fit with Beacon's RSI module
Every RSI<25 long bar and RSI>75 short bar came against the trend state (0
matches on both pairs). The trend state is a continuation filter, and the
Beacon RSI module is a reversal rule, so the trend state cannot gate it.

## Verdict
- Short arrow: small but real lift. +5.3 points over base on EURUSDz, +6.0 on
  GBPUSDz. Mean move is about 4 to 6 times the 6-point spread. Still under
  Beacon's 50% precision target and not stable in every window (lowest 34.6%).
- Long arrow: weak and not stable. The last window is 30.3% on EURUSDz and
  21.2% on GBPUSDz.
- Trend state on all bars: no lift over base.
- MTF agreement: no measured lift. 3 of 3 agreement is worse than no filter.

Do not use this script as a rule or a gate in the signal engine. Do not add
it as a live filter.

## Status (2026-12-29)
Steps 1 and 2 are done. `app/domain/strategy/feature_engineering.py` now has
`zlema_trend` and `zlema_dist_atr` (via `_zlema_trend_series`). Both stay
neutral (0 and 0.0) until 280 bars are in the history and use closed bars
only. `FEATURE_NAMES` grew from 44 to 46. Tests: the two zlema tests in
`tests/test_signal_engine.py`. Steps 3 to 7 (retrain, walk-forward compare,
second-pair check) are not done: the workspace has no training script or
model file, so the current model stays the baseline.

## Recommended feature work (in order)
1. Add two causal features to `app/domain/strategy/feature_engineering.py`:
   - `zlema_trend`: trend state (-1, 0, 1) from the script rules.
   - `zlema_dist_atr`: (close - zero-lag basis) / ATR(14).
   - Optional: `short_arrow` flag, only if the model shows gain from it.
   Build them with `MIN_BARS = 210` in mind. The band needs 280 bars of
   history (`length * 3 + length`), so return a neutral value (0) until the
   warmup is complete. Use closed bars only.
2. Add the feature names to `FEATURE_NAMES`. Do not use future bars.
3. Retrain the model with the project train flow, then run:
   - `tests/test_signal_parity.py`
   - `tests/test_closed_bar_signals.py`
   - the walk-forward harness with 4 windows (5-bar horizon, 0.5 ATR).
4. Keep the current model as the baseline. Accept a feature only if it raises
   walk-forward accuracy above 39.5% (2,918 signals) on EURUSDz H1 and does
   not lower precision on GBPUSDz H1 below the base rate.
5. Test the `zlema_dist_atr` feature alone first (one feature at a time).
   The script author picked 70 and 1.2 by eye. Do not tune them on this data
   before an out-of-sample check.
6. If a short-side feature helps, check it on a second pair (GBPUSDz) and on
   15m data before any live use. Keep any new gate shadow-only at first
   (Phase 1 veto and Phase 3 flip-exit stay shadow-only).
7. Do not add the MTF table as a gate. Test it only as a feature.

## Re-run the backtest
```
python3 scratchpad/zero_lag_backtest.py
python3 scratchpad/zero_lag_backtest.py -1
```
The script is not committed yet. Add it to git when the feature work starts,
or keep the numbers above as the record.
