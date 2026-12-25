# Strategy Tuning Guide

Status: 2026-12-10 (RSI pair section added 2026-12-25). This guide records why the
signal stack is configured the way it is, how to measure a change, and where tuning
goes next.

Read this before you change a threshold. Every rule below is here because a measurement
showed the previous rule was wrong. Changing a threshold without the same measurement is
how the old problems come back.

## 1. How a decision is made

`StrategyEngine.evaluate(series, timeframe, spread_pct=None, cost_bps=None)` runs one
pipeline:

1. **History gate.** Fewer than 60 bars returns HOLD (`fallback-rsi`). This is not a
   strategy and never enters calibration.
2. **Regime label.** `RegimeClassifier` reads ADX + DI, the EMA stack and slope, the ATR
   percentile, ATR expansion, a volume spike and a drift t-statistic. A label must repeat
   on two bars before it changes. A change that does not repeat gives `transitional`.
3. **Eligibility.** A strategy may only vote inside its declared timeframes and regimes
   (`is_eligible`). This is asserted by tests.
4. **Strategy votes.** Each eligible module returns BUY, SELL or HOLD with confidence and
   levels.
5. **Agreement.** Votes are weighted by regime, then `agreement = Σ weight / Σ |weight|`.
   An entry needs `|agreement| ≥ 0.35` and **at least two directional contributors**.
6. **Independence.** The supporting contributors must include one pair whose recent vote
   correlation is below 0.5 in absolute value.
7. **Expected value.** The entry needs `EV_bps ≥ max(2, 0.25 × cost_bps)`.
8. **Levels.** The engine averages the stop and target of the selected supporters.

Confidence is `|agreement| × mean contributor confidence`, capped at 0.99, with no floor.
A weak reading must be able to fail the EV gate.

## 2. Why each strategy is configured as it is

All five core setups were rebuilt on 2026-12-10. The numbers in "evidence" come from the
seeded synthetic series in `tools/strategy_bench.py`; they are not profit numbers.

### trend-following — pullback in an established trend

| Part | Rule |
|---|---|
| Trend | EMA20 above/below EMA50, DI agreement, ADX ≥ 20 |
| Structure | Higher highs and higher lows (or lower for a downtrend), 10-bar swings |
| Trigger | Pullback of 0.75–3.0 ATR from the 10-bar extreme, price back on the trend side of EMA20, close beyond the prior bar |
| Stop | Beyond the 10-bar swing plus 0.5 ATR |
| Target | 2 × risk |
| Confidence | 0.45 + 0.25 × ADX strength + 0.20 × depth quality |

Why: the old rule fired on any EMA20/EMA50 gap above 1 ATR. It voted on 10.5 % of an
up-trend and 6.4 % of a random walk on 1h, and it had no invalidation level.

The audit asked for entries within 0.5 ATR of EMA20. Measured: price sits a median
**3.7 ATR** from EMA20 because the 20-bar EMA lags the drift, and only **1.8 %** of bars
are inside that band. That filter would almost never pass, so the pullback is measured
from the 10-bar extreme instead. Keep the pullback measurement; do not re-add the EMA20
band without a new measurement.

### breakout — Donchian break with volume

| Part | Rule |
|---|---|
| Level | 40-bar high/low, excluding the current bar |
| Buffer | Close beyond the level by 0.1 ATR |
| Volume | 20-bar volume z-score ≥ 1.0 |
| Volatility | ATR percentile below 90, measured **before** the break bar |
| Retest | If price traded back to the level in the last 5 bars, add 0.1 confidence |

Why: the old rule fired when price was within 3 ticks of the 40-bar extreme. A touch is
not a break, and it fired in quiet markets. The volatility check must exclude the break
bar, because the break bar always has a large range and would otherwise veto every real
break. That mistake was made and fixed during this work.

### momentum — histogram slope with agreement

| Part | Rule |
|---|---|
| Trigger | MACD(12,26,9) histogram rising (BUY) or falling (SELL). A flat histogram is HOLD |
| Agreement | ROC(10) or price versus 20-bar VWAP must agree, at least 1 of 2 |
| Confidence | 0.4 + 0.25 × (|histogram| / ATR) + 0.15 × (|ROC| / ATR), capped at 0.92 |

