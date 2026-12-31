> **Historical audit snapshot.** This document was written on the date in its title against commit `53cb741` of `cdimabusinessent-byte/v4` (migration head `20261202_000022`, about 183 tests passing). It is preserved as reference. The current codebase is at commit `486e903` on branch `production-readiness` (migration head `20261230_000075`, about 308 tests passing). Several items listed below as open defects have since been resolved in code. See the "Reconciliation with current code" section at the end of this file and `PRODUCTION_READINESS_PLAN.md`. Statements here describe the state at the audit date, not the current code. Do not treat them as the current state of the project.

# Beacon V4 — Strategy and Trading-Signal Audit + Improvement Plan

**Scope:** `cdimabusinessent-byte/v4` at `53cb741`.
**Method:** read the full signal path (strategy modules, aggregator, multi-timeframe engine, pro-analysis gate, calibrator, decision policy, execution gates, backtest); ran the live engines on synthetic series (random walk, up-trend, down-trend, 280 closed-bar evaluations each) to measure real behaviour; checked config thresholds.

**Verdict:** the signal *plumbing* is good — a module contract, regime-weighted voting, a six-timeframe role engine, an execution gate, a Beta-Binomial calibrator and a durable attribution ledger. But the signal *content* is weak:

- On a **zero-drift random walk** the engine produced BUY on 44% of bars and SELL on 21%, HOLD on 35%. It trades noise.
- Confidence can only be 0.50–0.75, and the default entry gate is 0.50, so the gate almost never blocks.
- Two correlated EMA-crossover strategies (trend-following, scalping) are **never neutral** and dominate the vote (they agree 68% of the time, and each is BUY or SELL on 100% of bars).
- `supported_timeframes` and `suitable_regimes` are stored but **never enforced**, so "scalping" runs on daily bars and "trend-following" on 1-minute bars.

---

## 1. What exists (keep it)

| Layer | File | Role |
|---|---|---|
| Strategy modules | `app/domain/strategy/modules/*.py` | 11 strategies behind a `StrategyModule` protocol with a shared `StrategyContext` |
| Aggregator | `app/domain/strategy/engine.py` | Regime detection, regime weights, net-score vote, SL/TP combination |
| MTF engine | `app/services/multi_timeframe.py` | 1D→1M role hierarchy with veto rules |
| Pro-analysis gate | `app/domain/analysis/composition.py` | Session, VWAP, alignment, RR≥2, order-block checks |
| Calibrator | `app/services/strategy_attribution.py` | Beta-Binomial (Jeffreys) win probability per strategy |
| Decision policy | `app/services/decision_policy.py` | Confidence, closed candle, session, position checks |
| Attribution | `strategy_trade_attribution` | Signal→outcome ledger |
| Backtest | `app/services/trading.py` (`simulate_window`) | Costs, slippage, latency, walk-forward, Monte Carlo |

This is a solid skeleton. Nothing below asks for a rewrite.

---

## 2. Verified defects

### 2.1 The vote is dominated by two correlated, always-on strategies

Measured per-strategy output over 280 bars (1h, random walk, default strategy list):

| Strategy | BUY | SELL | HOLD |
|---|---|---|---|
| trend-following | 174 | 106 | **0** |
| scalping | 158 | 122 | **0** |
| multi-timeframe-confluence | 104 | 14 | 162 |
| grid | 83 | 113 | 84 |
| momentum | 57 | 49 | 174 |
| breakout | 19 | 9 | 252 |
| mean-reversion | 5 | 5 | 270 |
| smart-money-concepts | 0 | 4 | 276 |
| pattern-heuristic | 7 | 41 | 232 |
| pivot-breakout, sentiment-bias | 0 | 0 | 280 |

`trend-following` and `scalping` are the same idea (EMA fast vs slow) at two speeds. Both always take a side, including in a flat market. They agree on direction 190/280 (68%). The weighted vote therefore has a built-in long/short bias that depends only on micro noise, not on a real edge.

### 2.2 Confidence is not a probability, and it is bounded

`engine.evaluate()`:

```python
confidence = 0.5 + (min(1.0, abs(net_score)) * 0.25)   # -> 0.50 .. 0.75
```

- Floor 0.50 is "coin flip" but is reported and gated as if it were a probability.
- Ceiling 0.75 means no setup can ever look strong.
- Default gate `strategy_min_confidence_threshold = 0.5` (`app/config/__init__.py:88`) is below the floor → effectively disabled. The side thresholds (BUY 0.60 / SELL 0.30) are also inside the band.
- Calibration is applied *after* the action is chosen, so it changes reporting, not gating.

### 2.3 Timeframe and regime declarations are ignored

`STRATEGY_DEFINITIONS` declares `supported_timeframes` and `suitable_regimes` for each strategy. They are written to the registry and shown in the UI, but `evaluate()` never reads them. Every active strategy runs on every timeframe and in every regime. `pivot-breakout` needs 31+ bars and 15-bar pivots; on a 1m feed that is 30 minutes of "confirmation" — a different strategy from the 4h one.

### 2.4 Regime detection is a single-bar if/else

`_detect_regime()` returns `breakout | trend | range | volatile | balanced` from one bar's EMA gap and volume spike. No ADX, no slope, no volatility percentile, no hysteresis. On the random-walk series it labelled 245 bars `range` and 35 `trend`, then flipped between them. Regime weights only *boost*; nothing ever blocks a strategy in the wrong regime.

### 2.5 SELL is ambiguous, and short signals are mostly dead

`ARCHITECTURE.md` says a strategy SELL is `CLOSE_LONG`, not permission to open a short. When the account is flat:

- `trend-following` emits SELL 38% of bars, `scalping` 44%, `grid` 40%, `mean-reversion` 2%.
- `DecisionPolicy` blocks SELL with `NO_POSITION_TO_EXIT`.
- So a large part of the signal space can never be acted on, and mean-reversion (the natural short seller) is the one strategy that emits almost no SELL.

The signal contract must separate **open-short**, **close-long**, and **hold**.

### 2.6 `pivot-breakout` body logic is wrong

