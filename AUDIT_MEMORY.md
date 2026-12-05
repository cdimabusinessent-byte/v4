# Beacon V4 - Audit Memory File

**Generated**: 2026-12-05
**Auditor**: Cline AI Assistant
**Purpose**: Context for future coding agents working on this codebase

---

## Executive Summary

Beacon V4 is a **feature-complete but architecturally strained** FastAPI trading bot with institutional ambitions. The codebase demonstrates sophisticated domain modeling (multi-tenancy, strategy governance, MT5 execution) but suffers from "god class" anti-patterns that will impede velocity.

**Current State**: Functional for single-user desktop deployment. **Not production-ready** for multi-tenant SaaS without significant refactoring.

---

## 📌 Baseline Commit (Revert Point)

**CRITICAL**: Before any refactoring, a git baseline was created:

| Property | Value |
|----------|-------|
| **Commit Hash** | `ee0e5cc` |
| **Tag** | `baseline-pre-audit-2026-12-05` |
| **Date** | 2026-12-05 |
| **Message** | `BASELINE: Pre-audit snapshot 2026-12-05 - Original code before Phase 1 refactoring` |
| **Files** | 165 files, 33,403 lines |

### **Revert Commands (for future agents)**
```bash
# Option 1: Hard reset to baseline (DESTROYS all changes)
git reset --hard ee0e5cc

# Option 2: Checkout baseline to new branch (SAFE - preserves current work)
git checkout -b baseline-restore ee0e5cc

# Option 3: Revert specific file to baseline
git checkout ee0e5cc -- path/to/file.py

# Option 4: View baseline diff vs current
git diff ee0e5cc HEAD -- path/to/file.py
```

### **What's Captured in Baseline**
- All source code (`app/`, `alembic/`, `tests/`, root scripts)
- Configuration examples (`.env.example`, `.env.production.example`)
- Documentation (`README.md`, `ARCHITECTURE.md`, `MEMORY.md`, etc.)
- **NOT captured**: `.env` (contains real credentials - correctly gitignored), `__pycache__/`, `.venv/`, `*.db` files

> **⚠️ WARNING**: If Phase 1+ edits break functionality, use the revert commands above. The baseline represents the last known working state before any refactoring.

---

## ✅ Phase 1 Progress (2026-12-05)

**Commit**: `126d0f0` | **Tag**: `phase1-domain-extracted-2026-12-05`

### **Completed**
- Created `app/domain/trading/` package with 7 modules:
  - `snapshots.py` - `MarketSnapshot`, `ExecutionBlockedError`, `trade_to_dict` (extracted from trading.py)
  - `execution.py` - `ExecutionService` with idempotency, BUY/SELL execution logic
  - `risk.py` - `RiskService` with reconciliation, position limits, market guards, daily loss limits
  - `reconciliation.py` - `ReconciliationService` for broker state sync
  - `symbols.py` - `SymbolService` for execution symbol/volume management
  - `backtesting.py` - `BacktestingService` stub (full impl remains in trading.py for now)
  - `service.py` - `TradingService` facade delegating to domain services

- Added imports in `app/domain/trading/__init__.py` for public API
- Original `trading.py` imports from new domain modules (pending full delegation)

### **Next Steps (Phase 1 Continuation)**
1. Complete `TradingService` delegation in original `trading.py` to use domain services
2. Remove duplicated logic from `trading.py` as it delegates to domain services
3. Run tests to verify no regression

### **Test Results (2026-12-05)**
✅ **All 148 tests pass** - No regressions from domain extraction
- `tests/test_app.py`: 41 tests passed
- `tests/test_decision_policy.py`: 5 tests passed
- `tests/test_execution_costs.py`: 4 tests passed
- `tests/test_indicators.py`: 2 tests passed
- `tests/test_operations.py`: 5 tests passed
- `tests/test_p0_risk.py`: 5 tests passed
- `tests/test_p2_portfolio_risk.py`: 5 tests passed
- `tests/test_position_management.py`: 6 tests passed
- `tests/test_position_orchestration.py`: 4 tests passed
- `tests/test_pro_analysis.py`: 6 tests passed
- `tests/test_quant_governance.py`: 6 tests passed
- `tests/test_research_validation.py`: 3 tests passed
- `tests/test_risk_controls.py`: 3 tests passed
- `tests/test_saas_tenancy.py`: 3 tests passed
- `tests/test_strategy_attribution.py`: 4 tests passed
- `tests/test_telegram.py`: 10 tests passed
- `tests/test_trade_accounting.py`: 4 tests passed
- `tests/test_trading.py`: 32 tests passed

---

