# Implementation plan — seven trading-quality points

> **RECONCILED 2026-12-29 — the 2026-12-17 "Today" table is a historical baseline; several points are now built.** Verified in code: **Point 1** macro bias (`app/services/macro_data.py`, migrations `20261217_000039_macro_snapshots` and `000040_macro_events`, `MACRO_BIAS_ENABLED`, `FRED_API_KEY`, `macro_bias_*` settings). **Point 2** higher-timeframe trend alignment filter in `trend_following.py` (`htf_trend` blocks the opposing side; regime gating already existed). **Point 3** false-break guard in `breakout.py`/`pivot_breakout.py` and a pullback path in `trend_following.py`; a separate no-chase guard is not verified. **Point 4** central `min_reward_risk_ratio` (default 2.0) and R:R output in `app/domain/strategy/engine.py`. **Point 5** position management with saved exit policy, short-side handling, ATR trail, trend-break exit, and `use_auto_exit_plan` (`app/services/position_management.py`). **Point 6** strategy-path session filter and news stand-aside (`app/services/trading.py`, `app/services/news_calendar.py`, `news_stand_aside_enabled`). **Point 7** setup journal and auto-suspend service (`app/services/setup_auto_suspend.py`, `auto_suspend_enabled`, settings default off). Measured decisions and later tuning live in `STRATEGY_SETUP_REVIEW_2026-12-12.md`, `STRATEGY_TUNING_GUIDE.md`, and `RSI_TUNING_MEMORY_2026-12-25.md`; no profitability is claimed from this plan.

Status (historical): 2026-12-17. Plan only. No code changed in this step.

Scope: this plan covers the seven points from the Beacon code review. It
states what the code has today, what to build, and how to check each item.
Read it with `STRATEGY_TUNING_GUIDE.md` (how to measure a change) and
`STRATEGY_SETUP_REVIEW_2026-12-12.md` (setup-by-setup match).

Rules that apply to every item:

- One knob at a time. Measure on the three EURUSDz H1 windows (W0 recent,
  W1 2024-09..2025-10, W2 2023-08..2024-09) before keeping a rule change.
- No item is called profitable on synthetic data. A rule change is a
  behaviour change until live or paper fills show edge.
- Cost is 8 bp per trade (5 spread + 3 slippage). Net positive needs gross
  edge > 0.08 %.
- A rule change bumps `STRATEGY_SET_VERSION`.
- Flat and random-walk series stay at zero entries.
- No secrets in code or commits. API keys live in `.env` only.
- Do not push or deploy until the user says so.
- Verification for any built item: real request, 200 response, success
  line, reload check, plus tests and `py_compile` / `node --check`.

---

## Summary: current state and target

| # | Point | Today | Target after this plan |
|---|---|---|---|
| 1 | Bias with fundamentals (DXY, real rates, inflation, Fed) | Manual `news_sentiment_bias` only. No macro feed. | Free macro feed (FRED + Treasury), stored snapshot, computed bias score, wired into `sentiment-bias` and analysis report end to end. |
| 2 | Trade with trend on higher timeframes, skip choppy | EMA stacks exist. Regime blocks strategies. No explicit higher-timeframe filter in the engine. | Higher-timeframe alignment filter for trend-following. Explicit "choppy" skip (range/balanced/no trend side). |
| 3 | Enter on pullbacks, not blind breakouts | trend-following is pullback. breakout/pivot/SMC are break/sweep. | Pullback entry path shared. No-chase guard on breakout-type entries. Retest/close-back-inside guard. |
| 4 | Tight defined risk; small fixed percent; 1:2 R:R | Structural stops and 2R targets in 3 modules. Risk % is a setting. Grid targets center. | Central 1:2 R:R validator in the engine. All modules meet it or are rejected. Fixed-fraction risk percent enforced. |
| 5 | Manage the trade (break-even, partials, trailing) | Built with settings. Long side only. Fixed 1R trail. | Short side added. Trend-break exit rule. Optional ATR trail. Settings UI. |
| 6 | Filter noise (avoid news, liquid sessions) | Session filter exists in pro-analysis path. No news block path. | Session filter applied to the strategy/auto path too. Free news calendar (FOMC, CPI, NFP) with a stand-aside window. |
| 7 | Review and adapt (journal, cut setups after 20-30 trades) | Broker execution journal and lifecycle governance exist. No auto-disable. | Per-setup trade journal and an auto-suspend rule after 20-30 closed trades with negative net expectancy. |

