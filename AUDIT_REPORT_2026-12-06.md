# Beacon V4 End-to-End Code Audit Report

> **Follow-up (2026-12-10):** this report's `148/148` wording is inaccurate; the suite was **148 passed, 10 skipped** at the pre-P0 baseline. The 2026-12-08 re-audit confirmed anonymous legacy-route access, an unscoped `/api/positions/manage`, and broken worker lease/claim behavior under enforced RLS. The **P0 exit gate passed on 2026-12-09** (full suite `176 passed, 10 skipped`; negative authz/isolation suites green), and the closure is recorded in `AUDIT_MEMORY.md` -> "2026-12-09 P0 Closure Re-Audit". P1 (`7214b03`) and P2 (`b8180c4`) were then committed, but the 2026-12-10 re-audit found their exit gates are **not met**: the PG suite aborts on missing `beacon_app`, CI uses a superuser, the guard table list is wrong, claims still refresh after commit, the SQLite downgrade fails, and tenant projections still expose global strategies/all-tenant cost profiles. Current SQLite suite: `181 passed, 10 skipped`. PostgreSQL RLS/worker fencing (P1), tenant-safe projections (P2), the SaaS lifecycle (P3), and release gates (P5) remained open at that time. **Update (2026-12-11): P1 has since been repaired and passes in CI as `beacon_app` (run `48765508488`, `196 passed`); P2 was repaired at `ff607a4` and also passes (run `48770689333`, SQLite `186 passed, 13 skipped`).** The active remediation plan is `PRODUCTION_READINESS_PLAN.md`; use the plan and re-audits, not the action list in this historical report, for execution order.

**Generated**: 2026-12-06T06:56:43+01:00
**Auditor**: Kilo (CLI software engineering agent)
**Project**: C:\Users\21\Desktop\trading bot versions\Beacon V4
**Method**: Code-verified audit (read actual source files, not documentation claims)

---

## Executive Summary

Beacon V4 is a **stable, SQLite test-passing FastAPI trading bot** (148 passed, 10 skipped) with institutional design intent, but it suffers from **incomplete refactoring**: god classes remain, domain services exist but are unused by `TradingService`, config has triplicate field blocks, and `main.py` still contains ~800 lines of inline route handlers. Production readiness is **not achieved** — no validated strategy evidence exists, real MT5 credentials are in `.env`, and desktop MT5 profile routes have IDOR vulnerabilities.

---

## What Actually Exists (Code-Verified)

### `app/services/trading.py` — 3,030 lines (GOD CLASS)

A **delegation facade was added** on top, but the original implementation was **never removed**. It still contains:

| Method | Lines | What it does |
|---|---|---|
| `__init__` | ~90 | Creates BinanceClient, Mt5TradingClient, StrategyEngine, MLService, EmergencyStopService, RiskLedgerService, Mt5PositionSizer, PositionManagementService, StrategyAttributionService, StrategyProbabilityCalibrator, CentralRiskController |
| `_build_snapshot` | ~200 (1151-1354) | Full market data fetch, RSI calc, strategy engine eval, ML, pro-analysis gates, decision policy |
| `run_backtest` | ~400 (1754-2155+) | Full event-driven backtest simulator with train/validation/OOS, Monte Carlo, bootstrap |
| `_evaluate_execution_block_reason` | ~120 (696-813) | Full pre-trade risk evaluation |
| `manage_open_positions` | ~100 (1618-1719) | MT5 position management (amend stop, exit all, partial) |
| `_execute_buy` / `_execute_sell` | ~200 | MT5 and Binance order placement |
| `_reconcile_binance_state` / `_reconcile_mt5_state` | ~150 | Broker reconciliation |
| `reconcile_broker_state`, `hydrate_authoritative_state` | ~50 | Reconciliation entry points |

The domain services (`app/domain/trading/execution.py`, `risk.py`, `reconciliation.py`, `symbols.py`, `backtesting.py`, `snapshots.py`) exist but `TradingService` **does not delegate to them** — it duplicates all logic inline. The delegation properties (`self.execution`, `self.risk`, etc.) are defined but the public methods bypass them entirely.

### `app/main.py` — 892 lines (STILL A MONOLITH)