`_pivot_breakout()` uses `last_open = closes[-2]` (previous close, not open) and computes:

```python
wick_up = last_close - last_open          # this is the body, not a wick
if wick_up < 0 and abs(body_down) > abs(wick_up)
```

`StrategyContext` has no `opens` field, so candle anatomy cannot be evaluated correctly. The two "rejection vs continuation" branches can fire on the same candle shape. This strategy also never fired on the test series (0 signals in 280 bars), so its expected behaviour is untested in practice.

### 2.7 Two copies of the engine and two copies of the analysis service

- `app/services/strategy_engine.py` (691 lines) still contains the full original engine. `app/domain/strategy/engine.py` is the one `trading.py` uses. They duplicate regime weights, thresholds, EMA/MACD/ATR helpers, and the `StrategySignal` dataclass lives in the *services* module that the domain imports.
- `app/services/pro_analysis.py` (880 lines) duplicates `app/domain/analysis/composition.py` (650). `main.py` imports the services copy; `trading.py` and `api/market_intelligence.py` use the domain copy.

Any change to one copy will silently diverge in live vs legacy paths.

### 2.8 No costs, no expected value, no independence in the decision

- Spread, slippage and fees are modelled in the backtest, but the live signal never sees them.
- The 2.0R minimum is enforced only inside pro-analysis, not in the base engine.
- The weighted vote treats correlated strategies as independent evidence. Two EMAs agreeing is counted as two votes.
- Stops are `ATR × 1`, targets `ATR × 2` for every strategy, regardless of structure, timeframe or regime.

### 2.9 Other confirmed issues

- `sentiment-bias` reads a static env float (`NEWS_SENTIMENT_BIAS`); with no feed it is always HOLD. It is still in the default enabled list.
- `_safe_rsi()` returns 50 on short history, which reads as neutral instead of "unknown".
- `pattern-heuristic` uses arbitrary scales (`drift × 1000`, `vol × 200`, threshold ±0.45) with no validation.
- Calibration is per strategy only, not per (strategy, timeframe, regime), so a strategy that works in trends and fails in ranges reports one blended probability.
- `ml_override_strategy` allows an ML model to *replace* the rule direction. A meta-label should filter, never originate.
- No signal journal of the full feature snapshot, so a bad decision cannot be reproduced offline.

---

## 3. Improvement plan

Phases are ordered by risk and dependency. Each ends with a measurable gate.

### Phase 0 — Correctness and contract (≈1 week)

**Goal:** signals tell the truth before we make them smarter.

1. **New signal contract** (`app/domain/strategy/base.py`):
   ```python
   @dataclass(frozen=True)
   class Signal:
       strategy_id: str; timeframe: str; regime: str
       intent: Literal["OPEN_LONG","OPEN_SHORT","CLOSE","HOLD"]   # no bare BUY/SELL
       score: float            # -1..1 continuous, 0 = no view
       confidence: float       # 0..1, may be < 0.5; separate from score
       probability: float|None # calibrated, None until evidence exists
       entry, stop, targets: levels with structure basis
       expected_r: float       # (p*R_win - (1-p)*R_loss), net of costs
       cost_bps: float; horizon_bars: int
       features: dict[str, float]; reasons: tuple[str, ...]
   ```
2. **Remove the 0.5 floor**; allow an explicit `HOLD` with score 0. A strategy that has no view must say so. Fix `trend-following` and `scalping` to require separation (e.g. EMA gap > 0.2 ATR or slope alignment) before taking a side.
3. **Enforce `supported_timeframes` and `suitable_regimes`** in the aggregator; skip a strategy outside its declared context instead of voting with it.
4. **Split SELL semantics** into `CLOSE` vs `OPEN_SHORT`; only emit `OPEN_SHORT` for instruments the broker can short, and keep BEACON's "no naked short" policy explicit in config.
5. **Fix `pivot-breakout`**: add `opens` to `StrategyContext`, compute wicks from open/high/low/close, and add a fixture test for each of the four candle outcomes.
6. **Delete the duplicate engine**: one module registry in `app/domain/strategy/`, `StrategySignal` moved to the domain, compat imports from `app/services/strategy_engine.py` only. Same for `services/pro_analysis.py` → re-export from `composition.py`. Add `tests/test_signal_contract.py` and golden-fixture tests per strategy.

**Gate:** zero-signal and random-walk series produce HOLD on ≥85% of bars; no strategy emits an action outside its declared timeframe; one engine implementation resolves from both import paths.

### Phase 1 — Regime framework (≈1–2 weeks)

**Goal:** every strategy runs only where it has an edge.

1. New `RegimeClassifier` with a 3×3 grid: **trend up / trend down / range**, crossed with **vol low / normal / high**, using:
   - ADX(14) + DI spread for trend strength,
   - EMA(50) slope normalised by ATR for direction,
   - ATR percentile (100-bar) and Bollinger-width percentile for volatility,
   - variance ratio (Hurst proxy) for mean-reversion vs trend,
   - session (Asian / London / NY) as a separate tag, not a regime.
2. **Hysteresis**: a regime change needs 2 consecutive closed bars, so the label cannot flip every bar.
3. **Eligibility matrix** per strategy (e.g. mean-reversion: range + normal/high vol, ADX < 18; breakout: low/normal vol compressing then expanding; trend: ADX > 22 with slope agreement).
4. **Veto, not just weight**: a strategy outside its matrix contributes nothing. Keep soft weights only inside the allowed set.

**Gate:** on labelled synthetic data (constructed trend, range, and volatility regimes) the classifier is ≥80% accurate with ≤5 label flips per 100 bars; no strategy fires outside its matrix in a 10k-bar sweep.

### Phase 2 — Signal quality per strategy (≈2–3 weeks)

Make each strategy a *setup with trigger, filter and invalidation* rather than an indicator cross.