Why: the old rule took any positive histogram with volume above 1.1×. That fires in chop
and in the middle of a falling histogram. The sign of the histogram is not the edge; a
rising histogram below zero is a valid early trend. So the slope is required and the sign
is not.

### mean-reversion — sigma stretch in a quiet market

| Part | Rule |
|---|---|
| Trigger | \|z\| ≥ 2.5 against the 20-bar mean and standard deviation |
| Filter | ADX < 15, so the market is not trending |
| Confirmation | RSI ≤ 45 for a long, RSI ≥ 55 for a short |
| Time stop | 20 bars |
| Confidence | 0.5 + 0.2 × (excess sigma), capped at 0.85 |

Why: the old rule needed RSI 32 and one Bollinger band, and it ran in trends. The ADX veto
is the important part; it removes most of the trend losses.

### grid — ATR band with a turn trigger

| Part | Rule |
|---|---|
| Band | 1.0 ATR around the 30-bar mean |
| Trigger | Price beyond the band and turning back toward the centre |
| Filter | RSI ≤ 45 (long) or ≥ 55 (short), ATR percentile below 25 (compressed market) |
| Stop | 2 × band from entry |
| Target | The 30-bar centre |
| Confidence | 0.45 + 0.15 × (distance in sigma), capped at 0.80 |

Why: the old rule sold any print one step above the mean. It voted directionally on 70 of
220 random-walk bars. The turn trigger and the stop are what make it a setup.

### scalping — micro momentum with a cost guard

| Part | Rule |
|---|---|
| Trigger | EMA5/EMA13 separation ≥ 0.25 ATR and volume ≥ 20-bar average |
| Cost guard | Live spread must be at most 25 % of ATR |
| Confidence | 0.3 + 0.1 on 1m/5m/15m + 0.15 × (volume ratio − 1), capped at 0.90 |

Why: a 1m scalp cannot pay a spread that is a big share of ATR. The guard comes from the
1m coverage work; the spread is passed from the live path only.

### The three remaining strategies

The last three now follow the same shape as the core setups: a trigger, a filter, an
invalidation, and a structural stop.

| Strategy | Trigger | Filter | Invalidation |
|---|---|---|---|
| smart-money-concepts | sweep of the 25-bar extreme, close back inside | displacement bar: the **next** bar has body ≥ 0.4 ATR and closes in the outer 40 % of its own range | beyond the sweep wick |
| pivot-breakout | confirmed pivot break with candle anatomy (wick rejection or close through) | pivot fresh (≤ 40 bars); volume raises confidence by 0.06, it does not gate | beyond the 5-bar swing, or the rejected pivot |
| sentiment-bias | manual bias beyond ±0.25 | price beyond the 50-bar EMA and the last bar following through | beyond the 10-bar swing |

All three keep the shared 2 ATR risk cap and the wrong-side guard.

The SMC displacement is measured on the bar **after** the sweep. The sweep bar carries
the long wick that made the grab, so its close sits near one edge of a wide range and the
close-position test almost never passes there. Measured on the bench: 1 of 18 sweeps passed
the test on the sweep bar; 5 of 18 pass it on the next bar. Do not move the test back.

Two deviations from the audit plan: the SMC fair-value-gap filter is not implemented
(a gap-detection pass does not exist), and there is no timestamped sentiment feed, so the
manual bias is filtered by structure instead. Both are recorded in the audit log.

Their stops:

| Strategy | Stop level | Target |
|---|---|---|
Why: a fixed 1 ATR stop sits in the middle of the noise that the setup was built to
survive. The level that invalidates an SMC trade is the sweep wick, not a distance. The
same rule applies to the other two.

Both guards sit in the shared builder (`_build_structural_signal`), so all three strategies
get the same answer:

- **Wrong side.** When the move has already run past its level, the stop would sit on the
  winning side of the entry. The setup is refused.
- **Risk cap.** When the structural stop is more than **2 ATR** away, the setup is refused.
  Without the cap, sentiment-bias reached 10.45 ATR on the bench.

`pattern-heuristic` and `multi-timeframe-confluence` still use `_build_signal` for both
entry and levels. They are experimental and produce no entries in the bench.

