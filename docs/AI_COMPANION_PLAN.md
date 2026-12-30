# Beacon AI Companion — architecture and implementation plan

Status: **completed implementation record (reconciled 2026-12-30 against `production-readiness` @ `a374e29`).** All planned phases are built: A (skeleton, migration `000050`), B/B2 (page, chat, migrations `000051`, review fixes), C (plans and cost), V1 (page layout/context rail), V2 (animated presence), E (education and engagement), F (event companion and proactive messages), V3 (streaming replies), G (optional voice, 2026-12-27), and V5 (visual QA and hardening). Routes live in `app/api/companion.py`; service in `app/services/ai_companion.py`; config in `AI_COMPANION_*` and `AI_COMPANION_VOICE_*`; tests in `tests/test_ai_companion_*.py`. The separate forex course version 1 is built on top of the companion (migration `20261229_000063_ai_course_progress`; see `docs/FOREX_COURSE_PLAN.md`); its review status is `pending_human_review`. `PAPER` now includes `ai.companion` with a 300-messages-per-month limit (migration `20261230_000066_paper_companion_access`). **Not verified:** a live provider stream, live voice states, and managed staging (the QA server used a fake provider key). This document is a design/implementation record, not an unbuilt plan.

Source: the product brief "Beacon AI Trading Companion" (2026-12-26).
Read with `ARCHITECTURE.md`, `SAAS_MEMBERSHIP_PLAN.md` and
`SAAS_SECURITY.md`.

This plan says what Beacon has today, what the companion adds, how it stays
safe, and the order to build it. It is a plan for Beacon, not a copy of the
brief. Where the brief and the code disagree, the code wins and this plan
says so.

---

## 0. Decision summary

| Question | Decision |
|---|---|
| Do we host a model? | No. We call a hosted API. No GPU, no local weights, no new service. |
| Do we add a second backend? | No. The companion is a module inside `v4/app`, served by the same FastAPI app. |
| Can the model trade? | No. It never sends an order, never changes a setting, never bypasses risk. |
| Where do numbers come from? | Beacon services only. The model explains numbers it is given. It must not compute or invent them. |
| Which key? | Platform key for paid plans; optional per-tenant bring-your-own key (BYOK) reuses `ai_credentials`. |
| Which plan gets it? | Feature code `ai.companion`. All plans include it; `PAPER` has a 300-messages-per-month limit. |
| How is cost bounded? | Daily message limits, monthly token limits, short prompt, capped output, cache, and per-tenant usage records. |
| Does the companion depend on the trading loop? | No. Trading must work when the AI API is down. The AI must never be on the order path. |
| Which API shape? | Hosted JSON API with tool use. Start with the provider's current documented endpoint at build time; do not hard-code model names or prices from the brief. |

The brief names a model and a price. Do not put that in code. Model names and
prices change. Read them from settings and check the provider's pricing page
before launch.

---

## 1. What exists today (reuse, do not rebuild)

| Need of the companion | Existing piece |
|---|---|
| Outbound AI call with server-side key, URL safety, test injection | `app/services/ai_client.py` (`AIClient.chat`, `validate_ai_url`) |
| Per-tenant BYOK storage, encrypted, audited | `app/services/ai_credentials.py`, `app/models/ai_credentials.py`, `app/api/ai_credentials.py`, table `ai_credentials` |
| Account and market context for a symbol | `MarketSnapshot` (`app/domain/trading/snapshots.py`): regime, confidence, `strategy_details`, gate reasons, macro bias, stop/target |
| Snapshot builder | `TradingService.build_snapshot` / `build_snapshot_for_symbol` (`app/services/trading.py`) |
| Equity, day P&L, drawdown, loss streak | `AccountRiskLedger` via `UiProjectionService._account_metrics` |
| Paper balance and equity | `PaperAccount` (`app/models/paper.py`) |
| Trades, outcomes, R multiple | `Trade` (`app/models/trading.py`), `trade_to_dict` |
| Why a signal fired | `SignalJournal` (`candle_snapshot`, `news_context`), `strategy_trade_attribution` |
| Why an entry was blocked | `RiskDecision`, `DecisionPolicy`, `MarketSnapshot` gate fields |
| Position state and plan | `position_management_state.policy_json` |
| Proactive messages | `TenantNotification` (`app/models/notifications.py`), `app/services/notifications.py`, push in `app/services/push.py` |
| Page shell and routes | `build_dashboard_router` page map in `app/api/dashboard.py`, nav in `UiProjectionService` |
| Plan gates and quotas | `app/services/entitlements.py` (`require_feature`, `require_quota`, `consume_quota`), `usage_counters` |
| Tenant isolation | `TenantScope`, `set_database_tenant`, forced RLS, `app/services/rls_manifest.py` |
| Migration head | `20261223_000049_mt5_profile_single_strategy`; new work starts at `000050` |

The companion adds no trading logic. It reads existing services and explains
their output.

---

## 2. The boundary (the most important rule)

```text
User question
   |
   v
Companion service (app/services/ai_companion.py)
   |  builds a small, verified context package
   v
Tool layer (read-only functions)  --->  existing Beacon services
   |                                     (snapshot, ledger, trades, risk, journals)
   v
Model call (hosted API, server-side key)
   |
   v
Answer text + citations of the facts used
```

Rules:

1. The model gets a **context package** with facts and timestamps. It does
   not get database access, a session, or raw SQL.
2. Tools are **read-only**. No tool sends an order, closes a position,
   changes risk, changes a plan, or writes a strategy setting.
3. Every number in an answer must come from the package. If a fact is
   missing, the answer says it is missing. A missing value is never zero.
4. The answer labels its sources: `Beacon signal`, `Beacon account data`,
   `market observation`, `education`, `hypothetical example`.
5. If the AI API is slow or down, the page shows "Companion unavailable"
   and the rest of Beacon is unchanged. No trade path calls the companion.

---

## 3. Five capacities, mapped to real data

### A. Personal trading assistant

Answers from: `AccountRiskLedger` (equity, day start, day P&L, high-water
mark, loss streak), `PaperAccount` (balance, equity), open `Trade` rows,
`RiskDecision` limits, `tenant_runtime_state` (auto on/off, halt, pairs).

It may say: "Your stored equity is $X on account Y, last updated at T. Two
open positions carry about R% of that equity at risk by the entry stops."

It must not say: a balance it was not given, a margin figure Beacon does not
hold, or a promise about a future fill.

### B. Market companion

Answers from one `MarketSnapshot` per symbol: price, RSI, regime, EMA state,
ADX/DI if present in `strategy_details`, support/resistance from the module
outputs, higher-timeframe read, macro bias, session and news gates, signal
engine direction and confidence.