| Strategy | Upgrade |
|---|---|
| trend-following | Pullback to EMA20 in an established trend (HH/HL structure), ADX > 22, entry only within 0.5 ATR of EMA; stop below the last swing, not a fixed ATR |
| breakout | N-bar Donchian break with ATR buffer, volume z-score > 1, require a retest or a close beyond the level, avoid when volatility percentile > 90 |
| momentum | MACD histogram slope + ROC(10) agreement, price on the correct side of VWAP, no entry when histogram is falling |
| mean-reversion | Z-score vs VWAP/Bollinger (|z| > 2), RSI divergence optional, ADX < 18, time stop after N bars, never in a trend regime |
| scalping | Only 1m/5m, spread < 0.25 × ATR, volume impulse, hard max holding time |
| grid | ATR-scaled bands, range regime only, inventory-aware (no doubling into a breakout), hard stop at 2× band |
| SMC | Pivot liquidity sweep + displacement candle (body > 1.5 ATR) + unmitigated FVG; uses real opens |
| pivot-breakout | Fixed candle anatomy, pivot freshness (≤ 40 bars), volume oscillator as a *filter* only |
| sentiment-bias | Either a real feed with timestamped scores, or remove it from defaults |

**Confluence and independence:** compute the weighted vote with **correlation-aware weights**. Keep a rolling correlation matrix of strategy hit vectors; effective independent votes = `1 / Σ wᵢ²` style measure. Require at least 2 independent contributors (correlation < 0.5) before an entry is allowed. Cap total exposure when contributors are correlated (USD pairs share the USD leg).

**Costs and expected value:** using `ExecutionCostProfile` medians (already stored), compute:

```
EV_bps = p_hit × TP_bps − (1 − p_hit) × SL_bps − spread_bps − slippage_bps − fee_bps
```

Reject when `EV_bps < min_ev_bps` (default 2 bps or 0.25 × spread). This single change removes most of the noise trades.

**Levels:** stop = structure ± 0.5 ATR; TP1 = 1R (partial 50%), TP2 = 2R, TP3 = trailing after TP1; time stop per timeframe (e.g. 3 × horizon). Size from risk budget and stop distance (the position-sizing service already exists — connect it to the signal).

**Gate:** on 2 years of FX/crypto series, each strategy shows positive expectancy after modelled costs *inside its regime only*; EV-filtered entries cut trade count by ≥40% with no loss of expectancy.

### Phase 3 — Calibration and evidence (≈1–2 weeks)

1. Calibrate **per (strategy, timeframe, regime)** with Beta-Binomial on `strategy_trade_attribution`; require ≥30 closed trades and report the sample size with every probability.
2. Add **isotonic or Platt calibration** from raw score → probability once ≥200 samples exist; compare Brier score against the base rate and only publish the calibrated value when it improves.
3. Store the **feature snapshot and strategy-set version** on every signal so decisions can be replayed.
4. Governance: auto-suspend a strategy when live hit rate or slippage deviates from its scorecard (SPRT or a simple CUSUM). Today a strategy only leaves ACTIVE by manual review.

**Gate:** reliability diagram with ECE < 0.05 on out-of-sample trades; probabilities shown in the UI only with sample size and ECE.

### Phase 4 — Validation harness (≈2 weeks)

Extend `simulate_window` into a research harness:

- Purged, embargoed walk-forward; multiple-testing control (deflated Sharpe).
- Per-regime and per-session breakdown; MFE/MAE; time in market; turnover; capacity.
- Cost stress: 2× spread, 2× slippage; reject strategies that only survive at zero cost.
- Monte Carlo trade-order shuffle and bootstrap confidence intervals.
- **Benchmark comparison:** always report "always-long" and "random entry with the same stop" baselines. A strategy that does not beat random entry with identical risk is not a strategy.
- Shadow mode: log live signals without execution for 2 weeks and compare to the backtest distribution.

**Gate:** every activated strategy passes walk-forward, cost stress and a random-entry benchmark on two symbols and two regimes.

### Phase 5 — New signal sources (next quarter)

1. **Currency-strength index** across the FX basket for cross-sectional ranking; relative strength between pairs instead of 12 independent USD bets.
2. **Correlation-aware portfolio signal**: one position per currency leg, not per symbol.
3. **Session/liquidity features**: Asian-range breakout, London-open expansion, NY reversal window, hour-of-day volatility curves.
4. **Economic-calendar blackout**: block entries around high-impact events; replace the static sentiment float.
5. **ML as meta-labeler only** (López de Prado): primary rule signals stay authoritative; the model estimates `P(win | signal, features)`. Remove `ml_override_strategy` or restrict it to demo mode. Train with purged CV, and log feature drift.
6. **Microstructure proxies**: tick-volume delta, spread percentile, quote pressure where the broker exposes them.

### Phase 6 — Architecture and operations

1. One engine, one analysis service, one dataclass module; compatibility shims only.
2. Signal journal (append-only) with full features, version, regime, costs, EV — the basis for offline research and audits.
3. Version every strategy (`trend-following@2.1`) and stamp trades with the version; A/B one strategy per tenant or per paper account.
4. UI: signal card showing regime, contributors, independence score, EV after cost, and the exact block reason. The current card shows only a blended confidence.
5. A "no-trade" metric in the operations dashboard: signal rate, blocked reasons histogram, calibration drift.

---

## 4. Measured baseline vs target

| Metric | Current (measured) | Target |
|---|---|---|
| BUY/SELL rate on zero-drift random walk | 65% | ≤ 10% |
| Confidence range | 0.50–0.75 | 0.30–0.90 with explicit HOLD |
| Effective gate | never blocks at default 0.5 | blocks ≥ 40% of raw signals |
| Independent contributors required | 0 | ≥ 2 with correlation < 0.5 |
| Strategies always directional | 2 (trend-following, scalping) | 0 |
| Timeframe/regime declarations enforced | no | yes |
| Cost-aware EV filter | absent | EV > 0 after spread+slip+fee |
| Calibration granularity | per strategy | per strategy × timeframe × regime |
| Duplicate engine implementations | 2 engines, 2 analysis services | 1 each |

---

## 5. Order of work (summary)

