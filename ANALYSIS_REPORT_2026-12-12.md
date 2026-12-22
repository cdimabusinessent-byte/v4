# Beacon (v4) — Analysis Report, rerun

**Date:** 2026-12-12
**Repo:** https://github.com/cdimabusinessent-byte/v4.git
**Branch:** `production-readiness`, HEAD `881466f` (merge of PR #1), fetched fresh today
**Previous report:** `ANALYSIS_REPORT_2026-12-11.md` (HEAD `1166837`)

This rerun repeats the same checks on the current code. It also records what changed
since the last report and which earlier findings are now fixed.

---

## 1. What changed since the last analysis

The remote moved 28 commits (50 → 78). The code is now larger and the strategy layer
was rebuilt:

- Strategy engine rewritten: it now abstains when the evidence is weak instead of
  trading noise (`app/domain/strategy/engine.py`).
- New regime classifier with trend side, volatility band and hysteresis
  (`app/domain/strategy/regime.py`).
- New contributor-independence gate: two strategies that always vote together count
  as one view (`app/domain/strategy/independence.py`).
- New expected-value gate: an entry must clear the cost (`MIN_EV_BPS`,
  `MIN_EV_COST_FRACTION`).
- Measured hit rate per strategy cell feeds the gate when the sample is full.
- Structure-based stops with a two-ATR cap, and real entry setups for SMC,
  pivot-breakout and sentiment-bias.
- The two god classes were split: `app/services/pro_analysis.py` went from 884 to
  12 lines and `app/services/strategy_engine.py` from 696 to 13 lines; both are now
  thin re-export shims. Timeframe analyzers were split into six modules.
- New test suites (10 new files), a golden signal file `tests/golden/signal_golden.json`,
  and two repo tools: `tools/gen_golden.py` and `tools/strategy_bench.py`.
- Web sign-in rate limiting fixed, and the execution-cost profile list is now
  tenant-scoped.

## 2. Size and shape (current)

| Item | Value |
|---|---|
| Python files under `app/` | 158 |
| Lines of app code | 20,282 (was 20,072) |
| Lines of tests | 10,551 (was 8,561) |
| Tests collected | 326 |
| Tests passing on SQLite | 313 passed, 13 deselected |
| DB tables | 33 |
| Alembic migrations | 26 (head `20261211_000025`) |
| HTTP routes | 84 (was 61) |
| Largest file | `app/services/trading.py` 3,226 lines (was 3,176) |

## 3. Checks run in this rerun

| Check | Result |
|---|---|
| `python -m compileall -q app` | Pass |
| `python -m pytest tests/ -q -m "not postgres"` | **313 passed, 13 deselected**, exit 0, 111 s |
| `python tools/strategy_bench.py` | Ran, printed the baseline tables, exit 0 |
| Imports and 33-table metadata | Pass; `app.config` and `app.models` resolve to the packages |
| Secret grep over `app/` | Clean |
| `shell=True`, `eval`, `exec`, `verify=False` | None |
| GitHub Actions on `881466f` | **CI success** (all jobs, per the GitHub API) |
| Ruff and MyPy | **Not run**: not installed locally; `pip install` timed out last time |
| PostgreSQL / RLS / worker tests (13) | **Not run**: Docker is installed but its engine is not reachable |

The test count matches CI. The count in the docs does not (see F6).

## 4. Strengths (unchanged or better)

- Safety defaults are still safe: `DRY_RUN=true`, `SAAS_AUTH_REQUIRED=true`,
  registration off, live trading not armed.
- Tenant isolation keeps improving; each new gap now ships with a negative test.
- The strategy layer is now measurable: fixed-seed bench, golden signals, corpus
  tests, and documented knobs with expected effects.
- The project documents its own failures. `STRATEGY_TUNING_GUIDE.md` records the
  mistakes and the reason for each rule.
- CI runs four separate gates, three of them against real PostgreSQL 16 as the
  no-bypass `beacon_app` role.

## 5. Findings

### F1 — Secrets are still committed (HIGH, open)
`old env.txt` is still tracked at HEAD. It holds non-empty values for
`MT5_PASSWORD`, `MT5_LOGIN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and
`TELEGRAM_TARGETS` (key names and value lengths checked only; values not printed).
It has been in history since the baseline commit `ee0e5cc`. `.gitignore` covers
`.env` and `*.env`, but not this file name. The owner marked these values dead on
2026-12-10, but the file was never removed. Remove it, add an ignore rule, confirm
the token is revoked in Telegram, and add a secret scanner to CI.

### F2 — Dead duplicate modules still shadowed (MEDIUM, open)
`app/config.py` (427 lines) and `app/models.py` (573 lines, 34 model classes) are
still tracked. Python resolves `app.config` and `app.models` to the packages, so
these files are never used. They are old copies, so they drift. Delete both.

### F3 — `app/services/trading.py` is still the hot spot (MEDIUM, open)
It grew to 3,226 lines. The two other god classes were split this cycle, so this is
now the single largest file by a wide margin. It also gained live broker reads on
the 1m path and the EV/hit-rate wiring. Split it by task (entry, exit, cost,
reconciliation) with shims, as was done for pro-analysis.

### F4 — CI Docker job has no Dockerfile (LOW, open)
The `build` job in `.github/workflows/ci.yml` runs `docker/build-push-action`, but
the repo has no `Dockerfile` and no `.dockerignore`. The job only runs on `main`,
so it never breaks `production-readiness`. Add a Dockerfile or delete the job.

### F5 — Lint baseline is advisory only (LOW, open, unverified)
CI blocks only `E9,F63,F7,F82` and keeps the full Ruff run and MyPy as
`continue-on-error`. The note still quotes 587 findings. I could not confirm this
number because Ruff is not installed here.

### F6 — Documentation numbers are stale (MEDIUM, new)
Three docs quote old test counts:
- `README.md` and `PRODUCTION_READINESS_PLAN.md`: "186 passed, 13 skipped".
- `STRATEGY_TUNING_GUIDE.md`: "full suite 284 passed, 13 skipped".
- Actual now: 313 passed, 13 skipped. README also still lists `app/services/trading.py`
  as "RSI signal evaluation" and `app/models.py` as the model file.
The plan's own guardrail 9 says "documentation truth", so update these in the same
commit.

### F7 — Silent failure in module construction (LOW, new)
`StrategyEngine._build_strategy_modules` imports `create_sentiment_bias` twice and
wraps the call in `except Exception: pass`. If that module fails to build, the
engine silently loses a strategy and trades with a smaller quorum. It should raise
or log at warning level.

### F8 — Repo clutter (LOW, open)
Still in the tree: 17 `.playwright-cli/*.yml` snapshots, `output/playwright/*.png`
(732 KB), the unrelated `hf-qwen38-obliterated-demo/` sub-project, and one-off root
scripts (`check_db.py`, `check_sells.py`, `check_jobs.py`, `check_failures.py`,
`diagnose_trades.py`) that hard-code `beacon.db`. Move them to `tools/` or `scripts/`
and ignore the output folders.

### F9 — Unused SHA-1 in idempotency keys (INFO, open)
`app/services/trading.py:523` builds a 22-character idempotency suffix with
`hashlib.sha1`. It is not a security use, but `sha1` trips scanners. Use `sha256`.

## 6. Security summary

- Route and tenant boundary: no new gaps found in this pass. The one fix in this
  window (cost-profile listing) tightened scoping.
- Secrets: one tracked file with live-looking credentials (F1). This is the only
  high finding and it is unchanged from the last report.
- Injection and shell use: clean.
- Auth: session based, CSRF protected, rate limiting is now database-backed on web
  sign-in too.
- Live trading: still disarmed by default and blocked in production config.

## 7. Recommended order of work

1. **F1** — remove `old env.txt`, ignore the name, confirm the Telegram token is dead,
   add a secret scan to CI. This is the only high finding.
2. **F6** — correct the test counts and the stale architecture lines in README, the
   plan and the tuning guide.
3. **F2** — delete `app/config.py` and `app/models.py`.
4. **F4** — add a `Dockerfile` or drop the CI build job.
5. **F7** — fail loudly when a strategy module cannot be built.
6. **F3** — plan the `trading.py` split as P4 work.
7. **F8/F9** — repo hygiene and the SHA-256 swap.

## 8. What this analysis did not cover

- The 13 PostgreSQL, RLS and worker-lease tests: Docker's engine is not running on
  this machine, so they were deselected, as in the last run.
- Ruff and MyPy: not installed; the earlier install attempt timed out.
- Real MT5, broker and exchange behaviour: no credentials, no terminal.
- Managed Supabase/HF/Netlify deployment: not provisioned, so P2 is still only
  verified on CI and local runs.
- Profitability: the bench measures signal behaviour on synthetic series only. No
  fill model, no real price history, so no claim about returns is possible here.
