## 2027-01-01 — Opt-in paper leaderboard (TODO item 16)

- Added `leaderboard_entries` (migration `20270107_000088_leaderboard_entries`) with RLS policies: public read for opted-in paper rows only, tenant-only writes.
- Added `/api/leaderboard` public board plus authenticated consent, opt-in, refresh, withdraw and own-entry routes. Opt-in starts off and requires consent version `2027-01-v1`. Default identity is a random pseudonym.
- Paper scorecards only. The board hides until minimum entries and minimum closed paper trades are met. Snapshots are monthly and old periods stay frozen. Withdrawal hides an entry at once. Privacy export/delete now cover leaderboard rows.
- Added opt-in and public board panel on `strategies.html`. Tests: `tests/test_leaderboard.py`.

## 2027-01-01 — Strategy assistant chat (TODO item 20)

- Added tenant-owned strategy assistant chat history (`strategy_assistant_conversations`, `strategy_assistant_messages`, migration `20270106_000087_strategy_assistant_chat`) with RLS policies and manifest entries.
- Added `app/services/strategy_assistant.py` and `/api/strategy-assistant/*` routes: history list/detail/archive, message send, usage. Uses the tenant's encrypted BYOK key when enabled (server AI settings as fallback), enforces a daily message limit and a one-minute rate limit, and writes audit events without secrets.
- The assistant returns a validated paper strategy draft only. It never saves a config and never places an order.
- Added a strategy assistant panel on `strategies.html` that stays hidden when no provider key is configured. Tests: `tests/test_strategy_assistant.py`.

## 2027-01-05 — Paper fill mechanics (TODO item 19)

- Added realistic paper fills: configurable spread (`paper_spread_bps`), adverse slippage (`paper_slippage_bps`), daily swap (`paper_swap_rate_daily`), and commission via `fee_rate`.
- Paper BUY/SELL fills now use ask/bid plus slippage. Candle high/low stop and target exits run each paper cycle with conservative both-hit handling and gap-open fills.
- Paper mode is plan-driven: user paper cycles run even when the live service can place orders, using a forced dry-run copy so no broker order is sent.
- Tests: `tests/test_paper_fills.py`.

## 2027-01-05 — Intelligence enablement, production migration, terminal path

- Enabled the Market Intelligence Engine in `fly.toml` and added migration `20270105_000086_intelligence_source_terms_approval` to seed, review, and enable all official news sources. The migration also fixed a PostgreSQL-only boolean default bug in migrations `000083` and `000084`. Applied through migration head on the production Supabase database.
- Profile terminal path now wins over the machine path when it exists on the host; the machine path stays the fallback. Tests: `tests/test_mt5_terminal_path.py`.
- `.env.production.example` now leaves `SAAS_CSRF_SIGNING_KEY` blank with a comment so production fails closed until a real key is set.
- Phase 4 uploaded user strategies stay locked by owner decision.
- Added a server-computed what-if stress test: `GET /api/risk/stress-test` and a per-instrument table on Portfolio Risk; the browser no longer computes risk impact.
## 2026-12-31 — Roadmap depth and doc reconciliation

- Completed SSE summary UI updates (`live-updates.js` fills system status, positions and incidents; polling fallback uses `/api/ui/summary`).
- Added revocable public paper track-record share links (`paper_share_links`, migration `20261230_000076_paper_share_links`) with create/revoke API and public page `/share/track-record/{token}`.
- Added daily risk history snapshots (`risk_history_snapshots`, migration `20261230_000077_risk_history`) and a 14-day table on Portfolio Risk.
- Expanded the strategy fact sheet with paper config comparison and catalog presets.
- Added grounded weekly companion recap (`/api/companion/recap`) and a companion card.
- Added natural-language paper strategy draft (validate, preview, explicit save) and a research parameter sweep endpoint/UI.
- Added informational tenant goals (`tenant_goals`, migration `20261230_000078_goal_tracker`) with account UI.
- Added external signal ticket storage/routes/RLS (`external_signal_tickets`, migration `20261230_000079_external_signal_tickets`); draft/list/get/delete and guarded confirm. Live broker execution remains off.
- Added account UI for active sessions/revoke-others and audit search/filter.
- Added a Companion course progress ring, per-question quiz feedback with explanations, and SSE `price` plus `notifications` events with polling fallback.
- Migration head is `20261230_000079_external_signal_tickets` (82 files); RLS manifest has 62 tenant tables.

## 2026-12-30 — Forex course, credits and referrals, mobile parity, cross-pair Signals, docs truth pass

- Product roadmap Phase 0 completion and Phase 1 paper journal (committed 41d5a52): `/ui/alerts` Alerts center with category tabs, snooze 1h, mark read / read all and per-category mute (`notification_preferences`, migration `20261230_000069_alerts_center`); notification inbox deep links by kind with source kind and time; server-measured correlation matrix from stored candles (`app/services/risk_correlation.py`) with legend and missing-data reasons; reference reward at 10 confirmed referrals (`referral_rewards`, migration `20261230_000070_referral_rewards`) applied at checkout and marked used on a paid invoice; paper journal equity curve, P&L calendar, weekly review and entry notes/tags (migration `20261230_000071_paper_journal`). Tests: `tests/test_risk_correlation.py`, `tests/test_api_keys_notifications.py`, `tests/test_referral_flow.py`, `tests/test_referral_api.py`, `tests/test_paper_ledger_api.py`, `tests/test_rls_manifest.py`. Migration head is now `20261230_000075_annual_plans`.
- Plan-gap slice (committed 41d5a52): referral read-only APIs `GET /api/referrals/summary`, `GET /api/referrals` and `GET /api/referrals/terms`; billing page shows an accessible `X / 10` referral progress ring, remaining count, planned-reward note and collapsible terms. Tests: `tests/test_referral_api.py`. Mobile Phase 5 charts: server `chart_indicators()` returns RSI 14 through `/api/market/candles` `indicators.rsi`; Signal Dashboard and Market Intelligence show an RSI chip and an "Indicators & overlays" bottom sheet with FVG and Volume toggles that persist and sync. Tests: `tests/test_chart_phase5.py` and `tests/test_market_candles.py`. User signal execution plan version 1 started with six manual-signal settings (feature flag default off) and pure `app/services/external_signals.py` parser/validation helpers; no routes, storage, RLS or execution path yet. Tests: `tests/test_external_signals.py`. The four plan docs are reconciled to this state; migration head is now `20261230_000075_annual_plans`.
- PAPER access, trial and referral RLS (committed 41d5a52): `PAPER` now includes `ai.companion` with a 300-messages-per-month limit (migration `20261230_000066_paper_companion_access`). The billing page offers the 14-day `TRADER` trial when `billing.trial_available` is true, and trial eligibility is limited to the active Paper plan so a former paid account cannot start another trial. Migration `20261230_000067_referral_rls` adds forced RLS policies for `referral_codes` and `referral_attributions`; both tables are in the RLS manifest. PostgreSQL tests cover the credit and referral tables. Migration `20261230_000068_billing_webhook_rls` adds a narrow subscription lookup policy and an unmatched-inbox policy for `billing_webhook_events`; `record_webhook` now resolves and sets its tenant before the first protected read or write. Added PostgreSQL webhook tests and `tests/test_referral_flow.py` for the referral signup-to-bonus flow.
- Documentation reconciliation (2026-12-30) against `production-readiness` @ `a374e29`: then-current migration head `20261229_000065_referral_attributions` (68 migrations; now `20261230_000071_paper_journal`, 74 migrations), `app/main.py` 627 lines with 23 routers, `app/services/trading.py` 4133 lines. Updated `README.md`, `ARCHITECTURE.md`, `MEMORY.md`, `SAAS_SECURITY.md`, `PRODUCTION_READINESS_PLAN.md`, `DEPLOYMENT_CHECKLIST.md`, `LIVE_DEPLOYMENT.md`, `deploy/staging/README.md`, `CLOUD_DEPLOYMENT_PLAN.md`, `SAAS_MEMBERSHIP_PLAN.md`, `PWA_APP_INTERFACE_PLAN.md`, `UI_UX_DESIGN_PLAN.md`, `PREMIUM_WEBSITE_BRIEF.md`, `TODO_2026-12-15.md`, `docs/FOREX_COURSE_PLAN.md`, `docs/CREDIT_MEMBERSHIP_PLAN.md`, `docs/REFERRAL_REWARDS_PLAN.md`, `docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`, `docs/PHASE_8_DEVICE_CHECKLIST.md`, `docs/USER_SIGNAL_EXECUTION_PLAN.md`, and `docs/AI_COMPANION_PLAN.md`. Plans that are not built (external signal tickets) are marked as plans; the referral membership-discount reward is marked built (earn/apply/expire; refund-window job and audit events still open); the forex course version 1 is marked built and pending human content review.
- Forex course version 1 (`035a69a`, `84a31e0`, `17b3e02`, `3d3cecf`, `7f62383`, `2d8d3a4`): 6 modules, 17 lessons, 6 quizzes, migration `000063` with RLS, 4 routes under `/api/companion/course`, read-only tools, Learn-mode UI, dashboard suggestion and safety filter tests. Review status is `pending_human_review`.
- Credits and referrals (`dc9f9d2`, `5f78d73`): `TRADER` is $15/month (1500 cents); bucket-based credit costs, monthly grants, top-ups, 402 handling, billing meters and top-up UI, referral code/attribution, and 100-credit bonus on paid plan webhook. Migrations `000064` (credit tables with RLS) and `000065` (referral codes/attributions; RLS policies added in `000067`). The 10% membership-discount reward in `docs/REFERRAL_REWARDS_PLAN.md` is built: earn at 10 confirmed referrals, apply at checkout, mark used on paid invoice, expire after 365 days, and reject on canceled paid plans.
- Mobile parity (`a2017d4`, `7075ccb`, `4094776`, `bd5f9fa`, `e85ea7f`, `2b95f20`, `5f24c42`): removed desktop gating, renamed the Trade tab to Signals, added home account strip, Open/Orders/Closed position tabs, companion mobile bar and drawer styles, responsive chart height and timeframe chips, server-computed FVG overlay, billing/credits mobile layout, and the Phase 8 device checklist. Standalone indicator toggles/overlay sheet were added later on 2026-12-30 (see the plan-gap slice above); Phase 8 manual checks remain open.
- Cross-pair Signals (`11e4282`, `0904f46`, `e7323ea`, `559fa15`, `a374e29`): `/api/signals/opportunities` and `/api/signal-dashboard/opportunities`, execution-pair gating with upgrade-to-view, lazy loading and pagination of 3.

## 2026-12-29 — Zero-lag trend features for the signal engine, docs and FVG toggle

- Documentation reconciliation (2026-12-29): reconciled `README.md`, `ARCHITECTURE.md`, `MEMORY.md`, `SAAS_SECURITY.md`, `TODO_2026-12-15.md`, `DEPLOYMENT_CHECKLIST.md`, `WINDOWS_WORKER_RUNBOOK.md`, `deploy/staging/README.md`, and `deploy/staging/staging.env.example` to the verified code (migration head `20261229_000062_mt5_profile_algo_trading`, 65 migrations, `app/main.py` 610 lines, 23 routers). Marked plans that no longer match the code as obsolete/superseded with their progressed state: `CLOUD_DEPLOYMENT_PLAN.md`, `PORTABILITY_PLAN.md`, `PRODUCTION_READINESS_PLAN.md`, `SAAS_MEMBERSHIP_PLAN.md`, `PWA_APP_INTERFACE_PLAN.md`, `SCALE_GROWTH_PLAN.md`, `UI_UX_DESIGN_PLAN.md`, `UI_SIMPLIFICATION_PLAN.md`, `TRADING_APP_LAYOUT_PLAN.md`, `SIGNAL_ENGINE_PLAN.md`, `SIGNAL_ENGINE_INTEGRATION_PLAN.md`, `STRATEGY_SETUP_REVIEW_2026-12-12.md`, `STRATEGY_OPTIMISATION_TASK.md`, `FVG_SELL_SETUP_PLAN.md`, `docs/AI_COMPANION_PLAN.md`, `docs/MARKET_INTELLIGENCE_ENGINE_PLAN.md`, `docs/IMPLEMENTATION_PLAN_7_POINTS.md`, `docs/ZERO_LAG_TREND_FEATURE.md`, `docs/UI_UX_AUDIT.md`, `docs/UI_UX_REDESIGN_REPORT.md`. Added `LIVE_DEPLOYMENT.md` as the admin guide for live deploys and publishing (Fly.io, Netlify, Supabase, Windows MT5 worker).

- Added causal `zlema_trend` (-1, 0, 1) and `zlema_dist_atr` features to `app/domain/strategy/feature_engineering.py` from the AlgoAlpha "Zero Lag Trend Signals" rules (length 70, band 1.2). Both stay neutral until 280 bars of history and use closed bars only. Base feature count is now 46 and the extended count is 52. Tests: `tests/test_signal_engine.py` (warmup neutral, causality).
- Backtest record and verdict: `docs/ZERO_LAG_TREND_FEATURE.md`; harness `scratchpad/zero_lag_backtest.py`. Short arrow showed a small lift, long arrow and MTF agreement did not; no live rule was added. Retrain and walk-forward compare are still open.
- FVG sell setup: per-tenant switch in Administration → Conditions, stored in `tenant_runtime_state.fvg_sell_setup_enabled` (default off, migration `20261229_000061_fvg_sell_setup_toggle`), API `GET`/`POST /api/fvg-sell-setup/settings`, bot loop skips tenants while it is off.
- Workspace summary now returns `total` with the row count per list key. Commits `e7bb9ad`, `81e0012`, `71a0019`; not pushed.
- Dashboard snapshot now uses the tenant's active MT5 profile (TODO item 1). A hosted tenant with no active profile gets a clear note and never falls back to the `.env` MT5 account. The local desktop tenant keeps the old path. Tests: `tests/test_app.py`.
- MT5 profile edit (TODO item 3): `#profile-terminal` input in Administration, Edit action on saved profiles, `PATCH /api/mt5/profiles/{id}` and `Mt5ProfileService.update_profile` with audit; blank password keeps the saved one. Tests: `tests/test_mt5_profile_update.py`, `tests/test_app.py`.
- Trade management switch (TODO item 5): added `use_auto_exit_plan` (default On). The Trade management page and `/api/trading-settings` save it, each new position stores it in `policy_json`, and when Off the automatic break-even, partial, trail, max-hold, trend-break, setup time-stop and signal-flip exits are skipped while the hard stop loss still applies. Tests: `tests/test_position_management.py`, `tests/test_trading_settings.py`.
- Algo trading status (TODO item 4): `Mt5TradingClient.get_terminal_info()` reads `trade_allowed`; `Mt5Profile.algo_trading_enabled` stores On/Off/Unknown (migration `20261229_000062_mt5_profile_algo_trading`). Updated on profile test/activate and at worker start. Administration shows On/Off/Unknown and warns when it is off; the Saved profiles table now shows all rows on desktop and mobile cards keep the status and warning together. Tests: `tests/test_mt5_algo_status.py`, `tests/test_app.py`.

## 2026-12-25 — EURUSD RSI volatility filter 1.6 to 1.2; USDCAD and NZDUSD kept at 0.8

- Set `RSI_PAIR_DEFAULTS["rsi-signal"]["min_volatility_ratio"]` to 1.2 (was 1.6) in `rsi_signal.py`, and the matching `STRATEGY_PARAMETER_SPECS` default in `engine.py`. Filter 1.2 beat 1.6 on three separate H1 windows: 46.7 % / +0.0608 % against 38.9 % / +0.0291 % on 2021-01-03→2022-02-25; 56.7 % / +0.0894 % against 50.0 % / +0.0583 % on 2026-07-02→2026-12-24; and 40.0 % / +0.0161 % against 30.0 % / −0.0933 % on the first 30 trades of 2022-03-01→2026-07-01. Uncapped on that window: 376 trades 38.6 % / +0.0009 % against 98 trades 37.8 % / +0.0006 %. Filter 1.0 was rejected (more trades, lower accuracy, negative mean).
- Gate applied: `rsi-signal` (EURUSD) is ACTIVE, `enabled_for_signals=1` (n=30, expectancy 0.000894, profit factor 2.222, win rate 56.7 %, drawdown 0.55 %).
- Tested filter 1.2 against 0.8 on USDCAD and NZDUSD over 2026-07-01→2026-12-24 (3,045 bars). USDCAD: 0.8 gave 141 trades 36.2 % / −0.002 %, 1.2 gave 46 trades 30.4 % / −0.006 %. NZDUSD: 0.8 gave 154 trades 42.9 % / +0.0428 % (total +6.60 %), 1.2 gave 28 trades 57.1 % / +0.13 % (total +3.64 %). No default changed; both pairs stay at 0.8.
- Test fixture fix: `test_neutral_rsi_holds` widens the last 14 bars to ±1.5 so the bar reaches the RSI branch; `test_trend_series_produces_buys_and_no_sells` now reads the trend signal from `all_strategies` instead of narrowing the enabled list. 46 tests pass across the RSI, contract, parity and parameter suites; the 6 golden parity tests pass with the 1.2 output.
- Docs: new `RSI_TUNING_MEMORY_2026-12-25.md`; `STRATEGY_TUNING_GUIDE.md` gained section 9. Commit `ecfbb13` on branch `production-readiness`, not pushed.
- Not measured: no forward run on new candles yet. The broker feed ends 2026-12-24 21:00 and the market was closed for Christmas.

## 2026-12-21 — Signal engine feature pruning; LuxAlgo indicator test

- Tested 23 causal LuxAlgo-style indicator features (SMC swing structure, liquidity sweeps, FVG age/distance, ADX/DI, Stochastic, CCI, SuperTrend, previous-day high/low distance, volume POC distance) on 30,000 live EURUSDz H1 bars with 4 walk-forward windows. None improved accuracy: old 75 features gave 2,401 signals / 39.7%; old + 23 Lux features gave 2,185 / 38.6%; Lux only gave 1,324 / 34.9%. Each single Lux feature lowered accuracy or raised it by at most 0.3pp with fewer signals.
- Removed the 31 one-hot hour/day features (`hour_oh*`, `dow_oh*`) from `feature_engineering.py`; they are redundant with the cyclic time features and had near-zero importance. Feature count is now 44. Walk-forward with the production RF: 591 long, 2,327 short, 23,275 flat; 2,918 signals (+25%) and 1,154 accurate (39.5%, +0.2pp vs 2,334 / 39.3%). Windows: W1 37.3%, W2 40.5%, W3 39.2%, W4 43.5%.
- Retrained `artifacts/signal_model.pkl` on the 44 features (`scratchpad/train_signal_model.py`). Evidence scripts: `scratchpad/lux_experiment.py`, `prune_experiment.py`, `prune2.py`, `prune_sweep.py`, `prune_final.py`. Tests: `tests/test_signal_engine.py`, `tests/test_signal_parity.py` 14 passed.

## 2026-12-21 — Signal engine tuning on 3y live MT5 data

- Evaluated every signal-engine setting on 30,000 live EURUSDz H1 bars with 4 walk-forward windows (5-bar horizon, 0.5 ATR): confidence thresholds 0.40-0.70, raw vs conditional probabilities, 3-class vs binary labels, label horizons 3-20 bars and thresholds 0.3-1.5 ATR, model types (GradientBoosting, HistGradientBoosting, RandomForest, ExtraTrees, LogisticRegression, MLP), feature subsets, per-direction thresholds and ATR gating.
- Key finding: honest walk-forward accuracy tops out near 40-41% on this target; single features top out near 41%. The earlier 64.8% came from a model trained on overlapping earlier data. The old 0.55 threshold on the retrained causal model gave 1,266 signals at 35.8% OOS.
- Chosen fix: RandomForest depth 10 / leaf 30 on causal features, `MIN_CONFIDENCE` 0.45, model retrained on all 30k live bars (`scratchpad/train_signal_model.py`). Walk-forward: 342 long, 1,992 short, 23,859 flat; 2,334 signals, 917 accurate (39.3%); windows 37.3%, 40.9%, 39.9%, 40.1%. Both signal count and accuracy rise against the fair walk-forward baseline.
- Kept the two-contributor quorum and shadow-only veto/flip-exit. Files: `app/domain/strategy/signal_engine.py`, `artifacts/signal_model.pkl`. Tests: `tests/test_signal_engine.py`, `tests/test_signal_parity.py` 14 passed.

## 2026-12-21 — Causal higher-timeframe features and 3-year signal-engine run

- Fixed a look-ahead bug in `app/domain/strategy/feature_engineering.py`: `_htf_slope_series` used the final close of an unfinished 4h/1d bucket. It now uses the current bar close only, so the full-series feature matrix matches the live bar-by-bar prefix that `SignalEngine.evaluate` sees. Spot-check: 6/6 bars match `SignalEngine.evaluate`.
- Ran `scratchpad/signal_engine_3y.py` on 30,000 live MT5 EURUSDz H1 bars (2022-02-25 to 2026-12-21), 4 walk-forward windows, 5-bar horizon, 0.5 ATR, min confidence 0.55. Total: 161 long, 239 short, 29,391 flat, 209 warmup. Directional signals scored 400, accurate 259 (64.8%). Windows: Win1 53.1%, Win2 62.2%, Win3 69.5%, Win4 67.5%. Last 1000 bars: 3 long, 10 short, 987 flat.
- Note: `artifacts/signal_model.pkl` was trained before this feature fix (with leaky higher-timeframe slopes), so a retrain is needed before treating model scores as production-ready.
- Tests: `tests/test_signal_engine.py` and `tests/test_signal_parity.py` 14 passed.

## 2026-12-21 — Live MT5 Phase 0 and signal-engine checks

- Fetched fresh MT5 EURUSDz H1 candles: 9,000 bars (2025-07-10 to 2026-12-21) into `data/recorded/eurusdz_live_h1_9000.json`, and 2,000 bars into `data/recorded/eurusdz_live_h1.json`.
- Phase 0 live run (`scratchpad/phase0_live.py`): 8,460 evaluated bars gave 2 BUY and 2 SELL entries, 0.2 per 1,000 bars each. Target of 10 BUY and 10 SELL per 1,000 bars is not met. Contributors were always pairs. The 4 entries had +0.113% average 5-bar forward return and 50% win rate. No rule changed.
- Live signal-engine check on the last 1,000 live bars: 2 long, 17 short, 772 flat, 209 warmup. Backtest baseline and signal-engine both gave 0 trades. Signal accuracy on 2,000 live bars (5-bar horizon, 0.5 ATR): train 73.5%, validation 66.7%, out-of-sample 66.7%.
- Docs updated: `SIGNAL_ENGINE_INTEGRATION_PLAN.md`, `SIGNAL_ENGINE_PLAN.md`, `STRATEGY_TUNING_GUIDE.md`. Phase 1 hard veto and Phase 3 flip-exit stay paused (shadow-only).

## 2026-12-14 — Pricing extends the marketing base; push and Fly deploy

- `pricing.html` now starts with `{% extends "marketing/base.html" %}`. The page no longer carries its own header, phone menu, footer, or script tag. The base gives all four. The plan cards, the number table, the note text, and the route did not change. The plan words and prices still come from the server data.
- Two base links changed so they work from `/pricing` too. The header and phone menu section links now point to `/#platform`, `/#features`, and `/#research`. They worked on the home page before. From `/pricing` they now go back to the home page section. The `aria-current` mark on the old copied Pricing link is gone. The base has no such mark.
- Evidence: 27 tests pass (`test_billing_ui.py`, `test_api_keys_notifications.py`, `test_route_security_matrix.py`), exit 0; the tests prove the template extends the base, that it carries no header or footer copy, and that the base links point at the home sections. `node --check` passes on `marketing.js`, exit 0. Real requests for `/`, `/pricing`, and `/login` returned 200 with one footer each. `/pricing` carries 3 links to `/#platform` (desktop nav, phone menu, footer), 12 links to `/login`, and no `aria-current` mark.

## 2026-12-14 — Pricing page in the marketing design; footer checked on phones

- `/pricing` no longer uses the app shell styles. The page now loads only `marketing.css`, uses the marketing header and phone menu, and shows the plans as marketing cards: the same card look as the home page pricing section, with Trader marked Recommended and Desk marked For teams. The plan names, prices, limits and words still come from the server data (`public_plan_payload()` and `FEATURE_LABELS` in `app/api/pages.py`), so the numbers cannot drift from the plan catalog.
- Every link still works as before: all plan buttons go to `/login`, Sign In and Get Started go to `/login`, and the footer links are unchanged. The text under the table keeps the old note about launch prices and the planned trial, and the "Sign in to Beacon" link stays.
- Evidence: 22 tests pass (`test_pricing_page_is_public_and_lists_every_plan`, `test_api_keys_notifications.py`, `test_route_security_matrix.py`), exit 0; the tests prove the marketing shell is on the page, the four old style sheets are off it, the plan cards and table are present, and at least five links go to `/login`. `node --check` passes on `marketing.js`, exit 0. Real requests for `/pricing` and `/login` returned 200 with one footer each; `/pricing` carries 12 links to `/login` and no old style sheet. Browser at 390 px on `/pricing`: 4 plan cards in one column (327 px wide), the table has 15 data rows and scrolls inside its box, 12 links to `/login`, one footer in one column, no sideways scroll. Browser at 390 px on `/login`: the sign-in form is present, one footer in one column (343 px), brand and link colours read as on the home page, no sideways scroll.
- How the designed page loads: the page is made by the server from the template files in this repo. A push alone does not put it on the live site. The live site runs the Fly.io container (`beacon-go4wealth`, region `fra`), which is built from the pushed code by `fly deploy`. Netlify only forwards `beacon.go4wealth.org` to that container; it does not hold the page files. So the new design goes live only after the code is pushed and the Fly deploy runs. A browser may also hold an old copy of `marketing.css` for a short time; a hard refresh clears that.

## 2026-12-14 — Same footer on /pricing and /login

- The footer now lives in one file, `app/templates/marketing/footer.html`. The marketing base, `pricing.html` and `login.html` all include that file. No page carries its own copy, so a change to the footer reaches every page at once.
- `/pricing` and `/login` keep their own templates, routes, content and styles. Each page now also loads `marketing.css` and includes the shared footer once, after its main content. The sign-in form and the plan cards and table are unchanged. The routes are unchanged.
- The footer styles now also work outside the marketing page shell. The brand name, emblem size, link colours and the footer width rule carry plain fallback values, so `/pricing` and `/login` show the same footer as the home page.
- Evidence: 28 tests pass (`test_api_keys_notifications.py`, `test_pwa.py`, `test_route_security_matrix.py`), exit 0; the test proves each template includes the shared footer once after its content, that no template copies the footer, and that `/pricing` and `/login` each return 200 with exactly one footer, the copyright line, the risk line on `/pricing`, and the sign-in form on `/login`. `node --check` passes on `marketing.js` and `login.js`, exit 0. Real requests for `/`, `/pricing` and `/login` each returned 200 with one footer. Browser at 1440 px on `/pricing` and `/login`: one footer each, four columns (387 px + 215 px × 3), brand name in near-white at 17 px, links in muted grey, emblem 34 px, no sideways scroll. The sign-in screenshot shows the form above the four-column footer with the copyright and risk lines.

## 2026-12-14 — Footer in the marketing base; full suite green

- The footer moved from `marketing/home.html` into `marketing/base.html`, after the main content and before the script tag. Every marketing page that extends the base now gets the one footer by itself. Home no longer carries its own copy, so the page cannot show two footers.
- The footer links that jump to sections on the home page now point to `/#platform`, `/#features`, `/#research`, `/#faq` and `/#trust`. They work from the home page and from any other marketing page.
- Honest limit: `/pricing` and `/login` do not extend the marketing base. They use their own templates, so they do not get this footer yet. The test proves the base gives one footer to a bare page that extends it, instead of claiming those two pages have it.
- Evidence: the full suite passes, 462 passed and 19 skipped, exit 0. `node --check` passes on `marketing.js`, exit 0. A real request for `/` returned 200 with exactly one footer and the copyright line once. Browser at 390 px: one footer on the page, the CTA buttons stack at 327 px wide and 50 px high in a column, the footer grid is one 327 px column with the four groups stacked, the bottom row stacks, and there is no sideways scroll (page width equals client width, 375 px).

## 2026-12-14 — Final call to action and footer (brief sections 14–15)

- Brief section 19 check: sections 3–13 are built, so only sections 14 and 15 remain unbuilt. Both are built now, which completes the section structure in the checklist.
- `marketing/home.html` gains the final call to action (brief section 14), `id="get-started"`: the glowing Beacon emblem, the headline "Your Next Trading Evolution Starts Here.", the line "Research smarter. Validate strategies. Manage risk. Execute with Beacon.", and two buttons — "Get Started for Free" (blue, to `/login`, the same target as every other Get Started button) and "Explore the Platform" (to `#platform`). The section uses a dark blue gradient glow at the bottom.
- The same file gains the footer (brief section 15) after the main content: a brand column with the emblem, the name Beacon and the line "Intelligent Trading. Engineered for Precision.", then three link columns — Platform (Overview, Features, Strategy Research, Pricing), Resources (Documentation, Getting Started, FAQ, Support) and Legal (Terms of Service, Privacy Policy, Risk Disclosure). Links point to real targets: `/terms` and `/privacy` are live pages, `/docs` is the existing header target, Risk Disclosure goes to the trust risk disclaimer at `#trust`, and Getting Started and Support go to the sign-in page. The bottom row carries "Copyright © 2026 Beacon. All rights reserved." and "Trading foreign exchange involves significant risk. Past performance does not guarantee future results."
- `marketing.css` holds the new parts: `.cta-m`, `.cta-mark`, `.cta-title`, `.cta-actions`, `.site-footer`, `.footer-grid`, `.footer-brand`, `.footer-col`, `.footer-col__title`, `.footer-bottom`. The footer is four columns on a wide screen, two below 1080 px and one below 640 px.
- Evidence: 14 tests pass in `tests/test_api_keys_notifications.py`, exit 0; the test now also proves the CTA headline, description, both buttons and the emblem, all three footer columns with all eleven link names, the live `/terms` and `/privacy` targets, and the exact copyright and risk lines. `node --check` passes on `marketing.js`, exit 0 (no JavaScript changed). A real request for `/` returned 200 with the CTA headline, the free button once, and the copyright line. Browser at 1440 px: the CTA title and line read as built, both buttons point where they should, the emblem glow shadow is present, the footer grid has four columns with all link names and the copyright and risk lines, and there is no sideways scroll. The screenshot shows the glowing emblem, the headline, the line, and both buttons centred under the last FAQ rows.

## 2026-12-14 — Comparison table collapsed on desktop too; FAQ section (brief section 13)

- The "Compare plans" table now starts collapsed on a wide screen as well as on a phone. Only the key rows show first: Price, Members, MT5 profiles, Active workers, Research runs / month, and Live broker execution. The other seven rows wait behind "Show all plan features". The collapse rule moved out of the phone media query in `marketing.css`, and the width gate in `marketing.js` is gone, so desktop and phone behave the same. The server still sends every row and the button starts hidden, so without JavaScript the full table shows.
- Brief section 19 check: sections 3–12 are built, so the next unbuilt section is 13. `marketing/home.html` gains the FAQ section, `id="faq"`: the headline "Frequently Asked Questions." and twelve questions in brief order — What is Beacon?, MetaTrader 5 compatibility, the Windows computer need, how automated trading works, supported strategies, strategy validation, backtesting versus paper trading, managing multiple strategies, protecting trading operations, the subscription plans, managing a team, and whether Beacon guarantees profits. Each answer is short and accurate: the web application does not talk to a broker directly, the emergency halt stops new entries only, and no answer promises profits.
- The accordion uses real buttons with `aria-expanded` and `aria-controls` to their panels, so it works with a keyboard. With JavaScript the answers start closed; without it every answer stays visible.
- Evidence: 14 tests pass in `tests/test_api_keys_notifications.py`, exit 0; the test now also proves the collapse rule sits outside the phone media query, the price collapse is not width-gated, and all twelve FAQ questions, buttons and panels are present in order. `node --check` passes on `marketing.js`, exit 0. Browser at 1440 px: the table starts collapsed with the button reading "Show all plan features" and 0 of 7 extra rows visible; after opening, all 7 extra rows show and the label reads "Show key rows only"; the FAQ has 12 buttons, all closed at first, and the first button opens its answer. No console errors, no sideways scroll.

## 2026-12-14 — Comparison table collapsed on phones; trust section (brief section 12)

- On a phone the "Compare plans" table now shows only the rows that matter most: Price, Members, MT5 profiles, Active workers, Research runs / month, and Live broker execution. The other seven rows (paper execution, scheduled automation, portfolio backtests, measured risk, personal access keys, priority support, remove branding) carry the `price-row--extra` class and wait behind one button, "Show all plan features", which switches to "Show key rows only". The button has `aria-expanded` and `aria-controls` to the table body. On a wide screen every row shows and the button stays hidden. The server still sends every row, so without JavaScript the full table shows, the same no-JavaScript rule as Section 7. The table also drops its 640 px minimum width on a phone, so it fits the screen instead of scrolling.
- Brief section 19 check: navigation, hero, Platform, lifecycle, analytics, risk, MT5, team and pricing are built. The next unbuilt section is 12, so it is built now.
- `marketing/home.html` gains the trust section (brief section 12), `id="trust"`: the headline "Built Around Discipline, Not Promises.", four cards — 01 Structured Strategy Approval, 02 Execution Separation, 03 Risk-Aware Operations, 04 Portfolio-Level Evaluation — each with the brief's exact sentence, and a risk disclaimer. No profit promise, no guaranteed return, no risk-free claim.
- `marketing.css` holds the new parts: `.price-table-more` and the phone rules for `.price-table[data-compact]`, plus `.trust-m`, `.trust-grid`, `.trust-card`, `.trust-card__index`, `.trust-disclaimer`. Four trust cards in one row on a wide screen, two below 1080 px, one below 640 px.
- Evidence: 14 tests pass in `tests/test_api_keys_notifications.py`, exit 0; `node --check` passes on `marketing.js`, exit 0; a real request for `/` returned 200 with seven extra rows and the trust headline. Browser at 390 px: the table starts with 6 key rows visible and 0 extra rows, the button reads "Show all plan features"; after opening, all 7 extra rows show and the label reads "Show key rows only"; the trust cards stack in one column with no sideways scroll. Browser at 1440 px: all 13 rows show, the button stays hidden, and the four trust cards sit in one row of 288 px each. No console errors on the page.

## 2026-12-14 — Homepage pricing guarded against the plan catalog

- The pricing section on the homepage is hard-coded HTML, so it could drift from `app/services/plans.py` silently. The public-pages test now derives every expected value from `public_plan_payload()` and checks the rendered homepage against it: the four card names in order, each card price and monthly interval (Enterprise stays Custom, because its price is negotiated and the catalog carries 0), the four limit values per card (members, MT5 profiles, active workers, research runs), and the live-execution, API-key and branding lines, which a card may inherit through an "All Trader/Desk features" line only when the lower plan truly has the feature. The comparison table is checked cell by cell: the Price row, the four limit rows, and the eight feature rows (paper and live execution, scheduled automation, portfolio backtests, measured VaR risk, personal access keys, priority support, remove branding) must match the catalog features for every plan, and no required row may be missing.
- Three card lines were aligned to the catalog labels while adding the guard: Paper now reads "Paper execution" (was "Paper execution only"), Desk reads "All Trader features" (was "Everything in Trader"), and Enterprise reads "All Desk features" (was "Everything in Desk"), so the inherited-feature check can prove them.
- Evidence: the targeted public-pages test passes; a real local request for `/` returned 200 with the pricing cards present. Full suite: 462 passed, 19 skipped, exit 0. `node --check` passes on `marketing.js`, exit 0. The first guard run failed on the Desk card (live execution is inherited, not named), which led to the inheritance rule above; the table check itself passed unchanged.

## 2026-12-14 — Team panel tuned for the public; pricing section (brief section 11)

- Section 10 review: the workspace panel showed backend security rules a public visitor does not need — hash storage for keys, a seat held by an open invite, invites not moving a home workspace, and push payload rules. Those lines are gone. The panel now speaks only about visitor benefit: one workspace per team, simple email invitations, private sign-in you can stop, and alerts only if you opt in. The four roles stay, in plain words: Owner, Admin, Trader, Viewer. The test now fails if any private detail returns to the public panel.
- Section 9 review: the six-node MT5 flow stays. It proves the web tier never talks to a broker directly, which brief section 19 requires. The notes inside nodes are shorter now, and the panel no longer explains job collection. The four highlights stay.
- `marketing/home.html` gains the pricing section (brief section 11): the headline "Choose Your Trading Environment.", its description, four cards, one note, and a comparison table. Paper is Free. Trader is $49/month and is the recommended card. Desk is $149/month. Enterprise is Custom. Each card has a name, price, short description, feature list and a CTA. The lists and the table use only real plan data from `app/services/plans.py`: members 1/1/5/50, MT5 profiles 3/5/15/50, active workers 1/1/3/10, research runs 50/500/5,000/100,000 per month, live execution from Trader, portfolio backtests from Trader, measured risk from Trader, personal access keys from Desk, priority support from Desk, and remove branding only on Enterprise. No unlimited use is promised.
- The note under the cards states the brief rule: the plan decides members, profiles, research runs and live trading. It also names the payment providers from the brief and code: Stripe, Paystack, Coinbase, and a custom payment gateway.
- `marketing.css` holds the section: `.pricing-m`, `.price-grid`, `.price-card`, `.price-card--featured`, `.price-card__badge`, `.pricing-note`, `.price-table-shell`, `.price-table`. Four cards in one row on a wide screen, two below 1080 px, one below 640 px. The table scrolls inside its shell on a phone.
- Evidence: 9 tests pass, exit 0; `node --check` passes on `marketing.js`. Fresh browser check at 1440 px: four cards of 288 px in one row (Paper Free, Trader $49/month, Desk $149/month, Enterprise Custom), Trader badged Recommended, Desk badged For teams, a 13-row comparison table, the tuned team panel free of private details, and Section 9 still showing USER to BROKER in order; no console errors. At 390 px the four cards stack in one column with no sideways scroll and no console errors. A real request for `/` returned 200 with the pricing headline and no "Then hashed" line.

## 2026-12-14 — Useless test line removed; team and workspace section (brief section 10)

- The public-pages test had one line that always passed, whatever the page did. It is gone. In its place the test now checks the real rule for Section 7 without JavaScript: it splits the page at the analytics panel, proves the panel's own opening tag carries no `hidden` word, and proves the panel still holds the backtest chart and the illustrative line. If someone hides the panel in the server page again, this check fails.
- `marketing/home.html` gains the team and workspace section (brief section 10): the headline "One Platform. Multiple Traders. Complete Visibility.", its description, and one illustrative workspace panel. The panel has four cards — members and seats, invitations, personal API keys, and notices and alerts — and they cover workspace management, member invitations, the four access roles, personal API keys, in-app notices, push notifications, and PWA install support. A role list under the panel states what each role can do, from the real rules in `app/services/members.py`: the owner invites, removes, changes roles and manages plan and billing; the admin invites and removes but cannot invite as owner or change roles; the trader works but cannot invite or remove anyone; the viewer only reads, with risk cuts and emergency stops open to every role.
- `marketing.css` holds the section: `.team-m`, `.team-panel`, `.team-panel__intro`, `.team-grid`, `.team-roles`. Four cards in one row on a wide screen, two below 1080 px, one below 640 px. The role list is two columns on a wide screen and one column on a phone.
- Evidence: 9 tests pass, exit 0; `node --check` passes on `marketing.js`. Fresh browser check at 1440 px: the hero copy is 560 px on the left, the right column is 566 px in the same row with Get Started inside it, and the dashboard spans 1200 px underneath; the Section 7 button opened 942 px of charts and closed again; the Section 10 panel is 1200 px wide with four cards of 274 px in one row and the four roles under it; no console errors. At 390 px the right column stacks under the copy and the four cards stack in one column, with no sideways scroll and no console errors. A real request for `/` returned 200 with the hidden toggle head, the visible analytics panel, and the Section 10 headline.

## 2026-12-14 — Hero actions in the right column; Section 7 opens without JavaScript; MetaTrader 5 integration section

- On a wide screen the hero is two columns again, as the brief's section 4 asks: the eyebrow, headline and description stay on the left, and the Get Started button, Explore the Platform button, paper-trading note, three value points and the chips (Paper first, Exits stay open, Workspaces stay separate) now sit in the right column. The full-width landscape dashboard still spans underneath both columns. On a phone the right column stacks under the left, so the order reads the same.
- Section 7's fold now works with JavaScript off. The server sends the toggle hidden and the analytics panel visible. JavaScript shows the toggle and folds the panel on load, so the section starts folded only when JavaScript runs. With JavaScript off the charts show and no dead button appears.
- `marketing/home.html` gains the MetaTrader 5 integration section (brief section 9): the headline "Connected to MetaTrader 5. Engineered for Controlled Execution.", its description, and the six-node flow in order — USER, BEACON WEB APPLICATION, SECURE JOB QUEUE, MT5 WINDOWS WORKER, METATRADER 5, BROKER. Each node has one plain note, and the web application note says it does not talk to the broker. The four highlights follow: dedicated execution worker, queued trading instructions, separated web and execution responsibilities, and automated order processing. Nothing suggests the browser or web server places orders with a broker.
- `marketing.css` holds the section: `.mt5-m`, `.mt5-grid`, `.mt5-panel`, `.mt5-flow`, `.mt5-node`, `.mt5-node--worker`, `.mt5-arrow`, `.mt5-highlights`. Two columns on a wide screen; one column below 1080 px. The Windows worker node is blue, to mark where execution happens.
- Evidence: `test_public_pages_render_without_login` now checks the hero side position, the no-JavaScript fold state (hidden head, visible detail), the section 9 headline and description, all six node names in order, and the four highlights. 9 tests pass, exit 0; `node --check` passes on `marketing.js`. Browser checks: at 1440 px the hero copy is 560 px wide on the left, the side column is 566 px on the right in the same row, and the dashboard spans 1200 px underneath; the section 7 toggle opens 942 px of charts and closes again; no console errors. At 390 px the side column stacks under the copy and the section 9 panel sits above its highlights, with no sideways scroll. A real request for `/` returned 200 with the hidden toggle head, the visible analytics detail, and all six nodes.

## 2026-12-14 — Advanced research section folded; risk management section with emergency halt panel

- `marketing/home.html` gains the risk section (brief section 8): the headline "Control Is Built Into Every Trade.", its description, five items — pre-trade risk validation, entry/stop-loss/take-profit planning, position and exposure monitoring, emergency trading halt, and controlled order execution — and a highlighted emergency halt panel. The panel carries the brief's quote and the three states exactly: new entries HALTED, existing positions MANAGED, exit operations ENABLED. A note under the panel says the halt blocks new entries only; open positions stay managed and exits stay enabled. A centred disclaimer closes the section: trading foreign exchange involves significant risk, past performance does not guarantee future results, and risk controls manage exposure without removing risk.
- Section 7 now starts folded behind one button, "Show research detail". The button is a real button with `aria-expanded` and `aria-controls` to `analytics-detail`, the charts keep their `hidden` state without JavaScript, and the label switches to "Hide research detail" when open. Without JavaScript the whole panel stays hidden until the button is usable. The first test run caught one missing brief line — the risk item list had "emergency trading halt" in the panel but not as its own item — so the item was added to the list before the commit.
- `marketing.css` holds the section: `.risk-m`, `.risk-grid`, `.risk-list`, `.halt-panel`, `.halt-state`, `.state--halted`, `.state--managed`, `.state--enabled`, `.halt-button`, `.risk-disclaimer`, `.analytics-head`, `.analytics-toggle`. Two columns on a wide screen; one column below 1080 px. The halt accent is a warm red-orange top edge and badge on the dark card, so the halt reads as an intervention without claiming all trading stops.
- Evidence: `test_public_pages_render_without_login` now checks the section 8 headline, description, all five item titles, the halt quote, the three state labels and values, and the disclaimer, plus the analytics fold button and its `aria-controls`. 9 tests pass, exit 0; `node --check` passes on `marketing.js`. Browser checks: at 390 px the analytics detail starts hidden (height 0, label "Show research detail") and opens to 1632 px with the label switched; at 1440 px the risk grid is two columns of 576 px, the halt panel is 576 by 478 px, and the three states read HALTED, MANAGED, ENABLED with no console errors and no sideways page scroll.

## 2026-12-14 — Advanced research and analytics section; landscape hero dashboard; phone auto-swipe

- `marketing/home.html` gains the analytics section (brief section 7): the headline "Don’t Just Test Strategies. Understand Them.", its description, and one large illustrative panel — historical backtest results (in-sample and out-of-sample), walk-forward performance (six window bars), Monte Carlo simulation ranges with an outcome distribution, drawdown analysis, risk-adjusted returns, a reliability score, and portfolio contribution. Sample figures are labelled as illustrative with a past-performance line. The figures make no profit promise.
- The hero dashboard is now landscape on a wide screen: the hero copy sits on top, and the full-width dashboard sits underneath it in one wide card (metrics in a row of four, equity chart beside allocation, four side panels in a row). It stays open, with no collapse, so nothing jumps when the user scrolls. The phone keeps its "Show strategy detail" collapse, because the card is long on a phone.
- Phone strips now swipe themselves: the Platform cards and the lifecycle stages move on every 3.4 seconds on a phone, and loop back to the start. The motion stops when the user touches a strip, when the tab is hidden, when the strip is off screen, and for users who ask for less motion. A manual swipe is never fought.
- The note under the lifecycle stages is centred on a wide screen: the rule now carries `!important` weight through `.site .lifecycle-note` with `margin: ... auto 0` and centred text, so the card sits in the middle of the page.
- Evidence: `test_public_pages_render_without_login` now checks the section 7 headline, its description, all seven chart labels, and the illustrative and past-performance lines. 9 tests pass, exit 0; `node --check` passes on `marketing.js`. Browser checks: at 1440 px the hero is one column, the dashboard is 1200 px wide and sits under the hero copy, and the note is centred within 7 px of the page centre; at 390 px both strips moved on their own within 4.2 seconds (feature cards 14 to 346 px, stages 14 to 330 px) with no sideways page scroll. No console errors.

## 2026-12-14 — Strategy lifecycle section, and the old home template removed

- `marketing/home.html` gains the lifecycle section (brief section 6): the headline "Every Strategy Earns Its Place.", its description, and five stages in order — Research, Backtesting, Validation, Paper Trading, Active. The section carries `id="research"` and `scroll-margin-top`, so the nav "Strategy Research" link lands on it below the sticky header.
- The stage names use the brief's copy. Validation names walk-forward analysis, Monte Carlo simulations and reliability checks. Active makes clear that live execution starts only after the required conditions are met. The note under the stages says a strategy must demonstrate value to the overall portfolio before live deployment.
- `marketing.css` holds the section: `.lifecycle-m`, `.lifecycle-rail`, `.lifecycle-stage`, `.stage-node`, `.stage-index`. Circular nodes on a connecting line, one per stage, with a hover glow. Stage 05 is filled blue as the end of the flow. On a wide screen the stages sit in one row of five columns. Below 1080 px they go three per row and the line hides. On a phone they sit in a left-to-right swipe rail, one card shows and the next peeks at the edge, the same pattern as the feature cards — so the section takes one card height, not five.
- Removed `app/templates/home.html`. Nothing routes to it: the `/` route renders `marketing/home.html`, and the old template was used by no other route. The file was dead code.
- Evidence: `test_public_pages_render_without_login` now checks the headline, the description, all five stage names and numbers, and the portfolio note. 9 tests pass (the two public-home tests and `test_route_security_matrix.py`), exit 0. `node --check` passes on `marketing.js`. The page was opened in the browser: five stages in one row at 1440 px, one card in a swipe rail at 390 px with no sideways scroll. No console errors on the page.

## 2026-12-14 — Platform section with six feature cards

- `marketing/home.html` gains the Platform section (brief section 5): the headline "Everything Your Trading Workflow Needs.", its description, and exactly six cards in the given order — Intelligent Trading, Advanced Research, Portfolio Intelligence, Automated Execution, Risk Management, Team Collaboration. Each card has a line icon and the brief's copy. The copy names the Windows execution worker for MT5 and says nothing about profits.
- `marketing.css` holds the section: `.platform-m`, `.section-head`, `.feature-grid`, `.feature-card`. Three columns on a wide screen, two below 1080 px, one below 640 px. Hover lifts the card, lights the top edge and recolours the icon tile. The animation stops under `prefers-reduced-motion`.
- The section carries `id="features"` and `scroll-margin-top`, so the nav "Features" link and the hero "Explore the Platform" button land below the sticky header. The Platform link still lands on the hero (`#platform`).
- Evidence: `test_public_pages_render_without_login` now checks the headline, all six card titles and the execution-worker line. 9 tests pass (the two public-home tests and `test_route_security_matrix.py`), exit 0. The page was opened in the browser: 6 cards in 3 columns at 1280 px. On a phone the cards sit in a left-to-right swipe rail (one card shows, the next peeks at the edge), so the section takes one card height instead of six. The mobile dashboard preview keeps its detail behind one button.

## 2026-12-14 — Home redirect, phone menu and a shorter dashboard preview

- `GET /` no longer redirects on a cookie alone. `home_page` now checks the token with `MobileAuthService.get_session_context`, redirects only for a live session, and clears a dead cookie. Before this, an expired cookie sent the visitor to the Command Center, which answered "Invalid or expired session".
- New test `test_stale_session_cookie_stays_on_the_public_home` in `tests/test_api_keys_notifications.py`: a bad cookie gets 200 with the public home and a `set-cookie` that clears it.
- The phone menu is a bottom sheet, not a narrow dropdown: large rows with a one-line description, a close button, a scrim, a body scroll lock, Escape to close, and Sign In and Get Started at the bottom. The phone bar keeps the logo, a small Get Started button and a 44 px menu button.
- On a phone the dashboard preview now opens with the metric cards and the equity curve, then one button, "Show strategy detail", for the strategy allocation and the four side panels. The page drops from 1840 px to about 930 px. A wide screen still shows every panel and hides the button. Without JavaScript the whole card shows.
- The marketing page had no `[hidden]` rule, because it does not load `base.css`, so `hidden` did nothing and the menu showed on load on a wide screen. `marketing.css` now sets `[hidden] { display: none !important; }`.
- Three small facts sit under the hero value points (Paper first, Exits stay open, Workspaces stay separate). They are app rules, not marketing claims.
- Evidence: full suite `462 passed, 19 skipped`; `node --check` passes on `marketing.js`; the browser shows the sheet open and closed at 390 px, the detail button opening 792 px of panels, and the desktop header, hero and chips at 1440 px.

## 2026-12-14 — Beacon brand logo, tab icon and home-screen icons

- The brand art (beacon rays, rising arrow, MT5 mark) replaces the old "B" tile in the top bar of the app shell, the sign-in page and the marketing navigation.
- New `tools/make_brand_icons.py` cuts the emblem out of the art and writes every icon: `app/static/favicon.png` (64), `app/static/favicon-32.png`, `app/static/icons/beacon-mark.png` (128), `beacon-192.png`, `beacon-512.png`, `beacon-apple-180.png` and `beacon-maskable-512.png`.
- The crop stops above the word BEACON, because the words do not read at icon size. The small sizes use a tight crop with a small brightness lift. The maskable icon keeps 12% free on each edge, so a round or square launcher mask does not cut the art.
- Templates now declare the PNG icons and the Apple touch icon. `/static/favicon.svg` is no longer linked. The manifest keeps the same three files, so an installed app gets the new art on the next update.
- Evidence: all seven files written at the stated sizes, `tools/make_brand_icons.py` exits 0, 15 tests pass (`test_pwa.py`, `test_route_security_matrix.py`, the public-pages test), and the browser shows the mark at 34 px in the header with no console error.

## 2026-12-14 — Marketing site: sticky navigation and hero

- The signed-out home (`GET /`) now renders `app/templates/marketing/home.html`, which extends `marketing/base.html`: sticky navigation (Platform, Features, Strategy Research, Pricing, Documentation, Sign In, Get Started) and the hero with the dashboard preview.
- The marketing pages load their own `app/static/css/marketing.css` and `app/static/js/marketing.js`. They do not load the app shell CSS or JS, so a marketing change cannot move the signed-in product UI. The brief's colours live as local variables under `.site`.
- The dashboard preview uses sample numbers, is labelled "Illustrative dashboard. Sample data, not live performance", and shows no profit promise. The nav and the mobile menu close on Escape, and every animation stops under `prefers-reduced-motion`.
- `PREMIUM_WEBSITE_BRIEF.md` is in the repo as the reference. Section 17 now names Fly.io instead of Render.
- `test_public_pages_render_without_login` now checks "Sign In" and "Explore the Platform", because the old "Command Center" line is no longer on that page.
- Evidence: `node --check` passes on `marketing.js`; 11 tests pass (`test_api_keys_notifications.py::test_public_pages_render_without_login`, `test_route_security_matrix.py`, `test_health_probe.py`); local server on `127.0.0.1:8010` answered 200 on `/`, `/pricing` and `/login`. The page was opened in the browser. Not built yet: sections 5 to 15 of the brief.

## 2026-12-14 — Web host moved from Render to Fly.io

- `fly.toml` replaces `render.yaml`. It builds the repo `Dockerfile`, listens on port 8080 through `$PORT`, checks `/health` every 30 seconds, and sets `auto_stop_machines = "off"` so the Machine never sleeps. The four secrets stay out of the file: `DATABASE_URL`, `SAAS_CSRF_SIGNING_KEY`, `MT5_PROFILE_ENCRYPTION_KEY`, `CONTROL_API_KEY`.
- Why: cost and sleep. A 512 MB Machine costs about $4.26 a month in Frankfurt, and the Free plan includes $5 of use a month, so the web tier costs $0. Render charges $7 a month for a service that never sleeps, and its free plan sleeps after 15 idle minutes. Sleep breaks login latency, the proxy timeout, and the reconcile and billing loops. Frankfurt is a short hop from the Supabase project in Ireland.
- Frankfurt, not Amsterdam. Amsterdam is deprecated: `fly deploy` fails there with "Region ams is deprecated and cannot have new resources provisioned", so the first deploy cannot create a Machine. Frankfurt costs about $0.43 a month more and leaves about 37 GB of traffic inside the $5 allowance.
- One Machine only, on purpose. `fly deploy` starts two Machines by default, about $7.66 a month, which breaks the $5 allowance. The runbook now uses `fly deploy --ha=false` and checks `fly machines list`. `fly.toml` keeps `auto_stop_machines = "off"` and `min_machines_running = 1`, so the single Machine never sleeps. If use passes $5, Fly bills the whole month, not only the part above $5.
- `netlify.toml` now points `WEB_TIER_ORIGIN` at `https://beacon-go4wealth.fly.dev`. `CLOUD_DEPLOYMENT_PLAN.md` has a Fly deploy runbook in §12.1.1, and the `TRUSTED_HOSTS` examples list the new host.
- Removed: `render.yaml`, and `.github/workflows/keepalive.yml`, because a Fly Machine does not sleep, so the 10 minute wake-up ping has no job left.
- The local secrets file is now `.env.deploy` (was `.env.render`). It is still in `.gitignore`, and the app does not read it.
- Evidence: `fly.toml` parses with `tomllib`; `tools/netlify_build.py` writes `_redirects` with the new origin; the full SQLite suite passes, so the move changes config and docs only. Not done: no Fly app exists yet, so `https://beacon-go4wealth.fly.dev` does not answer.

## 2026-12-14 — Guard against RLS with no policy; Render values in one local file

- New test `test_no_table_has_rls_without_a_policy` in `tests/test_postgres_rls.py`. It lists every table in the schema that has row level security turned on and no policy. It fails when the list is not empty. That state hides every row from `beacon_app` and blocks inserts, which is what broke startup on Supabase. The test runs on any host and on any new table, so a host trigger cannot bring the fault back without a red test. It needs the PostgreSQL job: `RUN_POSTGRES_TESTS=1`.
- The two database URLs moved out of the temporary folder into `v4/.env.render`, next to `TRUSTED_HOSTS` and `CORS_ALLOWED_ORIGINS` for the Render dashboard. The file is in `.gitignore`, and the app does not read it. The temporary file is deleted.
- Evidence: `RUN_POSTGRES_TESTS=1 pytest tests/test_postgres_rls.py -q` → 7 passed on a fresh PostgreSQL 16 container with every migration. The same query on Supabase project `flojkhkojhqjhgtamihz` returned no rows, and 36 tables there have RLS, all with a policy.

## 2026-12-14 — First Supabase deploy: three startup blockers fixed

- Ran the real bootstrap on Supabase project `flojkhkojhqjhgtamihz` (West EU Ireland, pooler `aws-1-eu-west-1.pooler.supabase.com`, port 5432) and found three faults that only appear on a managed host.
- `deploy/supabase/bootstrap.sql`: the `ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator` block failed with 42501 because the executor (`postgres`) is not a superuser and not a member of that role. The script now grants `beacon_migrator` to the executing role first.
- `alembic.ini` pinned `sqlalchemy.url = sqlite:///./beacon.db`, which wins over the environment, so `alembic upgrade head` silently migrated the local SQLite file. The line is now empty and `alembic/env.py` reads `MIGRATION_DATABASE_URL` first, then the ini value, then `DATABASE_URL`.
- Supabase runs an `ensure_rls` event trigger that turns on row-level security for every new table in `public`. The global tables (tenants, app_users, plans, strategy_registry, ...) have no `tenant_id`, so they got RLS with no policy: `beacon_app` read zero rows and startup failed with `new row violates row-level security policy for table "strategy_registry"`. New revision `20261214_000033_global_tables_rls` turns RLS off only on tables that have no policy, so a tenant table can never be weakened.
- Evidence: `alembic upgrade head` reached `20261214_000033` on the pooler. The database has 47 tables, 36 with forced tenant RLS, and 39 policies. The app then booted against that database with `ENVIRONMENT=production` and `beacon_app`: `/health` returned `{"status":"ok"}`, and `/`, `/login`, `/pricing` and `/static/css/tokens.css` returned 200 (`/api/status` 401 as expected without a session).
- Not done: the Render service does not exist yet, so the live domain still points at the wrong origin.

## 2026-12-14 — Render origin: move off the taken beacon-web hostname

- Cause found: `netlify.toml` sent every request to `https://beacon-web.onrender.com`. That hostname belongs to a different Render account and serves a Next.js accessibility demo. Netlify was working as designed; the origin was wrong. Our app answers 404 on that host for `/health`, `/login` and `/static/css/tokens.css`.
- `render.yaml` now names the service `beacon-web-prod`, and `netlify.toml` sets `WEB_TIER_ORIGIN = "https://beacon-web-prod.onrender.com"`. Render hostnames are unique across accounts, so a new name is the only fix. The `CLOUD_DEPLOYMENT_PLAN.md` examples match.
- Evidence: `render.yaml` and `netlify.toml` parse. `tools/netlify_build.py` writes `_redirects` with the new origin (build inside `dist`). `https://beacon-web-prod.onrender.com` answered 404 on 2026-12-14, so the name is free.
- Not done: the service does not exist yet. The steps are in the deployment plan: Supabase bootstrap, `alembic upgrade head`, then create the Blueprint service and paste its secrets in the Render dashboard. The live domain cannot serve this app until that service is healthy and Netlify is redeployed.

## 2026-12-14 — Beacon landing page at the signed-out home

- The signed-out home page (`/`) is now a full landing page. It has a top bar with Plans, Privacy, Terms, Status and Sign in. It has a hero with the safety facts. It has the three main areas, the plans table from server data, and a safety section. A signed-in user still goes to the Command Center. No live numbers are shown. The page shows only catalog values and safety facts.
- Evidence: public-page, pricing and route-matrix tests pass (9 tests). Browser check on a local server at desktop and phone widths: the page renders in one column on a phone with no sideways scroll. The local `/` and `/pricing` and `/login` answers were 200. `/status` was operational.
- Note: `https://beacon.go4wealth.org` and `https://beacon-web.onrender.com` currently show a different accessibility-demo page. That page is not served by this repo. This change does not fix the live address. The live address needs the Netlify and Render setup in the deployment plan.

## 2026-12-13 — P4.3 step 1: golden tests for trading.py

- New `tests/test_trading_golden.py` (14 tests) pins current behavior for all six P4.3 areas before any code moves: snapshot fields (Binance and MT5), execution (dry-run buy and sell trade dictionaries with exact quantity, fee, and realized profit; MT5 lot-volume resolution), risk (the spread block message and full response), reconciliation (dry-run skip and the live Binance response), symbols (selection, volumes, rounding, and the four error messages), and backtesting (exact result keys, seeded MT5 metrics, Monte Carlo and trust values, and the portfolio correlation matrix).
- Values were captured from the running code with the fake clients in `tests/test_trading.py`. The tests call the public `TradingService` API only, never the domain services directly, so the same goldens must stay green while P4.3 steps 2–3 move code into `app/domain/trading/`. No production code changed in this step.
- State found, recorded honestly: `TradingService` already writes one-line delegates for snapshot, execution, risk, reconciliation, symbols, and backtesting, and lazily builds the domain services. But the domain services mostly call back into `TradingService`, and the real logic still sits in `app/services/trading.py` (3226 lines). A duplicate later definition of the symbol methods also still sits in the big file and wins. Moving real logic one domain at a time is steps 2–4 and has not started.
- Evidence: `tests/test_trading_golden.py` 14 pass; wider set (test_trading, golden, portfolio risk, position orchestration, P0 isolation) 92 pass.

## 2026-12-13 — P4.6: documentation truth pass

- `ARCHITECTURE.md`, `MEMORY.md`, `AUDIT_MEMORY.md`, and `SAAS_SECURITY.md` now state measured facts at commit `9ba94ce`: migration head `20261213_000031_api_keys_notifications` (32 revisions, one head), 33 RLS tenant tables, `app/main.py` 423 lines, `app/api/pages.py` 419, `app/services/bot_runtime.py` 390, `app/services/trading.py` 3226 (P4.3 deferred), and the deleted dead duplicates `app/config.py`/`app/models.py`.
- Status lines now read: P0/P1/P2 passed (P2 on CI/local evidence, managed Supabase re-run pending), P3 built locally, P4.1/P4.2/P4.4/P4.5 done. P5 release gates and managed staging stay open. Older dated sections in `MEMORY.md` and `AUDIT_MEMORY.md` remain as history and are labelled as superseded.
- Evidence: documents only, no code change. A fresh ten-file test run passed 105 tests on 2026-12-13.

## 2026-12-13 — P4.5: inline routes moved out of main.py; legacy page crash fixed

- `app/main.py` went from 1101 lines to 423. The public pages (`/`, `/status`, `/privacy`, `/terms`, `/login`, `/pricing`, `/invite/{token}`), `/legacy-dashboard`, `/api/status`, `/api/risk/emergency-stop`, `/api/reconciliation/status`, `/api/journal/executions`, `/metrics`, and `/api/ml/*` now live in `app/api/pages.py` as `build_pages_router`, wired in `create_app` the same way as the other routers. Startup helpers (bot state, MT5 startup checks, snapshot loaders), the no-store middleware, the background trading and reconciliation loops, and the billing maintenance loop moved to `app/services/bot_runtime.py`. `app/main.py` keeps only lifespan, app creation, the plan error handlers, and re-exports, so every old import from `app.main` still works and tests needed no import changes.
- No behavior change by design: the move is verbatim code with only the decorator prefix changed (`@app.` to `@router.`) and two dependency names passed in. A route parity check against the pre-move app shows 124 routes before and 124 after, with none missing and none extra.
- One real bug fixed during the move: `/legacy-dashboard` in development mode rendered the shared shell without a `plan` value, so the template crashed with `plan is undefined` (500) whenever `legacy_control_api_enabled` was on. The legacy route now passes the real plan payload for a signed-in tenant (the same payload the Command Center uses) and `None` for the anonymous legacy operator. This crash existed before the move; the move only made it visible.
- Evidence: focused tests (route security matrix, plan gating, API keys and notifications, app) pass, 65 tests. Ruff fatal checks and compile are clean on `app/main.py`, `app/api/pages.py`, and `app/services/bot_runtime.py`.
- Browser check on a local server (throwaway database, Desk owner): sign-in went to the Command Center; signed-in `/` redirected to `/ui/command-center`; `/ui/account` showed the API keys panel; `/legacy-dashboard` rendered 200 with the Legacy compatibility title (anonymous request also 200 after the fix); `/api/status` still refused a tenant user with the platform message (unchanged gate). Public pages `/`, `/status`, `/pricing`, `/privacy`, `/terms`, `/login` all answered 200.

## 2026-12-13 — Key login review: downgraded owners can still revoke, RLS list fixed

