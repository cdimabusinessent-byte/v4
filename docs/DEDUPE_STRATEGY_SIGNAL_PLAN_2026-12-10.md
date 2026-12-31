> **Historical audit snapshot.** This document was written on the date in its title against commit `53cb741` of `cdimabusinessent-byte/v4` (migration head `20261202_000022`, about 183 tests passing). It is preserved as reference. The current codebase is at commit `486e903` on branch `production-readiness` (migration head `20261230_000075`, about 308 tests passing). Several items listed below as open defects have since been resolved in code. See the "Reconciliation with current code" section at the end of this file and `PRODUCTION_READINESS_PLAN.md`. Statements here describe the state at the audit date, not the current code. Do not treat them as the current state of the project.

# Strategy and signal duplicates — why they exist and how to fix without regress

Date: 2026-12-10. Scope: read-only review of the whole repo.

Progress: **all steps (0–6) are done** (see section 8).

## 1. Why the duplicates exist

The repo is in the middle of the P4 "architecture cleanup" refactor
(`PRODUCTION_READINESS_PLAN.md`, P4.1 and P4.4). The refactor was done by copy, not by move:

1. A new `app/domain/...` tree was written next to the old `app/services/...` code.
2. The old code was kept as the import home for shared value objects, because the new
   modules still import `StrategySignal` from it.
3. The live wiring was moved to the new tree in some places, but tests and some imports
   still point at the old one.

So the duplicates are not two designs. They are one design, copied, with the old copy
still loaded and still tested.

## 2. What is duplicated, and who loads it

| Duplicate | Old (kept) | New (canonical) | Loaded by |
|---|---|---|---|
| Strategy engine + 11 strategies | `app/services/strategy_engine.py` (691 lines) | `app/domain/strategy/engine.py` (203) + `app/domain/strategy/modules/*` | Live: `app/services/trading.py:54` → domain. Tests: `test_quant_governance`, `test_research_validation`, `test_p2_tenant_isolation` → old |
| Module plumbing (`StrategyContext`, `CallableStrategyModule`) | `app/services/strategy_modules.py` (37) | `app/domain/strategy/modules/base.py` (36) | Old engine only |
| Value objects | `StrategySignal`, `StrategyDecision` in `services/strategy_engine.py` | none yet | 19 modules, both engines, `trading.py` (type hint) |
| Pro-analysis service | `app/services/pro_analysis.py` (880) | `app/domain/analysis/composition.py` (650) | Live: `api/market_intelligence.py:10`, `services/trading.py:43`. Tests: `test_pro_analysis`, `test_trading`. `main.py:65` imports the old one but never uses it (dead import) |
| `TimeframeAnalysis` dataclass | `services/pro_analysis.py` | `domain/analysis/timeframes/base.py` | Both services |
| Timeframe analyzers | inline loop + `_analyze_timeframe` | `TimeframeAnalyzer1m`…`1d` (371 lines in one file) | New only |

Shared and **not** duplicated: `MultiTimeframeDecisionEngine`, `DecisionPolicy`,
`StrategyGovernanceService`, `strategy_attribution`, the indicators module.

## 3. Measured equivalence (before any change)

Ran both copies on the same inputs.

* **Engines**: 5 configs × 5 synthetic series × 3 timeframes = 75 evaluations.
  Action, confidence, SL, TP, regime and every per-strategy signal matched in **75/75**.
  `strategy_catalog()` also matched for the default and a custom config.
  Conclusion: the domain tree is a faithful copy. It is safe to keep the domain copy
  and delete the old bodies.
* **Pro-analysis**: same fake MT5 and fake engine. The report payload was identical
  except `generated_at`. But the domain version made **12 `get_klines` calls instead of 6**
  (each interval twice: `1m,1m,5m,5m,...`). Cause: `_analyze_symbol` fetches the series,
  then calls `analyzer.analyze(symbol)`, which fetches again.
  This is the one real regression in the refactor: double broker load, and the
  `raw_series` used by the smart-money summary can differ from the series behind the votes.

So: the new tree is behaviour-equal today, and both copies cannot drift safely.
Tests currently cover the **old** copy, not the code that runs in production.

## 4. Regression risks to handle

1. `StrategySignal`/`StrategyDecision` are imported from the old module by 19 files.
   Deleting it first breaks everything. Move the classes first, re-export after.
2. `apply_governance`, `strategy_catalog`, `_active_strategy_names` are read by
   `main.py` startup (`ensure_registry` + `apply_strategy_governance`) via
   `trading_service.get_strategy_catalog()`. Signatures and output shape must not change.
3. `tests/test_pro_analysis.py:130` calls `service._confirmed_klines(rows, "1h", as_of=now)`.
   The domain analyzer has no `as_of` and no timeframe argument. Either keep the shim
   signature or update the test; a silent rename will look like a pass-through bug.
4. The old engine builds `sentiment-bias` with a `try/except: pass`. The domain engine
   silently drops the strategy if its factory raises. Losing a configured strategy must
   stay loud (it already raises on unknown names).