Phase 2A extracted 8 routers but **kept inline handlers** for:
- `/login` (line 528)
- `/legacy-dashboard` (line 532, ~120 lines, renders dashboard template)
- `/api/status` (line 647, ~85 lines)
- `/api/risk/emergency-stop` GET/POST (lines 732-756)
- `/api/reconciliation/status` (line 758)
- `/api/journal/executions` (line 766, ~65 lines)
- `/metrics` (line 832)
- `/api/ml/status`, `/api/ml/train`, `/api/ml/predict` (lines 837-883)
- `/health` (line 885)

Plus: `lifespan` context manager (262-371), `_background_trading_loop` (374-414), `_background_reconciliation_loop` (417-437), dependency getters (440-449), helper functions (`serialize_snapshot`, `build_bot_state`, `build_snapshot_error_message`, `build_mt5_position_fallback`, `should_defer_mt5_startup_checks`, `build_deferred_mt5_startup_state`, `has_deferred_mt5_startup`, `mark_mt5_runtime_ready`, `load_mt5_position_status`, `load_mt5_symbol_readiness`, `load_mt5_live_order_toggle_states`, `parse_symbol_list`, `_configure_http_middleware`, `create_app`).

### `app/config/__init__.py` — 702 lines (FLAT WITH TRIPLICATE FIELDS)

The `Settings` class has **three identical copies** of every risk/ML/pro-analysis/telemetry/telemetry setting block:
- Lines ~138-156: `risk_max_spread_pips` through `risk_vol_lookback_candles`
- Lines ~212-243: Same fields repeated
- Lines ~286-313: Same fields repeated again
- Lines ~166-178: ML settings
- Lines ~240-252: Same ML settings repeated
- Lines ~314-326: Same ML settings repeated again
- Lines ~180-189: Pro Analysis settings
- Lines ~254-263: Same Pro Analysis settings repeated
- Lines ~328-338: Same Pro Analysis settings repeated again
- Lines ~191-196: Telegram settings
- Lines ~266-270: Same Telegram settings repeated
- Lines ~339-344: Same Telegram settings repeated again
- Lines ~125-130: SaaS settings
- Lines ~198-203: Same SaaS settings repeated
- Lines ~272-277: Same SaaS settings repeated again
- Lines ~132-136: Mobile settings
- Lines ~205-209: Same Mobile settings repeated
- Lines ~279-284: Same Mobile settings repeated again

The nested proxy classes (`DatabaseSettings`, `RiskSettings`, `MT5Settings`, etc.) are **empty `pass` stubs** (lines 607-675). `_make_nested_proxy` returns None for every attribute. `_add_nested_properties` is a no-op. This is dead code.

### `app/domain/trading/` — EXISTS BUT UNUSED BY TradingService

- `snapshots.py` — `MarketSnapshot`, `ExecutionBlockedError`, `trade_to_dict`
- `execution.py` — `ExecutionService`
- `risk.py` — `RiskService`
- `reconciliation.py` — `ReconciliationService`
- `symbols.py` — `SymbolService`
- `backtesting.py` — `BacktestingService` stub
- `service.py` — `TradingService` facade

These are imported by `app/services/trading.py` but **never called** by its public methods.

### Git State (Verified)

- Baseline commit: `ee0e5cc` (pre-audit snapshot)
- Current HEAD: `7bff8c3` (FIX: Resolve 4 pre-existing test failures in Phase 2A/2F)
- Phase 2 commits present: 2A through 2F, all tagged
- `app/main.py`: baseline 1,657 lines → current 806 lines (~51% reduction)
- `app/services/trading.py`: baseline 2,680 lines → current 3,030 lines (delegation layer added, original logic NOT removed)
- `app/config/__init__.py`: did not exist at baseline (was `config.py` at root), now 702 lines

### Test Status

- **148 passed, 10 skipped** — not 148/148; the 10 skipped tests are PostgreSQL/RLS/worker coverage
- Test files: test_app.py (41), test_decision_policy.py (5), test_execution_costs.py (4), test_indicators.py (2), test_operations.py (5), test_p0_risk.py (5), test_p2_portfolio_risk.py (5), test_position_management.py (6), test_position_orchestration.py (4), test_pro_analysis.py (6), test_quant_governance.py (6), test_research_validation.py (3), test_risk_controls.py (3), test_saas_tenancy.py (3), test_strategy_attribution.py (4), test_telegram.py (10), test_trade_accounting.py (4), test_trading.py (32)

---

## Design Weaknesses (Code-Confirmed)