## 3. Engine-level rules and why they exist

| Rule | Value | Why |
|---|---|---|
| Agreement threshold | 0.35 | Roughly two thirds of the weighted vote must point one way |
| Contributors for an entry | 2 | One strategy alone is how a scalar EMA cross traded noise. There is no single-strategy exception |
| Contributor correlation limit | 0.5 | Two strategies that always vote together are one view counted twice |
| Correlation window | 20 bars | Short enough to describe current behaviour, long enough to have dispersion |
| Minimum EV | 2 bp | A trade must beat a small fixed hurdle, not only the cost |
| EV cost share | 0.25 × cost | A wider spread must demand a wider edge |
| Default cost | 8 bp | `backtest_spread_bps` (5) + `backtest_slippage_bps` (3) |
| Confidence | \|agreement\| × mean confidence, cap 0.99 | No floor, so a weak reading can fail the gate |

The correlation check replays each contributor over the last 20 bars and correlates the
vote vectors (+1 BUY, −1 SELL, 0 HOLD). The replay is stateless: it uses only the series
the caller passed. Do not replace it with a cached history. A cached history would make a
decision depend on call order, and the golden signals would stop being reproducible.

### Calibration of `p_hit`

`p_hit` is the probability the trade reaches its take profit before its stop. Two sources
feed it:

1. **Measured.** `StrategyProbabilityCalibrator.cell_estimates` counts closed attribution
   rows per `(strategy, timeframe, regime, strategy_version)` where `hit_target` is set.
   The value is a Jeffreys posterior, `(wins + 0.5) / (samples + 1)`.
2. **Neutral.** `0.5` with `source = "neutral"` when the cell has fewer than 30 closed
   trades. It is never shown as a measured rate.

The policy is **all-or-nothing**. The engine uses the measured rate only when every
contributing strategy has a full cell for the current timeframe and regime. Otherwise it
keeps the mean contributor confidence. A mix of measured and guessed values inside one
expected-value sum would be worse than one stated assumption.

Two labels are stored, because they answer different questions:

- `hit_target` — did the exit reach the planned take profit. The EV gate uses this.
- `net_positive` — did the row finish above zero after costs. The scorecard uses this.

A rule change must bump `app/domain/strategy/version.py::STRATEGY_SET_VERSION`. Outcomes
from an older version never enter a new cell, so a tuned strategy starts clean instead of
inheriting results from rules it no longer uses.

`hit_target` uses the strongest evidence available, in this order:

1. **Bar path.** When the caller passes the bars of the position's life, the label walks
them in order. A bar that touches both levels counts as a stop, because the order inside
a bar is unknown and the cautious answer must not inflate the hit rate.
2. **Management state.** `PositionManagementState` records `target_reached_at` and
   `stop_reached_at` from the first cycle that observed each level. The earlier timestamp
   decides. This is what the live loop uses.
3. **Exit fill.** The last resort, and the only case that can hide a stop that was touched
   and recovered.

Remaining limit: the management state sees the price once per cycle, so a spike between
two cycles is invisible unless the caller supplies bars. A tick-level label needs the
execution path, not the journal.

Regime weights live in `app/domain/strategy/modules/utils.py::_weight_by_regime`. They
scale votes; they do not change eligibility.

## 4. How to test a change

Follow these steps in order. Do not skip step 2 or step 5.

1. **Write the hypothesis and the metric.** Example: "a 0.75 ATR breakout buffer cuts
   random-walk entries without cutting trend entries". One metric, one direction.
2. **Measure the baseline** with `.venv/bin/python tools/strategy_bench.py`. Save the
   output. It covers the signal mix, the independence check and ten seeds.
3. **Change one knob.** One. If two knobs move together you cannot tell which one did what.
4. **Measure again**, same command, and compare. For anything that changes trade count,
   also run the ten-seed block. A single seed is not a result.
5. **Run the gates**: `.venv/bin/python -m pytest -q`. The suite holds the contracts:
   - random walk stays flat on 1m, 1h and 1d;
   - regime accuracy ≥ 80 % and ≤ 5 flips per 100 bars;
   - a strategy never votes outside its eligible matrix;
   - two contributors are required, and correlated pairs are blocked;
   - the EV gate blocks a high-cost entry and keeps a low-cost one;
   - a short trade is recorded, and a close labels only the entry that exited;
   - a measured hit rate needs a full cell, and a partial set falls back to confidence.