| Week | Work | Gate |
|---|---|---|
| 1 | Signal contract, HOLD semantics, timeframe/regime enforcement, pivot fix, engine dedupe | random-walk HOLD ≥ 85% |
| 2–3 | Regime classifier + eligibility matrix + veto | ≥80% regime accuracy, no out-of-matrix fires |
| 3–5 | Strategy upgrades, independence + EV filter, structure-based levels | positive expectancy after costs per regime |
| 6–7 | Calibration, versioning, auto-suspend | ECE < 0.05, reversible suspensions |
| 8–9 | Validation harness, shadow mode, benchmarks | passes walk-forward + random-entry baseline |
| 10+ | Strength index, sessions, calendar, meta-label ML | only after the above gates are green |

**Do not add new strategies before Phase 0–2.** The current problem is not a lack of strategies; it is that the existing ones vote on noise and are never told when to stay out.

---

## 6. Phase 0 implementation log (2026-12-10)

Implemented, with the engine now living only in `app/domain/strategy/`:

1. **Eligibility enforced.** `StrategyEngine.is_eligible()` checks `supported_timeframes`
   and `suitable_regimes`; a strategy outside its declaration does not vote and is not
   counted. If nothing is eligible the engine returns HOLD with confidence 0.0
   (`regime-filter`).
2. **Abstention.** `trend-following` needs an EMA20/EMA50 gap of at least 1.0 ATR;
   `scalping` needs 0.25 ATR of gap and volume above its 20-bar average. Flat markets
   produce HOLD instead of a coin flip.
3. **Quorum and confidence.** A directional action needs two contributing strategies, or
   one strong one (confidence ≥ 0.60) when it is the only eligible strategy. Confidence is
   now `|weighted agreement| × mean contributor confidence`, range 0.0–0.99, with no 0.5
   floor. `DIRECTIONAL_AGREEMENT_THRESHOLD` is 0.35.
4. **Candle anatomy.** `StrategyContext.opens` added; `pivot-breakout` decides from real
   open/high/low/close via `resolve_pivot_action()` (rejection wick vs confirmed break,
   volume gate first). Four unit fixtures cover the outcomes.

Measured on the same fixed synthetic series (220 closed bars):

| Series / timeframe | Before BUY/SELL/HOLD | After BUY/SELL/HOLD |
|---|---|---|
| random walk, 1h | 59.5 / 25.5 / 15.0 % | 6.4 / 3.2 / **90.5** % |
| up-trend, 1h | 97.3 / 0.0 / 2.7 % | 10.5 / 0.5 / 89.1 % |
| down-trend, 1h | 0.0 / 100.0 / 0.0 % | 0.0 / 10.9 / 89.1 % |
| confidence range, 1h | 0.503 – 0.750 | 0.000 – 0.950 |

Gate from the plan: random-walk HOLD ≥ 85 % — **met (90.5 %)**. Cost of this step: trend
entries are rarer, because on this data only one or two strategies are eligible per
regime. Phase 1 (ADX-based regime classifier) and Phase 2 (strategy upgrades, so more than
one trend strategy can corroborate) are what restore trend participation. On 1m and 1d
this synthetic set produces no entries at all: only one strategy is eligible and its
confidence stays below 0.60.

`tests/test_signal_contract.py` (23 tests) covers eligibility, abstention, the 85 % gate,
the confidence range, trend direction and the pivot fixtures. The golden signal file was
regenerated on purpose. Full suite: 254 passed, 13 skipped.

### Review follow-up (same day)

1. **Fallback signals are now fenced off.** `regime-filter`, `governance-hold` and
   `fallback-rsi` are listed in `NON_STRATEGY_SIGNAL_NAMES` (`app/domain/strategy/types.py`).
   The engine returns them in `all_strategies` only, with `selected_strategies=[]`, so
   calibration gets an empty list. `StrategyAttributionService.record_entry` and
   `StrategyProbabilityCalibrator.probabilities` / `is_calibrated` also drop those ids
   defensively. Fixed a real bug found here: `is_calibrated(["regime-filter"])` returned
   `True` because every id was skipped and the loop fell through to success.
2. **Scalping may not act alone — decided: no.** The single-contributor exception is
   removed; a directional action always needs two strategies. 1m declares only scalping,
   so 1m stays flat until a second 1m strategy exists (Phase 2). 5m and 15m still trade,
   because scalping is corroborated by momentum or grid there. Measured on 220 bars:
   5m flat 92.7 % HOLD, 5m trend 83.2 % HOLD, 15m flat 89.5 % HOLD, 15m trend 82.7 % HOLD.

`tests/test_signal_attribution_guard.py` (3 tests) covers the fence and the calibrator fix.
Full suite after the review: **258 passed, 13 skipped**.

### 1m coverage (same day)

1m had only scalping, so it could never reach the two-contributor quorum.

- `momentum` now declares `1m` (regimes trend, breakout) and `grid` declares `1m`
  (regimes range, low-volatility). 2 to 3 strategies are now eligible on 1m.
- The two-contributor rule is unchanged.
- **Spread guard**: `StrategyContext.spread_pct` and
  `StrategyEngine.evaluate(..., spread_pct=None)` were added. Scalping refuses when
  `spread_pct > 0.25 × atr_pct`, because the edge cannot pay the cost. The live trading
  snapshot reads bid/ask once on the 1m path only and passes the value; other timeframes
  and the analyzers pass nothing, so their behaviour is unchanged.

Measured on 220 bars, 1m, three spread values:

| Series | no spread | 1 bp | 4 bp | 10 bp |
|---|---|---|---|---|
| flat HOLD | 92.7 % | 92.7 % | 96.8 % | 100 % |
| up BUY | 9.5 % | 9.5 % | 7.3 % | 0 % |
| down SELL | 8.2 % | 8.2 % | 5.9 % | 0 % |

1m now produces signals in trends and stays flat in ranges, because `grid` still has no
range partner on 1m (`mean-reversion` does not declare 1m). Declaring `mean-reversion` for
1m (regimes range) would close that gap; it is not done yet.

`tests/test_scalping_cost_guard.py` (5 tests) covers the 1m declarations, the spread
rejection, the pass-through and 1m BUY coverage. Full suite: **263 passed, 13 skipped**.

### Phase 1 — regime framework (same day)