- A fresh review of the key plan gate (`7cb4377`) found three real problems. All three are now fixed.
- Problem 1, database protection list: migration `20261213_000031` enables forced row-level security (RLS, the database rule that hides other tenants' rows) on `personal_api_keys` and `tenant_notifications`, but `app/services/rls_manifest.py` did not list either table. The startup guard and the PostgreSQL policy test read that list, so both tables were silently skipped. Both tables are now listed (33 tables total). A new test proves both names are in the list.
- Problem 2, a downgraded owner was locked out of their own keys: `list_keys` and `revoke_key` required `api.access`, so after a downgrade to Paper the owner could not see their keys or kill a leaked one, and the leaked key would work again if Desk returned. Listing and revoking are now never plan-gated. Creating a key still needs `api.access` (402 on Paper). The `/ui/account` page already caught the refusal and showed the locked state, so the page needed no change; its table now shows the key with a Revoke button on Paper.
- Problem 3, last-used stamp: `verify_key_for_bearer` stamped `last_used_at` and committed before the plan check, so a refused downgraded attempt looked like a successful use. The check now only finds the row. The caller stamps last use with `touch_key` after the plan check passes, and commits once. A refused attempt no longer moves the stamp. The dead `except PlanRequired: raise` clause in `optional_current_principal` was also removed; `PlanRequired` is not an `HTTPException`, so it always propagated to the 402 handler.
- Tests: two new tests prove a downgraded owner can list and revoke by sign-in while create stays 402 and a revoked key stays dead after Desk returns, and that last use is stamped only after a success. The focused set passes (16 tests in `tests/test_api_keys_notifications.py` and `tests/test_rls_manifest.py`). Ruff fatal checks and compile are clean on the changed files.
- Browser check on a local server (throwaway database, Desk owner): Create key showed the plain key once and kept it on screen (reload mark still set). The key returned 200 on `/api/me` as Desk. After a downgrade to Paper it returned 402 `PLAN_REQUIRED/api.access`, while the session returned 200. The Account page on Paper showed Locked with no Create button, and the row "Review script" still showed Active with a Revoke button. Revoke by sign-in showed "Key revoked. It no longer works." at about 2 seconds with the mark still set, the page reloaded by 3 seconds, the row read REVOKED, and the key then returned 401.

## 2026-12-13 — Key login checks the current plan

- A key now stops working when the tenant plan no longer includes `api.access`. Every key login checks the stored plan snapshot with `require_feature(..., "api.access")`. A downgrade from Desk to Paper now makes the key return 402 `PLAN_REQUIRED`, not 200. The key row is not revoked. Sign-in still works. Restoring Desk makes the same key work again.
- Evidence: a new test creates a Desk key, downgrades to Paper, checks 402 with `feature` `api.access` and required plans Desk and Enterprise, checks sign-in still returns 200 and the key row stays ACTIVE, then restores Desk and checks 200 again. The full wide set passes (182 tests). Ruff and compile are clean on the changed files.
- Browser check on a local server: Create key stayed on screen with the reload mark still set. The key returned 200 on `/api/me` as Desk. After a downgrade to Paper it returned 402 `PLAN_REQUIRED/api.access`, while the session returned 200. After Desk was restored it returned 200. Revoke showed “Key revoked. It no longer works.” at about 2 seconds with the mark still set, reloaded by 3 seconds, the row read REVOKED, and the key then returned 401.

## 2026-12-13 — API key login, real notices, real `/status` check

- API keys now log in. A request may send `Authorization: Bearer beacon_…` where a session token used to go. The server finds the key by its hash (no tenant is trusted from the request), checks the user is active and still a member of the key's workspace, and stamps `last_used_at`. A dead, revoked, or made-up key gets 401. Session sign-in wins if both are sent. A key gets no browser CSRF shortcut: cookie writes still need the CSRF token, and a key can never create or revoke keys (403), so one leaked key cannot make new keys.
- key management (`/api/me/api-keys` create and revoke) now refuses an API-key caller with 403 `API keys cannot manage API keys.` Reads still work with a key.
- Notices now come from real events: a paid webhook writes "Payment received" with the plan name; a failed payment writes "Payment failed" and the plan stays in its grace; the maintenance job writes "Trial ended", "Plan is read-only" (dunning past grace), or "Plan ended"; a privacy export or delete writes "Data export ready" / "Data deleted" and writes "Privacy request failed" on failure. A replayed webhook writes no second notice.
- `/status` now runs a real `SELECT 1`. It returns `{"status":"operational","database":"ok","checked_at":…}` on success and 503 `{status:"degraded",database:"unavailable"}` when the database fails. A green status is now a real signal.
- Evidence: the full wide set passes (181 tests). Ruff fatal checks and compile are clean on the changed Python. Browser check on a local server (fresh session, Desk owner): Create key showed the plain key once and kept it on screen (`__reloadMark` still set). A fetch with the key to `/api/me` returned 200 with the owner's email; `curl` with the same key also returned 200. Revoke showed "Key revoked. It no longer works." at about 2 seconds with the mark still set, the page reloaded by 3 seconds, the row read REVOKED, and the same key then returned 401 from both the browser and `curl`.

## 2026-12-13 — High and Medium work: API keys, notices, account page, public pages, cleanup

- Overlap panel retested in the browser as a platform admin with SAAS_PLATFORM_ADMIN_ENABLED=true. Disable showed "London/New York overlap execution disabled." at about 2 seconds and reloaded by 3 seconds. Status became Disabled and the button became Enable overlap. Enable showed the enabled line the same way and reloaded. Both requests answered 200.
- Personal API keys (M6): a Desk or Enterprise user creates a key on the new Account page (/ui/account). The plain key shows once. The database stores only a hash and a short prefix. Revoke stops the key at once. A Paper user sees a locked panel that names the unlock plans. Cross-tenant keys cannot be read or revoked.
- In-app notices (M6): the server can write a notice for one tenant. The Account page lists notices with unread count. Mark read and Mark all read work after a session and CSRF check. Notices never carry secrets.
- Onboarding on the Account page: four steps in order (MT5 profile, plan check, team invites, paper first), each from real server state. Nothing there places a trade.
- Public pages: / is now a public home page for a signed-out visitor (plan catalog only, no tenant data). A signed-in visitor is sent to the Command Center at /ui/command-center. /status, /privacy and /terms are public and carry no tenant data. The old Command Center path / now lives at /ui/command-center; internal links were updated.
- Cleanup (P4 start): deleted the dead duplicate files app/config.py and app/models.py. The packages app/config/__init__.py and app/models/__init__.py were already the live modules. Removed the unused dummy nested-settings classes and proxy helpers from app/config/__init__.py. A new contract test proves the packages are the live modules and the dummy classes stay gone.
- Tests: new tests cover key create/hash/revoke, Paper refusal, cross-tenant refusal, tenant-scoped notices, and public pages. The route-security matrix now lists the four new public routes and probes /ui/command-center anonymously. The focused set passes: api keys/notifications, route matrix, config contract, import contract, app, plan gating, members, billing UI, tenancy and UI files. node --check is clean on the new account script.
- Browser check on a local server: public home, /status, /privacy and /terms render signed out. A platform admin re-ran overlap Disable and Enable (see above). On the Account page as Desk, Create key showed the plain key once and kept it on screen (no reload for this action, on purpose). Revoke showed "Key revoked. It no longer works." at 2 seconds and the row became REVOKED after reload.

## 2026-12-13 — Overlap panel hidden when the platform setting is off

- The overlap panel checked only the role. The server also needs the setting `SAAS_PLATFORM_ADMIN_ENABLED` on. A platform admin with that setting off saw a button that always failed with 403. The panel now checks both: role and setting.
- Tests: a new test proves a platform admin sees no panel while the setting is off. The existing test turns the setting on first. All 7 tests in `tests/test_ui_action_feedback.py` pass.
- Browser check on a local server: a platform admin with the setting off had no panel and no button, and the Recent commands panel still showed. A normal owner with the setting on had no panel and no button. Both are correct.

## 2026-12-13 — Command Center automation and overlap buttons tested in browser

- Automation Start and Stop now work end to end. Start opens the confirm dialog. The phrase START is typed. Confirm sends one command request. The receipt line “Set Automation queued · command #… ” stays for 3 seconds. Then the page reloads. Stop sends its command with no dialog. It shows the same way.
- The overlap button was missing from every page. The script also sent the wrong field name: “disabled” instead of “enabled”. The server rejects that with 400. The script now sends “enabled”. The Command Center now shows the overlap panel only to a platform admin. The server route needs a platform admin. A normal owner saw a button that only failed with 403. Now the owner sees no button. The panel shows the current state from the server and the right next action.
- Browser check with a local database and a throwaway platform admin: Disable overlap showed “London/New York overlap execution disabled.” at 2 seconds. The page reloaded by 3 seconds. Status became Disabled. The button became Enable overlap. Enable overlap showed “London/New York overlap execution enabled.” the same way. Status became Enabled. Both requests answered 200. A normal owner click answered 403 with the error line kept visible, which proved the old broken path.
- Full Command Center check in the same run: Run Strategy Now queued command #3 and kept its line. Release halt opened its dialog, took the phrase RELEASE, queued command #4, kept its line, then reloaded. Activate halt took a reason, queued command #5, kept its line, then reloaded. All command requests answered 200.
- Tests: two new tests prove a normal owner sees no overlap button and a platform admin sees it with the right state and action. The script test proves the “enabled” field. All 20 tests in the three UI files pass. `node --check` is clean on the Command Center script.

## 2026-12-13 — Other buttons keep their success message visible before reload

- I searched all scripts for reloads and page moves. Five buttons reloaded too fast and hid their success line. Billing Start trial waited 600 ms. Members actions waited 500 ms. Command Center automation, emergency halt, and overlap save reloaded at once. The workspace switch also reloaded at once; it showed no line at all before. All six now scroll the line into view and wait 3 seconds before reload, like Save, Activate, and Delete on Administration. The switch line now names the workspace: "Switched to … . Reloading…".
- Left alone on purpose: sign-in, sign-out, and the re-sign-in sheet move to another page at once because no success line is read first. Billing checkout leaves for the payment provider's page, which is the point of the button. Members invite creation shows the one-time invite link and does not reload.
- Tests: a new file proves billing, members, and workspace switch use the delayed reload and that the old 500 ms and 600 ms waits are gone. A new test in `tests/test_ui_action_feedback.py` proves the three Command Center handlers use it and that no handler reloads at once. All 18 tests in the three UI files pass. `node --check` is clean on the four changed scripts.
- Browser check on a local server: Billing Start trial showed "The request was accepted." at 2 seconds; the page reloaded by 3 seconds; the server answered 200. Members invite revoke showed "Done." at 2 seconds; the page reloaded by 3 seconds; one request, 200. Command Center emergency halt showed "Emergency Halt queued · command #1 · queued …" at 2 seconds; the page reloaded by 3 seconds; one command request, 200. Workspace switch showed "Switched to Visual Second Workspace. Reloading…" at 2 seconds; the page reloaded by 3 seconds; the switch request answered 200.

## 2026-12-13 — Save profile keeps its success message visible before reload

- The Save profile button still reloaded the page after 500 ms. The success line flashed and vanished. It now uses the same helper as Activate and Delete. The line stays on screen for 3 seconds. The page scrolls it into the middle of the view first. Then the page reloads.
- Tests: the delayed-reload test now covers Save, Activate, and Delete. It proves all three use the helper, that the old 500 ms wait is gone, and that each handler keeps its own success line. `node --check` is clean on the Administration script.
- Browser check on a local server: the seeded profile was deleted to open the form. The form was filled with a new throwaway profile and Save was clicked. One second later the result line read "Profile Save Check Profile saved without activation." and sat in the view. The request answered 200. Four seconds later the page had reloaded, the result was empty, and the saved profile showed in the table.

## 2026-12-13 — Administration success message stays visible before reload

- The Activate and Delete buttons reloaded the page at once after a good answer. The success line was written first, but the reload cleared it before anyone could read it. Both buttons now keep the line on screen for 3 seconds, then reload. The page scrolls the line into the middle of the view first, so the result is easy to see. Both buttons use one small helper for this.
- Tests: a new test in `tests/test_ui_shell.py` proves both handlers use the delayed reload, that no handler reloads at once, and that each handler keeps its own success line. The file now has 10 tests, all pass. `node --check` is clean on the Administration script.
- Browser check on a local server with the fake broker client from the last entry: Activate was confirmed with ACTIVATE. One second later the result line held "Profile active. The isolated account worker will use it. Live trading remains governed separately." and sat in the view. Four seconds later the page had reloaded and the profile showed ACTIVE with its buttons disabled. Delete was confirmed the same way with DELETE. The line held "Profile deleted." One request each, both 200, then the reload.

## 2026-12-13 — Administration Activate and Delete confirmed end to end

- A throwaway inactive profile was seeded on the Administration page in the browser. Delete was confirmed: the phrase DELETE was typed, Confirm was clicked, the page sent `DELETE /api/mt5/profiles/1`, the server answered 200, the page reloaded, and the row was gone. The table then showed "No saved MT5 profiles." The profile was re-seeded. Activate was confirmed the same way: the phrase ACTIVATE was typed, and the page sent `POST /api/mt5/profiles/1/activate`. The server answered 200. The profile then showed ACTIVE and Passed. Its Activate and Delete buttons were disabled, as the page intends for an active profile.
- Two things were learned. First, activation runs a live broker connection test before it saves anything. A throwaway profile can only pass that test against a fake broker answer, so the local check server gave the profile service a fake client that answers the account query with no real call. Second, the success line said "Profile queued for its isolated account worker." That text is now a lie: the activate handler reloads the page at once, so the line never shows. It also hides the truth that the profile is now active. The line now reads: "Profile active. The isolated account worker will use it. Live trading remains governed separately." It still never shows on screen, but no wrong text remains in the code.
- New tests in `tests/test_ui_shell.py`: confirming Delete removes the profile row from the database; confirming Activate (with a fake client whose connection test passes) makes the profile active, records a passed connection test, and answers with `worker_status` PENDING; the script carries the new success line and not the old one. The file now has 9 tests, all pass. `node --check` is clean on the Administration script.
- This proves both confirm paths in the browser and on the server. It does not prove a real broker login. No real MT5 terminal or broker account was involved.

## 2026-12-13 — Administration Activate and Delete clicked end to end

- A seeded inactive MT5 profile (Visual Demo Profile) was opened on the Administration page in the browser. Clicking Activate opened the confirm dialog with the title Activate runtime profile, the phrase field shown, and the required phrase ACTIVATE. Clicking Cancel closed the dialog. No request went to `/api/mt5/profiles`. The profile stayed INACTIVE and both buttons stayed enabled. Clicking Delete opened the confirm dialog with the title Delete inactive profile, the phrase field shown, the required phrase DELETE, and the danger style on Confirm. Clicking Cancel closed it the same way. No request went out. The profile stayed on the page, still INACTIVE, with both buttons enabled.
- Nothing was broken in this round. No product code changed. One new test in `tests/test_ui_shell.py` proves the page renders a saved inactive profile with both buttons enabled. The file now has 6 tests, all pass. `node --check` is clean on the Administration and dialog scripts, and the old broken dialog name is gone.
- This proves the cancel path end to end. It does not prove the confirm path. Confirming Activate would run a live MT5 connection test, and confirming Delete would remove the profile. Neither was run in the browser.

## 2026-12-13 — System health reads the right answer; Administration confirm fixed

- The System health dialog read `/api/ui/workspaces/command-center`. That answer has no `system_health` block, so every line showed an em dash. The dialog now reads `/api/ui/workspaces/administration`, which carries `system_health`. The field names already matched.
- The Administration profile buttons were broken. Activate and Delete called `window.BeaconDialogs.confirm`, which does not exist. Both buttons now call the real dialog, `window.BeaconConfirm`. Activate asks for the phrase `ACTIVATE`. Delete asks for `DELETE` and uses the danger style.
- Evidence: wider set 127 pass after the last template change. Two new tests in `tests/test_ui_shell.py` (the health endpoint carries the fields the dialog reads; the Administration script uses the real dialog name and phrases) — 5 pass in that file. `node --check` clean. Browser check on a local server: the System health dialog shows Environment DEVELOPMENT, Mode DRY_RUN, Database sqlite ready, and Reconciliation NOT_RUN. The confirm dialog opens and resolves true when the required phrase matches. No saved profile existed in the test database, so the Activate and Delete buttons themselves were not clicked; the dialog they call was tested directly.

## 2026-12-13 — App shell: nav groups, account menu with sign-out, system health sheet (UI-5)

- Plan phase UI-5, built fifth. The left rail now groups pages under Monitor (Command Center, Market Intelligence, Strategies), Operate (Portfolio & Risk, Positions & Execution, Research Lab, Operations, Administration), and Workspace (Plan & usage, Members & seats). Groups come from `navigation_groups` in the UI projection. The top bar has an Account menu with the signed-in email, Plan & usage, Members & seats, and Sign out. Sign out calls `POST /api/auth/logout`, clears `beacon.csrfToken` and `beacon.returnTo` from `sessionStorage`, and goes to `/login`. The logout endpoint now revokes the session the caller authenticated with, by session id, so a header (bearer) sign-out dies too; before, only a cookie token was revoked. A System health button at the bottom of the rail opens a dialog that reads `/api/ui/workspaces/command-center` and shows the server state, environment, mode, database, reconciliation, last cycle, and last error. The mobile restriction note now states the reason in one sentence: high-impact controls stay on desktop so a mis-tap cannot place a trade.
- Evidence: new `tests/test_ui_shell.py` (3 tests: grouped nav and account menu markup, shell script and CSS, sign-out revokes the bearer session so `/api/me` returns 401). Wider set passes (127 before the base.html script-tag fix; 28 re-run after). Browser check on a local server: groups render as Monitor, Operate, Workspace; the Account menu opens with `aria-expanded=true`; Sign out lands on `/login` with the CSRF and return-path keys cleared.


## 2026-12-13 — Screen refinements (UI-4)

- Plan phase UI-4, built fourth. The sign-in page no longer carries an inline `style`; the panel uses `.login-panel` in `components.css` instead. The Research backtest form shows a preview panel that lists exactly what will be sent (symbol, candles, balance, amount, fee override or its fallback) and updates as the user types, before anything runs. The Administration profile form is grouped into three labelled steps — Account, Connection, Symbols and volume — and the subtitle states the order: test, then save.
- Evidence: new `tests/test_ui_screen_refinement.py` (2 tests: login panel class and no inline style, preview and step markup), plus UI-1, UI-2, UI-3 files — 12 pass; `node --check` clean. Browser check on a local server: sign-in panel 512 px wide with no style attribute; Research preview shows "Preview — nothing has run yet" with current values before submit; Administration fields carry ten labels across three step headings.


## 2026-12-13 — Server-paged journals and mobile card lists (UI-3)

- The plan is `UI_UX_DESIGN_PLAN.md` phase UI-3, built third. The four journal tables (executions, risk decisions, incidents, experiments) now page on the server through `GET /api/ui/journals/{dataset}` with page size 25, debounced server search, Previous/Next controls, and a row count line. The old client-side row-hide filter no longer owns a paged table; it still serves the remaining client tables. Cells come from the server answer only; a missing value is an em dash, never a zero. Below 768 px each table becomes a labelled field list: header text becomes the field label, so no value is invented in the browser.
- Evidence: new `tests/test_ui_paged_tables.py` (2 tests: endpoint pages 60 rows as 25/25/10 and searches, page markup and script and CSS). Wider set: billing, plans, members, gating, tenancy, route matrix, app, config, UI-1 and UI-2 files — 120 pass; ruff clean; `node --check` clean. Browser check on a local server with 60 seeded executions: page 1 shows 25 rows with "Page 1 of 3 · 60 rows" and Previous disabled; Next loads page 2; search `SYM007USD` returns "Page 1 of 1 · 1 row"; at 390 px width the page has no horizontal scroll and fields show as labelled cards.


## 2026-12-13 — Trust layer: freshness chips, neutral evidence badges, no-store (UI-1)

- The plan is `UI_UX_DESIGN_PLAN.md` phase UI-1, built second after UI-2. New `app/templates/macros.html` holds the shared pieces: `freshness_chip` (server `as_of` plus `freshness_seconds`, amber stale marker past 60 s), `evidence_badge` (HEALTHY is a neutral evidence badge, not green; DEGRADED amber; CRITICAL red; UNAVAILABLE and INSUFFICIENT_EVIDENCE neutral), `direction_badge` (BUY/SELL are neutral labels with an arrow, never green/red), and `empty_state` with default, insufficient, and error variants, each with a reason and a next step. Panel headers on Command Center, Market Intelligence, Portfolio & Risk, and Operations now carry the chip and the evidence badge. `--text-dim` is `#8294ab`. `Cache-Control: no-store` is set by a small middleware on dynamic responses only; `/health` and `/static/` keep normal caching. Number and duration helpers (`fmt_price`, `fmt_percent`, `fmt_money`, `fmt_duration`) now live in one place in `app/api/dashboard.py`; a missing value is always an em dash, never `0`.
- Evidence: new `tests/test_ui_trust_layer.py` (5 tests: helpers never invent zero, chips and badges on pages, neutral direction labels, no-store scope, stale marker). Wider set: billing, plans, members, plan gating, tenancy, route matrix, app, config — 112 + UI-2/UI-1 files pass; ruff clean. Browser check on a local server: Command Center chips read "As of 2026-12-13 15:10:03"; the Healthy badge is neutral; `--text-dim` reads `#8294ab`; Portfolio & Risk shows "Insufficient evidence" as a dashed neutral badge; Market Intelligence shows the error empty state with a next step; `/login` carries `no-store` while `/health` and static files do not. A screenshot of Portfolio & Risk confirmed the chips and badges. The screenshot conversion also showed the top risk limits (`Correlation cap 0.0`, `VaR limit 0.0%`) as configured values from settings, not missing-value zeros; no screen prints `0` for a missing number.
## 2026-12-13 — Action feedback: human receipts, repeat-safe commands, tenant scheduler line (UI-2)

- The plan is `UI_UX_DESIGN_PLAN.md` phase UI-2. Six steps, in order. (1) Scheduler line fixed first: `TenantRuntimeService.get_state` now derives `last_run` and `last_error` from the tenant's own recent `TenantCommand` rows and returns them in `/api/tenant/runtime`. The process-wide bot state is never used, so one tenant's line can never overwrite another's. (2) Raw JSON is gone from action results: `app-shell.js` shows a human line, for example "Run Cycle queued · command #1 · queued 02:58:58 PM". Errors keep the plan panel, the 401 sheet, and a reference id. (3) The Command Center shows the last 5 commands from `GET /api/tenant/commands?limit=5`, so a receipt survives a reload. (4) `api-client.js` sends one `X-Idempotency-Key` per user intent; the key is kept in memory until the request succeeds, so a retry after a timeout cannot make a second command. (5) One in-flight action per panel: all controls in the panel disable and the panel gets `aria-busy`. (6) A `401` opens a sign-in sheet (`reauth.js`); the page stays behind it, the return path is kept in `sessionStorage`, and no write is replayed by itself. Polling pauses while the tab is hidden.
- Evidence: new `tests/test_ui_action_feedback.py` (3 tests: own-tenant last run/error, same key enqueues once, page and script markup). Wider set: members, billing, plan gating, SaaS plans, route matrix, app, config, and the new file — 86 + 32 run, all pass; ruff clean; `node --check` clean. Browser check on a local server: sign-in, scheduler shows "Automation stopped", Run shows "Run Cycle queued · command #1 · queued 02:58:58 PM" in the panel, the toast, and the Recent commands list; Last run then shows that time. The screenshot showed the top of the page; the receipt text was read from the page itself.

## 2026-12-13 — Sign-in picker display fixes (M5 fix 5)

- A browser check of fix 4 found two display defects on the sign-in page. The shared three-column form squeezed the workspace dropdown into a narrow cell, so long names were cut off ("demo personal te…"). The password-accepted message also showed twice: once as picker helper text and once as the status line.
- The sign-in form is now one column (`.login-form` in `components.css`), so the workspace picker spans the full panel width. The duplicate helper element (`#workspace-help`) is removed from the page and the script; the single status line in `login.js` carries the message. The probe-first flow is unchanged: step 0 still probes with `workspaces_only`, step 1 still signs in once with the chosen workspace.
- Evidence: `tests/test_members.py` 18 pass (the picker page test now asserts the one-column class, the CSS rule, exactly one "Password accepted" string in `login.js`, and no `workspace-help` anywhere); wider set 109 pass; `node --check` clean on the sign-in scripts. Browser check on a local server with a two-workspace user: the picker is 474px wide in a 510px panel and shows "demo personal tenant (home)" in full; the page contains exactly one "Password accepted" text; choosing Atlas Trading Desk still opened the dashboard as TRADER.

## 2026-12-13 — Sign-in workspace list shown only after the password passes (M5 fix 3)

- Removed the public call `GET /api/auth/workspaces?email=...`. It showed workspace names and roles for any email before a password check and is gone. The sign-in page makes no call on email change. The user types the password and signs in. The server checks the password, then returns the person's workspace list in the sign-in answer. Only then does the page show the list and ask for a choice. Home opens by default. Choosing another workspace switches the session there before the page moves on.
- A wrong password returns no workspace list. The browser shows only "Invalid email or password."
- Top bar style fix: the account picker (`#workspace-picker-field`) is now one row with the plan badge, the user name, and the role. Before, the shared form style made it a tall stacked block wider than the top bar.
- Visual check: I started the app on a local SQLite database with one user in two workspaces. Wrong password: no names shown. Right password: "Demo personal tenant (home)" and "Atlas Trading Desk" shown, home first. Continue with the team workspace: the dashboard opened in the team workspace with role VIEWER, and the top bar picker showed "Atlas Trading Desk" in one row on a wide window. Screenshots were taken and described to me; the picker worked in both states.
- Evidence: `tests/test_members.py` 17 pass, route matrix pass (the public route is removed), ruff clean.
## 2026-12-13 — Picker review: probe sign-in, no stored list, CSRF recovery (M5 fix 4)

- Fresh review of fix 3 found three things worth fixing. The sign-in page created a real session in home, then a second one via switch; the home session stayed valid and wasteful. `login.js` and `workspace-picker.js` also wrote the workspace list to `sessionStorage` under `beacon.workspaces` where nothing read it, so names sat in the browser after sign-out. Register and switch answers carried a fake empty `workspaces` list.
- Sign-in is now probe-first. `POST /api/auth/login` with `workspaces_only: true` checks the password and returns the list only — no session, no cookie. Continue signs in once with the chosen `tenant_id`. A wrong password still returns 401 with no list. Editing email or password after the list shows resets the page to step 0, and the submit button disables while a call is in flight.
- No script stores `beacon.workspaces` any more. `_web_session_response` includes `workspaces` only for real sign-ins; register and switch omit the field.
- CSRF edge: a new browser tab has an empty `sessionStorage`, so cookie writes failed with 403 even with a valid session. `GET /api/me/csrf` re-mints the token for the cookie session, and `api-client.js` fetches it when the stored token is missing. A test proves the switch endpoint refuses a cookie session with no CSRF header (403) and accepts the minted token.
- Evidence: `tests/test_members.py` 18 pass (new probe and CSRF tests), wider set 109 pass, ruff and `node --check` clean. I did not view the pages in a browser this round.


## 2026-12-13 — Workspace picker on sign-in and account pages; moved-home accounts repaired (M5 fix 2)

- Sign-in page: a workspace list appears when the person belongs to more than one workspace. Home is marked and opens by default. Pick a different workspace before you sign in to open it. The list comes from `GET /api/auth/workspaces?email=...`, which returns names and roles only and creates no session. An unknown email gets an empty list.
- Account pages: the top bar now carries the same picker (loaded on every page that extends `base.html`). It lists every workspace the person belongs to, marks home, and switching reloads in the new workspace. A person with one workspace sees no picker.
- Sign-in now returns the person's workspace list, so clients can offer the same choice.
- Repair: `repair_home_tenants()` in `app/services/members.py` puts home back for accounts the first M5 build moved. It moves home only when the person owns an active personal workspace, home names a workspace they accepted an invite for, and the personal workspace was created before that acceptance. The invited membership stays. Running it again changes nothing. `login_user` runs it for that account, so a moved account repairs itself at its next sign-in and opens home. The repair writes a `HOME_TENANT_REPAIRED` audit row in the personal workspace.
- Route matrix: `GET /api/auth/workspaces` is public by design (picker data only, no session, empty for unknown email).
- Evidence: `tests/test_members.py` 17 pass (2 new: picker data plus repair and sign-in repair, pages carry the picker), wider set 108 pass, ruff clean on Python files. The picker pages were checked by tests for the picker markup and scripts; I did not view them in a browser.

## 2026-12-13 — Seat gate reads the stored snapshot; invite accept keeps the home workspace (M5 fix)

- The seat gate now reads `max_members` from the tenant's stored entitlement snapshot (`TenantEntitlement.limits_json`), the same source every other quota gate uses. An empty snapshot falls back to the plan's catalog limits, so old rows keep working. A snapshot that differs from the catalog now governs. This matches what the tenant bought and paid for.
- Accepting an invite now only adds a membership. It does not move the person's home workspace (`AppUser.tenant_id`) and does not end any sign-in. The old flow rewrote the home tenant and revoked every session, which left the personal workspace with no way back in. The person's home tenant stays home.
- A person opens a joined workspace by choosing it at sign-in (`tenant_id` on the login request, checked against an active membership) or by switching: `POST /api/me/workspaces/switch` issues a new session for that workspace, and `GET /api/me/workspaces` lists every workspace the person belongs to, home first. A plain sign-in still opens the home workspace.
- The invite being accepted already holds its seat, so it does not count against itself at accept time. Other open invites still count.
- Removing a member now ends only that person's sessions in the workspace they were removed from. Their home workspace sessions keep working.
- The invite page copy says accepting adds a workspace, not that it switches the account.
- Evidence: `tests/test_members.py` 15 pass (3 new: snapshot limit governs and refuses at the snapshot limit, empty snapshot falls back, removal ends only that workspace's sessions; the accept test now proves home tenant and prior sessions survive), wider set 106 pass, ruff clean.

## 2026-12-13 — Members and seats: invites, roles, seat quotas (M5)

- A tenant invites people with `POST /api/tenant/members/invites`. One seat is held per active member and per open invite. Past the plan's `max_members`, the server answers 429 `QUOTA_EXCEEDED` for the `max_members` metric.
- Roles: OWNER (all, plus plan and billing), ADMIN (invite and remove, but no new admins, no role changes, no removing the owner), TRADER (works, cannot invite), VIEWER (reads only). Only the owner changes roles. The last owner cannot be demoted or removed.
- Token hashes only: an invite stores the token hash, never the plain token. The plain token comes back once, in `invite_url`. An invite lasts seven days, works once, and stops when revoked. `/invite/{token}` is the accept page. `POST /api/invites/accept` needs the email the invite was sent to.
- Accepting an invite adds a membership only. The person's home workspace stays home and no sign-in ends. (Fixed after M5 landed: the first build moved the account home and revoked every session, orphaning the personal workspace. The person now chooses the workspace at sign-in or switches to it.)
- Removing a member sets the membership to REMOVED and revokes that person's sessions at once. The audit row stays.
- New `tenant_invites` table in migration `20261213_000030_tenant_invites`, with a forced RLS policy and a manifest entry. A session now belongs to the tenant on its session row; registration stamps the home tenant there.
- `/ui/members` is the member screen (nav item ten): seat count, invite form, member table with role changes and remove, and the open invites table. The invite link is shown once, to copy and share by hand; email delivery is not wired yet.
- Evidence: `tests/test_members.py` 12 pass, wider set 103 pass, migration upgrade, downgrade and re-upgrade checked on SQLite, ruff clean.

## 2026-12-13 — Billing: checkout, portal, webhook inbox, trial, invoices (M4)

- Billing is not tied to one payment company. Four gateways sit behind one interface in `app/services/billing_gateways.py`:
  - `stripe` — card checkout and the Stripe billing portal.
  - `paystack` — card and bank transfer, signed with SHA512.
  - `coinbase` — crypto through Coinbase Commerce.
  - `custom` — any hosted checkout that takes a JSON POST and signs its webhook with a shared secret (Bybit Pay, an own gateway).
- A gateway opens only when its own keys are set. `GET /api/billing/providers` lists the open ones. No key ever reaches the browser.
- `POST /api/billing/checkout` asks the provider for a hosted page and returns its link. The server holds the secret key. `POST /api/billing/portal` opens the provider's own page for cards, invoices and cancellation.
- `POST /api/billing/webhook/{provider}` checks the signature over the raw body. A bad or missing signature gets 401 and writes nothing.
- New `billing_webhook_events` table is the inbox. `(provider, provider_event_id)` is unique, so a provider retry changes the plan once and stores one row.
- New `invoices` table mirrors the provider invoices. `GET /api/billing/invoices` is tenant-scoped; `GET /api/ui/*` never mixes tenants.
- Trial: `POST /api/billing/trial` starts one free trial per account (`subscriptions.trial_used`). The maintenance job ends it to `PAPER` and `READ_ONLY`.
- Dunning: a failed payment keeps the plan for the grace days, then the job sets `READ_ONLY`. Reads and exits stay open.
- Migration `20261213_000029_billing_gateways`: the two tables, `subscriptions.trial_used`, and a forced RLS policy on each new table. The two tables are in `app/services/rls_manifest.py`.
- `/ui/billing` now has a Change plan panel (provider choice, plan buttons, trial), a Manage payment button, and an invoice table.
- Evidence: `361 passed, 17 deselected` before the route-matrix entry, `tests/test_billing_gateways.py` 14 pass, route matrix 7 pass. Seen in a browser on a local server with Stripe keys set: the plan buttons, trial offer, invoice row and provider choice render; Manage payment reported the provider error in the panel.

## 2026-12-13 — Plan refusals render as a panel, not raw JSON

- `api-client.js` keeps the answer body on the error (`error.payload`), so a page can read the code.
- New `app/static/js/plan-error.js` replaces the result panel with the same locked panel the pages use:
  - 402: the server's message, the feature name ("Scheduled automation"), the plans that unlock it, and a "Compare plans" link.
  - 429: the server's message, the meter ("1 of 1 used"), the reset date and time in the reader's locale, and a "See plan and usage" link.
  - Every value is set with `textContent`. A server string never becomes HTML.
  - Any other error prints as before.
- Wired into `app-shell.js` (all guarded buttons), `research.js`, `administration.js` and `operations.js`.
- The 402 and 429 bodies now carry `feature_label`, `required_plan_names` and `metric_label`, so the page names plans and features without a second request.
- Proved in a browser on a local server: "Start automation" on Paper shows the panel with "Included from Trader, Desk, Enterprise"; a backtest over the run limit shows "Research runs per month limit reached / 1 of 1 used. Resets Jan 1, 2027". Full SQLite suite passed; ruff clean.

## 2026-12-13 — Plan badge, locked panels, pricing and billing pages (M3)

- The top bar shows the current plan and links to `/ui/billing`. A trial or non-active membership gets its own chip.
- Added `partials/locked_panel.html`. A locked feature stays visible, says what it does, and names the plan that unlocks it. Applied to: automation on the Command Center, portfolio backtests and export on the Research Lab, journal export on Positions, and a second MT5 profile on Administration.
- Added the public `/pricing` page: four plan cards, the feature matrix, and a sign-in link. `strategies.publish` is platform-only, so it is not shown there.
- Added the read-only `/ui/billing` page: current plan, renewal state, research-run meter, feature list with the unlocking plan, and an all-plans table. It renders the same payload as `GET /api/billing/plan`.
- Every workspace keeps its old test hooks; only extra elements were added.
- Proved: full SQLite suite `347 passed` (5 new in `tests/test_billing_ui.py`), ruff fatal checks clean. Looked at the pages in a browser on a local server: the badge, the locked panels, the pricing page and the billing page render, and the price column shows `Custom` for Enterprise.

## 2026-12-13 — Plan enforcement (M2)

- Added `app/services/entitlements.py`: `require_feature`, `require_quota`, `consume_quota` and `require_write_allowed`. Every gate reads the tenant snapshot.
- Three refusals now carry a stable code: `402 PLAN_REQUIRED` (with the feature and the plans that include it), `429 QUOTA_EXCEEDED` (with `limit`, `used`, `resets_at` and `Retry-After`), `403 SUBSCRIPTION_INACTIVE`.
- Gated: single backtests (`research.backtest`), batch and portfolio backtests (`research.portfolio`), journal and audit CSV export (`data.export`), `SET_AUTOMATION` and `RUN_CYCLE` commands, and a second MT5 profile (`profiles.multi`). The emergency halt, pair and volume commands, and every exit stay open.
- Added `usage_counters` and migration `20261213_000028_usage_counters` with a forced RLS policy, so a monthly quota is counted by the server.
- An old entitlement row with an empty snapshot falls back to its plan's features and limits instead of being locked out.
- Tests: new `tests/test_plan_gating.py`, and the migration seed is compared row by row with `PLAN_CATALOG`. Full SQLite suite `342 passed`; PostgreSQL RLS `6 passed`; ruff fatal checks clean.

## 2026-12-13 — Membership plans (M1)

- Added the plan catalog: `PAPER` (free), `TRADER`, `DESK`, `ENTERPRISE`, each with a fixed feature list and limits. One module, `app/services/plans.py`, owns the data so a database without the seed still resolves a plan.
- Added the `plans` table and the `subscriptions` table (one row per tenant, provider fields for Stripe later). `subscriptions` has a forced row-level security policy on PostgreSQL and is in the RLS manifest.
- Added the entitlement snapshot columns `features_json`, `limits_json`, `status`, `source` to `tenant_entitlements`, so a plan check needs one row and no join.
- Migration `20261213_000027_saas_plans` seeds the four plans, backfills every existing tenant from its old `plan_code`, and gives each tenant a subscription row. Down migration drops the tables and columns.
- Registration now calls `provision_tenant_plan()` instead of hard-coding a `PAPER` row, so a new tenant always has a snapshot and a subscription.
- Added `GET /api/plans` (public catalog, pricing data) and `GET /api/billing/plan` (tenant plan, features, limits, subscription state).
- Proved: full SQLite suite `334 passed` (6 new in `tests/test_saas_plans.py`), PostgreSQL RLS suite `6 passed`, ruff fatal checks clean. The migration up/down and the legacy backfill are covered on SQLite.

## 2026-12-13 — Public domain and brand name

- The public site is `https://beacon.go4wealth.org`, served by the Netlify site. The proxy forwards this `Host`, so `TRUSTED_HOSTS` must list `beacon.go4wealth.org` and `beacon-web.onrender.com`, and `CORS_ALLOWED_ORIGINS` is `https://beacon.go4wealth.org`.
- `render.yaml` comments now show those exact values. `netlify.toml` and `CLOUD_DEPLOYMENT_PLAN.md` record the domain.
- The navigation rail showed `Beacon Institutional`; it now shows `{{ settings.app_name }}`, which is `Beacon`. Page titles already used that name.

## 2026-12-13 — Netlify build default

- `netlify.toml` now sets `WEB_TIER_ORIGIN = "https://beacon-web.onrender.com"` in `[build.environment]`. The build failed on Netlify with exit code 1 because the variable was missing from the site settings; a file default makes the build work with no manual setup.
- A value set in the Netlify UI for one context still overrides the file, so staging previews can point at a staging container later.
- Proved locally: `tomllib` parsed the file, and `python tools/netlify_build.py` with that value wrote 15 files, including `_redirects` with the Render origin.

## 2026-12-13 — Portable container image

- Added `docker/entrypoint.py`. It reads `PORT` (default 7860) and starts uvicorn with `--proxy-headers`, so one image runs on any host. Optional: `BIND_HOST`, `WEB_CONCURRENCY`, `FORWARDED_ALLOW_IPS`. A bad `PORT` stops the container with one clear sentence.
- The `Dockerfile` health check now reads the same `PORT`, and the container runs as the non-root user `beacon` (uid 10001).
- `compose.yaml` uses `APP_PORT` for the container and `WEB_PORT` for the machine, and sets `restart: unless-stopped`. Using our own name keeps a stray shell `PORT` from moving the app.
- `.dockerignore` also skips `dist/`, `*.log` and `*.sh`.
- Proved locally: image built, container ran on `PORT=8080`, `/health` returned `{"status":"ok"}`, Docker reported `healthy`, and `id` showed uid 10001.

## 2026-12-02 — SAAS-P0 through SAAS-P3

- Added authenticated web sessions, `/api/me`, CSRF protection, session/device management, scrypt password migration, and disabled public registration by default.
- Removed caller-selected MT5 ownership and browser-stored operator credentials; profile access now derives exclusively from `CurrentPrincipal`.
- Added personal tenants, memberships, entitlements, tenant audit events, privacy requests, tenant runtime state/commands, and tenant keys across private trading records.
- Added PostgreSQL forced row-level security policy generation and a one-active-profile-per-tenant constraint.
- Replaced shared web-process MT5 activation with dedicated tenant/profile workers, durable queued jobs, renewable leases, and fencing tokens.
- Tenant-scoped dashboard projections, journals, exports, positions, risk decisions, experiments, incidents, and alerts.
- Added two-user IDOR, spoofing, worker-fencing, command-isolation, migration, and regression coverage. Full suite: 148 passing tests.

## 2026-11-18

- Added persistent strategy registry and lifecycle state machine.
- Added standalone performance scorecards with return, expectancy, Sharpe, Sortino, profit factor, drawdown, win/loss, and loss-streak metrics.
- Added marginal portfolio-contribution analysis using correlation, Sharpe delta, and drawdown delta.
- Added activation gates requiring validation and paper-trading evidence.
- Added role-based 1D/4H/1H/15M/5M/1M decision hierarchy.
- Excluded incomplete candles from professional multi-timeframe analysis.
- Added governance operator APIs and Alembic migration `20261118_000005`.
- Corrected the renamed pattern-heuristic regime-weight mapping.
- Added quantitative governance, correlation, lifecycle, and timeframe disagreement tests.
- Added the complete system audit, component classifications, strategy inventory, target architecture, and prioritized roadmap.
- Made MT5 exposure signed by broker position direction.
- Added explicit position-ticket-aware `CLOSE_LONG` execution for direct and queued MT5 modes.
- Changed account position caps and entry risk gates so they cannot block position-reducing exits.
- Added fail-closed handling for ambiguous multiple-position MT5 exits.
- Added migration `20261118_000006` for queued position tickets and explicit execution actions.

## 2026-12-01

- Added a durable global emergency entry halt that blocks new exposure while preserving position-reducing exits.
- Added an append-only risk-control event trail recording actor, reason, previous state, new state, and timestamp.
- Added protected operator APIs for inspecting, activating, and releasing the emergency halt.
- Added an MT5 queue-worker recheck so BUY jobs queued before activation cannot bypass the halt.
- Added migration `20261201_000007` and regression tests for persistence, audit history, entry blocking, and exit preservation.
- Completed P0 with equity/stop/tick-aware MT5 sizing, broker lot normalization, and fail-closed minimum-volume handling.
- Added durable daily, weekly, high-water drawdown, and consecutive-loss state in migration `20261201_000008`.
- Added independent strategy module contracts, normalized ensemble conviction, signal-to-outcome attribution, and sample-gated empirical calibration.
- Rebuilt research simulation for deterministic costs/fills, conservative same-bar exits, train-only parameter selection, independent OOS capital, rolling walk-forward selection, bootstrap, and sensitivity evidence.
- Added timestamp-synchronized multi-symbol portfolio backtesting and immutable research experiment ingestion through migrations `000009` and `000010`.
- Added durable structured risk decisions, signed currency exposure, risk-budget allocation, versioned position-management states, and MT5 protection amendments through migrations `000011` and `000012`.
- Added PostgreSQL enforcement for live production, modular operations routes, incident/deployment evidence, verified SQLite backup drills, and institutional dashboard summaries through migration `000013`.

## 2026-12-02

- Completed P1 with a shared live/simulator decision policy, empirical session-aware TCA profiles, automatic confirmed-fill ingestion, and broker-neutral FIFO outcome accounting.
- Completed P2 with live marginal-VaR proposal gates and automated exact-ticket position management for confirmed direct and queued MT5 actions.
- Completed P3 with modular research/position routers, a dashboard projection service, PostgreSQL readiness, durable alerts, full restore drills, and fingerprint-only secret-rotation evidence.
- Added migrations `000014` through `000016`, disarmed the development environment, restored nonzero capital limits, and documented the strategy configuration audit and P0-P3 acceptance matrix.
- Completed UI-P0 through UI-P3 with an eight-workspace institutional shell, external design-system assets, typed/versioned UI projections, global safety and operations status, and responsive monitoring mode.
- Added Command Center, market hierarchy, lifecycle registry/detail, portfolio risk evidence, exact-ticket execution blotters, research catalog, operations assurance, and separated MT5 profile administration workspaces.
- Added audited exact-ticket position-management requests, server-side journal pagination/filtering, injection-safe CSV exports, typed confirmation/reason dialogs, and mobile restrictions for capital-impacting controls.
- Added UI route/projection/static-asset tests and Playwright responsive/keyboard/dialog verification. Lighthouse scored accessibility `1.00` and performance `0.97`; the complete automated suite passes `145` tests.

## 2026-12-20 — Signal engine integration: shadow-only, per-pair auto-trade toggle, backtest harness

- Signal engine module (`app/domain/strategy/signal_engine.py`) with shared
  feature engineering (`app/domain/strategy/feature_engineering.py`) and trained
  model (`artifacts/signal_model.pkl`).
- `TradingService` loads the model, caches the last signal per symbol, and
  exposes a per-pair auto-trade toggle persisted to
  `artifacts/auto_trade_disabled.json`.
- Entry veto and flip-exit are implemented but shadow-only by default
  (`signal_engine_shadow_mode` defaults to True): they log only.
- Backtest comparison harness: `scratchpad/bt_compare.py`,
  `scratchpad/bt_replay.py` (runs on recorded bars via `input_series`).
- Tests: `test_signal_engine.py`, `test_auto_trade_toggle.py`,
  `test_auto_trade_api.py`, and shadow-mode cases in both.
- Docs reconciled: `SIGNAL_ENGINE_INTEGRATION_PLAN.md`,
  `SIGNAL_ENGINE_PLAN.md`, `MEMORY.md`.