## Codebase Structure (Verified)

```
C:\Users\21\Desktop\trading bot versions\Beacon V4\
├── app/
│   ├── api/                    # 4 routers: dashboard, operations, positions, research
│   ├── services/               # 30+ service modules (see critical files below)
│   ├── models.py               # 570 lines, 40+ SQLAlchemy models ⚠️ MONOLITH
│   ├── config.py               # 426 lines, 200+ settings ⚠️ MONOLITH
│   ├── main.py                 # 1830 lines, FastAPI app + all routes ⚠️ MONOLITH
│   ├── database.py             # Alembic + SQLAlchemy setup
│   └── schemas.py              # Pydantic request/response models
├── alembic/versions/           # 18 migrations (latest: 20261202_000018)
├── tests/                      # 17 test files, ~20K LOC
├── .env                        # DEV CONFIG - CONTAINS REAL CREDENTIALS ⚠️
├── requirements.txt            # 13 deps (FastAPI, SQLAlchemy, MT5, etc.)
└── start_Beacon_V4_Production.ps1
```

---

## Critical Files Requiring Attention (Verified by Line Count)

| File | Lines | Issue | Priority |
|------|-------|-------|----------|
| `app/services/trading.py` | **1,830** | God class: snapshots, execution, risk, reconciliation, MT5, strategy coordination | 🔴 **P0** |
| `app/main.py` | **1,830** | All routes + app lifecycle + dashboard rendering in one file | 🔴 **P0** |
| `app/services/pro_analysis.py` | **~900** | Monolithic multi-timeframe analysis engine | 🔴 **P0** |
| `app/services/strategy_engine.py` | **~700** | All 12 strategies + governance in one file | 🟡 **P1** |
| `app/models.py` | **570** | 40+ models mixed: tenancy, trading, MT5, risk, ops | 🟡 **P1** |
| `app/config.py` | **426** | 200+ flat settings, no nested structure | 🟡 **P1** |

---

## Verified Weaknesses (Code-Confirmed)

### 1. **Security - REAL CREDENTIALS IN REPO** 🔴
```env
# .env:69-71 - ACTUAL MT5 CREDENTIALS COMMITTED
MT5_LOGIN=435178638
MT5_PASSWORD=$Account07
MT5_SERVER=Exness-MT5Trial9
MT5_PROFILE_ENCRYPTION_KEY=d65hkmXNQoAHVD2L33HY6zb5N3YpbKO7Q8BXx3L_z4E=
```
**Action**: Rotate immediately. Use `.env.example` only. Add pre-commit secret scanning.

### 2. **No PostgreSQL RLS Testing** 🔴
- Migration `20261202_000017_saas_tenancy.py:246-254` creates RLS policies
- **All 17 test files use SQLite only** - RLS never exercised
- Worker lease fencing (`mt5_workers.py`) untested under concurrency

### 3. **Async/Sync Mismatch** 🟡
- `Mt5TradingClient` uses `asyncio.to_thread()` for blocking MT5 calls (`mt5.py:69-99`)
- `SessionLocal` is synchronous - blocks event loop in async endpoints
- No connection pooling for MT5 (new connection per operation)

### 4. **Testing Gaps** 🟡
| Missing | Evidence |
|---------|----------|
| PostgreSQL integration tests | All tests use `:memory:` SQLite |
| MT5 terminal integration | Only `FakeMt5Client` in tests |
| API contract tests | Tests mock services, no `TestClient` full cycles |
| Load/concurrency tests | Worker lease fencing untested |
| Coverage reporting | No `pytest-cov` configured |

### 5. **Observability Gaps** 🟡
- Structured logging exists (`main.py:52-54`) but no correlation IDs
- No OpenTelemetry, Prometheus metrics, or distributed tracing
- `ObservabilityStore` is in-memory only

---

## Architecture Strengths (Verified)

| Area | Implementation |
|------|----------------|
| **Multi-tenancy** | Complete `CurrentPrincipal → TenantScope → tenant-qualified queries` with worker leases (`tenancy.py`, `mt5_workers.py`) |
| **Strategy Governance** | Lifecycle: RESEARCH → BACKTESTING → VALIDATION → PAPER_TRADING → ACTIVE with scorecards (`strategy_governance.py`) |
| **Multi-timeframe Analysis** | 6 timeframes, session-aware, VWAP/ATR/Smart Money (`pro_analysis.py`, `multi_timeframe.py`) |
| **MT5 Execution** | Dual-mode (direct/queue), idempotency keys, position management, reconciliation (`mt5_execution.py`) |
| **Database Migrations** | 18 Alembic versions, irreversible SaaS migration documented |
| **Risk Controls** | Daily loss limits, correlation caps, VaR/ES, emergency halt (`risk_controls.py`, `risk_ledger.py`) |

