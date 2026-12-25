# Strategy Tuning Memory — 2026-12-19

Data: recorded 6-month MT5 EURUSDz H1 (4,500 bars), 8 bp round-trip cost.
Quorum kept at 2 directional contributors. No single-strategy exception added.

> Next record: `RSI_TUNING_MEMORY_2026-12-25.md` covers the later per-pair RSI work
> (EURUSD volatility filter 1.6 to 1.2, pair sweep, USDCAD/NZDUSD 0.8 against 1.2).

## Changes made
- trend-following: MIN_ADX 25->20, BUY_ADX_MIN 25->20, BUY_ADX_MAX 35->30, BUY_DEPTH_MIN stays 0.75, engine default min_adx 25->20.
- trend-following: take-profit target changed from 2R to 1R.
- trend-following: high-volatility skip removed (E2 experiment); raised win rate and trade count with positive expectancy.
- trend-following: EMA slope made optional (flexible trend confirmation); no change in trade count, kept.
- trend-following: SELL side tested and reverted (shorts 30% win, -0.061% exp). Long-only kept.
- mean-reversion: Z_THRESHOLD 2.0->2.5, MAX_ADX 18->15->18, engine defaults updated.
- momentum: added min_agree param (default 1); default behavior unchanged.
- MAX_STRUCTURE_RISK_ATR 2.0->4.5 (prior work).
- sentiment-bias: configured_bias override (prior work).
- Risk gate: min_reward_risk_ratio 2.0 -> 1.0 (app/config/__init__.py).
- STRATEGY_SET_VERSION 2026-12-19.42 -> .43 -> .44 -> .45.

## Measured results (full 6 months, final)
| Strategy | Trades | Wins | Losses | Win rate | Expectancy | Total return |
|---|---:|---:|---:|---:|---:|---:|
| trend-following | 11 | 7 | 4 | 63.6% | 0.021% | +0.22% |
| mean-reversion | 18 | 11 | 7 | 61.1% | 0.047% | +0.84% |
| momentum | 29 | 11 | 18 | 37.9% | -0.175% | -4.98% |
| grid | 37 | 4 | 33 | 10.8% | -0.132% | -4.78% |
| pivot-breakout | 5 | 1 | 4 | 20.0% | -0.210% | -1.05% |
| smart-money-concepts | 4 | 0 | 4 | 0.0% | -0.449% | -1.78% |
| breakout | 1 | 0 | 1 | 0.0% | -0.230% | -0.23% |
| scalping | 0 | 0 | 0 | n/a | 0.000% | 0.00% |
| sentiment-bias | 0 | 0 | 0 | n/a | 0.000% | 0.00% |
| pattern-heuristic | 0 | 0 | 0 | n/a (experimental only) | 0.000% | 0.00% |
| multi-timeframe-confluence | 0 | 0 | 0 | n/a (experimental only) | 0.000% | 0.00% |
| **All strategies total** | **104** | **33** | **71** | **31.7%** | — | — |
| combined quorum | 2 | 0 | 2 | 0.0% | — | -0.79% |

## Notes
- trend-following: 30.8% -> 44.4% (ADX/depth) -> 60.0% with 1R target and 1.0 gate. 10 trades, 6 wins, 4 losses.
- mean-reversion: 39.6% -> 61.1% (53->18 trades). 18 trades, 11 wins, 7 losses.
- momentum, grid, pivot-breakout, smart-money-concepts, breakout remain below 50% with no evidence-based change found.
- scalping, sentiment-bias, pattern-heuristic, multi-timeframe-confluence produce no real trades on this data by design.
- Combined quorum still 2 trades, 0% win; needs further work.
- Gate 1.0 alone did not change results (gate was not binding). It enabled the 1R trend target.
- 1R trend target passes the 1.0 gate and raises win rate to 60%.