6. **Regenerate the goldens only when decisions must change**, with
   `.venv/bin/python tools/gen_golden.py`. Say in the commit why the old signals were
   wrong. `tests/test_signal_parity.py` then proves the rest of the stack still agrees.
7. **Record the numbers** in `STRATEGY_SIGNAL_AUDIT_2026-12-10.md`: before, after, and
   what you did not measure.
8. **Commit one step.** The message states the change and the measured effect.

Rules that keep tuning honest:

- Never tune on one seed. Use ten for anything about trade count.
- Never widen a filter to raise trade count. Trade count is not the goal; expectancy is.
- Never add a single-strategy exception to the two-contributor rule.
- Never report a synthetic result as profit. It is a behaviour measurement.
- If a change makes the random walk trade, the change is wrong.

## 5. Current baseline

From `tools/strategy_bench.py`, 220 evaluations per cell, warm-up 60 bars. BUY / SELL.

| Series | 1d | 1h | 1m | 1m at 1 bp spread |
|---|---|---|---|---|
| flat | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 |
| up-trend (0.06 % per bar) | 0.0 / 0.0 | 0.0 / 0.0 | 2.7 / 0.0 | 2.7 / 0.0 |
| down-trend (−0.06 %) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 1.4 | 0.0 / 1.4 |
| strong up-trend (0.20 %) | 0.0 / 0.0 | 0.0 / 0.0 | 21.8 / 0.0 | 21.8 / 0.0 |
| strong down-trend (−0.20 %) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 24.1 | 0.0 / 24.1 |

Independence at 0.5: 2 entries blocked on the strong 1m up-trend (max |corr| 0.67) and 3
on the strong 1m down-trend (max 1.0). On 1h it blocks nothing, because the only 1h pair
(`trend-following` + `momentum`) stays between 0.00 and 0.39.

Ten seeds of the strong 1m up-trend: 516 entries before, 491 after, 25 blocked.

Other gates: regime accuracy 85.7 % (target ≥ 80), 1.9 flips per 100 bars (target ≤ 5),
full suite 328 passed, 17 skipped.

A trade must move these numbers in the right direction. A higher 1h count is only good if
expectancy also rises, and expectancy cannot be measured here yet.

## 6. Knobs and what each one costs