New `app/domain/strategy/regime.py` with `RegimeClassifier` and `RegimeState`:

- **Inputs:** Wilder ADX(14) with +DI/-DI, EMA20/EMA50 side, EMA50 slope, ATR percentile
  over 100 bars, ATR expansion ratio, volume spike, and the drift signal-to-noise ratio
  (`mean return / (stdev / sqrt(n))` over up to 100 bars).
- **Labels** stay in the existing vocabulary, so strategy declarations and the UI do not
  change: `trend`, `breakout`, `volatile`, `range`, `balanced`, plus `transitional` while a
  change is unconfirmed.
- **Rules:** `trend` needs ADX ≥ 25, an EMA/DI side and |t| ≥ 3. `breakout` needs a volume
  spike with ATR expansion. `volatile` needs ATR ≥ p90 and ≥ 1.3× its 100-bar mean. `range`
  needs |t| < 2.5 with ADX < 25.
- **Hysteresis:** a change needs two consecutive closed bars; otherwise the established label
  is kept, or `transitional` when neither label has two bars. The classifier is stateless, so
  a backtest replay produces the same labels.
- The old single-bar `_detect_regime()` and `_volatility_pct()` helpers are deleted. The
  engine reads `self.regime_classifier`.

Gate results on labelled synthetic data (trend up, range, trend down, range; 50-bar warm-up
after each boundary, 350 scored bars):

| Gate | Target | Measured |
|---|---|---|
| Regime accuracy | ≥ 80 % | **85.7 %** |
| Regime flips per 100 bars (transitional ignored) | ≤ 5 | **1.9** |
| Strategy fires outside its declared matrix | 0 | **0** (enforced by `is_eligible`, asserted in tests) |

Signal effect of the new labels (same series as before):

| Series / timeframe | Before (Phase 0) | After (Phase 1) |
|---|---|---|
| random walk, 1h | 6.4 / 3.2 / 90.5 % | 1.8 / 3.6 / **94.5** % |
| up-trend, 1h | 10.5 / 0.5 / 89.1 % | 8.2 / 0.9 / 90.9 % |
| down-trend, 1h | 0.0 / 10.9 / 89.1 % | 0.0 / 10.9 / 89.1 % |
| random walk, 1m | 5.0 / 2.3 / 92.7 % | 0.0 / 0.0 / 100 % |

Note: the variance ratio is computed and reported in `RegimeState`, but it does not gate the
label. Its first version was numerically unstable on smooth series (a pure trend read 0.26);
the corrected version still does not separate the synthetic regimes better than ADX plus the
t-statistic, so it stays informational until real data shows otherwise.

`tests/test_regime_classifier.py` (7 tests) covers trend, range, random-walk behaviour, the
two-bar rule, the accuracy and flip gates, and the engine wiring. Golden signals were
regenerated on purpose. Full suite: **269 passed, 13 skipped**.

### Phase 2 — strategy setups (same day)

Each strategy is now a setup with a trigger, a filter and an invalidation. The maths changed
on purpose; the numbers before are the Phase 1 engine.

| Strategy | Before | Now |
|---|---|---|
| trend-following | EMA20/EMA50 gap > 1 ATR | EMA stack + ADX ≥ 22 + higher highs/higher lows, 0.75–3 ATR pullback from the 10-bar extreme, EMA20 reclaim and prior-bar break, stop beyond the swing |
| breakout | price within 3 ticks of the 40-bar extreme | close beyond the 40-bar Donchian level plus 0.1 ATR, volume z-score ≥ 1, volatility percentile < 90 (measured before the break bar), retest adds confidence |
| momentum | any positive MACD histogram with volume > 1.1× | rising histogram (falling is blocked), plus ROC(10) or VWAP agreement |
| mean-reversion | RSI 32/68 and one Bollinger band | \|z\| ≥ 2 against the 20-bar basis, RSI confirmation, ADX < 18, 20-bar time stop |
| grid | any print beyond one step from the mean | ATR-scaled band (1 ATR), turn-back trigger with RSI, volatility percentile < 90, hard stop at 2× band |

Deviation from the audit plan: it asked for trend entries within 0.5 ATR of EMA20. On the
test series price sits a median **3.7 ATR** from EMA20, because a 20-bar EMA lags the drift,
and only **1.8 %** of bars are inside that band. The pullback is therefore measured from the
10-bar extreme, with the EMA20 reclaim as the filter.

Engine behaviour after the change (same synthetic series, 220 evaluations each):

| Series | 1h before | 1h after | 1m before | 1m after |
|---|---|---|---|---|
| random walk, BUY / SELL / HOLD | 1.8 / 3.6 / 94.5 % | **0.0 / 0.0 / 100 %** | 0.0 / 0.0 / 100 % | 0.0 / 0.0 / 100 % |
| up-trend, BUY / SELL / HOLD | 8.2 / 0.9 / 90.9 % | 0.5 / 0.0 / 99.5 % | 7.3 / 7.3 / 85.5 % | 16.4 / 0.5 / 83.2 % |
| down-trend, BUY / SELL / HOLD | 0.0 / 10.9 / 89.1 % | 0.0 / 1.8 / 98.2 % | 7.7 / 8.2 / 84.1 % | 0.0 / 21.8 / 78.2 % |

Two consequences to keep in mind:

1. The 1h trade count fell by about 80 %. That is the two-contributor rule plus the stricter
   setups. The audit gate for this step (positive expectancy after costs inside each regime)
   **was not measured**: there are no broker fills and no real series in this workspace.
2. The 1d timeframe stays flat. No strategy that declares 1d produces a setup on the test
   series; 1d needs its own coverage review.

`tests/test_strategy_setups.py` (6 tests) covers the pullback entry and structure stop, the
breakout volume/level filters, the mean-reversion trend veto, the grid band and stop, a flat
engine on a random walk for 1m/1h/1d, and trend-aligned engine trades. Golden signals were
regenerated on purpose. Full suite: **275 passed, 13 skipped**.

#### Cost-aware EV gate (same day)

`StrategyEngine.evaluate(..., cost_bps=None)` now computes, after the action and levels are
chosen:

```
EV_bps = p_hit × TP_bps − (1 − p_hit) × SL_bps − cost_bps
```

and blocks the entry when `EV_bps < max(2, 0.25 × cost_bps)`. The decision carries `ev_bps`
and `block_reason` so the block is visible without re-running the engine.

- `cost_bps` is a round-trip cost. When the caller does not pass one, the engine uses
  `backtest_spread_bps + backtest_slippage_bps` (5 + 3 = 8 bp by default).
- On 1m the live path passes `spread_pct × 10000 + backtest_slippage_bps`, so the live spread
  sets the gate.
- `p_hit` is the **mean contributor confidence**, not a calibrated probability. Phase 3
  replaces it with a measured hit rate; until then the gate is a cost floor, not a forecast.

Effect (same series, 220 evaluations):

| Series | Before the gate | After the gate |
|---|---|---|
| 1m up-trend, BUY | 16.4 % | **2.7 %** (−83 %) |
| 1m down-trend, SELL | 21.8 % | **1.4 %** (−94 %) |
| 1h up-trend, BUY | 0.5 % | 0.5 % |
| 1h down-trend, SELL | 1.8 % | 1.8 % |
| random walk, 1m / 1h | 0.0 % | 0.0 % |

The 1m trade count fell by 83–94 %, well past the audit's ≥40 % target. The other half of
that gate — *no loss of expectancy* — **was not measured**, because there is no fill data.
That measurement needs Phase 4 (validation harness) on real series.

`tests/test_ev_gate.py` (3 tests) covers the block and its reason at high cost, a positive EV
at low cost, and the configured cost fallback. Full suite: **278 passed, 13 skipped**.

#### Correlation-aware contributors (same day)

Two strategies that vote together are one view counted twice. The engine now measures it.

- `app/domain/strategy/independence.py` replays a strategy over the last **20 bars** and turns
  its votes into a vector (BUY +1, SELL −1, HOLD 0). Pearson correlation between two vectors
  gives the dependency.
- The replay is stateless: it uses only the series the caller passed. A decision stays a pure
  function of its inputs, so tests and golden signals stay deterministic.
- An entry needs **one pair** of supporters whose absolute correlation is below **0.5**. If
  every pair is at or above it, the entry is blocked and `block_reason` says which strategies
  move together. `StrategyDecision.independence` carries the pairs and their correlations.
- A flat vote vector has no Pearson correlation. A strategy that only ever votes one way is
  counted as fully dependent on another voter on the same side.

Cost: the replay runs only after the quorum and agreement checks pass, so it costs nothing on
bars that do not propose an entry.

Effect (same seeded series, 220 evaluations, gate on versus off):

| Series | 1h before | 1h after | 1m before | 1m after |
|---|---|---|---|---|
| flat | 0.0 / 0.0 % | 0.0 / 0.0 % | 0.0 / 0.0 % | 0.0 / 0.0 % |
| up-trend | 0.5 / 0.0 % | 0.5 / 0.0 % | 2.7 / 0.0 % | 2.7 / 0.0 % |
| down-trend | 0.0 / 1.8 % | 0.0 / 1.8 % | 0.0 / 1.4 % | 0.0 / 1.4 % |
| strong up-trend | 0.0 / 0.0 % | 0.0 / 0.0 % | 21.8 / 0.0 % | **20.9 / 0.0 %** (2 blocked) |
| strong down-trend | 0.0 / 0.0 % | 0.0 / 0.0 % | 0.0 / 24.1 % | **0.0 / 22.7 %** (3 blocked) |

(BUY / SELL percentages. Same result at a 1 bp 1m spread.)

On the 1m strong up-trend, 10 seeds: **516 → 495** entries, **21 blocked**. The highest
correlation seen was 1.0, and the only 1m pair is `scalping` + `momentum`, which reach +0.67
in a fast trend. On 1h the only pair is `trend-following` + `momentum`, at 0.00 to +0.39, so
the rule never blocks a 1h entry on these series.

Reading: the rule is a small trim (about 4 % of 1m entries) on synthetic data, because the
stricter setups already removed most entries. It will matter more once more 1m strategies
vote. The audit's second half of this item — capping weight when contributors are correlated
instead of blocking — is **not done**: a blocked entry has no weight to cap.

`tests/test_contributor_independence.py` (6 tests) covers the correlation maths, the flat-vector
fallback, a blocked correlated pair, a passing independent pair, and the one-contributor case.
Golden signals did not change. Full suite: **284 passed, 13 skipped**.

#### 1d coverage (same day)

The 1d timeframe was flat on every series. The cause was not a threshold: only
`trend-following` ever voted on 1d, and `sentiment-bias` holds without a manual bias, so
the two-contributor rule blocked every entry. `trend-following` did vote (7 BUY on the
up-trend, 9 SELL on the down-trend), and all of them were dropped by the quorum.

`momentum` now declares 1d. Effect on the same series (220 evaluations):

| Series | 1d before | 1d after |
|---|---|---|
| flat | 0.0 / 0.0 % | 0.0 / 0.0 % |
| up-trend | 0.0 / 0.0 % | **0.5 / 0.0 %** |
| down-trend | 0.0 / 0.0 % | **0.0 / 1.8 %** |
| strong up-trend | 0.0 / 0.0 % | 0.0 / 0.0 % |
| strong down-trend | 0.0 / 0.0 % | 0.0 / 0.0 % |

`breakout` was tested for 1d as well and never voted, because no 1d bar in the sample was
labelled `breakout` or `volatile`, so it was not added. The strong trends stay flat: the
pullback depth exceeds 3 ATR in a fast drift, and momentum alone cannot reach the quorum.

Caveat: the bench series is timeframe-agnostic, so the 1d numbers equal the 1h numbers.
They prove coverage, not a daily-bar edge. `STRATEGY_SET_VERSION` moved to `2026-12-10.2`,
and the goldens were regenerated on purpose. `tests/test_timeframe_coverage.py` (2 tests)
checks the two-strategy rule per timeframe and the 1d trend/flat behaviour. Full suite:
**301 passed, 13 skipped**.

#### Structure stops for the legacy strategies (same day)

`smart-money-concepts`, `pivot-breakout` and `sentiment-bias` took their stop and target
from `_build_signal`: a fixed 1 ATR stop and 2 ATR target. They now lean on the structure
the setup is built on, with the target at 2R.

| Strategy | Stop level | Median stop before | Median stop after | Votes |
|---|---|---:|---:|---:|
| smart-money-concepts | beyond the liquidity-grab wick | 1.00 ATR | 0.96 ATR (0.56–1.49) | 18 |
| pivot-breakout | beyond the 5-bar swing, or the rejected pivot | 1.00 ATR | no trigger on the bench | tests |
| sentiment-bias | beyond the 10-bar swing | 1.00 ATR | 0.80 ATR (0.50–1.98) | 515 of 1100 |

The SMC median barely moves, but the level does: it now follows the wick that grabbed the
liquidity instead of a fixed offset. The sentiment stop roughly doubles, because a 10-bar
swing is usually farther than 1 ATR.

Two guards came out of the work, both in the shared builder so every strategy gets them:

- **Risk cap.** A stop more than 2 ATR from the entry is refused. Before the cap,
sentiment-bias reached 10.45 ATR; 585 of its 1100 bench signals now stand aside, and the
largest accepted stop is 1.98 ATR. On the pivot series a 1 % jump bar produced a 3.7–6 ATR
stop, which is not a trade.
- **Wrong-side guard.** The old code could place the stop on the winning side of the entry
when the break had already run past its level. That is now a HOLD.

The engine signal mix on the bench is unchanged: these three rarely contribute an entry
(sentiment holds without a manual bias; SMC and pivot need a specific sweep or break).
`pattern-heuristic` and `multi-timeframe-confluence` keep fixed levels; they are
experimental and produce no bench entries.

`tests/test_structure_stops.py` (7 tests) covers the level maths, the shared guards, the SMC
grab wick, the sentiment swing and cap, the pivot 2 ATR bound and the chase refusal.
`STRATEGY_SET_VERSION` moved to `2026-12-10.4`. Goldens did not change. Full suite:
**308 passed, 13 skipped**.

#### Entry upgrades for the last three strategies (same day)

The audit's Phase 2 table asked these three for a trigger, a filter and an invalidation,
like the five core setups. They now have one:

| Strategy | Trigger | Filter | Invalidation |
|---|---|---|---|
| smart-money-concepts | sweep of the 25-bar extreme, close back inside | displacement bar: body ≥ 0.4 ATR, close in the outer 40 % | beyond the sweep wick |
| pivot-breakout | confirmed pivot break with candle anatomy | pivot ≤ 40 bars old; volume adds 0.06 confidence | beyond the 5-bar swing or the rejected pivot |
| sentiment-bias | manual bias beyond ±0.25 | price beyond the 50-bar EMA and last bar following through | beyond the 10-bar swing |

Effect on 1100 bench evaluations per strategy, with the reasons for standing aside:

| Strategy | Before | After | Main refusal |
|---|---:|---:|---|
| smart-money-concepts | 18 | **1** | 17 of 18 sweeps fail the displacement test |
| pivot-breakout | 0 | **18** | stale pivots 95, risk cap 20, wrong side 3 |
| sentiment-bias (bias 0.6) | 515 | **18** | structure filter 641, risk cap 441 |

Two deviations from the audit plan, both deliberate:

- The SMC unmitigated fair-value gap is **not** implemented; a gap-detection pass does not
exist, so displacement is the hard filter and a close beyond the prior bar adds 0.06
confidence.
- There is no timestamped sentiment feed in the workspace. The manual bias stays and is
filtered by structure instead of being removed.

The SMC rate (1 in 1100) is very low: its sweep is rare (18 of 1100) and displacement
rejects 17 of those 18. Whether that is right cannot be decided on a random-walk bench, so
no filter was loosened to raise the count.

Bench stops after the change (median, ATR): SMC 1.31 (1 vote), pivot 1.32 (0.81–1.95),
sentiment 1.37 (0.92–1.89). Engine signals and goldens did not change; these strategies
contribute an entry only in rare regimes. `tests/test_signal_contract.py` now expects volume
to be a filter, not a gate. `STRATEGY_SET_VERSION` moved to `2026-12-10.5`. Full suite:
**308 passed, 13 skipped**.

## 7. Phase 3, first item: calibration foundations

Goal: replace mean contributor confidence in the EV gate with a measured hit rate per
strategy and regime. What exists now after two commits:

**Ledger (`d0d7aee`)**

- Attribution rows carry `hit_target` (did the exit reach the planned take profit),
  `net_positive` (did the row finish above zero), the entry levels and
  `strategy_version`. Both labels are stored; the gate reads `hit_target`.
- `record_entry` writes the trade's own side. Before, only BUY rows existed, so every
  short was invisible to calibration.
- `close_open` labels only the entry that exited. Before, a close on one position closed
  every open row for the symbol, so a later entry inherited another trade's outcome.
- One migration: `20261210_000023_strategy_outcome_labels`.

**Estimator and gate (`36441f8`)**

- `cell_estimates()` counts closed rows per `(strategy, timeframe, regime, version)` and
  returns the Jeffreys posterior plus the sample size and whether it is measured or
  neutral. Rows from another rule-set version are ignored.
- Policy, as chosen: **all-or-nothing**. The engine uses the measured rate only when every
  contributing strategy has 30 closed trades in the current cell. Otherwise it keeps mean
  confidence. There is no shrinkage across regimes.
- `StrategyEngine.evaluate(..., p_hit_by_strategy=None)` uses the mean of the supporters'
  measured rates. The decision records `p_hit`, so a block can be audited.
- `app/services/trading.py` builds the cells from the active strategies for the current
  timeframe and regime. Test doubles without a classifier skip calibration.

**Measured effect.** None yet, by design. A synthetic replay labelled each engine entry by
walking forward to the TP or the stop:

| Series | Cell | Samples | Hit rate | Entries kept |
|---|---|---:|---:|---|
| 1m strong up-trend, 10 seeds | momentum, trend | 455 | 100.0 % | 455 / 455 |
| 1m strong up-trend, 10 seeds | scalping, trend | 455 | 100.0 % | 455 / 455 |
| 1h up-trend, 4 seeds | momentum, trend | 12 | 91.7 % | 12 / 12 (cell not full) |
| 1h up-trend, 4 seeds | trend-following, trend | 12 | 91.7 % | 12 / 12 (cell not full) |
| 1m flat | — | 0 | — | 0 |

The 100 % is the drift, not the strategy: at 0.20 % per bar, a 2-ATR target inside 20 bars
is almost certain. That is why a synthetic hit rate cannot calibrate anything. The 1h cells
have 12 samples, below the 30 floor, so the gate stays on mean confidence.

**Label source (same day).** The first version took `hit_target` from the exit fill, so a
stop touched inside a bar and recovered counted as a hit. The label now uses, in order:

1. the bar path, when the caller passes the bars of the position's life. A bar that
touches both levels counts as a stop;
2. the management state, which now records `target_reached_at` and `stop_reached_at` from
the first cycle that saw each level. The earlier timestamp decides;
3. the exit fill, as the last resort.

Migration `20261210_000024_position_level_observations` adds the observation columns. The
management loop calls `observe()` before it plans an action. Remaining limit: the loop sees
one price per cycle, so a spike between cycles is invisible unless bars are supplied.

**Still needed:** real or paper trades to fill the cells; a tick-level label if a spike
between cycles must count; and the reliability plot from the audit gate (ECE < 0.05).
The new tests are in `tests/test_strategy_outcome_labels.py` (9) and
`tests/test_cell_calibration.py` (6). Full suite: **299 passed, 13 skipped**.

## 8. Keeping the result: the tuning guide

`repo/STRATEGY_TUNING_GUIDE.md` is the working document for future tuning. It records, for
every strategy and every engine-level rule, the current setting and the measurement that
puts it there. It also gives the change procedure: one knob, bench before and after, gates,
goldens only when decisions must change, numbers in this audit, one commit per step. It
lists the known mistakes and their fixes, so a later change does not repeat them, and it
sets the way forward in priority order with an acceptance test for each item.

Two scripts make the procedure repeatable and are now in the repository:

- `repo/tools/strategy_bench.py` reproduces the baseline tables above (signal mix, the
  independence rule on and off, ten seeds). Its output is markdown for this document.
- `repo/tools/gen_golden.py` regenerates `tests/golden/signal_golden.json`. The port is
  verified: the file it writes is identical to the committed golden.

## 9. What I did not do

- No production or paper-trading data was available; measurements use synthetic series with a fixed seed.
- Apart from the Phase 0 log in section 6, this is an audit and a plan. Phases 1–6 are
  not implemented.
- Broker-side short capability, real spreads and MT5 tick data were not exercised.

## 10. Follow-up: SMC displacement on the bar after the sweep

Rule set `2026-12-10.6`.

**Hypothesis.** The SMC displacement test rejects almost every sweep because it runs on the
sweep bar. That bar holds the long wick that made the liquidity grab, so its close sits near
one edge of a wide range and the close-position test can hardly pass. Measure the
displacement on the next bar instead, and keep the stop beyond the sweep wick and the 2 ATR
cap.

**Change.** `smart_money_concepts.py` now finds the sweep on bar −2 (25-bar range ending on
bar −3, close back inside) and tests displacement on bar −1. Body ≥ 0.4 ATR and close in the
outer 40 % of that bar's range, the same thresholds as before. The stop level is unchanged:
the sweep wick on bar −2. `tests/test_structure_stops.py` builds a series with the sweep on
bar −2 and the displacement on bar −1.

**Measured on `tools/strategy_bench.py`, 1h series, 1100 evaluated bars.**

| Stage | Before (test on sweep bar) | After (test on next bar) |
|---|---|---|
| Sweeps found | 18 | 18 |
| Pass the displacement test | 1 | 5 |
| Refused by the wrong-side guard | 0 | 4 |
| Directional votes | 1 | 1 |
| Stop distance (ATR) | 0.96 | 0.87 |

The displacement filter is the part that was too tight, and it is now 5 times looser on the
same sweeps. The vote count does not rise, because 4 of the 5 passing setups have already
traded back through the wick on the displacement bar. The stop would sit on the winning side
there, so the shared guard refuses them. That refusal is correct: the sweep failed. The 2 ATR
cap is unchanged, and the one vote keeps a 0.87 ATR stop.

The signal mix, the independence table and the ten-seed block are unchanged (516 entries
before correlation, 495 after, 21 blocked). Full suite: **308 passed, 13 skipped**. The
goldens did not change: `tools/gen_golden.py` writes the committed file byte for byte.

**Not measured:** real series (item 2). The SMC rate of 1 vote per 1100 bars is still too low
to call it a working contributor, and loosening it further is a separate step that needs real
data first.
---

## Reconciliation with current code (2026-12-31)

The Phase 0-2 work described in sections 6 and 7 of this audit **is implemented** in the current code:

- Eligibility, abstention, two-contributor quorum, confidence range, candle anatomy (`opens`).
- Regime classifier with hysteresis (`app/domain/strategy/regime.py`).
- Strategy setups for trend-following, breakout, momentum, mean-reversion, grid, smart-money-concepts, pivot-breakout, sentiment-bias.
- Cost-aware EV gate and correlation-aware contributor independence.
- Structure stops with a 2 ATR risk cap; 1m, 5m, 15m and 1d coverage.
- Calibration foundations: outcome labels, per-cell `p_hit`, migration `20261210_000023` and `20261210_000024`.

Phases 3-6 (calibration evidence, validation harness, new signal sources, architecture/ops) remain future work. The audit's measured tables are from synthetic series on the audit date; real-series expectancy (the Phase 2 gate) is still not measured. Current migration head is `20261230_000075`; test count is about 308 passing.

Cross-reference: `STRATEGY_TUNING_GUIDE.md`, `docs/USER_STRATEGY_ON_MT5_PLAN.md`.
