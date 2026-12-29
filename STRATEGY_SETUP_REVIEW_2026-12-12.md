# Strategy Setup Review — Ten Setups Against the Current Stack

**Status: historical review and decision log (reconciled 2026-12-29).** The
2026-12-12 baseline below is historical; later sections record measured
changes and decisions through 2026-12-19 (compression gate kept for grid,
false-break guard removed from pivot-breakout, mean-reversion time stop fixed,
SMC structure shift dropped, prior-session levels dropped, pairs rejected as
not cointegrated, carry blocked). Current tuning rules live in
`STRATEGY_TUNING_GUIDE.md`; later RSI work is in
`RSI_TUNING_MEMORY_2026-12-25.md`. Do not treat the original "No code changed"
line as current state.

Scope: compare a list of ten well-known trading setups with what
`app/domain/strategy/` already implements, state where each one helps, where it
would regress the stack, and give an ordered plan. Read this together with
`STRATEGY_TUNING_GUIDE.md` (how a decision is made, how to measure a change) and
`STRATEGY_CONFIGURATION_AUDIT.md` (lifecycle gates, risk limits).

No setup in this document is described as profitable. None has been measured on
real bid/ask data. The workspace holds synthetic series and no broker fills.

## 1. What the engine does today

One pipeline: history gate (60 bars) → regime label → eligibility → votes →
weighted agreement (≥ 0.35) → two-contributor quorum → independence check
(|corr| < 0.5) → expected-value gate (EV ≥ max(2 bp, 0.25 × cost)) → averaged
stop and target. `p_hit` comes from measured cells only when every supporter has
one; otherwise it uses mean contributor confidence.

Regime labels in use: `trend`, `breakout`, `volatile`, `range`, `balanced`,
`transitional`, `insufficient-data`. There is no compression label and no
volatility-expansion label.

## 2. Setup-by-setup match

| # | Setup | Where it lives now | Match | What is missing |
|---|---|---|---|---|
| 1 | Trend following | `trend_following.py`: EMA20/50, ADX ≥ 22, HH/HL, 0.75–3.0 ATR pullback, 2R | Core rule exists. Votes on 1h, 4h, 1d in `trend` only | No trailing exit. The exit rule text says "exit on trend break"; no code enforces it. No higher-timeframe alignment filter |
| 2 | Breakout | `breakout.py`: 40-bar Donchian, 0.1 ATR buffer, volume z ≥ 1.0, volatility percentile < 90 | Good match to the intended idea | Entry only on the break. A retest adds 0.1 confidence but is not an entry path. No close-back-inside guard after the break |
| 3 | Pullback / continuation | Same module as #1 | Partial. The pullback measurement is the core of this module | No confluence stack (order block, fair-value gap, prior level). No separate entry after a deep pullback |
| 4 | Mean reversion | `mean_reversion.py` (z ≥ 2, ADX < 18, RSI confirm) and `grid.py` (1 ATR band, turn trigger) | Partial. The ADX veto is the important part and it is in place | No VWAP anchor. No band-width input. The 20-bar time stop appears only in the exit-rule text — enforcement is **not verified** here |
| 5 | Momentum | `momentum.py`: MACD histogram slope + ROC(10) or VWAP. `scalping.py`: EMA5/13 gap + volume | Partial | Relative volume is measured against the last 20 bars only, not against the same hour of prior days. No cross-sectional momentum (needs many symbols) |
| 6 | Support and resistance | `pivot_breakout.py`: confirmed 15/15 pivots, candle anatomy, freshness ≤ 40 bars | Good match | No prior-day or prior-week levels. No round-number levels. No zone quality score beyond freshness |
| 7 | Volatility expansion | Indirect only: `breakout` and `volatile` regime labels, ATR percentile checks in breakout and grid | Weak | No compression precondition. Nothing measures "ATR percentile is low and the range is narrow" before the expansion |
| 8 | Liquidity sweep + reversal | `smart_money_concepts.py`: 25-bar sweep, close back inside, next-bar displacement (body ≥ 0.4 ATR, close in outer 40 %), stop beyond the wick | Good match to steps 1–5 of the model | No market-structure shift as a separate step. No fair-value gap or order block (recorded as a deviation in the module docstring). Target is 2R, not the opposing liquidity |
| 9 | Statistical pairs | Nothing | Absent | The engine takes one series. No spread, no cointegration test, no second leg |
| 10 | Carry | Nothing | Absent | No swap, rollover or financing field anywhere in `app/` |

Two extra facts from the review:

- `grid` declares `suitable_regimes: ["range", "low-volatility"]`, but the
  classifier never emits `low-volatility`. That half of the declaration is dead. Fixed 2026-12-19: see section 9.
- The session filter exists (`session_analyzer.py`, used by the pro analysis and
  `decision_policy`), but the strategy engine does not read it. Session timing
  and the vote path are separate today.

## 3. Where the ten setups help, and where they regress

### Help — changes that reuse what exists

| Area | Why it helps | Regression risk |
|---|---|---|
| **#7 compression precondition** | The classifier already computes ATR percentile. A low-percentile gate before a breakout or grid entry is one input to an existing rule, not a new voter. It targets the one market state the stack cannot describe now | Low. Needs a measurement that trend entries do not drop with it |
| **#2 false-break guard** | A close back inside the level is the classic evidence that the break failed. The breakout module already computes the level and the buffer | Medium. It will cut entries; the bench must show which ones and that expectancy-facing behaviour improves |
| **#8 structure-shift step** | Adds a confirmation to an existing module instead of a new module. The displacement test is already the hard filter; a structure-shift check is the natural next filter | Medium. The tuning guide already shows 4 of 5 SMC setups are refused by the wrong-side guard, so a further filter may leave the module silent. Measure before keeping |
| **#6 prior-session levels** | Prior day high/low and round numbers are cheap to compute and fit the existing pivot module as a filter or an extra level candidate | Low to medium. Extra levels mean extra refusals under the 2 ATR cap |
| **#4 VWAP anchor** | `momentum.py` already computes VWAP. Using it as the mean-reversion anchor is a change inside an existing module | Low. One knob at a time |
| **#1 exit rules** | The stack decides entries; it barely describes exits. Trailing and trend-break exits belong in position management, not in a new voter | Low at the signal layer, but it cannot be measured without a bar-path backtest |
| **#3 confluence as confidence** | The user's list is right that confluence strengthens a setup. Here it must raise confidence, not become a new gate, or entries will dry up | Low if it only scales confidence |