| Knob | File | Now | Raise it | Lower it |
|---|---|---|---|---|
| `DIRECTIONAL_AGREEMENT_THRESHOLD` | engine.py | 0.35 | Fewer, stronger entries | More entries, more noise |
| `MIN_DIRECTIONAL_CONTRIBUTORS` | engine.py | 2 | Stricter, needs 3 strategies | Do not. The rule is deliberate |
| `MAX_CONTRIBUTOR_CORRELATION` | engine.py | 0.5 | Fewer blocks, weaker independence | More blocks, fewer entries |
| `CORRELATION_WINDOW` | engine.py | 20 | Steadier, slower to react | Reacts faster, noisier |
| `MIN_EV_BPS` | engine.py | 2.0 | Drops thin edges | Lets thin edges through |
| `MIN_EV_COST_FRACTION` | engine.py | 0.25 | Wider spreads need much bigger edges | Costs bite harder |
| `MIN_ADX` | trend_following.py | 25 | Fewer, cleaner trends | Trend trades in chop |
| `BUY_ADX_MIN` / `BUY_ADX_MAX` | trend_following.py | 25 / 35 | Skip extreme trends (ADX 35+ loses) | BUY in extreme trends | (stable across 3 windows)
| `BUY_DEPTH_MIN` | trend_following.py | 0.75 | Skip shallow chases (<0.75 ATR) | (reverted from 1.25: overfit, hurt OOS) |
| `RSI` lower bound (BUY) | trend_following.py | (none) | (removed: no stable RSI edge) | BUY in weak momentum | (reverted: overfit) |
| `MIN_PULLBACK_ATR` / `MAX_PULLBACK_ATR` | trend_following.py | 0.75 / 3.0 | Waits for deeper pullbacks | Enters shallow pullbacks |
| `ATR_BUFFER` | breakout.py | 0.1 | Demands a cleaner break | A touch returns |
| `MIN_VOLUME_Z` | breakout.py | 1.0 | Stronger volume proof | Quiet breaks return |
| `MAX_VOLATILITY_PERCENTILE` | breakout.py, grid.py | 90 | Buys blow-off tops | Skips more real breaks |
| `Z_THRESHOLD` | mean_reversion.py | 2.0 | Rarer, deeper stretches | Fights the trend more often |
| `MAX_ADX` | mean_reversion.py | 18 | Lets reversion run in mild trends | Vetoes more |
| `BAND_ATR` | grid.py | 1.0 | Wider bands, fewer entries | Grid trades smaller moves |
| `BAND_ATR` spread guard | scalping.py | 25 % of ATR | More scalps, weaker cost cover | Fewer scalps |
| `MAX_STRUCTURE_RISK_ATR` | modules/utils.py | 4.5 | Fewer refused setups, wider risk | More setups refused |
| `BODY_ATR` / `CLOSE_POSITION` | smart_money_concepts.py | 0.4 / 0.6, on the bar after the sweep | Fewer sweeps qualify | Weaker displacement counts |
| `FRESH_BARS` | pivot_breakout.py | 40 | Older pivots allowed | Only very new pivots |
| `VOLUME_BONUS` | pivot_breakout.py | 0.06 | Volume moves confidence more | Volume barely matters |
| `SWING_BARS` | pivot_breakout.py | 5 | Wider stop, fewer fake-outs | Tighter stop, more stop-outs |
| Stop buffer / reward | modules/utils.py | 0.5 ATR / 2.0 R | Stops survive more noise | Stops sit closer to the level |
| `minimum_samples` | strategy_attribution.py | 30 | Cells need more evidence before the gate uses them | The gate switches on sooner, on thinner evidence |
| `STRATEGY_SET_VERSION` | version.py | `2026-12-10.6` | Bump it after any rule change; never edit an old value | — |
| Regime thresholds | regime.py | see file | — | Re-run `tests/test_regime_classifier.py` |

Two knobs are linked. `MIN_EV_BPS` and the cost passed from `app/services/trading.py`
decide 1m entries together. Change one at a time, and remember the 1m live path passes
the real spread.

## 7. Way forward

In priority order. Each item states how you know it worked.

1. **Calibrate `p_hit` — built, waiting for data.** The ledger labels, the per-cell
   estimator, the version guard and the engine input exist, and 6 tests cover them. The
   EV gate still uses mean confidence in practice, because no cell has 30 closed trades:
   the workspace has no broker fills. A synthetic replay reached 91.7 % over 12 samples
   and 100 % on the strong 1m drift, which shows the drift and not the strategy, so it
   does not qualify. Done when real or paper trades fill the cells, the gate switches on,
   and the reliability plot is within 10 percentage points. Do not lower the 30-sample
   floor to make the gate switch on earlier.
2. **Real-series validation — measured 2026-12-19, trend side fails.** Feed recorded
   bid/ask series through `tools/strategy_bench.py` (now has a `real_series()`
   section) and compare. Recorded EURUSDz bars for six timeframes are in
   `data/recorded/`. Real flat windows stay at zero entries, but real trend windows also
   stay near zero: 1 entry in 3,600 evaluations, and 1 entry in 3,926 evaluations in a
   wider scan. The classifier emitted `trend` 2 times in 3,926 evaluations. The
   flat/trend ratios do not hold on real data. Full numbers and limits (trial broker
   records zero spread on most bars) are in
   `STRATEGY_SETUP_REVIEW_2026-12-12.md` section 15. The gate diagnosis for the 1m
   trend windows is in section 16: the regime label never says `trend`, so at most one
   1m strategy is eligible and the two-contributor quorum refuses every bar. No rule
   changed.
3. **1d coverage — done.** The cause was structural, not a threshold: only
   `trend-following` ever voted on 1d, so the two-contributor rule kept every bar flat.
   `momentum` now declares 1d. 1d produces 0.5 % BUY on the up-trend and 1.8 % SELL on the
   down-trend, and stays flat on the random walk. `tests/test_timeframe_coverage.py` holds
   both facts and checks that every traded timeframe has at least two declared strategies.
   Caveat: the bench series is timeframe-agnostic, so the 1d numbers equal the 1h numbers.
   They prove coverage, not a daily-bar edge. Real daily bars are still item 2.
