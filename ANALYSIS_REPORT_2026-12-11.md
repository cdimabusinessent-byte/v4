# Beacon v4 — Full Project Analysis

Date: 2026-12-11
Repository: https://github.com/cdimabusinessent-byte/v4.git
Branch analysed: `production-readiness` (HEAD `1166837`)
Local copy: `v4/` in this workspace

## 1. What the project is

Beacon is a FastAPI trading application. It started as a simple RSI bot.
It is now a multi-user (SaaS) system with these parts:

- Market data: Binance, Coinbase, Kraken, OKX (auto-fallback)
- Execution: MetaTrader 5 (MT5) workers, one isolated worker per tenant profile
- Analysis: multi-timeframe analysis (1m to 1d), trade plans, Pro Analysis endpoint
- Strategies: 11+ strategy modules (trend, breakout, scalping, grid, SMC, etc.)
  with a governance lifecycle: RESEARCH -> backtest -> paper -> ACTIVE
- Risk: daily/weekly loss limits, kill switches, VaR/ES portfolio limits,
  central risk decisions, emergency stop
- Multi-tenancy: tenants, memberships, roles, audit events, PostgreSQL
  row-level security (RLS), worker lease fencing
- Web UI: server-rendered Jinja pages + vanilla JS, dashboard, login,
  command centre, portfolio risk, research lab, administration
- ML: scikit-learn status/train/predict endpoints
- Ops: health, metrics, reconciliation status, Telegram alerts

The project states its own status clearly: P0, P1 and P2 passed.
P3, P4 and P5 are still open. **It is not production-ready yet.**
Public registration and live trading are off by default.

## 2. Size and shape

| Item | Count |
|---|---|
| Files in repo (excl. `.git`) | 237 |
| Python files | 158 |
| App Python lines | 20,072 |
| App + test Python lines | 28,633 |
| Markdown docs | 16 files, 4,409 lines |
| Database tables | 33 |
| Alembic migrations | 23 |
| API routes (`app/api/*`) | 61 in 11 routers |
| Git commits | 50 (2026-12-05 to 2026-12-11, one author) |

Layout:

- `app/main.py` (841 lines) — app factory, middleware, dashboard routes, health/metrics/ML endpoints
- `app/api/` — auth, administration, dashboard, execution, market intelligence,
  operations, positions, research, risk, strategies, dependencies (426 lines)
- `app/domain/` — pure logic: trading (risk, execution, reconciliation,
  backtesting), strategy modules, analysis composition
- `app/services/` — trading (3,176 lines), MT5, pro analysis, ML, exchanges, Telegram, tenancy, RLS
- `app/models/` — split SQLAlchemy models: tenancy, trading, mt5, users, risk, strategy, execution, operations, analytics
- `app/config/` — settings package
- `alembic/` — 23 migrations, 000001 to 000023
- `deploy/postgres/roles.sql` — `beacon_migrator` / `beacon_app` roles
- `tests/` — 27 test files
- `hf-qwen38-obliterated-demo/` — a separate small demo inside the repo

## 3. Checks run in this analysis

| Check | Result |
|---|---|
| Clone and branch check | OK, clean tree on `production-readiness` |
| `python -m compileall app` | OK |
| Pytest, SQLite suite, `-m "not postgres"` | **186 passed, 13 deselected, 29s** |
| Import check (`app.config`, `app.models`) | OK — 33 tables load (see Finding 2) |
| Grep for `shell=True`, `eval`, `exec`, `verify=False`, hardcoded secrets, `innerHTML` | Clean, except one SHA-1 use (see §6) |
| Ruff (fatal rules) and mypy | **Could not run** — tool install timed out in this environment |
| PostgreSQL RLS / worker-lease tests | **Could not run** — no PostgreSQL here; 13 tests deselected |
| Live MT5 / broker / exchange calls | Not run (correctly — dry-run and no credentials) |

Local Python was 3.14.3. CI uses Python 3.12. Results can differ.
SQLAlchemy emitted a Python 3.12+ datetime deprecation warning during tests.

## 4. Strengths

1. **Tests are real and pass.** 186 passed locally, matching the number in the README.
   Coverage focuses on the dangerous parts: tenant isolation, RLS, risk controls,
   worker leases, route security matrix, trade accounting, position orchestration.
2. **Safe defaults.** `DRY_RUN=True`, `SAAS_AUTH_REQUIRED=True`,
   registration off, live trading requires explicit arming.
3. **Tenant isolation was taken seriously.** P0/P1/P2 work in git history:
   authorization boundary, 26-table RLS manifest, `NOBYPASSRLS` app role,
   tenant-scoped execution costs, fenced worker claim/heartbeat/complete.
4. **CI is split well.** Separate jobs for lint, SQLite tests, PostgreSQL RLS
   tests, worker lease tests, and a Docker build. Postgres jobs run as the
   restricted `beacon_app` role, not as superuser.
5. **Dependencies are pinned** with exact versions in `requirements.txt`.
   MetaTrader5 is correctly limited to Windows (`sys_platform == "win32"`).
6. **No hardcoded secrets in code.** No `eval`/`exec`/`shell=True`/`verify=False`.
   No `innerHTML` in the frontend JS.
7. **Migrations exist and go both ways** (upgrade/downgrade tested for P2).

## 5. Findings, in priority order

### F1 (High, hygiene) — Real-looking secrets are in the public repo history