It must not invent candles, indicator values or "signals". If Beacon has no
active signal, it says so.

### C. Trading educator

No account data needed. It explains a concept, a rejection reason, or a
module rule. The rejection reason comes from the stored gate fields, so the
lesson is about the real reason, not a guess.

It adapts to a stored knowledge level (see 6.3). It does not give personal
financial advice. It teaches the rule; the engine applies it.

### D. Engagement companion

Stories, market history, quizzes, challenges, short casual chat. No trading
data needed, so it is the cheapest mode and the safest. It is opt-in. It
never starts a chat during a risk event or a halt.

### E. Trade event companion

Reads events that Beacon already writes (fill journal, position state,
`RiskDecision`, `SignalJournal`, notifications). It produces an explanation
or a notice, never an action. Triggers are throttled (see 8.3).

---

## 4. Service design

New module: `app/services/ai_companion.py`.

```text
AiCompanionService(settings, db, scope, principal)
  async def ask(request, message, mode, personality) -> CompanionReply
  def context_package(symbol=None) -> dict          # pure read, no network
  def list_tools() -> list[ToolSpec]                # read-only contracts
  async def run_tool(name, args) -> dict            # dispatches to services
  async def summarize_conversation(conversation_id) # older turns -> summary
  def usage_snapshot() -> dict                      # tokens, messages, limits
```

### 4.1 Model client

Extend `app/services/ai_client.py` rather than adding a second HTTP layer:

- keep `AIClient.chat` for the existing news-bias path;
- add `AIClient.respond(messages, tools, max_output_tokens, timeout)` for
  tool-capable calls, with the same URL validation, timeouts, retries and
  injected `fetcher` used by tests;
- no key or prompt is ever logged; errors carry a short code only.

Settings (all in `app/config/__init__.py`, secrets in env only):

```text
ai_companion_enabled: bool = False
ai_companion_model: str = ""              # set per environment
ai_companion_model_fallback: str = ""     # cheaper model for chat/education
ai_companion_api_url: str = ""            # default provider endpoint
ai_companion_api_key: str = ""            # platform key, secret
ai_companion_timeout_seconds: float = 20.0
ai_companion_max_output_tokens: int = 600
ai_companion_history_turns: int = 8
ai_companion_cache_seconds: int = 60
ai_companion_daily_messages_paper: int = 10
ai_companion_daily_messages_trader: int = 100
ai_companion_daily_messages_desk: int = 400
ai_companion_monthly_tokens_*: int = ...  # per plan
ai_companion_proactive_enabled: bool = False
ai_companion_proactive_min_seconds: int = 3600
```

Model choice: cheap model for chat and education; the stronger model only
when the request needs several tools or a long explanation. Both names are
configuration, not code.

### 4.2 Context package (one call, small)

Build with the authenticated `TenantScope` only. Never accept `tenant_id` or
`account_id` from the browser.

```json
{
  "account": {"source": "mt5_risk_ledger", "equity": 1180.0, "balance": 1250.0,
               "day_pnl": -12.4, "as_of": "2026-12-26T10:00:00Z",
               "currency": "USD", "stale": false},
  "positions": [{"symbol": "EURUSDz", "side": "BUY", "lots": 0.02,
                  "entry": 1.0841, "stop": 1.0801, "target": 1.0921,
                  "risk_pct_equity": 0.7, "state": "open"}],
  "risk": {"daily_loss_limit_pct": 3.0, "used_pct": 1.1,
            "trades_today": 2, "halt": false},
  "signals": [{"symbol": "EURUSDz", "action": "HOLD", "confidence": 0.41,
                "regime": "range", "blocked_by": ["rr_below_min"],
                "as_of": "..."}],
  "macro": {"bias": 0.18, "as_of": "...", "proxy": "...", "stale": false},
  "limits": {"messages_left_today": 87, "plan": "TRADER"}
}
```

Cap it: one account block, at most 5 positions, at most 5 symbols, no raw
candle arrays. The package is JSON-safe and built by
`UiProjectionService`-style code, not by templates.

### 4.3 Tool contracts (read-only)

Every tool takes a symbol only; the tenant comes from the scope.

| Tool | Source |
|---|---|
| `get_account_summary` | `AccountRiskLedger`, `PaperAccount` |
| `get_open_positions` | open `Trade` + `PositionManagementState` |
| `get_trade_history(limit)` | `Trade` closed rows, `trade_to_dict` |
| `get_daily_performance` | ledger day P&L, closed trades today |
| `get_risk_capacity` | `RiskDecision` rules, `central_risk` limits |
| `get_market_snapshot(symbol)` | `TradingService.build_snapshot_for_symbol` |
| `get_active_signals(symbols)` | snapshot + `SignalJournal` |
| `explain_signal_rejection(symbol)` | `RiskDecision`, snapshot gate fields |
| `get_trade_details(trade_id)` | `Trade` row inside the scope |
| `get_strategy_status` | `strategy_configs`, `tenant_strategy_scorecards` |
| `get_news_calendar` | `news_calendar` service (when enabled) |
| `get_education_topic(topic)` | static lesson catalog (new, small) |
| `get_quiz(topic, level)` | static question bank (new, small) |

Each tool returns `{data, as_of, source, stale}`. A tool that fails returns
`{error: "not_available"}`; the model must say the fact is not available.

No tool may call a write service. Enforce with a test that scans the tool
registry and fails if a write function is registered.

---

## 5. Data model (migration `20261226_000050_ai_companion`)

All tenant-owned tables get `tenant_id`, forced RLS, and one entry in
`app/services/rls_manifest.py`.

```text
ai_conversations
  id, tenant_id, user_id, title, mode ('advice'|'market'|'education'|'chat'|'events'),
  personality ('professional'|'mentor'|'friendly'|'strategist'),
  summary, summary_updated_at, created_at, updated_at, archived_at

ai_messages
  id, tenant_id, conversation_id, role ('user'|'assistant'|'system'), content,
  mode, tokens_in, tokens_out, model, tools_used_json, sources_json,
  error_code, created_at

ai_user_preferences
  tenant_id (PK part), user_id (PK part), enabled, personality, knowledge_level
  ('beginner'|'intermediate'|'advanced'), proactive_enabled, proactive_kinds_json,
  daily_message_limit_override, updated_at

ai_usage_records
  id, tenant_id, user_id, period_day (date), period_month (text),
  messages, tokens_in, tokens_out, failed_requests, created_at, updated_at
  UNIQUE(tenant_id, user_id, period_day)

ai_learning_progress
  id, tenant_id, user_id, topic, level, attempts, correct, last_seen_at

ai_quiz_results
  id, tenant_id, user_id, topic, question_id, chosen, correct, created_at
```