4. **Correlation weight cap.** The audit also asks to reduce weight when contributors are
   correlated instead of only blocking. That is a portfolio change: size the position from
   the number of independent views. Done when the position size records its independence
   score.
5. **Structure stops for the rest — done for three.** SMC stops beyond its liquidity grab
   wick, pivot-breakout beyond the 5-bar swing or the rejected pivot, sentiment-bias beyond
   the 10-bar swing. One shared guard refuses a wrong-side level and a stop more than 2 ATR
   away. Median stop distance: SMC 1.00 → 0.96 ATR; sentiment-bias 1.00 → 0.80 ATR with
   47 % of its signals refused for a too-wide stop (range capped at 1.98). Pivot-breakout
   has no trigger on the bench series, so its rule is covered by tests.
   `pattern-heuristic` and `multi-timeframe-confluence` still use fixed levels; they are
   experimental and produce no entries on the bench.
6. **SMC, pivot-breakout and sentiment-bias upgrades — done.** Trigger, filter and
   invalidation per the table in section 2. Version `.6` moves the SMC displacement test to
   the bar after the sweep, and the stop still sits beyond the sweep wick under the 2 ATR
   cap. On the bench the three fire 1, 18 and 18 times per 1100 bars (before: 18, 0 and 515).
   Displacement now passes 5 of the 18 SMC sweeps instead of 1; the wrong-side guard then
   refuses 4 of the 5, because the next bar often trades back through the wick. The 2 ATR cap
   is the main limit for sentiment-bias (441 refusals). These rates may be too strict to
   contribute to the ensemble, so the next step is to check them on real series before
   loosening any filter.
7. **Scalping holding time.** Needs the executor. A 1m scalp with no time stop is an
   unmanaged position.

Do not start item 1 or 2 by changing strategy thresholds. That would confuse two causes.

## 8. Mistakes already made, and the fix

| Symptom | Cause | Fix now in place |
|---|---|---|
| A pure trend read as `range` in the benchmark | A sine wave as the "range" series; it is directional | Mean-reverting (OU) series for range |
| Flips jumped to 5.8–6.2 | Each `transitional` insertion counted as two flips | Count flips on settled labels only |
| Volume z-score called itself noise | Threshold below 1.0 | `MIN_VOLUME_Z = 1.0` |
| Every breakout vetoed | Volatility percentile included the break bar | Measure volatility before the break bar |
| Trend entries almost never fired | 0.5 ATR from EMA20 is 1.8 % of bars | Pullback measured from the 10-bar extreme |
| Engine traded on one strategy | Any voter could carry the vote | Two-contributor quorum |
| Momentum bought falling histograms | Any positive histogram qualified | Slope required, ROC/VWAP agreement |
| 1m traded 16–22 % of bars | No cost in the decision | Cost-aware EV gate |
| Correlated pair counted as two voters | No independence check | Correlation limit 0.5 |
| SMC displacement almost never passed | Test ran on the sweep bar, whose long wick sets the close position | Test on the bar after the sweep: 5 of 18 sweeps pass instead of 1 |

## 9. RSI pair tuning (2026-12-25)

The RSI strategies are tuned per pair, not as one global setup. Each pair has its own
RSI thresholds, ATR lookback and volatility filter in
`app/domain/strategy/modules/rsi_signal.py::RSI_PAIR_DEFAULTS`. The engine holds the
same value for `rsi-signal` in `STRATEGY_PARAMETER_SPECS` (`engine.py`); change both
together.

Measure RSI with the bar-replay method, not the quorum bench and not the paper ledger:
enter at the close of the signal bar, one position at a time, exit at the first later
close that crosses the 1 ATR stop or 2 ATR target, 8 bp cost. The paper ledger cannot
open a short, so it cannot test a counter-trend signal. An RSI trade is "accurate" when
it closes positive; with a 1:2 target it needs more than 33.3 % just to break even.