5. `app/services/trading.py` mutates `decision.confidence` and `decision.stop_loss`
   after `evaluate()`. `StrategyDecision` must stay a mutable `dataclass` (not frozen).
6. `main.py` startup imports governance state; a partial engine swap would change the
   active-strategy set on boot, not at request time.

## 5. Fix plan (safe order)

Each step is its own commit, with the parity check run before and after.
The rule: **no change to confidence, weights, thresholds or strategy maths in this work.**
Signal-quality changes come after, so a regression has one possible cause.

### Step 0 — Add the guard test (no production change)
`tests/test_signal_parity.py`: fixed seeded series (flat, up-trend, down-trend,
high-vol, low-vol) and 3 timeframes. Assert the full `StrategyDecision` tuple and the
per-strategy list against golden values taken from the current live (domain) engine.
Add a second test that builds the engine twice and asserts `strategy_catalog()` is stable.
Add a pro-analysis golden test: fake MT5, fixed `as_of`, assert the report payload
(minus `generated_at`) and assert **6** kline calls.

### Step 1 — Move the value objects
New `app/domain/strategy/types.py` with `StrategySignal` and `StrategyDecision`
(same fields, same mutability, `slots=True`).
In `app/services/strategy_engine.py`, replace the class bodies with
`from app.domain.strategy.types import StrategyDecision, StrategySignal`.
This keeps the 19 import paths working and keeps one class identity (so `isinstance`
and dataclass equality stay correct). No other file changes.
Check: full test suite.

### Step 2 — Delete the copied module plumbing
Make `app/services/strategy_modules.py` re-export from
`app/domain/strategy/modules/base.py`, then delete the file once the legacy engine
no longer imports it. Only one caller today.
Check: full test suite.

### Step 3 — Retire the legacy engine bodies
Replace `app/services/strategy_engine.py` with a shim:
`from app.domain.strategy.engine import StrategyEngine` plus the two re-exported value
types, and delete the 11 private strategy methods plus the helper copies
(`_ema`, `_macd`, `_atr_pct`, `_detect_regime`, `_weight_by_regime`, `_combine_risk_levels`,
`_build_signal`, `_volatility_pct`, `_pivot_breakout`, `_safe_rsi`).
That removes ~650 lines and the per-strategy copies (the 11 `modules/*.py` files become
the only place the maths lives). The legacy class name still resolves to the domain class,
so the three test files keep passing and now cover the production engine.
Check: parity test, governance tests, full suite.

### Step 4 — One pro-analysis service
a. Add `as_of` to `TimeframeAnalyzer._confirmed_klines` (default `None` = now) so the
   filter is testable and deterministic. No behaviour change when `None`.
b. Remove the double fetch: give the analyzer an `analyze_series(series)` entry point and
   call it from `_analyze_symbol` with the already-fetched, already-confirmed series.
   `analyze(symbol)` stays as a thin fetch + `analyze_series` wrapper for callers.
   Assert the payload is unchanged and calls drop to 6.
c. Turn `app/services/pro_analysis.py` into a compatibility shim that re-exports
   `ProfessionalAnalysisService` and `TimeframeAnalysis` from `app.domain.analysis`.
   Keep `_confirmed_klines(klines, timeframe, as_of=None)` only if a test still calls it,
   otherwise update `tests/test_pro_analysis.py:130` and `tests/test_trading.py:13`.
d. Point tests and the dead `main.py:65` import at `app.domain.analysis`; remove the
   unused import from `main.py`.
Check: `test_pro_analysis`, the pro-analysis tests in `test_trading`, the `/api/analysis/pro`
test in `test_app`, then full suite.

### Step 5 — Split the 371-line analyzer file
Move `TimeframeAnalyzer1m`…`1d` into `analyzer_1m.py`…`analyzer_1d.py`, keep re-exports in
`base.py`/`__init__.py`, and add a factory test that returns six distinct types.
Optional; do it after Step 4 passes.

### Step 6 — Read-only checks and docs
`rg` for the old modules; update `AUDIT_MEMORY.md` and the P4 checklist. Add
`tests/test_import_contract.py` asserting that `app.services.strategy_engine.StrategyEngine`
is `app.domain.strategy.engine.StrategyEngine`, so the shim cannot silently fork again.

## 6. What stays for the signal-improvement work

This plan removes duplicates only. These defects from
`STRATEGY_SIGNAL_AUDIT_2026-12-10.md` stay open and are fixed after the dedupe, in the
domain modules only (one copy, so a fix lands in one place):
noise trading, the 0.50–0.75 confidence band, always-on EMA strategies, unenforced
`supported_timeframes`/`suitable_regimes`, the `pivot-breakout` candle anatomy bug,
no cost/expected-value filter, and SELL-means-close semantics.

## 7. Verified / not verified

## 8. Progress log