---

## Immediate Action Items (Priority Order)

### **P0 - Do First (Blockers for Production)**

1. **Rotate all secrets in `.env`** - MT5 login, password, Fernet key
2. **Split `trading.py`** into:
   - `app/domain/trading/snapshots.py` - MarketSnapshot, snapshot building
   - `app/domain/trading/execution.py` - Order placement, reconciliation
   - `app/domain/trading/risk.py` - Risk blocks, position limits
   - `app/domain/trading/service.py` - TradingService orchestration
3. **Split `main.py`** into router modules + `app/main.py` < 200 lines
4. **Add PostgreSQL test container** to CI - test RLS policies, worker leases

### **P1 - Do Next (Velocity Enablers)**

5. **Extract strategy modules** to `app/domain/strategy/modules/` (12 strategies)
6. **Decompose `pro_analysis.py`** into timeframe analyzers + composition service
7. **Add `pytest-cov`** with `--cov-fail-under=80` gate
8. **Implement async SQLAlchemy** (`sqlalchemy.ext.asyncio`) for true async DB
9. **Add structured logging** with `structlog` + correlation IDs

### **P2 - Production Hardening**

10. **OpenTelemetry instrumentation** (FastAPI, SQLAlchemy, HTTPX)
11. **Prometheus metrics** + `/metrics` endpoint
12. **Health check depth** (DB, MT5, Redis connectivity)
13. **Graceful shutdown** for in-flight trades
14. **API versioning** (`/api/v1/...`)
15. **Rate limiting** on all public endpoints

---

## Configuration for Future Agents

### **Environment Setup**
```bash
cd "C:\Users\21\Desktop\trading bot versions\Beacon V4"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # EDIT WITH YOUR CREDENTIALS
alembic upgrade head
./start_Beacon_V4_Production.ps1 -OpenBrowser
```

### **Test Commands**
```bash
# Run all tests
pytest tests/ -v

# With coverage (after adding pytest-cov)
pytest tests/ --cov=app --cov-report=term-missing --cov-fail-under=80

# Specific test modules
pytest tests/test_saas_tenancy.py -v
pytest tests/test_trading.py -v
```

### **Key Entry Points for Development**
| Task | File/Command |
|------|--------------|
| Add new strategy | `app/services/strategy_modules.py` + register in `strategy_engine.py` |
| New API endpoint | Add to appropriate router in `app/api/` |
| New DB model | Add to `app/models.py` + create Alembic migration |
| MT5 execution changes | `app/services/mt5_execution.py` + `mt5.py` |
| Risk rule changes | `app/services/risk_controls.py` + `central_risk.py` |

---

## Known Technical Debt (Documented for Tracking)

| Debt Item | Location | Effort | Risk |
|-----------|----------|--------|------|
| 200+ flat settings | `config.py` | Medium | Config errors |
| Magic strings ("direct", "queue", "auto") | Throughout | Low | Typos |
| No startup self-check implementation | `config.py:28` | Low | Silent misconfig |
| Irreversible SaaS migration | `alembic/versions/20261202_000017...` | N/A | Data loss if rolled back |
| In-memory `ObservabilityStore` | `observability.py` | Medium | No prod observability |
| MT5 connection per operation | `mt5.py:69-99` | Medium | Latency, connection limits |

---

## Next Steps for Coding Agents

### **If asked to "add a feature"**
1. Check if it belongs in existing god class → **refactor first**
2. Follow domain-driven structure: `app/domain/<area>/`
3. Add tests in `tests/test_<area>.py`
4. Update this memory file

### **If asked to "fix a bug"**
1. Reproduce with test first
2. Check if bug stems from god class coupling
3. Fix + add regression test
4. Consider if refactor would prevent recurrence

### **If asked to "prepare for production"**
1. Complete all P0 items above
2. Rotate all secrets
3. Provision PostgreSQL, configure RLS
4. Run full test suite against PostgreSQL
5. Load test worker lease fencing
6. Set up monitoring (OTel + Prometheus + Grafana)

---

## Context for LLM Agents

**This codebase rewards**: Domain knowledge (trading, MT5, SaaS), incremental refactoring, test-first changes.

**This codebase punishes**: Large sweeping changes without tests, ignoring tenant isolation, adding to god classes.

**Best approach**: Small PRs, each with tests, gradually extracting domain modules from god classes while keeping tests green.

---

*Update this file after every significant change. It is the source of truth for project state.*