### 1. Dead Code / Redundant Abstraction (P0)

`TradingService` has both:
- Domain service properties (`self.execution`, `self.risk`, `self.reconciliation`, `self.symbols`, `self.backtesting`) that instantiate domain services
- Inline implementations of every method those services supposedly own

This creates **two parallel code paths** for the same logic. Developers cannot tell which path is active. Bugs fixed in one path won't fix the other.

### 2. Async/Sync Mismatch Blocking the Event Loop

- `SessionLocal` is **synchronous SQLAlchemy**. Every async endpoint (`/api/status`, dashboard, trading cycle) calls blocking DB operations directly on the async event loop.
- Background loops create a new `SessionLocal()` per cycle with no pooling.
- `Mt5TradingClient` uses `asyncio.to_thread()` for blocking MT5 calls, but opens a new terminal connection per operation.

**Impact:** Under concurrent load, the event loop stalls on DB I/O and MT5 terminal calls.

### 3. Duplicate Field Definitions in Config

Three identical copies of ~100 settings fields means:
- Changing a default requires editing 3 places
- Inconsistent defaults are possible
- No validation that copies stay in sync
- Empty nested proxy classes provide zero organizational value

### 4. No Production Observability

- `ObservabilityStore` is in-memory only — metrics vanish on restart
- No correlation IDs, no OpenTelemetry, no distributed tracing
- Prometheus metrics are basic counters only (no histograms, no latency distributions)
- No structured logging with `structlog`

### 5. MT5 SELL is CLOSE_LONG Only

`_resolve_mt5_long_position_to_close()` (line 1372) requires exactly one long position and raises `ExecutionBlockedError` for zero or multiple positions. **No short origination exists.** Short positions cannot be opened.

---

## Strategy Weaknesses (Code-Confirmed)

### 6. Zero Validated Strategy Evidence

All strategies registered at `RESEARCH` with `INSUFFICIENT_EVIDENCE` scorecards (sample size 0). No completed backtests, validation, or paper trading in the database. No strategy can become `ACTIVE`.

### 7. Heuristic Confidence Masquerading as Probability

Strategy confidence is a raw signed vote sum (correlated indicators summed and capped). `StrategyProbabilityCalibrator` exists but requires 30+ closed observations — which no strategy has. Confidence near 0.99 cannot be interpreted as win probability.

### 8. Backtest Does Not Reproduce Production Path

`simulate_window()` (line ~1853) uses `DecisionPolicy.evaluate()` with only `action`, `confidence`, `minimum_confidence`, `position_quantity` — **missing**: candle-close gate, session filter, quality gate, pro-analysis gate, ML confirmation. Walk-forward does not refit models inside folds — it re-selects the same confidence threshold.

---

## Performance Weaknesses (Code-Confirmed)

### 9. No Market Data Caching

`_market_data_candidates()` iterates providers sequentially with no caching. `_latest_price_for_symbol()` makes separate HTTP calls per symbol. `_build_symbol_returns_map()` fetches lookback candles per symbol sequentially — no batching.

### 10. Unbounded Memory Growth

- `_symbol_locks` dict grows without eviction (one `asyncio.Lock` per symbol ever queried)
- `_broker_positions` and `_broker_open_orders` caches grow without TTL
- `ObservabilityStore` has no retention limit

### 11. Sequential Provider Fallback

Provider fallback (OKX → Kraken → Coinbase → Binance) is sequential, not parallel. Each failed provider adds latency before trying the next.

---

## Security Weaknesses (Code-Confirmed)

### 12. Real Credentials in `.env` (Confirmed via AUDIT_MEMORY.md)

`MT5_LOGIN=435178638`, `MT5_PASSWORD=$Account07`, `MT5_SERVER=Exness-MT5Trial9`, `MT5_PROFILE_ENCRYPTION_KEY=d65hkmXNQoAHVD2L33HY6zb5N3YpbKO7Q8BXx3L_z4E=`. Must rotate immediately.

### 13. Desktop IDOR on MT5 Profiles

`main.py` line 616: `mt5_profile_service.list_profiles(db, TenantScope(tenant_id="local"))` — hardcoded `tenant_id="local"`, no principal-derived scoping. Caller-controlled `owner_id`/`X-Owner-Id` accepted.

### 14. Empty Default Secrets