Suggested order: 1, 4, 2, 3, 6, 5, 7. Point 1 is first because the bias
input feeds point 3 and the analysis report. Point 4 is a small safety
change with clear tests.

---

## Point 1 — Bias with fundamentals (DXY, real rates, inflation, Fed)

Target: a free data path that produces a macro bias score in [-1, +1], a
stored snapshot with timestamps, and one consumer path end to end:
data -> snapshot table -> bias score -> `StrategyContext` / `sentiment-bias`
-> analysis report -> trading snapshot -> UI.

### 1.1 Free data sources

All of these are free. No paid vendor is needed.

| Input | Primary free source | Endpoint / series | Key needed | Update rate |
|---|---|---|---|---|
| Real yield (10Y TIPS) | US Treasury daily real yield curve (XML/CSV) | `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_real_yield_curve&field_tdr_date_value=YYYY` | No | Daily, ~3:30 PM ET |
| Real yield (backup) | FRED | series `DFII10` via `https://api.stlouisfed.org/fred/series/observations` | Free FRED key | Daily |
| Inflation (breakeven) | FRED | series `T10YIE` | Free FRED key | Daily |
| Inflation (CPI) | FRED or BLS | series `CPIAUCSL` (FRED) or BLS API | Free FRED key | Monthly |
| Fed funds | FRED | series `DFF` (daily effective) and `FEDFUNDS` (monthly) | Free FRED key | Daily / monthly |
| Fed meeting dates | Federal Reserve FOMC calendar page | `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm` (HTML) or FRED release dates for the FOMC release | No (HTML) / free key | Per meeting |
| Dollar index (broad) | FRED | series `DTWEXBGS` (nominal broad USD index) | Free FRED key | Daily |
| Dollar index (DXY-style) | Frankfurter (ECB rates) | `https://api.frankfurter.app/latest?from=USD` and `/YYYY-MM-DD` | No | Daily |
| No-key fallback for any FRED series | FRED graph CSV | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10` | No | Daily |

Notes:

- FRED API: one free 32-character key from
  `fredaccount.stlouisfed.org`. Limit is about 120 requests per minute.
  Request a separate key for each app. Treat it as a secret.
- The true ICE DXY index is proprietary. Use `DTWEXBGS` or the
  Frankfurter EUR-heavy basket as a free proxy. State the proxy in the UI.
- Treasury real yield and FRED `DFII10` are the same curve. Use Treasury
  as the no-key primary and FRED as cross-check.
- Never use a value before its release or observation date. Daily yields
  are known at end of day. CPI is known at the release date, not the
  month it covers. Keep the date fields and apply them in scoring.

### 1.2 Where it wires in (end to end)

1. **Settings** (`app/config/__init__.py`):
   - `macro_bias_enabled: bool = False`
   - `fred_api_key: str = ""` (secret, env only)
   - `macro_data_ttl_minutes: int = 360`
   - `macro_http_timeout_seconds: float = 10.0`
   - `macro_bias_weight: float = 0.5` (0..1, scales the bias in signals)
   - `macro_bias_min_abs: float = 0.25` (same threshold as the manual bias)
   - `macro_source: str = "treasury+fred"` (selects the source set)
2. **Service** `app/services/macro_data.py` (new):
   - `MacroDataService(settings, db)` with `refresh()` and `latest()`.
   - Fetch with `httpx.AsyncClient` (the project already uses it in
     `binance.py`, `coinbase.py`, `kraken.py`, `okx.py`).
   - Parse each source with a pure function so tests can use fixtures.
   - Cache result in a new table (see 1.3) with `fetched_at` and
     `expires_at`. Skip the network when the cache is fresh.
   - On network error, keep the last good snapshot and set a
     `stale` flag. Never crash the trading loop.
   - Compute a score in [-1, +1]. Suggested inputs and signs (document and
     tune later, do not treat as final):
     - Real yield trend (10Y TIPS change over 20 trading days): rising real
       yield = USD support = score more positive for USD.
     - Broad dollar index trend (20-day change): rising = positive USD.
     - Breakeven inflation change: rising = mild USD negative (tune).
     - Fed stance: target-rate level and direction; hike/hold vs cut.
     - FOMC proximity: if a meeting is within N hours, reduce the absolute
       score toward zero and raise the stand-aside flag (ties to point 6).
   - Clamp to [-1, +1] and store the per-input values in `raw_json`.
3. **Model + migration** (`app/models/` and `alembic/versions/`):
   - New table `macro_snapshots` (or tenant-scoped if a tenant needs its
     own feed; default global read-only).
   - Columns: `id`, `as_of`, `source`, `dxy_value`, `real_yield_10y`,
     `breakeven_10y`, `cpi_yoy`, `fed_funds`, `fomc_next_date`,
     `macro_bias`, `stale`, `raw_json`, `fetched_at`, `expires_at`.
   - Add to `RLS_TENANT_TABLES` only if tenant-scoped. If global, add a
     note in the RLS manifest comment.
4. **Strategy context** (`app/domain/strategy/modules/base.py`):
   - Add `macro_bias: float = 0.0` and `macro_bias_allowed: bool = True`
     to `StrategyContext`.
5. **Strategy engine** (`app/domain/strategy/engine.py`):
   - Accept `macro_bias` and `macro_bias_allowed` in `evaluate(...)` or
     pass them through from the caller.
   - Pass both into `StrategyContext`.
6. **`sentiment-bias` module** (`app/domain/strategy/modules/sentiment_bias.py`):
   - Use `context.macro_bias` when `macro_bias_enabled`. Fall back to the
     manual `news_sentiment_bias` when the macro feed is off or stale.
   - Keep the structure filter (price vs 50-bar EMA, last bar direction).
   - If `macro_bias_allowed` is false (FOMC stand-aside), return HOLD.
7. **Analysis report** (`app/domain/analysis/composition.py`):
   - `_fundamental_bias_summary` reads the latest macro snapshot when
     available. It shows the proxy name, the as-of date and the score.
   - Keep "manual bias" text only when no macro feed is configured.
8. **Trading snapshot** (`app/services/trading.py`):
   - Load the latest snapshot once per cycle. Pass `macro_bias` to the
     strategy engine and expose it in the market snapshot for the UI.
9. **Refresh job**:
   - Add a small `tools/refresh_macro.py` CLI for manual runs.
   - Add a maintenance interval setting (like billing maintenance) or a
     scheduled task for the server. Cache TTL keeps the request count low.
10. **UI**:
    - Show the macro bias and its inputs on the market-intelligence page
      with an "as of" date and a "proxy" note. Mark stale data clearly.

### 1.3 Tests for point 1

- Parser tests with small fixture JSON/XML/CSV per source (no network).
- Scoring test: fixed inputs give the expected sign and clamp.
- Cache test: fresh cache skips the network; stale cache refreshes.
- Failure test: network error keeps the last snapshot and marks stale.
- Lookahead test: a CPI row dated after `as_of` is not used.
- `sentiment-bias` test: macro bias overrides manual bias when enabled;
  manual is used when disabled; FOMC stand-aside returns HOLD.
- Composition test: `_fundamental_bias_summary` shows macro data and the
  proxy label.
- No secret is logged or returned in API payloads.

### 1.4 Acceptance for point 1

- A real refresh against Treasury (no key) and FRED (with key) returns
  200 and writes one snapshot row.
- The UI shows the score, inputs, as-of date and stale flag.
- All tests pass and `py_compile` is clean.
- Edge is measured on the three EURUSDz H1 windows before the bias is
  trusted as a filter. The bias is a filter input, not a profit claim.

---

## Point 2 — Trade with the trend on higher time frames, skip choppy

Current: `trend-following` uses EMA20/50 on the signal timeframe. The
regime classifier blocks strategies outside declared regimes. There is no
explicit higher-timeframe alignment filter in the engine.

Plan:

1. Add a higher-timeframe trend read. In the caller (trading cycle), build
   a 4H and 1D EMA stack and pass `htf_trend` (`up`/`down`/`none`) into
   `StrategyContext`.
2. In `trend_following.py`, require `htf_trend` to agree with the signal
   side (BUY only when 4H/1D agree or are neutral, depending on the
   chosen rule). Measure both "strict" and "neutral-allowed" variants.
3. "Skip choppy": keep the regime gate. Add an explicit skip when the
   regime is `range`/`balanced`/`transitional` or when `trend_side` is
   `none` or `trend_tstat` is below a measured floor. Reuse the existing
   `RegimeState` fields; do not add a second classifier.
4. Files: `modules/base.py` (context fields), `engine.py` (pass HTF),
   `trading.py` (build HTF series), `modules/trend_following.py`.
5. Measure trade count and net expectancy on W0/W1/W2. Reject the filter
   if it over-filters (for example under 5 trades per window) or does not
   improve net expectancy. Bump `STRATEGY_SET_VERSION`.
6. Tests: HTF agreement blocks opposite side; neutral handling; no lookahead
   on the higher timeframe (use closed bars only); golden update with reason.

Acceptance: measured net expectancy is not worse after cost, trade count
stays usable, random-walk series stay at zero entries.

### Point 2 measurement (2026-12-17)

Data: 21,000 real EURUSDz H1 bars (2023-09 to 2026-12), sorted by bar
open time. Each decision uses a 560-bar trailing window of closed bars.
The 4H and 1D EMA20/50 trends come from closed 4H and 1D bars only, with
the last forming bar dropped. Windows are by entry-bar time: W0 from
2025-10, W1 2024-09 to 2025-10, W2 2023-08 to 2024-09. Return is the
fixed 24-bar close-to-close change. Cost is 8 bp per trade. Net is gross
minus 0.08 %.

Regime conflict resolution: the engine allows trend-following in balanced
when the trend side is up or down, but the Point 2 module first skipped
balanced. Skipping balanced removed every trend-following entry in all
three windows (0 trades), so it over-filtered. The module now skips only
range, transitional and no-trend-side regimes. Balanced stays allowed with
a confirmed trend side.

| Variant | W0 n / net | W1 n / net | W2 n / net | Total n / net |
|---|---|---|---|---|
| Baseline, no HTF filter | 40 / +0.0364 % | 33 / +0.1041 % | 37 / -0.1795 % | 110 / -0.0159 % |
| HTF neutral-allowed, balanced kept | 18 / -0.0098 % | 21 / +0.1939 % | 21 / -0.1534 % | 60 / +0.0112 % |
| Skip balanced | 0 | 0 | 0 | 0 |
| HTF strict | 4 / +0.5100 % | 19 / +0.2081 % | 5 / -0.2514 % | 28 / +0.0765 % |

Decision: keep the HTF neutral-allowed filter. Overall net expectancy
improves from -0.0159 % to +0.0112 % and every window has at least 18
trades. Reject the strict variant (W0 has 4 trades) and the balanced skip
(0 trades). Random-walk series stay at zero entries.

Re-check (2026-12-19): the 2026-12-17 script already sorted the bars by
open time, so the chunk-order bug did not affect this item. Re-running the
same method on the current rules adds 2 entries because the RSI >= 80 BUY
filter was removed after 2026-12-17: baseline 112 / -0.0144 % (W0 40 /
+0.0364 %, W1 34 / +0.1094 %, W2 38 / -0.1785 %); HTF neutral-allowed
62 / +0.0133 % (W0 18 / -0.0098 %, W1 22 / +0.1981 %, W2 22 /
-0.1527 %); strict 28 / +0.1692 % (the old strict total +0.0765 % was an
arithmetic error); skip balanced 0. The decision does not change. See
`STRATEGY_SETUP_REVIEW_2026-12-12.md` section 14.

---

## Point 3 — Enter on pullbacks, not blind breakouts

Current: `trend-following` is a pullback entry. `breakout`,
`pivot-breakout` and `smart-money-concepts` are break/sweep entries.

Plan:

1. Keep pullback as the main entry for trend-following.
2. Add a no-chase guard for breakout-type entries: reject an entry more
   than X ATR from EMA20 (or from the broken level). Measure X.
3. Add the false-break guard: reject a breakout when price already closed
   back inside the broken level within N bars. `breakout.py` already
   computes the level and buffer.
4. Add a shared pullback-continuation confidence bump (not a new gate):
   when a breakout retests and holds, raise confidence only. Do not add
   a new voter.
5. Files: `modules/breakout.py`, `modules/pivot_breakout.py`,
   `modules/smart_money_concepts.py`, shared helper in `modules/utils.py`.
6. Measure blocked set and expectancy on W0/W1/W2. Update golden only when
   a decision must change; record the reason.
7. Tests: false break is blocked; pullback reclaim still fires; flat and
   random-walk series stay at zero.

Acceptance: blocked entries are described and the net result is not worse.

### Point 3 measurement (2026-12-17)

Data: 21,000 real EURUSDz H1 bars (2023-09 to 2026-12), chronological.
Each decision evaluates the module on a trailing prefix of closed bars.
Windows by entry bar: W0 14000-20999 (2025-10+), W1 7000-13999
(2024-09..2025-10), W2 0-6999 (2023-08..2024-09). Return is the fixed
24-bar close-to-close change (signed for SELL). Cost is 8 bp per trade.
Net is gross minus 0.08 %. Measurement is at module level (single
strategy, no engine vote or EV gate) so the guard effect is isolated.

No-chase guard (EMA20 distance, X ATR): measured on pivot-breakout.
Blocked trades had positive expectancy, so the guard removes winning
trades. It is not justified and was removed from all three modules.

| X | n (kept) | net % | blocked n | blocked avg % |
|---|---|---|---|---|
| 2.0 | 1440 | -0.1677 | 103 | (worse net) |
| 3.0 | 1528 | -0.1645 | 15 | +0.2464 |
| 5.0 (off) | 1543 | -0.1613 | 0 | - |

False-break guard (close back inside the level within N bars): measured
on pivot-breakout. Blocked trades had negative expectancy, so the guard
removes losing trades. N=5 is justified: blocked trades avg -0.4865 %.
Larger N blocks more bad trades with diminishing returns after N=15.

| N | n (kept) | net % | blocked n | blocked avg % |
|---|---|---|---|---|
| 3 | 1479 | -0.1536 | 64 | -0.37 (est.) |
| 5 | 1427 | -0.1385 | 116 | -0.4865 |
| 7 | 1367 | -0.1187 | 176 | -0.42 (est.) |
| 10 | 1282 | -0.0954 | 261 | -0.4051 |
| 15 | 1192 | -0.0834 | 351 | -0.38 (est.) |
| 20 | 1177 | -0.0826 | 366 | -0.37 (est.) |

Per-module guard effect at X=3.0 / N=5 (both guards vs none):

| Module | off n / net | on n / net | blocked n | blocked avg % |
|---|---|---|---|---|
| breakout | 1 / -1.1206 % | 1 / -1.1206 % | 0 | - |
| pivot-breakout | 1543 / -0.1613 % | 1412 / -0.1418 % | 131 | -0.2919 % |
| smart-money-concepts | 146 / -0.1385 % | 142 / -0.1384 % | 4 | -0.0618 % |

Decision: remove the no-chase guard (it blocks profitable trades).
Keep the false-break guard at N=5 (it blocks losing trades and improves
net expectancy). Breakout and SMC keep only the false-break guard where
applicable (SMC has no level-based false break; only no-chase was
removed). Random-walk series stay at zero entries. STRATEGY_SET_VERSION
bumped to 2026-12-17.30.

Correction (2026-12-19): `scratchpad/bars.json` stores 21 chunks of 1,000
bars newest-first, each chunk ascending. The 2026-12-17 measurement used
`bars[::-1]`, which reversed time inside every chunk. Re-measured on bars
sorted by open time (21,000 bars, 2023-08-01 to 2026-12-16, same windows,
24-bar return, 8 bp cost):

| Module | guard off n / net | guard on n / net | blocked n | blocked avg % |
|---|---|---|---|---|
| breakout | 534 / -0.0770 % | 534 / -0.0770 % | 0 | - |
| pivot-breakout | 1044 / -0.0372 % | 953 / -0.0417 % | 91 | +0.0105 % |

Pivot-breakout guard on vs off by window: W2 362 / +0.0051 % vs 391 /
+0.0177 %; W1 323 / -0.0568 % vs 347 / -0.0564 %; W0 268 / -0.0869 % vs
306 / -0.0856 %. The guard removes trades with positive average net and
makes net worse in every window, so the acceptance test "net result is not
worse" fails. The false-break guard was removed from pivot-breakout on
2026-12-19. The breakout guard blocks no entries on this file and stays
(harmless, no measured effect). Decision text above about pivot-breakout
is superseded. STRATEGY_SET_VERSION bumped to 2026-12-19.38. See
`STRATEGY_SETUP_REVIEW_2026-12-12.md` section 13.

---

## Point 4 — Tight defined risk; small fixed percent; 1:2 R:R

Current: structural stops and 2R targets in trend-following, SMC,
sentiment-bias. `risk_mt5_per_trade_pct` is a setting (default 0.5).
Grid targets the center (can be under 2R).

Plan:

1. Add `min_reward_risk_ratio: float = 2.0` to `Settings`.
2. Add a central validator in `StrategyEngine.evaluate`: when a directional
   action has stop and target, reject it if `(TP - price) / (price - SL)` is
   below the minimum for BUY (mirror for SELL). Set action to HOLD and add
   a block reason.
3. Fix `grid.py`: current target is the center. Either set the target to at
   least 2R beyond the band or cap the stop so the reachable target is 2R.
   Measure both. Grid is range-only; do not silently keep a sub-2R target.
4. Check every module's stop/target against the validator in tests.
5. Enforce fixed-fraction risk: confirm `risk_mt5_per_trade_pct` drives
   position size at entry, and add a hard cap setting
   (`risk_max_per_trade_pct`) that rejects oversized sizing.
6. Files: `app/config/__init__.py`, `engine.py`, `modules/grid.py`,
   `services/trading.py` (sizing check).
7. Tests: sub-2R signal is rejected; 2R passes; grid meets the rule or is
   rejected; sizing uses the percent and respects the cap.

Acceptance: no directional entry can reach the order path with R:R < 2.0.

---

## Point 5 — Manage the trade (break-even, partials, trailing)

Current: `position_management.py` does break-even at 1R, 50 % partial at
2R, 1R trail, 1440-minute max hold. Values come from `Settings` and are
saved per position. Long side only (`register_entry` requires stop below
entry). Trail is a fixed 1R distance.

Plan:

1. Add short-side support:
   - `register_entry`: allow stop above entry for a SELL trade.
   - `plan()`: compute risk as `initial_stop - entry_price` for a SELL,
     and R multiple as `(entry_price - current_price) / risk`.
   - Mirror the break-even, partial and trail levels for SELL.
2. Add a trend-break exit rule (the exit text already says it): close
   when the signal timeframe closes against the position (for example
   below EMA20 for a BUY). Gate it behind a setting so it can be measured.
3. Make the trail optional ATR/volatility-based:
   - setting `trailing_mode: str = "r"` (`"r"` or `"atr"`).
   - do not change the default until a bar-path replay measures it.
4. Note the known limit: observations are per cycle, so intra-bar spikes
   are missed. Add a note in the UI or docs; a bar-path replay is needed
   before claiming stop accuracy.
5. Files: `app/services/position_management.py`,
   `app/config/__init__.py`, tests `tests/test_position_management.py`.
6. Tests: SELL break-even, partial and trail; trend-break exit; settings
   saved per position and kept when settings change.

Acceptance: both sides are managed the same way; no unmanaged position.

---

## Point 6 — Filter noise (avoid news, liquid sessions)

Current: a session filter exists in the pro-analysis path
(`pro_analysis_execution_require_session_filter`, overlap toggle, fed
through `decision_policy`). There is no news block path. Only the manual
`news_sentiment_bias` input exists.

Plan:

1. **Sessions on the strategy path.** Pass `session_allowed` into the
   strategy/auto decision path as well, not only pro-analysis. Reuse
   `SessionAnalyzer` and `StyleAnalyzer`. Add explicit London/NY window
   settings and the overlap toggle. Keep the existing default off-switch so
   nothing changes until measured.
2. **Free news calendar.** Build a small calendar service from free
   sources:
   - FOMC dates: the Fed FOMC calendar page (HTML) or FRED release dates.
   - CPI and Employment Situation (NFP): FRED release dates (look up the
     release ids at build time; do not hard-code a guess).
   - Store events in a `macro_events` table (`event_type`, `event_time`,
     `source`, `as_of`).
3. **Stand-aside window.** Add settings:
   - `news_stand_aside_enabled: bool = False`
   - `news_stand_aside_minutes_before: int = 60`
   - `news_stand_aside_minutes_after: int = 60`
   - `news_high_impact_types: str = "FOMC,CPI,NFP"`
   Block new entries inside the window. Existing positions stay under
   position management. Do not close on the event by default.
4. Wire into `DecisionPolicy` / trading snapshot as a block reason, like
   the session filter. Show the reason in the UI.
5. Give the user a clear message: "No new entries: FOMC in 35 minutes."
6. Tests: session block, overlap toggle, news window block before/after,
   outside window allowed, stale calendar does not block (or blocks with a
   warning, choose one and test it).

Acceptance: both session and news blocks are visible and explainable; no
entry inside the stand-aside window.

---

## Point 7 — Review and adapt (journal, cut setups after 20-30 trades)

Current: broker execution/position journals exist. Strategy lifecycle
governance (RESEARCH -> BACKTESTING -> VALIDATION -> PAPER_TRADING ->
ACTIVE -> UNDERPERFORMING -> SUSPENDED -> RETIRED) and scorecards exist.
There is no auto-disable after N trades.

Plan:

1. **Per-setup journal.** Record each closed trade with: strategy name,
   timeframe, regime, strategy version, config id (track), entry/exit,
   R multiple, net result, and the setup's key features at entry (ADX,
   pullback depth, etc.). Extend the existing attribution/outcome tables;
   do not duplicate the broker journal.
2. **Scorecards per cell.** Group by `(strategy, timeframe, regime,
   version, config)`. Require at least `N` closed trades (default 25,
   range 20-30) before judging.
3. **Auto-suspend rule.** When a cell has >= N closed trades and net
   expectancy after cost <= 0 (or profit factor below the existing
   `strategy_governance_min_profit_factor`), transition the strategy to
   `UNDERPERFORMING` or `SUSPENDED` through `StrategyGovernanceService`,
   write an audit event, and notify the tenant. Require a manual review to
   re-enable. Never auto-re-enable.
4. **UI.** A review page per config: trade count, win rate, net expectancy,
   profit factor, drawdown, and the suspend state with reason. Mark paper
   results as "Simulated results. Not real trading results."
5. **Tests.** Suspend at threshold with negative expectancy; no suspend
   below threshold; no suspend with positive expectancy; manual re-enable;
   tenant scope; audit has no secrets.

Acceptance: a bad setup is suspended by rule, not by hand, after enough
closed trades, and the reason is visible.

---

## Cross-cutting checks

For each item when built:

- Run the focused tests for the changed files.
- Run `py_compile` on changed Python files.
- Bump `STRATEGY_SET_VERSION` when a strategy rule changes.
- Re-run the three-window measurement and record the numbers.
- Real request -> 200 -> success line -> reload check for any UI/API change.
- No untracked report files, no `supabase/`, no `beacon.db` in a commit.
- Do not push or deploy until the user says so.