Store no key material and no prompt text beyond the message content the user
can already see. Retention: messages deleted on request through the privacy
path; a default retention period is a setting and must be stated to users.

---

## 6. API and UI

### 6.1 Routes

New router `app/api/companion.py` (the plan first named it
`app/api/ai_companion.py`; the real file is `app/api/companion.py`),
registered in `main.py` next to the other `include_router` calls:

| Method | Path | Gate |
|---|---|---|
| GET | `/ui/companion` | signed in |
| GET | `/api/companion/conversations` | `ai.companion` |
| POST | `/api/companion/conversations` | `ai.companion` |
| DELETE | `/api/companion/conversations/{id}` | owner only |
| GET | `/api/companion/messages?conversation_id=` | owner only |
| POST | `/api/companion/messages` | `ai.companion` + daily quota |
| GET | `/api/companion/usage` | signed in |
| GET/PUT | `/api/companion/preferences` | signed in |
| GET | `/api/companion/events` | `ai.companion` |
| POST | `/api/companion/feedback` | signed in |

All mutating routes use `require_scoped_write` and CSRF, like the rest of the
app. `POST /api/companion/messages` returns 402 with `PLAN_REQUIRED` when the
plan lacks `ai.companion`, and 429 with `QUOTA_EXCEEDED` and `resets_at` when
the daily allowance is gone.

### 6.2 Page

Add `/ui/companion` to the `pages` map in `app/api/dashboard.py` and to
`UiProjectionService.NAVIGATION` plus a group ("Workspace" or a new "Assist"
group). Template `app/templates/pages/companion.html`. CSS in
`app/static/css/pages.css`; controller `app/static/js/companion.js`.

Layout: conversation list (left), transcript (centre), context rail (right)
with the account block and the open positions the answer may use. A mode
switch (Advice / Market / Learn / Chat) and a personality switch. Suggested
questions come from the server, not hard-coded in the browser. Show the
`as_of` time on every fact card. Use the existing design tokens; do not load
a third-party chat widget.

The right rail uses real data only. It is wired in phase V1, after the read
tools in phase D exist. Until then it says "Not available" with a reason; it
never shows a mock number.

Streaming is a later step (phase V3). First ship a normal request with a
loading state and a clear error state. The reviewed visual direction is in
section 13.8 and 13.9.

### 6.3 Personalities and levels

Personality changes tone only. Facts, gates and refusals are identical. The
server holds the personality strings so the browser cannot inject a system
prompt. Knowledge level is stored per user and is used to choose lesson depth.

---

## 7. Plans, quotas and cost

1. Add `ai.companion` to `PLAN_CATALOG` and to the seed
   used by the plans migration test. All plans include it; `PAPER` has a
   300-messages-per-month limit through `limits_json`.
2. Limits: `ai_messages_per_day`, `ai_tokens_per_month` in `limits_json`.
   Enforce with `require_feature` + `require_quota`; count in
   `ai_usage_records` and `usage_counters`.
3. Cost controls: short context, 8 turns of history plus a summary, capped
   output, 60-second cache for market reads, no call on every tick, event
   triggers throttled, cheap model by default.
4. Admin: enable/disable, default model, per-plan allowance, token and cost
   report. Never return the key in an API response; show `configured: true`
   only.
5. BYOK: if the tenant has an enabled `ai_credentials` row, use it and skip
   the platform allowance; show that in the usage view.

Measure real token use in phase B before setting final allowances. Do not
publish a price from the brief.

---

## 8. Safety and reliability

### 8.1 Hard rules (each gets a test)

- No order, close, amend or setting write from any companion tool or answer.
- No bypass of risk, halt, plan gate or emergency stop.
- No invented balance, price, indicator or signal.
- No guarantee of profit; no revenge-trading or "increase risk to recover"
  language. The system prompt forbids it; a test with canned replies checks
  the post-filter.
- No advice to disable a protective stop.
- Facts are labelled; hypotheticals are labelled.
- A halted tenant sees the halt in the context and the answer must mention it.

### 8.2 Failure behaviour

- Timeout or 5xx: one retry, then a clear error. No partial answer.
- Trading loop untouched. A test stops the AI client and runs a paper cycle.
- Missing market data: answer says the data is not available.
- Rate limit from the provider: 429 to the browser with `retry_after`.

### 8.3 Proactive events

Only when the user opts in. Allowed triggers: position opened, 50 % to
target, near stop, target hit, stopped out, daily loss limit reached, halt
set. At most one proactive message per hour per tenant, none during a halt,
none between 22:00 and 07:00 local time. Write through `TenantNotification`
and push. Never call the model for a tick.

---

## 9. Phases

Each phase ends with focused tests, `py_compile`, and one real request that
returns 200 with a success line. No phase changes trading behaviour.

Phase order (updated 2026-12-26, function and visual work together):
V1 → V2 → E → F → V3 → G (voice) → V5. (B2, C and D are built.)
A visual phase starts only when the phase it depends on is done.

**A. Skeleton (no plan gate yet) — built 2026-12-26**
Settings, `AiCompanionService`, `respond()` in `AIClient`, context package,
tool registry, migration `000050`, RLS entries, conversation and message
store. Tests: context package is tenant-scoped and JSON-safe; tool registry
has no write function; a fake fetcher returns an answer; key never appears in
a response or log. Built in `app/services/ai_companion.py`,
`app/models/ai_companion.py` and `tests/test_ai_companion_phase_a.py`
(14 tests).

**B. Page and chat — built 2026-12-26**
`/ui/companion`, message endpoint, history, suggested questions, error and
loading states, usage view. Tests: page 200 and signed-out redirect; message
persists; another tenant cannot read the conversation; over-limit 429.
Built in `app/api/companion.py`, `app/templates/pages/companion.html`,
`app/static/js/companion.js`, migration `20261226_000051_ai_companion_plan`
and `tests/test_ai_companion_phase_b.py` (7 tests).

**B2. Fix Phase B review defects — built 2026-12-26**
Fixed the review findings on `a543829` before new features:
- Conversation and message reads filter by both `tenant_id` and `user_id`,
  so tenant members cannot read each other's chats.
- `list_messages` and `_history` return the newest N messages in time order,
  so history does not freeze after 40 messages and the UI does not drop new
  messages after 100.
- Migration `000051` fills every missing plan limit (empty limit no longer
  means unlimited), adds the `idempotency_key` column and its unique index,
  and reverses both on downgrade.