`old env.txt` is tracked in git since the baseline commit `ee0e5cc`.
It holds non-empty values, including an MT5 login and password, a Telegram
bot token and chat IDs. The values were not printed in this analysis.

Mitigating fact: the owner confirmed on 2026-12-10 that these values are dead
(recorded in `CLOUD_DEPLOYMENT_PLAN.md`, commit `e58e5e2`). The project already
tracks this as item W0.

Still required:

1. Delete `old env.txt` from the current tree and add it to `.gitignore`.
2. Confirm every value is rotated or dead — not only the MT5 password.
3. Decide on history purge (force-push rewrite) or accept the residual risk.
4. Add secret scanning in CI (e.g. gitleaks) so this cannot recur.

### F2 (High, maintainability) — Two shadowed, dead modules

Python imports the package, not the file, when both exist:

- `app/config.py` (427 lines) is **shadowed by** `app/config/__init__.py` (518 lines)
- `app/models.py` (573 lines) is **shadowed by** `app/models/__init__.py`

Verified locally: `import app.config` loads the package file.
Anyone who edits `app/config.py` or `app/models.py` changes nothing,
and the two copies can drift apart silently.
Fix: diff each pair, merge anything unique into the package, delete the `.py` files.

### F3 (Medium) — One very large service file

`app/services/trading.py` has 3,176 lines — about 16% of all app code.
`app/main.py` (841), `app/services/pro_analysis.py` (880) and
`app/services/strategy_engine.py` (691) are also large.
Large files slow review and make safe change harder.
Fix: split `trading.py` by responsibility (signals, positions, orders,
history queries) behind the existing test suite.

### F4 (Medium) — CI Docker build has no Dockerfile

The CI `build` job builds a Docker image on pushes to `main`.
There is no `Dockerfile` in the repository, so that job cannot succeed.
It does not run on `production-readiness`, so the failure is hidden.
Fix: add a Dockerfile, or remove/disable the job until one exists.

### F5 (Medium) — Lint and type debt is recorded but not enforced

CI states a pre-existing baseline of 587 Ruff findings.
The full Ruff run and mypy are advisory (`continue-on-error: true`).
Only fatal rules (E9, F63, F7, F82) block. There is no `pyproject.toml`
or other lint/type config file in the repo.
53 broad `except Exception` handlers were found in `app/`.
Fix: add `pyproject.toml`, ratchet the baseline down per release (this is P4).

### F6 (Medium) — Documentation is heavy and partly stale

4,409 lines of Markdown for 20,072 lines of app code.
`MEMORY.md`, `AUDIT_MEMORY.md` and the plans overlap.
The README still describes the old simple architecture
(single RSI strategy, `app/models.py`, Binance only),
which no longer matches the multi-tenant domain/services layout.
Fix: one short README pointing to ARCHITECTURE.md and the readiness plan;
archive dated audit reports.

### F7 (Low) — Repository hygiene

- Root one-off scripts (`check_db.py`, `check_sells.py`, `check_jobs.py`,
  `check_failures.py`, `diagnose_trades.py`) hardcode `beacon.db`. Move to `scripts/` or delete.
- `output/playwright/` screenshots and `.playwright-cli/` dumps sit in the tree.
- `hf-qwen38-obliterated-demo/` is an unrelated sub-project. Give it its own repo.
- Files use CRLF line endings throughout. Add `.gitattributes` (`* text=auto eol=lf`).
- Single author, 50 commits in 7 days, baseline snapshot commit suggests
  history was compressed. Reviews and bus-factor are a business risk, not a code risk.

### F8 (Low) — Minor code notes

- `app/services/trading.py:523` uses SHA-1 truncated to 22 hex chars to build an
  idempotency key. This is not a security use, but SHA-256 would be cleaner.
- CI uses Python 3.12; local runs on 3.14 pass. Pin a supported range in README.

## 6. Security summary

Good: production requires PostgreSQL RLS with a non-bypass app role; auth is
required by default; MT5 profile passwords are Fernet-encrypted at rest;
rate limiting and CSRF signing keys are configurable; CORS/trusted-host and
HTTPS redirect middleware exist; emergency halt is tenant-scoped.

Residual risks: F1 (secrets in history), secrets for MT5/Telegram must never
share values with any committed file, and the PostgreSQL gates have not yet
been re-run against managed Supabase (per README). No critical code-level
vulnerability was found by the scans run here. This was a grep-level scan,
not a full penetration test.

## 7. Recommended order of work

1. F1 — remove `old env.txt`, confirm rotation, add secret scanning. (Now)
2. F2 — delete shadowed `app/config.py` and `app/models.py` after diff. (Now)
3. F4 — add Dockerfile or disable the dead CI build job.
4. Close P3 (SaaS lifecycle), then re-run P1/P2 gates on managed PostgreSQL.
5. F3/F5 — split `trading.py`; add `pyproject.toml`; burn down the 587-findings baseline (P4).
6. F6/F7 — trim docs, move scripts/artifacts, add `.gitattributes`.
7. F8 — replace SHA-1 idempotency digest; state the supported Python range.

## 8. Verification limits

Not verified here: PostgreSQL RLS and worker-lease tests (13 deselected),
Ruff/mypy counts (install timed out), live broker/exchange behaviour,
frontend behaviour in a browser, and dependency CVE status (no audit tool run).
The 186-pass result is SQLite-only, on Python 3.14, branch `production-readiness`.