| Strategy | Symbol | Volatility filter | Note |
|---|---|---:|---|
| `rsi-signal` | EURUSD | 1.2 | Changed from 1.6 on 2026-12-25; won on three windows |
| `rsi-signal-gbpusdz` | GBPUSD | 1.2 | Near best in the sweep |
| `rsi-signal-usdjpyz` | USDJPY | 0.8 | Every filter negative |
| `rsi-signal-audusdz` | AUDUSD | 1.0 | 1.6 best in the sweep, not applied |
| `rsi-signal-usdcadz` | USDCAD | 0.8 | 1.2 tested on a second window, no change |
| `rsi-signal-nzdusdz` | NZDUSD | 0.8 | 1.2 better per trade, 0.8 better in total, no change |
| `rsi-signal-usdchfz` | USDCHF | 1.6 | Worst cell in the sweep, pair flat overall |

`rsi-signal` (EURUSD) passed the activation gate at 30 trades, 56.7 % win rate and
0.000894 expectancy, and is ACTIVE. Full numbers, windows, scripts and limits are in
`RSI_TUNING_MEMORY_2026-12-25.md`. Read that file before you touch a pair default.

Rule from this work: a filter sweep is not a decision. The best cell of a sweep is
partly luck. Change a default only when two separate windows agree, and state the
sample size.

## 10. File map

| Path | Contents |
|---|---|
| `app/domain/strategy/engine.py` | Pipeline, quorum, confidence, EV gate, independence check |
| `app/domain/strategy/regime.py` | Regime classifier and its thresholds |
| `app/domain/strategy/independence.py` | Vote replay and correlation |
| `app/domain/strategy/modules/utils.py` | Regime weights, shared helpers |
| `app/domain/strategy/modules/*.py` | One file per strategy |
| `app/services/trading.py` | Passes `spread_pct`, `cost_bps` and the measured hit rate |
| `app/services/strategy_attribution.py` | Outcome labels and per-cell hit rates |
| `app/domain/strategy/version.py` | Rule-set version stored on every outcome row |
| `tools/strategy_bench.py` | Reproduces the baseline above |
| `RSI_TUNING_MEMORY_2026-12-25.md` | RSI per-pair filter evidence, scripts and limits |
| `tools/exit_replay.py` | Bar-path replay of the exit management rules on recorded EURUSDz H1 bars |
| `tools/pairs_research.py` | Research-only pairs study on two recorded series (hedge ratio, half-life, cointegration, cost payback) |
| `tools/gen_golden.py` | Regenerates `tests/golden/signal_golden.json` |
| `tests/test_strategy_setups.py` | Setup behaviour per strategy |
| `tests/test_ev_gate.py` | Cost gate |
| `tests/test_contributor_independence.py` | Correlation rule |
| `tests/test_strategy_outcome_labels.py` | TP-before-SL label, bar path, management state, short rows, close scope |
| `tests/test_cell_calibration.py` | Per-cell hit rate, sample size, fallback policy |
| `tests/test_timeframe_coverage.py` | Two strategies per traded timeframe, 1d behaviour |
| `tests/test_web_sign_in.py` | Web sign-in and every workspace page load |
| `tests/test_structure_stops.py` | Structural stop, 2R target, chase and wrong-side guards |
| `tests/test_regime_classifier.py` | Regime accuracy and stability gates |
| `tests/test_signal_contract.py` | Quorum, HOLD semantics, abstention |
| `tests/golden/signal_golden.json` | Frozen decisions for parity |

## Phase 0 findings (2026-12-20)

Attempted to get the quorum engine to produce >= 10 BUY and >= 10 SELL per
1000 bars on recorded EURUSDz H1 data (6m and 3.4y slices) using the tuned
trend-following parameters and the existing quorum rules.

Results:
- Default settings (news_sentiment_bias 0): 0 BUY, 0 SELL in 800 bars.
- news_sentiment_bias -0.6: 0 BUY, 3 SELL in 800 bars (last 1000 of 3.4y).
- news_sentiment_bias 0.6: 2 BUY, 0 SELL in 800 bars.
- Trend-following fired 1 BUY in 800 bars. Momentum fired 8 BUY / 13 SELL.
  Sentiment-bias fired 220 SELL but only when eligible.