### Regress — do not do these now

| Temptation | Why it hurts this project |
|---|---|
| **Add #9 pairs as an eleventh module** | The engine contract is one series (`evaluate(series, ...)`). A pair needs two series, a spread, a hedge ratio and two-leg costs. Forcing it through the vote path would fake a single-series signal. It also breaks calibration cells and the golden replay |
| **Add #10 carry as a signal** | There is no swap or financing data in the models. A carry signal without funding data is a guess. Carry also needs multi-day holding, which the executor does not yet manage (see item 7 in the tuning guide) |
| **Add cross-sectional momentum** | It needs a ranked universe and synchronized bars. The stack is per-instrument today |
| **Add a 0–100 "regime confidence" as a second gate** | The stack already has agreement, contributor confidence, `p_hit` and EV. A second quality number would compete with them and make a block explainable two ways. The 0–100 idea is fine as a display of the existing numbers, not as a new gate |
| **Loosen filters to raise trade count** | The tuning guide forbids it. A higher count with no expectancy evidence is the old failure |
| **A single-strategy exception for 1m/sessions** | The two-contributor rule is the main guard against noise. The user's list does not justify breaking it |
| **News trading** | Needs a timestamped calendar, a stand-aside rule and its own tested behaviour. The manual `news_sentiment_bias` input stays a research input |

One structural point about the current ten strategies: every added voter makes
the quorum easier to reach but also raises the chance that the independence check
blocks the entry. It also splits calibration: each new `(strategy, timeframe,
regime, version)` cell needs 30 closed trades. More modules means slower
calibration, not faster evidence.

## 4. Plan, in order

Each item states the hypothesis, the measurement, and what "done" means. Follow
the steps in `STRATEGY_TUNING_GUIDE.md` section 4 for every one: one knob, ten
seeds when trade count moves, suite green, version bumped when a rule changes.

### Phase A — improve the existing modules (no new data needed)

1. **Compression gate for breakout and grid (#7).**
   Hypothesis: a breakout that starts from ATR percentile < 25 has a better
   follow-through than one from a normal or high percentile.
   Measure: bench entry counts on the flat, trend and mean-reverting series, and
   the fraction of breaks that close back inside within 5 bars.
   Done when the flat series stays at zero entries, trend entries do not drop,
   and the close-back-inside rate falls. This is the highest-value item because
   it is the one market state the classifier cannot express today.
2. **False-break guard for breakout (#2).**
   Hypothesis: refusing a new entry when price has already closed back inside the
   broken level removes the worst breaks.
   Measure: same bench, plus the label mix from `strategy_attribution`.
   Done when random-walk entries stay at zero and the blocked set is described.
3. **Fix the dead `low-volatility` eligibility.**
   Either the classifier emits the label or `grid` stops declaring it. Decide
   with a measurement, not by editing the list. This is a correctness item: today
   the declaration promises something the engine cannot produce.
4. **Verify the mean-reversion time stop (#4).**
   The 20-bar stop is stated in the exit rule. Check whether position management
   enforces it. If not, that is an unmanaged position, the same defect as item 7
   in the tuning guide. No threshold change.

   Verified 2026-12-19: not enforced. Fixed. See section 10.
5. **SMC structure shift (#8), only after item 1–2.**
   Hypothesis: a sweep plus displacement plus a structure shift is a cleaner
   setup than a sweep plus displacement.
   Measure: bench sweep count, refusals, and the wrong-side refusals.
   Done when the module still produces entries. If it goes silent, drop it.

   Measured 2026-12-19: dropped. The filter leaves 0 of 146 entries. See section 11.
6. **Prior-session levels for pivot-breakout (#6).**
   Hypothesis: prior-day high/low is a stronger level than a 15/15 pivot alone.
   Measure: bench trigger count and the median stop distance under the 2 ATR cap.
   Done when it adds entries that pass the cap, or it is dropped.

   Measured 2026-12-19: dropped. It adds 2,641 entries that pass the cap, but they lose in every window. See section 12.

### Phase B — evidence before any new strategy

7. **Real-series validation.** Run `tools/strategy_bench.py` on recorded bid/ask
   series for the instruments in use. This is item 2 in the tuning guide and it
   blocks every claim about edge, including the Phase A changes.

   Measured 2026-12-19: comparison recorded in section 15. Real flat windows
   stay at zero entries, but real trend windows also stay near zero (1 entry in
   3,600 evaluations). The trend side of the criterion fails. No rule changed.
   Finished 2026-12-19: the gate follow-up is in section 16. Item 7 is closed
   as a negative validation: the stack is almost silent on real EURUSDz bars.
   Regime tuning tested 2026-12-19: TREND_TSTAT 2.5 gives 20 trend labels and
   0 entries; 2.0 gives 53 labels and 2 entries (both negative, -0.05 % and
   -0.07 %); 1.5 gives 139 labels and 3 entries (all negative). TREND_ADX and
   RANGE_TSTAT changes do not create entries. No threshold changed.
8. **Calibration.** Fill the 30-trade cells from paper trading. Do not lower the
   floor. Until this happens the EV gate runs on confidence, not on a measured
   probability, and that must stay visible in the UI.

   Status 2026-12-19: no paper fills are available, so the cells stay empty and
   `p_hit` stays neutral. The signal dashboard now states that the EV gate uses
   contributor confidence until 30 closed trades per cell.
9. **Exit management.** Add the trend-break and trailing exit rules (#1) once a
   bar-path replay can measure them. Before that, the rules would be untested
   text.

   Measured 2026-12-19: the rules are already in `position_management.py`
   (seven-point plan Point 5). A bar-path replay is built in
   `tools/exit_replay.py`. Trend-break exit is mixed and trailing never
   triggered (the hard 2R take-profit closes before the 2R partial). Defaults
   kept. See section 17.

### Phase C — research-only extensions (new data and new risk model)

10. **Pairs (#9) as a portfolio research job, not an engine module.** Needs two
    synchronized series, a hedge ratio, a spread z-score, a cointegration test
    and two-leg costs. The existing portfolio pieces (`portfolio_evaluation.py`,
    correlation cap 0.85) are the right home. Reject it if the spread half-life
    is shorter than the cost payback.

    Measured 2026-12-19: research tool `tools/pairs_research.py` on EURUSDz vs
    GBPUSDz H1 (10,000 common bars, 2025-05-13..2026-12-18). Hedge ratio
    1.228, spread std 0.0144, half-life 812 bars, ADF t -1.98 (not
    cointegrated at 5%), cost payback 4.0 bars. Verdict: reject, not
    cointegrated. No engine module added.
11. **Carry (#10) as a swing overlay, not a signal.** Needs broker swap data and
    positions held for days. Until the executor manages holding time, this is a
    spreadsheet, not a feature.

    Status 2026-12-19: blocked. No broker swap data is available and the
    executor does not manage multi-day holding time. Not implemented.

### Phase D — presentation only

12. **Setup-quality bands.** If the 0–100 table is wanted in the UI, map the
    existing `|agreement|`, contributor confidence, `p_hit` and `ev_bps` to bands
    and label them as derived. Do not add a fifth gate. Do not let a band
    override the EV gate or the quorum.

    Status 2026-12-19: not started. Optional presentation work; no request for
    the bands has been made.

## 5. Prerequisites the plan depends on

- Real bid/ask series per instrument. Without it Phase A is a behaviour change,
  not an improvement.
- Paper fills. Without them `p_hit` stays neutral and the EV gate stays
  confidence-based.
- A decision on holding time per timeframe. Scalping has no time stop; carry
  needs days. Both are open today.

## 6. Regression guards for every item above

- Flat and random-walk series stay at zero entries.
- The two-contributor rule and the independence check stay unchanged.
- The 2 ATR structural risk cap stays unchanged.
- A rule change bumps `STRATEGY_SET_VERSION`; old outcome rows never enter a new
  cell.
- Goldens change only when a decision must change, with the reason recorded.
- No new strategy is described as profitable on synthetic data.
- The full suite stays green; the bench numbers go into the audit record.

## 7. Summary judgement

The list adds little that is new to the *entry* logic. Trend, breakout, pullback,
mean reversion, momentum, support/resistance, sweep-and-reverse are already
implemented, and three of the ten (#9, #10, and cross-sectional #5) need data the
project does not have. The real gaps are narrower: compression before expansion,
the false-break guard, structure-shift confirmation, prior-session levels, and
exit management. Four of those five touch an existing module and one input, so
they can be measured with the bench and the existing tests.

The largest unclaimed gain is not a strategy. It is evidence: real series and
paper fills, which unlock `p_hit`, the EV gate and any statement about edge.

## 8. Phase A item 1 measurement — compression gate (2026-12-19, corrected data)

Data-order correction (2026-12-19): `scratchpad/bars.json` holds 21 chunks of
1,000 bars. Each chunk is ascending in time, but the chunks are stored newest
first. Earlier scripts used `bars[::-1]`, which reversed time inside every
chunk. The sections 8, 9 and 11 numbers below are re-measured on the bars
sorted by open time (2023-08-01 11:00 to 2026-12-16 11:00 UTC, 21,000 H1
bars). Windows by entry bar: W0 14000-20999, W1 7000-13999, W2 0-6999.
Return is the fixed 24-bar close-to-close change (signed for SELL). Cost is
8 bp per trade. Net is gross minus 0.08 %.

Breakout: the current module produces 534 entries (W2 202 / -0.1225 %,
W1 180 / -0.0358 %, W0 152 / -0.0654 %, total 534 / -0.0770 %). Every
compression threshold gives worse total net expectancy and does not lower
the 5-bar close-back-inside rate (53.1 % under 25 vs 52.7 % at 25 or more).

| Gate | Total n / net | Blocked n / avg net |
|---|---|---|
| off | 534 / -0.0770 % | - |
| percentile < 50 | 350 / -0.0910 % | 184 / -0.0504 % |
| percentile < 40 | 249 / -0.0819 % | 285 / -0.0728 % |
| percentile < 30 | 167 / -0.1016 % | 367 / -0.0658 % |
| percentile < 25 | 128 / -0.0948 % | 406 / -0.0714 % |

Decision: no compression gate on breakout. The existing percentile > 90
blow-off rejection stays.

Grid: the pre-gate module produces 4,214 entries with net -0.0754 %.

| Gate | W2 n / net | W1 n / net | W0 n / net | Total n / net | Blocked n / avg net |
|---|---|---|---|---|---|
| off | 1392 / -0.0677 % | 1451 / -0.0855 % | 1371 / -0.0726 % | 4214 / -0.0754 % | - |
| percentile < 50 | 657 / -0.0892 % | 693 / -0.0677 % | 672 / -0.0754 % | 2022 / -0.0773 % | 2192 / -0.0737 % |
| percentile < 40 | 530 / -0.0939 % | 560 / -0.0735 % | 541 / -0.0663 % | 1631 / -0.0777 % | 2583 / -0.0739 % |
| percentile < 30 | 389 / -0.0787 % | 413 / -0.0579 % | 397 / -0.0655 % | 1199 / -0.0671 % | 3015 / -0.0787 % |
| percentile < 25 | 329 / -0.0788 % | 348 / -0.0426 % | 312 / -0.0751 % | 989 / -0.0649 % | 3225 / -0.0786 % |

Decision: keep the compression gate at ATR percentile < 25 for grid only.
It improves total net expectancy from -0.0754 % to -0.0649 %, blocked
trades are worse than kept trades (-0.0786 % average), and every window
still has at least 312 trades. W2 is slightly worse; W1 and W0 are better.
The result is still net negative before real fills; this is a measured
behaviour change, not a profit claim. STRATEGY_SET_VERSION bumped to
2026-12-19.36. Flat and random-walk series stay at zero engine entries.

## 9. Phase A item 3 measurement — dead low-volatility eligibility (2026-12-19, corrected data)

Data and windows as in section 8. Each grid entry after the compression
gate (989 entries) was classified with `RegimeClassifier` on the full
history up to that bar.

By current classifier label:

| Label | n | net % | W2 n / net | W1 n / net | W0 n / net |
|---|---|---|---|---|---|
| balanced | 554 | -0.0448 % | 188 / -0.0397 % | 196 / -0.0279 % | 170 / -0.0699 % |
| range (eligible today) | 420 | -0.0904 % | 137 / -0.1318 % | 143 / -0.0576 % | 140 / -0.0834 % |
| transitional | 11 | -0.0467 % | 4 / -0.0982 % | 5 / -0.0468 % | 2 / +0.0565 % |
| trend | 4 | -0.2225 % | 0 / - | 4 / -0.2225 % | 0 / - |

By classifier volatility band: low 813 / -0.0698 %, normal 176 / -0.0422 %.

Candidate A — classifier emits `low-volatility` when volatility is low:
813 entries fall in `low-volatility` with net -0.0698 %. Of those, 470
entries were not eligible today and have net -0.0479 %. The label change
would also relabel 813 quiet bars for every other strategy, including the
343 low-volatility `range` bars that count as `range` for mean-reversion
today, and the regime weights would change. No measured gain for grid
justifies that wider effect.

Candidate B — grid stops declaring `low-volatility`: behavior does not
change today because the classifier never emitted that label. Grid already
requires a compressed market itself through the ATR percentile < 25 gate
(Phase A item 1).

Decision: remove `low-volatility` from grid's `suitable_regimes`. Grid now
declares `["range"]` only. Add a contract test that no strategy declares a
regime label the classifier cannot emit. No rule or decision changes, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.36 and the golden signals are
unchanged.

## 10. Phase A item 4 verification — mean-reversion 20-bar time stop (2026-12-19)

Check: `PositionManagementService.plan()` enforced only the global
`maximum_holding_minutes` (default 1,440 minutes) and the saved exit-plan
fields. The mean-reversion exit rule says "time stop after 20 bars", but no
code recorded or enforced it. A mean-reversion trade therefore ran up to the
global maximum holding time (24 hours on H1) instead of 20 bars, unless the
operator lowered the global setting for every strategy. Result: not enforced.

Fix:
- `PositionManagementService.register_entry` accepts an optional setup time
  stop (`time_stop_minutes`, `time_stop_bars`, `time_stop_label`) and saves it
  in the position's `policy_json` with the rest of the exit plan. Open
  positions keep the policy they started with.
- `PositionManagementService.plan` exits the position with `EXIT_ALL` and the
  reason "Mean-reversion time stop reached (20 bars)." when the saved setup
  time stop is reached. An entry without a setup time stop behaves as before.
- `TradingService` builds the setup time stop when it opens a trade whose
  selected strategies include `mean-reversion`: 20 bars of the strategy
  candle interval (20 minutes on 1m, 300 on 15m, 1,200 on 1h, 4,800 on 4h)
  through `_setup_time_stop_policy`. Other strategies, and mixed entries
  without mean-reversion, do not get a setup time stop.
- `STRATEGY_SET_VERSION` bumped to 2026-12-19.37 because the exit rule for
  mean-reversion entries changed.

Tests: `tests/test_position_management.py` (saved policy and exit at bar 20,
not before) and `tests/test_trading.py` (policy per timeframe and setup).
The global `maximum_holding_minutes` safety cap is unchanged. On a 4h chart
the global cap still closes a position before 20 four-hour bars; that is the
existing general cap, not the setup stop.


## 11. Phase A item 5 measurement — SMC structure shift (2026-12-19, corrected data)

Configuration check on 2026-12-19: `smart-money-concepts` is in the engine
registry, enabled by default, declared for 15m/1h/4h and regimes
breakout/volatile/transitional, and eligible on 1h in those regimes. Its
contract, setup, structure-stop and parity tests pass (45 tests). The
measurement evaluates the live module directly on a 140-bar trailing window;
the module reads at most the last 27 bars, so the window is exact.

Data: 21,000 EURUSDz H1 bars sorted chronologically (not reversed chunks;
see section 8). Return is the fixed 24-bar close-to-close change (signed for
SELL). Cost is 8 bp. Windows by entry bar: W0 14000-20999, W1 7000-13999,
W2 0-6999.

Baseline step counts over 20,940 evaluated bars: 20,049 no sweep, 695 sweep
with no displacement bar, 139 refused for the 2 ATR risk cap, 1 refused for
a wrong-side structural stop, 56 entries (26 BUY, 30 SELL). Baseline net:
W2 12 / -0.0449 %, W1 16 / +0.1206 %, W0 28 / -0.2006 %, total
56 / -0.0755 %.

Structure shift was tested as: the displacement close also breaks the most
recent prior structure before the sweep bar (for BUY, above the most recent
swing high; for SELL, below the most recent swing low). The swing is a
confirmed pivot with 1, 2 or 3 bars on each side, scanned 5, 10, 20 or 50
bars before the sweep. Break variants were tested against the highest high
(BUY) or lowest low (SELL) of the 2, 3, 4, 5, 10 or 20 bars before the
sweep, the sweep bar extreme, and the prior bar extreme.

| Variant | Entries kept | W2 | W1 | W0 | Net (kept) |
|---|---|---|---|---|---|
| Swing pivot, p=1/2/3, lookback 5/10/20/50 (all 12) | 1 / 56 | 0 | 1 | 0 | -0.2165 % |
| Pre-sweep K-bar break, K=10 or 20 | 0 / 56 | 0 | 0 | 0 | - |
| Pre-sweep K-bar break, K=5 | 1 / 56 | 0 | 1 | 0 | -0.2165 % |
| Pre-sweep K-bar break, K=4 | 2 / 56 | 1 | 1 | 0 | -0.2879 % |
| Pre-sweep K-bar break, K=3 | 5 / 56 | 1 | 1 | 3 | -0.0915 % |
| Pre-sweep K-bar break, K=2 | 13 / 56 | 2 | 2 | 9 | -0.1684 % |
| Prior bar extreme break (current confidence +0.06 condition) | 31 / 56 | 6 | 7 | 18 | -0.1570 % |
| Sweep bar extreme break | 48 / 56 | 10 | 14 | 24 | -0.0620 % |

The prior-bar variant blocks trades with a positive average (+0.0257 %),
and the K=2 variant keeps trades that lose more than the baseline
(-0.1684 % vs -0.0755 %). Only the sweep-bar-extreme variant keeps most
entries with a slightly better total (-0.0620 %), but it is a one-bar
confirmation, not a structure shift, and it still loses in W2 and W0.

Why pivot structure shift is silent: the setup sweeps a 25-bar extreme and
then allows one displacement bar. After a sweep of the low, that one bar
usually closes below the prior swing highs (mirror for SELL), so a close
beyond prior structure on the same bar is rare. Requiring more bars for the
shift would change the entry timing and is a different rule.

Decision: drop the structure-shift filter. The SMC rule stays as sweep,
rejection and next-bar displacement. No behaviour change, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.37 and the golden signals are
unchanged.

## 12. Phase A item 6 measurement — prior-session levels for pivot-breakout (2026-12-19)

Data: 21,000 EURUSDz H1 bars sorted chronologically (2023-08-01 to
2026-12-16). Return is the fixed 24-bar close-to-close change (signed for
SELL). Cost is 8 bp. Windows by entry bar: W0 14000-20999, W1 7000-13999,
W2 0-6999.

Baseline: the current pivot-breakout module (confirmed 15/15 pivots,
candle anatomy, false-break guard, structural stop with 2 ATR cap).

Candidate: when the pivot path returns HOLD, the same candle anatomy and
false-break guard are checked against the prior UTC day's high and low
(PDH/PDL). The stop sits beyond the 5-bar swing or the rejected level, under
the same structural guard and 2 ATR cap.

Baseline: 953 entries (W2 362 / +0.0051 %, W1 323 / -0.0568 %, W0 268 /
-0.0869 %, total -0.0417 %).

Candidate session steps: 11,324 HOLD (no level touched), 4,004 BUY break
candidates, 3,895 SELL break candidates, 389 BUY rejection candidates, 351
SELL rejection candidates. Refused: 1,204 false breaks, 4,643 over the
2 ATR cap, 151 wrong-side stops. Added entries that pass the cap: 2,641.

| Set | W2 n / net | W1 n / net | W0 n / net | Total n / net |
|---|---|---|---|---|
| baseline | 362 / +0.0051 % | 323 / -0.0568 % | 268 / -0.0869 % | 953 / -0.0417 % |
| added (PDH/PDL fallback) | 883 / -0.1383 % | 864 / -0.1089 % | 894 / -0.0767 % | 2641 / -0.1078 % |
| combined | 1245 / -0.0966 % | 1187 / -0.0947 % | 1162 / -0.0790 % | 3594 / -0.0903 % |
| added, break only | 740 / -0.1552 % | 721 / -0.1121 % | 759 / -0.0777 % | 2220 / -0.1147 % |
| added, rejection only | 143 / -0.0505 % | 143 / -0.0925 % | 135 / -0.0710 % | 421 / -0.0714 % |
| added, volume confirmed | 22 / -0.1687 % | 19 / -0.0012 % | 18 / +0.0751 % | 59 / -0.0404 % |
| added, break + volume confirmed | 16 / -0.2208 % | 9 / -0.0045 % | 8 / +0.0229 % | 33 / -0.1028 % |

Decision: drop prior-session levels for pivot-breakout. The candidate does
add 2,641 entries that pass the 2 ATR cap. But every added subset is net
negative in total, added entries lose in all three windows, and combined
net expectancy worsens from -0.0417 % to -0.0903 %. The tuning guide says
trade count is not the goal; expectancy is. No behaviour change, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.37 and the golden signals are
unchanged.

## 13. Data-order correction follow-up — Point 3 false-break guard recheck (2026-12-19)

The data-order bug in `scratchpad/bars.json` (section 8) also affected the
Point 3 decision in `docs/IMPLEMENTATION_PLAN_7_POINTS.md`. Re-measured on
the sorted bars with the shared 140-bar window, 21,000 bars, 24-bar fixed
return, 8 bp cost and the same window boundaries:

| Module | guard off n / net | guard on n / net | blocked n | blocked avg % |
|---|---|---|---|---|
| breakout | 534 / -0.0770 % | 534 / -0.0770 % | 0 | - |
| pivot-breakout | 1044 / -0.0372 % | 953 / -0.0417 % | 91 | +0.0105 % |

Pivot-breakout guard on vs off by window: W2 362 / +0.0051 % vs 391 /
+0.0177 %; W1 323 / -0.0568 % vs 347 / -0.0564 %; W0 268 / -0.0869 % vs
306 / -0.0856 %. On the reversed-order data the guard appeared to block
losing trades; on the corrected data it blocks 91 trades with positive
average net and makes net worse in every window. The Point 3 acceptance
test ("net result is not worse") fails, so the guard was removed from
pivot-breakout. The breakout guard blocks no entries on this file; it
stays because it has no measured effect.

This changes decisions, so `STRATEGY_SET_VERSION` is bumped to
2026-12-19.38. `tests/test_signal_parity.py`, `test_trading_golden.py`,
`test_strategy_setups.py` and `test_signal_contract.py` pass (52 tests)
without regenerating the goldens, so the golden inputs do not contain a
false-break block.

## 14. Point 2 re-measurement on sorted bars (2026-12-19)

History check: the 2026-12-17 Point 2 script already loaded the bars with
`sorted(BARS, key=lambda item: int(item[0]))`. It did not use `bars[::-1]`,
so the Point 2 measurement was not affected by the chunk-order bug. This
was confirmed by re-running the same method on sorted bars with the RSI
filter that was active on 2026-12-17 (BUY blocked when RSI(14) >= 80).
That run reproduces the old table exactly: baseline 110 / -0.0159 %,
HTF neutral-allowed 60 / +0.0112 %, strict 28, skip balanced 0.

Current-code re-run (2026-12-19): same method (560-bar trailing window of
closed H1 bars, closed 4H and 1D EMA20/50 stacks on the last 120 closed
buckets, 24-bar fixed return, 8 bp cost, EV gate and 2R check, month-based
windows W0 from 2025-10, W1 2024-09..2025-10, W2 2023-08..2024-09) on the
same 21,000 sorted EURUSDz H1 bars (2023-08-01 to 2026-12-16). The only
rule difference is that the RSI >= 80 BUY filter was removed after
2026-12-17, which adds 2 entries: one in W1 and one in W2.

| Variant | W0 n / net | W1 n / net | W2 n / net | Total n / net |
|---|---|---|---|---|
| Baseline, no HTF filter | 40 / +0.0364 % | 34 / +0.1094 % | 38 / -0.1785 % | 112 / -0.0144 % |
| HTF neutral-allowed, balanced kept | 18 / -0.0098 % | 22 / +0.1981 % | 22 / -0.1527 % | 62 / +0.0133 % |
| Skip balanced | 0 | 0 | 0 | 0 |
| HTF strict | 4 / +0.5100 % | 19 / +0.2081 % | 5 / -0.2514 % | 28 / +0.1692 % |

The old table's strict total (+0.0765 %) was an arithmetic error; the
weighted total of its own window rows is +0.1692 %. No rule change is
made here. The decision stands: keep the neutral-allowed HTF filter
(overall net goes from -0.0144 % to +0.0133 %, every window stays at 18+
trades), reject strict (W0 has only 4 trades), reject skip balanced (0
trades). `STRATEGY_SET_VERSION` stays at 2026-12-19.38.

## 15. Phase B item 7 measurement — real-series validation (2026-12-19)

Data: real EURUSDz bars recorded from the MT5 terminal
(Exness-MT5Trial10, `copy_rates_from_pos`) and saved in
`data/recorded/eurusdz_<tf>.json`. Six timeframes:

| tf | bars | span (UTC) | bars with spread > 0 | median nonzero spread |
|---|---:|---|---:|---:|
| 1d | 1,864 | 2021-01-03..2026-12-18 | 31 | 1.39 bp |
| 4h | 9,607 | 2021-01-03..2026-12-18 | 84 | 1.39 bp |
| 1h | 21,000 | 2023-08-03..2026-12-18 | 1,033 | 0.43 bp |
| 15m | 10,000 | 2026-07-27..2026-12-18 | 374 | 0.62 bp |
| 5m | 10,000 | 2026-11-02..2026-12-18 | 388 | 0.83 bp |
| 1m | 10,000 | 2026-12-09..2026-12-18 | 394 | 1.12 bp |

Each bar holds bid OHLC, volume and the broker spread in points; the spread
as a fraction of price is `spread_points * point / close`. The trial terminal
records zero spread on most bars, and its current quote spread is 6 points
(0.56 bp). Broker commission and a real ask-side fill are not in this
recording. The engine still uses the configured 8 bp fallback cost in the
EV gate, so the earlier 8 bp cost results still apply.

Method: `tools/strategy_bench.py` now has a `real_series()` section. It loads
the recorded files, cuts each into 160-bar windows (60-bar warm-up, 100
evaluations), ranks windows by the return t-statistic, and replays the same
engine loop on the flattest 2 windows, the strongest up-trend 2 windows and
the strongest down-trend 2 windows, using each bar's recorded spread. This is
the real-data counterpart of the synthetic flat/trend table in the tuning
guide.

Result (200 evaluations per cell, 3,600 evaluations total):

| Window | tf | BUY | SELL | entry rate |
|---|---|---:|---:|---:|
| real flat | all six | 0 | 0 | 0.0 % |
| real up-trend | 1d / 4h / 1h / 15m / 1m | 0 | 0 | 0.0 % |
| real up-trend | 5m | 1 | 0 | 0.5 % |
| real down-trend | all six | 0 | 0 | 0.0 % |

A wider stride scan of the same recorded files gave the same picture:

| tf | evaluations | BUY | SELL | entry rate | `trend` labels |
|---|---:|---:|---:|---:|---:|
| 1d | 602 | 0 | 0 | 0.00 % | 0 |
| 4h | 637 | 0 | 0 | 0.00 % | 0 |
| 1h | 698 | 1 | 0 | 0.14 % | 1 |
| 15m | 663 | 0 | 0 | 0.00 % | 0 |
| 5m | 663 | 0 | 0 | 0.00 % | 0 |
| 1m | 663 | 0 | 0 | 0.00 % | 1 |
| Total | 3,926 | 1 | 0 | 0.03 % | 2 |

The single 1h entry came in the `breakout` regime. `balanced` and `range`
dominate the labels on every timeframe (about 70-90 % together); `breakout`,
`volatile` and `transitional` are the rest; `trend` is almost never emitted.

Comparison with the current synthetic baseline (same bench run; tuning guide
section 5 baseline refreshed from it):

- Flat: synthetic 0.0 % entries on 1d/1h/1m; real flat windows 0.0 %. Holds.
- Trend: the synthetic trend series now give 0.0 % on every 1d and 1h cell.
  They trade on 1m: up-trend 2.7 % BUY, down-trend 1.4 % SELL, strong
  up-trend 21.8 % BUY and strong down-trend 24.1 % SELL. Real 1h trend windows
  give 0 entries in 400 evaluations; real 1m trend windows give 0 entries in
  400 evaluations. The only real bench entry is 1 BUY in 200 5m up-trend
  evaluations. The trend side does not hold where the synthetic baseline
  trades (1m).

Decision: the comparison is recorded, but the acceptance criterion is only
half met. The flat side holds; the trend side fails. On real EURUSDz the full
engine is almost silent (0.03 % entries over 3,926 evaluations), and the
classifier almost never emits `trend` (2 of 3,926 evaluations). The synthetic
trend entry rates do not transfer to real data. This still shows no edge.
No threshold or rule was changed here. The next step is to measure which gate
refuses the trend-window setups (regime label, module filters, quorum,
independence or the EV gate) before any filter is loosened; the tuning guide
rule forbids loosening a filter to raise trade count without expectancy
evidence.

## 16. Item 7 follow-up — gate that refuses the 1m trend windows (2026-12-19)

Prompted by section 15. Replayed the exact four 1m trend windows that
`tools/strategy_bench.py` picks: two up-trend and two down-trend, 160 bars
each (60-bar warm-up, 100 evaluations; 400 evaluations total). No threshold
was changed.

Windows (UTC):

| Direction | Start index | Span (UTC) | Window t-stat |
|---|---:|---|---:|
| up | 1,920 | 2026-12-11 07:08..09:47 | +2.23 |
| up | 5,280 | 2026-12-15 15:15..17:54 | +2.03 |
| down | 800 | 2026-12-10 12:23..15:02 | -2.47 |
| down | 2,240 | 2026-12-11 12:28..15:07 | -2.21 |

Regime labels over the 400 bars:

| Label | Bars |
|---|---:|
| range | 186 |
| balanced | 183 |
| transitional | 17 |
| breakout | 9 |
| volatile | 5 |
| trend | 0 |

Eligible 1m strategies per bar:

| Eligible | Bars | What is eligible |
|---|---:|---|
| 0 | 22 | transitional (17) + volatile (5): no 1m strategy declares these regimes |
| 1 | 378 | range 186 -> grid only; balanced 183 -> scalping only; breakout 9 -> momentum only |
| 2 or more | 0 | only `trend` allows scalping + momentum, and `trend` occurs 0 times |

First gate that refuses, in pipeline order:

| Gate | Bars | Share |
|---|---:|---:|
| regime label / eligibility (no eligible strategy) | 22 | 5.5 % |
| quorum — 0 directional votes | 296 | 74.0 % |
| quorum — 1 directional vote | 82 | 20.5 % |
| agreement threshold (< 0.35) | 0 | 0 % |
| independence | 0 | 0 % |
| EV gate | 0 | 0 % |
| 2R gate | 0 | 0 % |
| Entries | 0 | 0 % |

Module filters (only bars where the module is eligible):

| Module | Eligible bars | BUY | SELL | HOLD | Main HOLD reasons |
|---|---:|---:|---:|---:|---|
| scalping | 183 (balanced) | 43 | 21 | 119 | no micro EMA separation or volume impulse (119) |
| grid | 186 (range) | 6 | 8 | 172 | volatility percentile not compressed (99), inside the band (39), beyond the band without a turn or RSI (34) |
| momentum | 9 (breakout) | 0 | 4 | 5 | no histogram, ROC or VWAP agreement (5) |

Diagnosis: the blocker is the regime label, through eligibility and quorum.
On 1m the only regime with two eligible strategies is `trend` (scalping and
momentum). None of the 400 trend-window bars got the `trend` label. Every
bar had at most one eligible strategy, so the two-contributor quorum could
never be met. The one directional vote that did appear (82 bars) was always
alone. Independence, agreement threshold, EV gate and 2R gate were never
reached.

This does not prove the module filters are right or wrong. It shows the
quorum is the hard stop because the regime classifier does not label these
real windows as `trend`. No rule change here. Loosening the quorum is
forbidden (tuning guide). If the `trend` label thresholds are tested later,
measure them on real bars first, one knob at a time, and keep flat and
random-walk series at zero entries.

## 17. Phase B item 9 measurement — exit management bar-path replay (2026-12-19)

The trend-break and trailing rules already exist in
`app/services/position_management.py` (seven-point plan Point 5). They had
no bar-path measurement. New `tools/exit_replay.py` fills that gap.

Method: walk the recorded EURUSDz H1 bars (`data/recorded/eurusdz_1h.json`,
21,000 bars, 2023-08-03..2026-12-18) one bar at a time and call the real
`PositionManagementService.plan` state machine. The replay checks the
intrabar stop and take-profit first (stop wins when both levels touch in one
bar). At each bar close it applies break-even at 1R, 50 % partial at 2R,
trailing (fixed 1R or ATR mode), 1440-minute max hold and the optional
trend-break exit (close below EMA20 for a long). Entry is at the signal bar
close; exits start on the next bar. Cost is 8 bp per trade, the same as
earlier sections.

Entries are the trend-following setup from section 14 (560-bar trailing H1
window, closed 4H/1D EMA20/50 stacks with the neutral-allowed filter, EV
gate, 2R check, W0/W1/W2 windows): 62 candidate signals. Only one position
is open at a time, so signals that arrive while a trade is open are skipped:
37 trades for defaults and 39 for the trend-break variant.

| Variant | Window | n | net % | win % | avg bars | exits |
|---|---|---:|---:|---:|---:|---|
| defaults (trend break off, trail 1R) | W0 | 12 | -0.1190 | 25.0 | 17.3 | max hold 6, stop 5, target 1 |
| defaults | W1 | 14 | +0.0151 | 42.9 | 12.1 | max hold 5, stop 6, target 3 |
| defaults | W2 | 11 | -0.0993 | 27.3 | 10.6 | max hold 3, stop 6, target 2 |
| defaults | Total | 37 | -0.0624 | 32.4 | 13.4 | max hold 14, stop 17, target 6 |
| trend break on | W0 | 13 | -0.0975 | 15.4 | 8.5 | trend break 9, max hold 2, stop 1, target 1 |
| trend break on | W1 | 15 | +0.0106 | 26.7 | 7.0 | trend break 7, max hold 3, stop 2, target 3 |
| trend break on | W2 | 11 | -0.1138 | 18.2 | 8.1 | trend break 6, max hold 1, stop 3, target 1 |
| trend break on | Total | 39 | -0.0605 | 20.5 | 7.8 | trend break 22, max hold 6, stop 6, target 5 |
ATR-trail variants are identical to their R-trail counterparts (0 partial exits).

Findings:

- Trend-break exit: total net moves from -0.0624 % to -0.0605 % (+0.19 bp
  per trade). W0 improves, W1 gets worse (+0.0151 % -> +0.0106 %) and W2
  gets worse (-0.0993 % -> -0.1138 %). Win rate falls from 32.4 % to
  20.5 %, average hold falls from 13.4 to 7.8 bars, and 22 of 39 trades
  exit on trend break. Trade count rises from 37 to 39 because earlier
  exits free slots. The gain is mixed and small; all windows except W1
  stay net negative. Keep `trend_break_exit_enabled = False`.
- Trailing: no partial exit happened in any variant (0 of 37 / 0 of 39).
  The hard take-profit sits at about 2R, and the partial target is also
  2R. The take-profit closes the whole position before bar-close
  management can take the partial and start the trailing stop. ATR trail
  and 1R trail give identical results. Trailing is inactive in this
  wiring and is not validated by this replay. Keep `trailing_mode = "r"`.
  To measure trailing, resolve the 2R take-profit / 2R partial conflict as
  one separate change and replay it again.

Decision: item 9 is complete as a measurement. The rules are in place and
the bar-path replay can measure them. The measured evidence does not
support changing either default. No threshold or rule changed;
`STRATEGY_SET_VERSION` stays `2026-12-19.38`. The replay covers long
trend-following trades only (the module is long-only) and uses H1 high/low
paths with a conservative stop-first rule; it is not a profit claim.

## 18. Phase C item 10 measurement — pairs research (2026-12-19)

Method: `tools/pairs_research.py` on recorded EURUSDz and GBPUSDz H1 bars
(`data/recorded/eurusdz_1h.json`, `data/recorded/gbpusdz_1h.json`), 10,000
common bars from 2025-05-13 to 2026-12-18. It builds a log-price spread
with an OLS hedge ratio, estimates the half-life from an AR(1) fit, runs
an Engle-Granger ADF test on the spread, computes a rolling 100-bar
z-score, and compares the half-life with a cost payback estimate. Cost is
16 bp per round trip (two legs at 8 bp each).

Result: hedge ratio 1.228, spread std 0.0144, half-life 812 bars, ADF
t-statistic -1.98 (5% critical -2.86, not cointegrated), rolling z-score
-1.27, mean absolute spread change 4.0 bp per bar, cost payback 4.0 bars.
Verdict: reject. The pair is not cointegrated at the 5% level, so no
spread-trading module is added. The half-life and cost payback are not
compared because the cointegration test fails first.

Item 10 stays a research job. No engine module, no strategy registration,
and `STRATEGY_SET_VERSION` is unchanged.

## 19. Regime threshold tuning on real EURUSDz 1m bars (2026-12-19)

Method: `scratchpad/measure_1m_knob.py` and `scratchpad/measure_1m_entries.py`
on the four 1m trend windows used by section 16 (400 evaluations). One knob
changed at a time; all others stayed at their defaults. Flat and random-walk
series stayed at zero entries for every value tested.

TREND_TSTAT (baseline 3.0):
- 3.0: 0 trend labels, 0 entries.
- 2.5: 20 trend labels, 0 entries.
- 2.0: 53 trend labels, 2 entries, both negative (-0.05 % and -0.07 %).
- 1.5: 139 trend labels, 3 entries, all negative.

TREND_ADX (baseline 25.0, with TREND_TSTAT 3.0): 25, 20 and 18 all give
0 trend labels and 0 entries.

RANGE_TSTAT (baseline 2.5): 2.5, 2.0 and 1.5 give 0 entries.

Decision: no threshold changed. Lowering TREND_TSTAT creates entries, but
every measured entry is negative, so there is no expectancy evidence to
loosen it. `STRATEGY_SET_VERSION` stays `2026-12-19.38`.