* **Step 0 — done.** `tests/test_signal_parity.py` (golden decisions for 3 configs × 5 series
  × 3 timeframes, catalog stability, governance hold, shared class identity) with
  `tests/golden/signal_golden.json`; `tests/test_pro_analysis_parity.py` (old and new
  pro-analysis return the same report). 7 tests added.
* **Step 1 — done.** `app/domain/strategy/types.py` now holds `StrategySignal` and
  `StrategyDecision`; `app/services/strategy_engine.py` imports and re-exports them, so all
  19 import sites and the dataclass identity are unchanged.
* Full suite after Step 1: **190 passed, 13 skipped** (same 13 skips as before: they need
  Docker). No signal values changed.
* **Step 2 — done.** `app/services/strategy_modules.py` is now a 14-line re-export of
  `app.domain.strategy.modules.base`; the copied `StrategyContext`, `StrategyModule` and
  `CallableStrategyModule` definitions are gone. Full suite after Step 2: **190 passed,
  13 skipped**. Committed as `d1c4951` together with Steps 0 and 1.
* **Step 3 — done.** `app/services/strategy_engine.py` is now a 16-line re-export of
  `app.domain.strategy.engine` (691 → 16 lines; −681 lines in the commit). The 11 modules,
  `modules/base.py`, `modules/utils.py`, the domain engine, `composition.py` and
  `services/trading.py` now import from `app.domain.strategy.types`, so there is no import
  cycle through the shim. `StrategyEngine` and `StrategySignal` have one identity.
  Full suite: **190 passed, 13 skipped**; goldens unchanged. Committed as `5b3bb78`.
  Three test files still import the old path; that is intentional — they now exercise the
  domain engine through the shim.
* **Step 4 — done.** `app/services/pro_analysis.py` is now a 12-line re-export (880 → 12;
  −907 lines with the other edits). `_analyze_symbol` calls the new
  `TimeframeAnalyzer.analyze_series(series)`, so the broker is asked once per interval
  (12 → 6 calls) and the smart-money summary uses the same series as the votes.
  `_confirmed_klines` gained `as_of` and keeps the 60-candle guard. The parity test asserts
  one call per interval and the report contract (headline, vote, entry, SL, TP2, lots).
  Full suite: **191 passed, 13 skipped**. Committed as `fdc9c26`.
  Note: `strategy_catalog` is still read from the live engine, unchanged.
* **Step 6 — done.** `tests/test_import_contract.py` (26 tests) checks that every shim
  attribute is the same object as its domain source, that each shim declares `__all__`
  and stays at or below 20 lines, that all 13 strategy modules and `services/trading.py`
  use `app.domain.strategy.types`, and that no file under `app/` imports a shim module
  (the only allowed shim imports are the shims themselves). Full suite after Step 6:
  **217 passed, 13 skipped**.
* **Step 5 — done.** `TimeframeAnalyzer1m`…`1d` moved to `analyzer_1m.py`…`analyzer_1d.py`;
  the package `__init__` re-exports them and `base.py` keeps only the base class, the
  factory and the shared timeframe tables (388 → 268 lines). The factory imports its
  subclasses inside `create_analyzer`, so importing one analyzer module first cannot
  cycle. Each analyzer's `weight` now reads the shared table instead of raising
  `AttributeError` (nothing called it before). `tests/test_timeframe_analyzers.py` checks
  six distinct factory types, module-to-class identity, timeframe seconds and weights,
  and the unknown-timeframe error. Full suite: **231 passed, 13 skipped** (217 + 14 new).
  Committed as `963c427`.


* Verified: import graph, live vs test wiring, engine parity on 75 evaluations, catalog
  equality, pro-analysis payload equality, 6 vs 12 kline calls, file sizes.
* Not verified: MT5-specific behaviour (no broker in this VM), the Postgres/RLS tests
  (Docker is not available here; those 13 tests skip), and front-end effects of the
  pro-analysis payload (none expected; payload was equal).
---

## Reconciliation with current code (2026-12-31)

The deduplication plan in this document is **complete** in the current code:

- `app/services/strategy_engine.py`, `app/services/strategy_modules.py` and `app/services/pro_analysis.py` are thin re-export shims over `app/domain/`.
- `app/domain/strategy/types.py` holds `StrategySignal` and `StrategyDecision`; import identity is enforced by `tests/test_import_contract.py`.
- `app/domain/analysis/composition.py` is the single pro-analysis implementation.

Strategy work continued after this plan; see `STRATEGY_SIGNAL_AUDIT_2026-12-10.md` (section 6/7) and `STRATEGY_WORK_ANALYSIS_2026-12-11.md` for the Phase 0-2 implementation log. Current code keeps those changes. Migration head is `20261230_000075`; test count is about 308 passing.

Cross-reference: `STRATEGY_TUNING_GUIDE.md`, `docs/USER_STRATEGY_ON_MT5_PLAN.md`, `docs/ADVANCED_TRADER_CUSTOMIZATION_PLAN.md`.