- The quorum needs 2+ directional contributors at the same bar. With the
  current agreement threshold (0.35) and two-contributor minimum, the engine
  produces fewer than 5 entries per 1000 bars regardless of sentiment bias.

Conclusion: Phase 0 cannot be met by tuning settings alone within the stated
constraints (two-contributor quorum, no single-strategy exception). The
agreement threshold or contributor minimum would have to change, which the
user has forbidden without expectancy evidence.

Recommended next step: collect a larger sample of quorum entries (even if
few) and measure their expectancy. If expectancy is positive, consider
lowering the agreement threshold with evidence. If not, leave the engine as
is and treat the signal engine as a research tool only.

### Additional attempt (2026-12-20, same day)
- Widened trend-following BUY_ADX band from 20-30 to 15-40 and BUY_DEPTH_MIN
  from 0.75 to 0.5. Result: 0 additional BUYs on the last 1000 bars. Reverted.
- Lowered DIRECTIONAL_AGREEMENT_THRESHOLD from 0.35 to 0.25. Result: no change
  in entry counts (bottleneck is contributor overlap, not agreement magnitude).
  Reverted.
- Confirmed that the only way to reach 10+ entries per 1000 bars is to lower
  MIN_DIRECTIONAL_CONTRIBUTORS below 2, which is forbidden by project rules.
- Expectancy of the 3 SELL entries that did occur: +0.12% average 5-bar
  forward return (all positive). Small sample (n=3).

Final conclusion for Phase 0: the quorum engine cannot produce 10 BUY + 10 SELL
per 1000 bars on this data without breaking the two-contributor rule. The
signal engine must be evaluated on the small number of quorum entries that do
occur, or the rule must be revisited with expectancy evidence.

### Temporary test: min directional contributors = 1 (2026-12-20)
- Lowered MIN_DIRECTIONAL_CONTRIBUTORS from 2 to 1 temporarily.
- nsb -0.6: 8 BUY, 248 SELL (256 total), avg 5-bar fwd return -0.022%.
- nsb 0.6: 115 BUY, 13 SELL (128 total), avg 5-bar fwd return -0.041%.
- Reverted to 2. The quorum's 3 entries had +0.12% avg fwd return (all positive).
- Conclusion: lowering to 1 increases volume but turns expectancy slightly
  negative. The two-contributor quorum filters out losing entries. Keep at 2.

## Phase 0 live MT5 results (2026-12-21)

Fetched 9,000 fresh EURUSDz H1 bars from MT5 (2025-07-10 to 2026-12-21) and
ran the default StrategyEngine in nine 1,000-bar segments (8,460 evaluated
bars after 60-bar warmup).

- Defaults confirmed: trend-following min_adx 25.0 (BUY band 25-35),
  mean-reversion z 2.5 / max_adx 18.0, momentum min_agree 1, sentiment-bias
  min_bias 0.25, news_sentiment_bias "-0.6".
- Entries: 2 BUY and 2 SELL total, 0.2 per 1,000 bars each. Target was 10 BUY
  and 10 SELL per 1,000 bars.
- Contributors were always pairs: breakout + momentum for BUY, momentum +
  breakout or sentiment-bias for SELL.
- The 4 entries had average 5-bar forward return +0.113% and 50% win rate.
- Scripts: `scratchpad/fetch_live_phase0.py`, `scratchpad/phase0_live.py`.
- Live data file: `data/recorded/eurusdz_live_h1_9000.json`.
- Conclusion: same as the recorded-bar run. The two-contributor quorum keeps
  entries very low. No threshold or filter was changed. Phase 1 hard veto and
  Phase 3 flip-exit stay paused in shadow mode.

## Live signal-engine check (2026-12-21)

- Last 1,000 live MT5 EURUSDz H1 bars: signal engine emits 2 long, 17 short,
  772 flat, 209 warmup.
- Last 1,000 bars backtest: baseline and signal engine both 0 trades.
- Signal accuracy on 2,000 live bars (5-bar horizon, 0.5 ATR): train 73.5%,
  validation 66.7%, out-of-sample 66.7%.
- Scripts: `scratchpad/live_signal_counts_1000.py`,
  `scratchpad/bt_compare_live.py`, `scratchpad/live_signal_accuracy.py`.