- Quota reserve uses one conditional update before the AI call. The daily
  and monthly limits are both enforced. A failed AI call gives the quota
  back and leaves no conversation or user message row.
- The `X-Idempotency-Key` header is honoured per user. A repeat returns the
  stored answer and does not call the AI again.
- Invalid mode or personality returns 400. The 503 disabled path and the
  cross-tenant POST are tested.
Built in `app/services/ai_companion.py`, `app/api/companion.py`,
`app/services/entitlements.py`, `app/models/ai_companion.py`,
`alembic/versions/20261226_000051_ai_companion_plan.py` and
`tests/test_ai_companion_phase_b2.py` (9 tests): same-tenant member
isolation; newest 100 and 40 messages; migration upgrade, downgrade and
backfill; parallel quota requests; failed AI call leaves no charge and no
orphan row; duplicate idempotency key returns one result; daily limit;
invalid mode and personality 400; disabled 503; cross-tenant POST.

**C. Plans and cost — built 2026-12-26**
`ai.companion` feature, daily and monthly quotas, admin usage report, cache,
conversation summary. Added the usage fields the page needs
(`messages_left_today`, `tokens_month`, `tokens_left_month`, `plan`,
`byok`, `key_source`). Built in `app/services/ai_companion.py`,
`app/services/ai_credentials.py`, `app/api/companion.py` and
`app/templates/pages/companion.html`:
- Cache: a repeated question with the same facts, mode and history inside
  `ai_companion_cache_seconds` reuses the stored answer and makes no model
  call. The key excludes `generated_at` and the quota countdown.
- Summary: older turns become `ai_conversations.summary` through
  `summarize_conversation`; the prompt keeps the newest
  `ai_companion_history_turns` turns plus the summary.
- BYOK: a tenant with its own enabled key skips the platform message quota
  and daily limit. Its tokens still go into the usage table.
- Admin report: `GET /api/companion/admin/usage` (platform admin only, with
  optional `?month=YYYY-MM`) returns per-tenant message, quota and token
  counts and the `byok` flag. It never returns a key.
Tests in `tests/test_ai_companion_phase_c.py` (11 tests): PAPER has companion access; a custom snapshot without `ai.companion` returns 402; quota 429
with `resets_at`; usage fields and page text; summary keeps history short;
cache reuses an answer; a cached answer still counts toward the daily and
monthly quota; BYOK skips platform quota; a BYOK call does not count against
the platform allowance; admin report access and totals; a concurrent request
with the same idempotency key gets 409 and runs the model once; migration
`20261226_000052_ai_companion_idempotency` upgrades and downgrades.
The new table `ai_idempotency_keys` is the transaction-level guard for
concurrent idempotency keys. It is in `RLS_TENANT_TABLES`.

**D. Account and market tools**
Wire the read tools to the existing services, add `sources_json` to replies,
label facts and hypotheticals. Fix `get_daily_performance` so it returns the
day P&L and closed trades it promises, not only the account block. Add one
read endpoint (for example `GET /api/companion/context`) that returns the
same verified context package for the right rail, with `as_of` and `stale`.
Tests: answers cite `as_of`; missing data says unavailable; a risk answer
matches the ledger numbers exactly; the context endpoint is tenant-scoped
and never returns another tenant's rows.

Status: **built** in `app/services/ai_companion.py` and
`app/api/companion.py`. Trade history and daily performance use
`TradingService.list_recent_trades` and `TradingService.list_execution_journal`
when the service is passed. The new `get_market_snapshot` tool uses
`TradingService.build_snapshot_for_symbol`. When a risk decision record
exists, risk uses `CentralRiskController.from_block_reason` for it; with no
record, `last_decision` is `None`. Tool results carry a source `label`
(Beacon account data, Beacon signal, market observation) and the system
prompt requires facts, as_of times and hypothetical-example labels. Replies
include `sources_json`, with context sources plus sources from tools used.
`get_daily_performance` returns `day_pnl`, closed trade count and today's
closed trade list plus the account block. `GET /api/companion/context` is
plan-gated and tenant-scoped; it returns the context package with `market`
when `symbol` is given, plus top-level `as_of` and `stale`. Tests:
`tests/test_ai_companion_phase_d.py` (8 tests).

**V1. Companion page layout and context rail** (built)
Build the reviewed visual layout on real data, without animation yet:
- Three regions on desktop: conversations (left), transcript (centre),
  context rail (right). On mobile the sidebars become drawers.
- Right rail: account overview, open positions, risk exposure, market
  conditions and active signals from the phase D context endpoint only. Show
  `as_of` and a stale marker. A missing block says "Not available" and why.
- Left list filters conversations by mode (`advice`, `market`, `education`,
  `chat`, `events`). Show archive only when an archive control exists.
- Keep server suggestions, message timestamps and text status. Add a copy
  button and a clear "Companion unavailable" state with text.
- Use tokens from `tokens.css` only (dark and light theme). No external CSS
  or widget.
Tests: page 200 signed in; locked panel unchanged; rail shows no value for
missing data; no hard-coded account numbers in the template; controls have
labels; keyboard order works. Built in `tests/test_ai_companion_phase_v1.py`
(6 tests). The rail fetches `/api/companion/context` with the page's primary
symbol. Drawers use buttons with `aria-expanded`, close on Escape and show no
archive label because no archive control exists yet.

**V2. Animated AI presence** (built)
Add the orb as the one focal point, driven by real request state:
- States: idle, thinking, error. Listening and speaking come in phase G.
- Use Canvas 2D and CSS, or a library vendored under `/static/`. Do not load
  from unpkg or another CDN. Preferred: Canvas 2D, no library.
- The orb reads the same state that drives the text status. Every state has
  a text label; color is secondary.
- Pause when the tab is hidden. Cap device pixel ratio and frame rate. Stop
  the loop on page unload. Under `prefers-reduced-motion` show a static orb.
- If canvas is unsupported, the page works without the orb.
Tests: no external script in the page; no CSP error; orb state matches
request state; reduced-motion rule exists in CSS; page works with the orb
script removed. Built in `tests/test_ai_companion_phase_v2.py` (7 tests).
The orb uses Canvas 2D in `app/static/js/companion-orb.js`, has idle,
thinking and error states with text labels, caps DPR at 2 and frames at 30
fps, pauses when hidden, stops on page unload and draws a static frame under
`prefers-reduced-motion`. `companion.js` hides the canvas and keeps the page
usable when the orb script or canvas is missing. The jsdom DOM test in
`tests/companion_orb.test.mjs` checks idle, thinking, error, hidden-tab pause,
reduced motion and missing-orb fallback. Run it with `npm run test:companion-orb`
after `npm install`; the pytest wrapper runs it when jsdom is installed.