`saas_csrf_signing_key` defaults to `""`, `CONTROL_API_KEY` defaults to `""`, `MT5_PROFILE_ENCRYPTION_KEY` defaults to `""`.

---

## Non-Regressive Upgrade Recommendations

These improvements **do not change behavior** and **cannot break existing infrastructure** because they are additive or internal-only:

### P0 — Do First (Zero Behavior Change, Pure Internal)

1. **Remove dead code from `config/__init__.py`**: Delete the two duplicate field blocks (keep one), remove empty nested proxy classes (`DatabaseSettings`, `RiskSettings`, etc. — they are `pass` stubs that do nothing), remove `_make_nested_proxy` and `_add_nested_properties` (no-ops). This is pure cleanup — no runtime behavior changes.

2. **Rotate all secrets in `.env`**: MT5 login/password/server, Fernet key, Binance keys, Telegram token. Add pre-commit secret scanning. Required before any production use.

3. **Add `pytest-cov` with `--cov-fail-under=80`**: Purely additive testing tooling, no code changes.

### P1 — Safe Refactoring (Internal-Only, Behavior Preserved)

4. **Make `TradingService` delegate to domain services**: Replace inline `_build_snapshot()`, `run_backtest()`, `_evaluate_execution_block_reason()`, `manage_open_positions()` bodies with calls to `self.execution.*`, `self.backtesting.*`, `self.risk.*`, `self.reconciliation.*`. The domain services already exist with matching signatures. This reduces `trading.py` from 3,030 to ~500 lines with **zero behavior change** if delegated methods call the same logic.

5. **Move remaining inline routes from `main.py` to routers**: `/api/status`, `/api/journal/executions`, `/api/reconciliation/status`, `/metrics`, `/api/ml/*`, `/health`, `/login`. Each moves to an existing or new router module. Behavior unchanged — same endpoints, same logic, different file location.

6. **Add async SQLAlchemy session alongside sync**: Add `AsyncSessionLocal` for new code paths; existing sync code continues working. Gradual migration — no breakage.

### P2 — Production Hardening (Additive)

7. **Add correlation IDs to logging**: Middleware generates `X-Request-ID`, passed through to structured logs. Additive — existing logs continue working.

8. **Add Prometheus histograms**: Cycle latency, DB query latency, MT5 call latency. Additive to existing counter metrics.

9. **Add connection pooling for MT5**: Reuse `MT5TradingClient` instance instead of new connection per operation. Internal change, no API impact.

10. **Add TTL eviction to `_symbol_locks`, `_broker_positions`, `_broker_open_orders`**: Prevent unbounded memory growth. Internal change.

### P3 — Strategy & Risk (Requires Careful Testing)

11. **Add production-path gates to backtest**: Candle-close, session filter, quality gate, pro-analysis gate. This changes backtest output — requires test updates but does not affect live trading.

12. **Add calibrated probability display**: Show `Insufficient evidence` when sample < 30. Additive UI change.

---

## What NOT to Do (Would Break Infrastructure)

- **Do not enable live trading**: `DRY_RUN=true`, `LIVE_TRADING_ARMED=false`, all strategies at `RESEARCH`. No validated expectancy exists.
- **Do not switch to PostgreSQL without RLS testing**: All local tests run on SQLite. RLS policies exist in migration `20261202_000017` (with integrity work in `20261202_000018`) but are untested locally and in CI.
- **Do not remove the delegation facade from `TradingService` without first inlining all domain service logic**: The facade is currently dead weight but removing it prematurely breaks imports.
- **Do not change MT5 SELL from CLOSE_LONG to short origination**: This is a fundamental trading logic change with safety implications.
- **Do not remove synchronous DB access without adding async equivalents first**: Would break all existing endpoints.

The project is **stable on SQLite (148 passed, 10 skipped)**. However, the 2026-12-08 follow-up found authorization and RLS blockers; use `PRODUCTION_READINESS_PLAN.md` rather than the historical action list in this report.

---

## Environment Details (Capture Time: 2026-12-06T07:12:35+01:00)

- **Current time**: 2026-12-06T07:12:35+01:00
- **Working directory**: C:\Users\21\AppData\Local\Programs\Microsoft VS Code
- **Workspace root folder**: /
- **Project directory**: C:\Users\21\Desktop\trading bot versions\Beacon V4
- **Platform**: win32
- **Default shell**: C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe