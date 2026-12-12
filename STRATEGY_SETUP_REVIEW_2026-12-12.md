# Strategy Setup Review — Ten Setups Against the Current Stack

Status: 2026-12-12. Review and plan only. No code changed.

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
  classifier never emits `low-volatility`. That half of the declaration is dead.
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
5. **SMC structure shift (#8), only after item 1–2.**
   Hypothesis: a sweep plus displacement plus a structure shift is a cleaner
   setup than a sweep plus displacement.
   Measure: bench sweep count, refusals, and the wrong-side refusals.
   Done when the module still produces entries. If it goes silent, drop it.
6. **Prior-session levels for pivot-breakout (#6).**
   Hypothesis: prior-day high/low is a stronger level than a 15/15 pivot alone.
   Measure: bench trigger count and the median stop distance under the 2 ATR cap.
   Done when it adds entries that pass the cap, or it is dropped.

### Phase B — evidence before any new strategy

7. **Real-series validation.** Run `tools/strategy_bench.py` on recorded bid/ask
   series for the instruments in use. This is item 2 in the tuning guide and it
   blocks every claim about edge, including the Phase A changes.
8. **Calibration.** Fill the 30-trade cells from paper trading. Do not lower the
   floor. Until this happens the EV gate runs on confidence, not on a measured
   probability, and that must stay visible in the UI.
9. **Exit management.** Add the trend-break and trailing exit rules (#1) once a
   bar-path replay can measure them. Before that, the rules would be untested
   text.

### Phase C — research-only extensions (new data and new risk model)

10. **Pairs (#9) as a portfolio research job, not an engine module.** Needs two
    synchronized series, a hedge ratio, a spread z-score, a cointegration test
    and two-leg costs. The existing portfolio pieces (`portfolio_evaluation.py`,
    correlation cap 0.85) are the right home. Reject it if the spread half-life
    is shorter than the cost payback.
11. **Carry (#10) as a swing overlay, not a signal.** Needs broker swap data and
    positions held for days. Until the executor manages holding time, this is a
    spreadsheet, not a feature.

### Phase D — presentation only

12. **Setup-quality bands.** If the 0–100 table is wanted in the UI, map the
    existing `|agreement|`, contributor confidence, `p_hit` and `ev_bps` to bands
    and label them as derived. Do not add a fifth gate. Do not let a band
    override the EV gate or the quorum.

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