**E. Education and engagement** (built 2026-12-27)
Lesson catalog, question bank, knowledge level, progress and quiz tables,
modes and personalities. Tests: level changes depth, not facts; quiz scoring
persists; an answer never claims an untested strategy is profitable.
Built in `app/services/ai_education.py`, `app/services/ai_companion.py`,
`app/api/companion.py`, `app/templates/pages/companion.html` and
`app/static/js/companion.js`:
- Static catalog (`position_sizing`, `stop_loss`, `risk_reward`, `testing`)
  with the same `facts` at every level and longer `explanation` at each
  higher level. The question bank grades answers on the server and returns
  public questions without the correct key.
- New read-only tools `get_education_topic(topic)` and
  `get_quiz(topic, level?)` return `education` source labels and sources
  `education_catalog` / `quiz_bank`. The lesson tool always uses the stored
  knowledge level.
- `AiUserPreference`, `AiLearningProgress` and `AiQuizResult` are used by
  `GET/PUT /api/companion/preferences`, `GET /api/companion/lessons`,
  `GET /api/companion/lessons/{topic}`, `GET /api/companion/quiz`,
  `POST /api/companion/quiz/answer` and `GET /api/companion/progress`.
  Preferences and quiz progress are tenant- and user-scoped. `ask` reads the
  stored knowledge level when the request omits it; lessons and quiz tools
  use the stored level by default.
- The page has a labelled knowledge-level selector. `companion.js` loads
  preferences, saves changes with PUT, and sends `knowledge_level` with each
  message.
- The prompt forbids profit claims for untested strategies. A post-filter
  replaces any answer that promises profit, says a strategy will win, or
  suggests revenge trading, increasing risk to recover, or removing a stop.
  The replacement makes no profit claim.
Tests: `tests/test_ai_companion_phase_e.py` (5 tests).

**F. Event companion and proactive messages** (built 2026-12-27)
Event hooks, throttle, opt-in, quiet hours, notification and push reuse.
Add the orb "event" pulse only when a real event arrives. Tests: no proactive
message during halt; one per hour maximum; opt-out makes zero; an event pulse
fires only with a stored event.
Built in `app/services/ai_proactive.py`, `app/services/ai_companion.py`,
`app/services/position_management.py`, `app/api/companion.py`,
`app/templates/pages/companion.html`, `app/static/js/companion.js`,
`app/static/js/companion-orb.js` and `app/static/css/pages.css`:
- `AiProactiveService.emit_event` accepts the allowed triggers (position
  opened, partial target, near stop, target hit, stopped out, daily loss
  limit, halt set). It writes a `TenantNotification` with kind
  `AI_EVENT_<type>` and queues a short generic `PushNotification` through the
  existing notification service. If the user has a live push subscription,
  it adds a dispatch job to a background worker with its own database
  session. No push network call runs on the risk or trading path. It never
  calls the model.
- A notice is skipped when the global proactive switch is off, the user did
  not opt in (`AiUserPreference.proactive_enabled`), the tenant is in an
  emergency halt or risk emergency stop, the local hour is 22:00 to 07:00,
  or the tenant received a proactive notice within
  `ai_companion_proactive_min_seconds`. Throttle is per tenant and uses one
  fixed key per tenant in `ai_idempotency_keys`: insert or a conditional
  update claims the slot, so simultaneous events allow only one notice.
- Position management hooks emit the event at entry, target hit, near stop,
  stop reached and partial target. `RiskLedgerService.evaluate_entry` emits
  `daily_loss_limit` when the stored daily loss reaches the limit or kill
  switch. Hooks run only when proactive is enabled; the default is off, so
  trading behaviour is unchanged.
- `PUT /api/companion/preferences` now accepts `proactive_enabled`, and the
  page has a labelled opt-in checkbox. `GET /api/companion/events` returns
  stored `AI_EVENT_*` notices for the tenant, with optional `after_id`. A
  signed-in user who is not opted in receives an empty list, so an opt-out
  user gets no pulse from old notices.
- `companion.js` loads stored events on page open, focus and tab return. It
  pulses the orb only when the API returns a stored event id it has not seen.
  The orb has an `event` state with an `Event` text label and a pulse; no
  timer starts a pulse without a stored event.
Tests: `tests/test_ai_companion_phase_f.py` (10 tests) and the event pulse case
in `tests/companion_orb.test.mjs`. The slow-push test blocks the push request
and checks that the risk check returns first, then releases the push and
checks that the device receives it.

**V3. Streaming replies** (built 2026-12-27)
- Add a streaming variant of the message route (SSE on the same origin;
  `connect-src 'self'` already allows it). Keep the JSON route.
- Quota and failure cleanup must stay correct: count one use only when the
  stream completes; a broken stream leaves no partial stored answer.
- Typing indicator and incremental text. Orb state comes from real stream
  events, not a timer.
Built as `POST /api/companion/messages/stream` in `app/api/companion.py`,
with provider SSE reading in `AIClient.respond_stream`. The route keeps the
JSON endpoint and shares `prepare_ask`, the tool round, reply storage and
failure cleanup with the JSON route. Quota is reserved before the stream; a
completed stream stores one user and one assistant message and counts one
use. A failed or closed stream refunds the quota, records one failed request,
releases the idempotency key and stores no conversation or message. Each
provider sentence is checked by the safety filter before it is sent. If a
later sentence fails, the server sends a `reset` event, clears the bubble and
sends the safe answer instead. `companion.js` reads SSE with `fetch`, shows a
typing indicator and appends checked text in small chunks; the orb stays in
`thinking` until a real `done` event returns it to `idle`, and an `error`
event sets the error state.
Streaming requests set `stream_options.include_usage` so the provider sends
usage; a provider that omits usage still completes with zero token counts.
Tests: `tests/test_ai_companion_phase_v3.py` (8 tests): one use on a completed
stream; failed stream leaves no charge or orphan row; a closed stream after
a partial delta cleans up; checked text arrives before the provider finishes;
a later unsafe sentence resets to the safe answer; provider stream parser;
streamed usage is recorded and missing usage still works; CSP and page stream
events.

**G. Optional: voice** (built 2026-12-27)
Provider: OpenAI Audio API through the Beacon server. Voice is off by default
and turns on with `AI_COMPANION_VOICE_ENABLED=true` plus STT/TTS model
settings. PAPER accounts get a daily voice trial; TRADER and above get full
voice. Separate later step
with the provider's real-time voice API. It needs a transport, a cost model
and a mute control. Not in the first release. Required work:
- Speech-to-text and speech-to-playback go through the Beacon server; no
  provider key in the browser.
- The microphone is opt-in with an explicit button. Never ask on page load.
- The app currently sends `Permissions-Policy: microphone=()`. Change it
  only for the companion page and only when the voice flag is on.
- Use Web Audio to analyse real mic or playback audio for the orb, waveform
  and listening/speaking states. No fake sync.
- Add voice fields to `ai_user_preferences`. Add voice cost limits.
- Controls: push-to-talk, stop, pause/resume, interrupt, voice choice, speed.
Tests: no mic request on page load; header still blocks mic by default; no
audio leaves the browser except to the Beacon server; voice off hides all
voice controls.

**V5. Visual QA and hardening** (QA run 2026-12-27)
- Check dark and light theme, desktop, laptop, tablet and mobile.
- Check reduced motion, hidden tab pause, low-power laptop frame time.
- Check that the service worker and static file list need no external asset.
- Confirm acceptance items 9 to 11 in section 10.
- No new dependency unless a recorded decision approves it.
Visual QA ran with a copy of the database and a seeded TRADER user.
- Themes: dark and light at 1440×1000 and 1280×800; dark at 768×1024; light at 390×844. The theme toggle saved the choice and reload restored it. No page had horizontal overflow.
- Layout: three columns at 1440 and 1280; drawers at 768 and 390. The Context and Conversations drawers opened, set `aria-expanded="true"`, showed a backdrop and closed on Escape. No overflow while open.
- Orb: idle, thinking, error and event states showed the labels `Idle`, `Thinking`, `Error` and `Event`. With an intercepted SSE response, thinking showed the typing indicator and disabled Send; done returned to idle and cleared the indicator. Reduced motion held the canvas still; normal motion changed it. A forced hidden tab held the canvas still; showing the tab resumed motion. At 4× CPU throttle the orb drew 23 frames in one second; `clearRect` averaged 0.04 ms (max 0.4 ms).
- Context rail: values matched `GET /api/companion/context`; cards showed `as_of`; missing balance showed "Not available". Equity 1,180.00, day P&L -70.00, loss streak 1 and used risk 5.60% matched the seeded ledger.
- Static assets: `tests/test_static_assets.py`, `tests/test_pwa.py` and `tests/test_ai_companion_phase_v2.py` passed (20 tests). Service worker precache paths exist locally and contain no external URL. The companion template has no external script or CSS reference.
- Acceptance 9 to 11 pass in the app code. The preview proxy injected a Cloudflare insights script and returned 403 for the manifest; CSP blocked the script. No new dependency was added.
Not checked: a live provider stream (the QA server used a fake provider key; stream states used a routed SSE response); live voice states (Phase G voice is built, 2026-12-27, but real audio/provider checks were not run); managed staging.

---

## 10. Acceptance for the whole feature

1. A paid tenant asks "Can I afford another trade?" and gets an answer whose
   balance, equity and risk percentages match the ledger row exactly, with a
   timestamp.
2. A paper tenant with no `ai.companion` gets a visible locked panel and a
   402 from the endpoint.
3. Two tenants cannot read each other's conversations, usage or context; the
   existing cross-tenant suite is extended with this case.
4. No tool in the registry writes. An order cannot be produced by the
   companion in any test.
5. With the AI endpoint stopped, a paper cycle still completes and the page
   shows "Companion unavailable".
6. Token and message counts appear in the admin usage view, and the daily
   limit returns 429 with `resets_at`.
7. No key, prompt or account identifier appears in logs or error payloads.
8. The migration upgrades and downgrades on SQLite and PostgreSQL, and every
   new table is in `RLS_TENANT_TABLES`.
9. The companion page loads same-origin scripts only. A test finds no
   external CDN or widget request.
10. Each orb state matches a real request or voice state and has a text
    label. Reduced motion shows a static orb.
11. Every right-rail value matches the context endpoint and shows `as_of`.
    Missing data says "Not available" and never shows zero or a mock value.

---

## 11. Do not

- Do not add a second trading engine, a second MT5 connection or another
  backend.
- Do not let the model compute risk, size, R multiple or P&L. Beacon computes;
  the model explains.
- Do not hard-code a model name, price or allowance from the brief.
- Do not store the provider key in the database for the platform path.
- Do not call the model on a timer, a tick, or inside the order path.
- Do not make the companion a dependency of execution, reconciliation or
  strategy governance.
- Do not describe it as production-ready before the phases and tests above
  pass on managed staging.

---

## 12. Open decisions

1. Which plans include `ai.companion` at launch: TRADER and above, or DESK
   and above?
2. Platform key for all paid plans, BYOK only, or both? (Plan says both, with
   BYOK skipping the platform allowance.)
3. Default retention for conversations: 30, 90 or 365 days?
4. Should the companion appear on the Command Center as a card in v1, or only
   as its own page?
5. Voice: OpenAI Audio API, TRADER and above, with a PAPER daily trial. Decided 2026-12-27.
6. Orb implementation: Canvas 2D with no library (recommended), or a vendored
   Three.js under `/static/`?
7. Streaming transport: SSE on the existing route (recommended), or WebSocket?
8. Light theme on the companion page: required by the token system. Confirm
   that the companion is not dark-only.

---

## 13. Visual design direction (discussion draft)

Status: discussion draft, 2026-12-26. Reviewed 2026-12-26 against this plan
and the code. Parts are approved and merged into phases V1, V2, V3, G and V5
in section 9. Conflicts and decisions are in 13.8 and 13.9. Read 13.8 before
any code. The existing Beacon architecture uses FastAPI, Jinja
templates, plain JavaScript, SQLAlchemy and the existing auth and account
services. The companion must respect that architecture. It must not introduce
a new frontend framework, and it must not break existing pages or trading
functionality.

### 13.1 Goal

Make the Beacon AI page a futuristic, premium AI command centre rather than a
conventional chatbot. The central attraction is an animated AI presence that
feels alive. Its visual appearance changes when the AI listens, thinks,
speaks or interacts with the user.

Recommended visual style: a dark, sophisticated interface with electric-blue
and violet lighting, subtle particle effects, animated energy waves and a
central AI orb.

### 13.2 Central AI presence

Make the AI orb the centrepiece of the page. It should have different animated
states:

| State | Visual behaviour |
|---|---|
| Idle | Slowly rotating energy sphere with floating particles. |
| Listening | Orb expands and contracts with microphone audio input. |
| Thinking | Faster rotating rings with flowing electric particles. |
| Speaking | Pulsating light waves synchronized with speech. |
| Interacting | Electric-blue lightning briefly travels around the orb. |
| Error | Subtle red/orange warning illumination. |

Special effect: when Beacon AI starts speaking, electric energy should travel
from the centre of the orb into surrounding circular rings, creating the
impression that the AI is communicating.

### 13.3 Main page layout

Use a three-section layout:

```text
+----------------------------------------------------------+
| BEACON AI                         Account | Settings     |
+------------------+-----------------------+---------------+
|                  |                       |               |
|  CONVERSATIONS   |       AI PRESENCE     | ACCOUNT       |
|                  |                       | OVERVIEW      |
|  + New Chat      |       [AI ORB]         |               |
|                  |                       | Balance       |
|  Recent Chats    |    Good morning!       | Equity        |
|                  |                       |               |
|  Market Analysis |   How can I help?      | Open Trades   |
|  Trading Lessons |                       | Daily P/L      |
|  Trade Reviews   |    [Voice] [Text]      | Risk Exposure |
|                  |                       |               |
|                  |                       | MARKET STATUS |
|                  |                       | EURUSD        |
|                  |                       | GBPUSD        |
+------------------+-----------------------+---------------+
|             Ask Beacon anything...                       |
+----------------------------------------------------------+
```

On mobile, collapse the sidebars into accessible drawers.

### 13.4 Animated interactions

**When listening:**
- Microphone indicator illuminates.
- Orb reacts to the user's voice amplitude.
- Circular audio spectrum responds to speech.
- Listening status appears underneath.

**When thinking:**
- Orb develops a brighter core.
- Particles circulate around it.
- A subtle lightning effect appears.
- Status changes to "Thinking".

**When speaking:**
- Dynamic waveform animation.
- Light pulses synchronize with generated audio.
- Orb expands and contracts.
- Small electrical arcs appear around the energy sphere.

**When idle:**
- Ambient lighting continues.
- Particles drift slowly.
- Orb rotates gently.

Use the Web Audio API for actual audio-reactive animations rather than random
animation that merely looks synchronized.

### 13.5 Visual technology

For the existing FastAPI, Jinja and JavaScript infrastructure:

| Technology | Purpose |
|---|---|
| CSS animations | Smooth transitions and glowing effects |
| Three.js | 3D animated AI orb |
| Web Audio API | Audio-reactive visualizations |
| Canvas API | Particles and lightning effects |
| GSAP | Advanced animation sequencing |
| WebSocket | Streaming conversation updates |

Avoid introducing React or another frontend framework just for this feature.
Keep it compatible with Beacon's existing architecture.

### 13.6 Design prompt for the coding agent

# BEACON AI - FUTURISTIC CONVERSATIONAL INTERFACE

## DESIGN OBJECTIVE

Design and implement a premium, futuristic AI Companion interface for Beacon.

The interface must feel like interacting with an intelligent, living digital
entity rather than using an ordinary chatbot.

The visual experience should combine:

- Futuristic AI aesthetics.
- Premium financial technology design.
- Animated 3D elements.
- Dynamic lighting.
- Audio-reactive visualizations.
- Subtle electrical and energy effects.
- Smooth transitions.
- Sophisticated typography.
- Excellent usability.

The result should feel comparable to a premium AI product, not a generic
dashboard template.

## 1. VISUAL IDENTITY

Use a sophisticated dark interface.

Recommended visual direction:

- Deep black and midnight backgrounds.
- Dark navy surfaces.
- Electric blue illumination.
- Violet and cyan accent lighting.
- Subtle gradients.
- Translucent glass surfaces.
- Soft glowing borders.
- Carefully controlled shadows.

Avoid excessive neon, visual clutter and distracting animations.

The interface must remain comfortable for extended use.

## 2. CENTRAL AI VISUALIZATION

Create a prominent animated AI orb as the central visual element.

Use Three.js or an appropriate lightweight alternative.

The orb should feature:

- Glowing spherical core.
- Multiple rotating energy rings.
- Floating particles.
- Dynamic light emissions.
- Subtle surface movement.
- Atmospheric glow.
- Responsive animation states.

The AI visualization should be the primary visual attraction.

## 3. ANIMATION STATES

Implement distinct visual states.

IDLE:
- Slowly rotating orb.
- Gentle breathing animation.
- Floating particles.
- Ambient illumination.

LISTENING:
- Orb responds to microphone input.
- Energy rings expand and contract.
- Audio-reactive waveform.
- Illuminated microphone indicator.

THINKING:
- Increased particle movement.
- Faster rotating rings.
- Brighter central core.
- Subtle electric arcs.

SPEAKING:
- Orb pulses in synchronization with generated speech.
- Surrounding energy waves react to audio.
- Dynamic waveform visualization.
- Controlled lightning effects.
- Animated speaking indicator.

ERROR:
- Subtle warning illumination.
- Clear visual status.
- No aggressive flashing.

Animations must be state-driven, not independent random effects.

## 4. LIGHTNING AND ENERGY EFFECTS

Implement sophisticated electrical effects.

When the AI speaks or interacts:

- Small electric arcs travel around the orb.
- Energy briefly illuminates surrounding rings.
- Light pulses radiate outward.
- Particles respond to the interaction.
- Lightning intensity varies according to interaction state.

Lightning must look elegant and sophisticated.

Avoid constant aggressive lightning or effects that distract from
conversation.

## 5. PAGE STRUCTURE

Create a responsive three-column desktop layout.

LEFT SIDEBAR:
- Beacon AI branding.
- New conversation.
- Conversation history.
- Saved conversations.
- Market analysis conversations.
- Educational conversations.
- Trade reviews.

CENTRAL AREA:
- AI visualization.
- Greeting and contextual messages.
- Current AI status.
- Voice interaction controls.
- Text conversation interface.
- Suggested questions.
- Message history.

RIGHT SIDEBAR:
- Account balance.
- Account equity.
- Daily performance.
- Open positions.
- Current risk exposure.
- Market conditions.
- Active trading signals.

Use existing Beacon account and market services for all displayed
information. Do not create mock account figures.

## 6. CONVERSATION EXPERIENCE

Create a modern conversational interface.

Include:

- Streaming AI responses.
- Message timestamps.
- Clear user and assistant messages.
- Typing/thinking indicators.
- Suggested prompts.
- Conversation history.
- New conversation.
- Message copying.
- Error handling.
- Voice playback controls.

Allow the AI visualization to remain prominent without making the
conversation difficult to read.

## 7. VOICE EXPERIENCE

Integrate with the existing AI Companion architecture.

Support:

- Microphone activation.
- Push-to-talk.
- Speech recognition status.
- AI voice playback.
- Pause and resume.
- Interrupt AI speech.
- Voice selection.
- Speaking speed.
- Audio visualization.

Use the Web Audio API to analyze incoming and outgoing audio and synchronize
the orb, particles and waveform with actual audio amplitude.

Do not simulate audio synchronization using arbitrary animations.

## 8. INTERACTION EFFECTS

Implement subtle feedback when:

- The user sends a message.
- The AI receives a message.
- The AI begins thinking.
- The AI starts speaking.
- The user interrupts speech.
- A trading event is received.

Use appropriate transitions, illumination and energy animations.

## 9. PERFORMANCE

The design must remain efficient.

Requirements:

- Optimize Three.js rendering.
- Use requestAnimationFrame appropriately.
- Pause or reduce animations when the page is inactive.
- Support reduced-motion preferences.
- Avoid unnecessary GPU consumption.
- Avoid memory leaks.
- Clean up animation loops and audio resources.
- Provide graceful fallbacks for unsupported devices.

The AI page must work well on ordinary desktop computers without dedicated
GPUs.

## 10. RESPONSIVENESS

Support:

- Desktop.
- Laptop.
- Tablet.
- Mobile.

On smaller screens, reorganize the layout without sacrificing the central AI
experience.

## 11. IMPLEMENTATION CONSTRAINTS

The existing Beacon architecture uses:

- FastAPI.
- Jinja templates.
- Plain JavaScript.
- SQLAlchemy.
- Existing authentication and account services.

Respect this architecture.

Do not introduce a new frontend framework.

Reuse existing components and design conventions where appropriate.

Do not break existing pages or trading functionality.

## 12. FINAL QUALITY REQUIREMENTS

The finished page should:

- Look premium and professionally designed.
- Feel responsive and alive.
- Have smooth, natural animations.
- Provide clear visual feedback for every AI state.
- Synchronize voice visualizations with real audio.
- Maintain excellent readability.
- Work efficiently on ordinary hardware.
- Be fully integrated with the real Beacon AI Companion.

Before implementation, inspect the existing project and identify the correct
integration points.

Implement the complete feature, not merely a static visual mockup.

### 13.7 Strongest design recommendation

Make the animated AI orb the signature identity of Beacon AI. Users should
immediately recognize when it is listening, thinking or speaking, even without
reading the status text. That visual identity can become one of Beacon's most
recognizable product features.

(Review note: keep the text status too. A color or motion alone is not an
accessible signal, and some users turn motion off.)

### 13.8 Review against the plan and the code (2026-12-26)

Verdict: the direction is good. The orb as identity, real data only, and no
frontend framework all fit Beacon. But the draft cannot be built as written.
It conflicts with the plan and with the app's security policy in several
places. The table gives the decision used in the phases.

| # | Draft | Plan or code today | Decision |
|---|---|---|---|
| 1 | Mic listening, speech recognition, voice playback on the main page | `bot_runtime.py` sends `Permissions-Policy: camera=(), microphone=(), geolocation=()`; plan puts voice in optional Phase G | Voice moves to phase G. The mic opens only after an explicit user action on the companion page. Pick the provider first (open decision 5). |
| 2 | Web Audio reacts to speech | Web Audio only measures audio. It is not speech-to-text or speech output. | Audio-reactive visuals start only when real audio exists (mic capture or playback). No fake sync. |
| 3 | Three.js, GSAP, Canvas and WebSocket | CSP: `script-src 'self' https://unpkg.com`, `connect-src 'self'`; no WebSocket or streaming code exists; the service worker caches `/static/` | Do not load from unpkg. Vendor any library under `/static/`, or use Canvas 2D. Recommended: Canvas 2D orb, no library. WebSocket does not help without a server change. |
| 4 | Streaming replies now | Plan 6.2: "Streaming is a later step". Quota is consumed after a saved answer. | Streaming is phase V3. It must keep quota and failure cleanup correct. |
| 5 | Dark-only, violet and cyan, glass, neon | `tokens.css` has dark and light themes; UI report says one blue accent, semantic colors only for status | Use tokens only. Blue accent. Keep one controlled glow on the orb only. The page must work in light theme. |
| 6 | Right rail: balance, equity, positions, risk, market, signals | Plan 2: no invented numbers. Phase B has no account or market tools yet. | Build the rail in V1 after phase D. A missing block says "Not available" with a reason. No mock value in template or JS. |
| 7 | Left sidebar: Saved, Market analysis, Lessons, Trade reviews | Data model has `mode` and `archived_at` only; no saved flag and no group field | Filter by mode and use the archive field when the archive control exists. Do not show labels that have no data behind them. |
| 8 | Voice selection and speaking speed | `ai_user_preferences` has no voice fields | Add fields in phase G, not now. |
| 9 | Orb "interacting" state on a trading event | Trade events arrive in phase F | Add the event pulse in phase F, only for a stored event. |
| 10 | Orb states: idle, listening, thinking, speaking, interacting, error | Listening and speaking need voice; error must be text too | Ship idle, thinking and error in V2. Add listening, speaking and interacting in phases G and F. |
| 11 | Error = red or orange glow | Plan 6.2 and 8.2: clear text "Companion unavailable" | Text status always shows. Color is secondary. Respect `prefers-reduced-motion`. |
| 12 | Suggested prompts, timestamps, message copy | Suggestions come from the server (plan 6.2); Phase B has timestamps | Keep. Copy is a small V1 add-on. |

What the review keeps from the draft:

- The orb is the one focal point. Animation follows real state, not a timer.
- No mock account figures. Right-rail values come from Beacon services.
- No React or other frontend framework. Jinja and plain JavaScript.
- Mobile drawers, keyboard access, reduced motion and low-power safeguards.
- The conversation stays easy to read while the orb is present.

### 13.9 Visual scope agreed for the phases

| Item | Agreed scope | Phase |
|---|---|---|
| Layout | Conversations left, transcript centre, context rail right. Mobile: drawers. | V1 |
| Right rail | Real data only from the context endpoint, with `as_of`, stale marker and "Not available" fallback | V1 |
| Style | Existing tokens, dark and light theme, blue accent, one glow on the orb | V1 |
| Orb | Canvas 2D first. States idle, thinking, error from real request state. Pause on hidden tab, cap DPR and frame rate, static under reduced motion. Text label for every state. | V2 |
| Streaming | SSE on the same origin, quota counted once on completion | V3 |
| Event pulse | Only for a stored event | F |
| Voice | Opt-in, server-proxied STT and playback, scoped `Permissions-Policy` change, Web Audio on real audio, voice preferences, cost limits | G |
| QA | Themes, breakpoints, motion, frame time, no external asset | V5 |
