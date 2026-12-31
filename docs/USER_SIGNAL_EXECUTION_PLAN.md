# Execute a user-supplied trading signal — plan

Status: **version 1 built (2026-12-31). Built: manual signal settings,
parser/validation helpers, lot and risk sizing preview, tenant opt-in, manual
BUY gate, paper SIMULATED flow, guarded live MT5 path, `external_signal_tickets`
storage with RLS, signal ticket UI at `/ui/signal-tickets`, and focused tests.
Live execution stays off by default (`MANUAL_SIGNAL_EXECUTION_ENABLED=false`
and tenant opt-in default false). The migration head is
`20261230_000080_manual_signal_optin`.
The plan was revised after fresh-eyes review (2026-12-29) and re-verified
against the code on 2026-12-30 (`production-readiness` @ `a374e29`).
This document answers the question "Can I tell Beacon to execute a trading
signal I got somewhere, and Beacon does it on that pair?" and gives the plan to
build it. It includes voice input, timing, direct MT5 sending, pending MT5
orders and image input (sections 7, 8 and 9).

## 0.1 Version 1 start (2026-12-30)

Built as the first safe, non-executing slice:

- Settings in `app/config/__init__.py`: `manual_signal_execution_enabled`
  (default `False`), `manual_signal_ticket_ttl_minutes` (5),
  `manual_signal_max_spread_pct` (0.05), `manual_signal_max_drift_pct` (0.10),
  `manual_signal_default_risk_pct` (0.5) and `manual_signal_max_lots` (1.0).
- `app/services/external_signals.py`: `parse_signal_text()` extracts pair,
  side, order type, reference price, stop, target and risk from pasted text;
  `validate_ticket_fields()` enforces BUY-only and MARKET-only in version 1,
  configured symbols, stop/target side checks, live take-profit requirement,
  stop-loss requirement, paper missing-target warning, 0.5% default risk with a
  1% hard cap, 5 minute default expiry with a 30 minute cap, 2000 character raw
  text cap, reward-to-risk below 1:1 warning and the source-not-verified
  warning. It returns `valid`, `errors`, `warnings` and `normalized` fields.
- Tests: `tests/test_external_signals.py` covers parsing, field validation,
  error cases and safe defaults.

Not built yet: ticket storage and migration, routes, CSRF/write checks, RLS,
broker symbol mapping, lot size and risk-in-money preview, ticket state
machine, execution slot locking, MT5 order tags, paper/live execution, rate
limits and UI. No order path calls these helpers yet.

## 0. Fresh-eyes review (2026-12-29)

The first plan was too wide and missed code facts that can cause unsafe
orders. This revision fixes these points before build:

- **Version 1 scope is cut.** Build MT5 BUY market entries on configured
  symbols, with Paste and Form input, preview, confirm, paper mode, audit and
  status. Voice, image, companion chat intake, ticket status tool, SELL or
  short entries, closing trades from a ticket and pending orders move to later
  phases.
- **SELL is not a short entry in Beacon today.** The MT5 `_execute_sell` path
  closes a long and needs a position ticket. The entry risk guards are built
  for BUY only and use the fixed strategy `trade_amount_usdt`, not the ticket
  size. Do not call this path for an external SELL. Version 1 is BUY only.
- **Direct MT5 send is not idempotent at the broker.** `_build_order_comment`
  returns a fixed `v2` string and ignores `client_order_id`. A timeout can
  leave the order filled while Beacon records a failure. Never auto-retry an
  unknown send. Add a short broker-visible tag, or reconcile deals and
  positions by symbol, time, volume and magic, before live use.
- **Unsafe defaults are removed.** No spread cap was the default because
  `risk_max_spread_pct` defaults to 0 (off). Manual tickets must use a non-zero
  spread cap. Expiry drops from 15 minutes to 5 minutes, with a 30 minute hard
  maximum. Take profit is required for live tickets. Risk defaults to 0.5% and
  never exceeds the 1% hard cap. Position-size cap must be set before live use.
- **Missing checks are added:** risk in money at confirm, price at or through
  the stop or target, broker minimum stop distance, lot step and min/max,
  margin, market hours, quote age, configured symbols only, single-flight
  execution per account and symbol, rate limits, raw text length caps and no
  audio or image storage by default.
- **Phases are explicit:** version 1 is the core BUY ticket. Phase 2 adds
  voice, image and companion intake. Phase 3 adds short entries and pending
  orders.

## 1. Answer today: no

Beacon cannot currently execute a signal that the user brings from another
source. The version 1 start adds only deterministic parsing and field
validation helpers (section 0.1); there is no ticket route, storage or order
path yet.

Verified in code:

| Area | File | Current state |
|---|---|---|
| Execution routes | `app/api/execution.py` | Routes only set pairs, pair volume, auto-trading on/off, run Beacon's own cycle (`/api/bot/run`), and symbol toggles. There is no route to place a user-supplied entry. |
| Positions | `app/api/positions.py` | One route `/manage`, for exits and position management. No entry. |
| AI Companion | `app/services/ai_companion.py`, `app/api/companion.py` | Read-only tools only. `ALLOWED_TOOL_PREFIXES = ("get_", "list_", "explain_")`. The prompt and tests forbid placing orders. The AI is not on the order path. |
| Signal dashboard | `app/api/signal_dashboard.py` | Shows Beacon's own signal and a "Remind me" push. It does not accept a signal from outside. |
| Beacon entries | `app/services/trading.py` (`_execute_buy`, `_execute_sell`) | Entries come from Beacon's own strategy snapshot (`MarketSnapshot`). They pass risk checks and go to Binance or MT5. For MT5, BUY uses the market buy path. SELL closes a long and calls `close_position` with a position ticket. MT5 orders go direct or queue in `mt5_execution_jobs`. |
| Risk gate | `TradingService._evaluate_execution_block_reason`, `RiskService.evaluate_entry_block` | Checks halt, live armed, pending request, duplicate idempotency key, cooldown, loss ledger, symbol toggle, MT5 position limit, reconciliation, spread/market guards and portfolio limits. Many entry-only guards apply to BUY only. Some position and exposure checks use the fixed strategy `trade_amount_usdt`. |

So the user cannot tell Beacon "buy EURUSD, stop 1.0810, target 1.0900" today.

## 2. Recommended design

Add an **external signal ticket** (the UI calls it "Signal ticket"). It is a
separate, deterministic order path for a signal the user got elsewhere.
Version 1 supports MT5 BUY market entries only. Keep the risk path small and
proven before adding short entries or pending orders.

Core rule: **the AI model never places an order.** In phase 2 the model may
explain the feature and help read a pasted signal, but execution needs a
structured ticket and an explicit user confirmation. All server checks and
risk rules still run.

### Flow

```text
User pastes signal text or fills the form (version 1 input)
        |
        v
Server-side parser makes a DRAFT ticket (no order)
        |
        v
Preview: configured pair, BUY, stop, target, lot size, risk in money and %,
warnings, expiry countdown
        |
        v
User confirms the exact ticket (button + CSRF + trade permission)
        |
        v
Confirm claims one execution slot per account and symbol, locks the row,
uses a fresh quote and re-checks expiry, price, spread and risk in money
        |
        v
BUY entry guards with the ticket notional + MT5 direct send (or queue where
the deployment requires it; SIMULATED trade in paper mode)
        |
        v
FILLED / QUEUED / REJECTED / UNKNOWN / EXPIRED, stored with source and audit
trail
```

### What the user gives (version 1)

- Pair: one of the tenant's configured MT5 symbols (from
  `effective_mt5_symbols`). Show the mapped execution symbol. Reject other
  symbols.
- Direction: **BUY only in version 1**. Refuse a SELL or short signal with
  "Short entries are not supported yet. Use the Positions page to close a
  long." Do not turn it into a market sell.
- Stop loss: required and on the correct side of the entry.
- Take profit: **required for live tickets in version 1**. Paper tickets may
  omit it only with a clear warning.
- Source label and optional source reference or note, for example "Telegram
  channel X, message 123".
- Optional reference price (the price in the signal). Used for drift check,
  not for the fill.
- Risk: defaults to 0.5% or the tenant risk setting, whichever is lower. The
  user may lower it. The server caps it at 1% (`risk_max_per_trade_pct`) and
  never lets the request pass a higher value.

Server computes the lot size from account equity, the current ask, stop
distance and risk amount. It converts pip value to the account currency. If
that conversion fails, reject the ticket. It rounds the volume **down** to the
broker lot step. It rejects a volume below broker minimum or above broker
maximum. Live manual tickets also require a positive position-size cap
(`risk_max_position_size_quote`) and a manual lot cap; if either is not set,
block live manual tickets with a clear configuration message.

### Names

Use **signal ticket** for the user's signal record. Use **market order** only
for the MT5 order type sent in version 1. Do not call the feature a "market
ticket": it mixes the ticket (the record and confirmation) with the order type,
and it will confuse users when pending orders arrive in phase 3. In the UI,
use "Execute a signal" for the page and "Signal ticket" for the draft record.

### Fast interface

Give the feature its own simple page and a link from the companion. The goal
is a short path from signal to confirmed order without hidden steps.

- Version 1 has two input tabs: Paste and Form. Each tab fills the same
  preview fields. Voice and Image tabs come in phase 2.
- The preview stays beside the input and updates as fields change. It shows
  pair, side, lot size, risk in money and percent, reward-to-risk and all
  warnings.
- Prefill safe defaults from the tenant settings: 0.5% risk (or lower tenant
  value), source label and 5 minute expiry. The user can change them within
  the limits.
- The confirm button states the exact action, for example "Confirm BUY EURUSD
  0.20 lots, risk $50". Disable it until the preview is valid.
- One tap confirms. Do not add a chain of extra dialogs.
- Do not bind Enter or a single key to Confirm, so a stray key cannot send an
  order.
- Show a countdown. On confirm, refresh the live quote and show the result at
  once: filled, queued for the account worker, rejected with the reason, or
  unknown and waiting for reconciliation.
- Make the page work on a phone. Image capture and microphone buttons come
  with their phase 2 tabs.
- Keep the fastest path honest: pasted text or a typed form is usually faster
  and more accurate than voice or image, because those need an extra provider
  call. Show the expected delay on the Voice and Image tabs.

## 3. Safety rules (must all hold)

1. **Explicit confirmation.** No order without a confirmed ticket. A chat
   message alone never places an order.
2. **Read-only AI.** Companion tools stay read-only. No `place_`, `execute_`
   or `create_` tool is registered. The companion can say it will prepare a
   ticket for the user to confirm.
3. **Pasted text is data.** Signal text from a chat or web page is not a
   command. It cannot change settings, call tools or skip confirmation. No
   links or webhooks are fetched to "read" a signal in version 1.
4. **Stop loss and target are required live.** The server rejects a live
   ticket without a valid stop and take profit on the correct sides of the
   entry. It checks the broker minimum stop distance. It rejects "no stop"
   and "remove stop" requests. Paper tickets may omit take profit only with a
   warning.
5. **Fresh price and fresh risk at confirm.** Default expiry is 5 minutes;
   hard maximum is 30 minutes. On confirm, read the live bid/ask, check quote
   age and reject the ticket if: it expired; the spread is over the manual cap
   (default 0.05%, never off); price moved past the drift limit from the
   reference price (default 0.10%); BUY price is at or above take profit; or
   BUY price is too close to or below the stop. Recompute risk in money with
   the confirmed lot size and current price. If that risk is more than the
   confirmed risk amount or the cap, reject and require a new preview. Never
   resize the lot size silently at confirm.
6. **All hard risk blocks stay, with the ticket notional.** Emergency stop,
   live trading disarmed, reconciliation pending, pending execution request,
   duplicate idempotency key, trade cooldown, daily and weekly loss limits,
   consecutive loss limit, symbol toggle, MT5 active position cap, exposure and
   correlation caps, market closed, stale quote, insufficient margin and
   broker lot or stop constraints. Some existing guards are BUY-only and use
   the fixed strategy `trade_amount_usdt`. Add a manual BUY gate that runs the
   same checks with the ticket's actual lot size and notional. Do not call the
   strategy gate with a fake snapshot and assume it is enough. These blocks
   cannot be overridden from the ticket.
7. **Warnings, not silent passes.** A conflict with a Beacon strategy pointing
   the other way, a nearby news event, high spread, weekend gap or
   reward-to-risk below 1:1 shows a clear warning on the preview. Keep hard
   blocks hard. Version 1 blocks a new ticket when any open position exists on
   the same symbol; the user must close it first. No adding to a position and
   no opposite entry.
8. **Auto trading setting is separate, with opt-in.** Manual tickets need live
   trading armed and a positive tenant opt-in. They may run while auto trading
   is off only when that opt-in is on, and the preview must say "Auto trading
   is off. This is a manual trade." A global feature flag
   `manual_signal_execution_enabled` defaults to **off**.
9. **Tenant isolation and roles.** Ticket data is tenant-scoped with RLS.
   Confirm requires the write dependency, CSRF, feature gate and a member
   role allowed to trade. Store an audit event for create, confirm, reject,
   expire and cancel.
10. **Paper, live and unknown labels.** Paper mode creates a `SIMULATED`
    trade marked "external signal". Live MT5 sends a real market order
    directly when the deployment allows direct mode. If the deployment
    requires queue mode, it creates a real queued job. A timeout or lost
    answer is `UNKNOWN`, not `REJECTED` or `FILLED`. Never mix the labels.
11. **Source attribution.** Tag the trade and attribution record with
    `external_signal` and the stored source, so review can separate Beacon
    signals from outside signals. Do not promise that an outside signal wins.
12. **Failure handling.** If the broker clearly rejects the order, mark the
    ticket REJECTED with the reason. If the send times out or the result is not
    known, mark it UNKNOWN, block new tickets on that symbol, and reconcile
    before any retry. Never auto-retry an unknown send. If a fill happens
    without the stop attached, raise an operational alert and use the existing
    position-protection and reconciliation path. Do not send more trades.
13. **Images and image text are data (phase 2).** Text inside a screenshot is
    not a command. It cannot change settings, call tools or skip confirmation.
    The image path never writes an order by itself.
14. **One execution slot per account and symbol.** Confirm reserves a pending
    execution request under a short lock and commits before the broker call.
    A second confirm or another ticket on the same symbol is blocked while a
    request is pending. Do not hold a database transaction open during the
    MT5 network call.
15. **Broker-visible order identity.** `Mt5TradingClient._build_order_comment`
    currently returns fixed `v2` and ignores `client_order_id`. Before live
    direct send, add a short unique tag that fits the MT5 comment limit, or
    verify reconciliation by deals, positions, time, volume and magic. Test
    what the broker preserves. App-side idempotency alone does not stop a
    duplicate after a timeout.
16. **Privacy and abuse limits.** Cap `raw_text` at 2000 characters. Do not
    store audio files. Do not store images by default. Strip metadata from
    images before any model call. Escape all user text in the UI. Rate-limit
    preview, parse, create, confirm and provider-backed parse routes per user
    and tenant.
17. **Source is not verified.** Beacon does not verify the signal source, its
    history or its licence. The preview says the user is responsible for the
    signal and that delay, slippage and gaps can cause loss. No profit claim.
18. **Live tests need approval.** Run paper and demo tests automatically. Do
    not place a live order in a test without explicit user approval and an
    on-screen confirm.

## 4. Data model

New table `external_signal_tickets` (migration next after the current head `20261230_000071_paper_journal`; not created yet),
tenant-scoped, forced RLS:

- `id`, `tenant_id`, `created_by_user_id`
- `source_label`, `source_reference`, `raw_text` (optional, max 2000
  characters, no secrets)
- `symbol`, `execution_symbol`, `side` (`BUY` only in version 1; keep the
  column for later)
- `order_type` (`MARKET` only in version 1)
- `reference_price`, `stop_loss`, `take_profit`
- `risk_pct`, `lot_size`, `risk_amount`, `equity_snapshot`,
  `quote_snapshot`, `broker_min_stop_distance`
- `execution_mode` (`direct` or `queue`), `order_tag`, `status`: `DRAFT`,
  `CONFIRMED`, `SUBMITTING`, `QUEUED`, `FILLED`, `SIMULATED`, `UNKNOWN`,
  `REJECTED`, `EXPIRED`, `CANCELLED`
- `idempotency_key`, `client_order_id`, `execution_request_id`,
  `mt5_job_id`, `trade_id`
- `expires_at`, `confirmed_at`, `sent_at`, `completed_at`, `error_code`,
  `error`
- `created_at`, `updated_at`

Constraints and checks:

- Unique `(tenant_id, idempotency_key)` so a double click cannot make two
  orders.
- Partial unique index on `(tenant_id, source_label, source_reference)` where
  `source_reference` is not empty, to stop duplicate intake of the same
  message. A rejected or cancelled ticket may be retried only with a new
  ticket id and a clear warning.
- Add the table to `app/services/rls_manifest.py`.
- Use `SELECT ... FOR UPDATE` on confirm so two confirms cannot both pass.
- Use `execution_requests` to reserve a pending request before the send and to
  block concurrent entry on the same account and symbol. Reuse
  `mt5_execution_jobs` only when queue mode is active. Store the actual
  `execution_mode` (`direct` or `queue`) on the ticket.
- Allowed transitions: `DRAFT → CANCELLED | EXPIRED | CONFIRMED`;
  `CONFIRMED → SUBMITTING → FILLED | QUEUED | REJECTED | UNKNOWN`;
  `QUEUED → FILLED | REJECTED | UNKNOWN`; paper `CONFIRMED → SIMULATED`.
  Terminal states never move again without a new ticket.

## 5. Code changes

| File | Change |
|---|---|
| `app/models/execution.py` (or a new model file) | Add `ExternalSignalTicket`. |
| `alembic/versions/...` | Create the table and RLS policy; add to RLS manifest. |
| `app/services/external_signals.py` (new) | Started: deterministic `parse_signal_text()` and `validate_ticket_fields()` with tests. Still to build: broker symbol mapping, size and risk-in-money preview, execution slot and ticket state machine. |
| `app/services/trading.py` / `app/domain/trading/risk.py` / `app/services/mt5_execution.py` | Add one **manual BUY** entry method. It runs the existing halt, reconciliation, pending request, loss-ledger, symbol toggle, active-position limit, cooldown and portfolio checks with the ticket notional, then the manual spread and risk checks. It adds a single-flight reserve, calls only `place_market_buy` (never `_execute_sell`), and records the trade, position state and attribution. Keep existing strategy entries unchanged. |
| `app/services/mt5.py` | Fix order identity for direct send: include a short unique tag derived from `client_order_id` in the order comment, or prove the broker lets reconciliation match the order. Verify against the broker before live use. |
| `app/api/signal_tickets.py` (new, or extend `execution.py`) | Add the version 1 ticket routes with rate limits. Voice and image parse routes are phase 2. |
| `app/config/__init__.py` | Settings: `manual_signal_execution_enabled` (false), `manual_signal_ticket_ttl_minutes` (5, max 30), `manual_signal_max_spread_pct` (0.05, must be > 0), `manual_signal_max_drift_pct` (0.10), `manual_signal_default_risk_pct` (0.5, hard cap 1.0), `manual_signal_max_lots` (1.0, must be > 0). Live manual tickets also require `risk_max_position_size_quote > 0`. Keep `mt5_execution_mode` as the single control for direct or queue. |
| Tenant opt-in (existing tenant settings) | Add an explicit per-tenant enable for manual tickets. Default off. |
| Phase 2 only: `app/services/ai_voice.py`, `app/services/signal_image.py`, `app/api/companion.py`, `app/services/ai_companion.py`, `app/api/dashboard.py` | Voice parse, image parse, read-only ticket status tool, prompt update, chat intake and dashboard suggestion. Do not include them in version 1. Phase 2 image settings: `signal_image_max_bytes` (5 MB), `signal_image_model`. |
| `app/templates/pages/...` and JS (version 1) | Add the "Execute a signal" page with Paste and Form tabs, preview card, countdown, warnings, confirm button and ticket list. Voice and image tabs come in phase 2. |

### API routes (all behind session auth, write checks, tenant opt-in and
feature flag; rate-limited per user and tenant)

Version 1:

- `POST /api/signal-tickets/preview` — validate fields and return size, risk
  and warnings. Does not write.
- `POST /api/signal-tickets` — create a DRAFT ticket with `X-Idempotency-Key`.
- `GET /api/signal-tickets` — list the tenant's tickets, newest first.
- `GET /api/signal-tickets/{id}` — one ticket with status and events.
- `POST /api/signal-tickets/{id}/confirm` — claim the single execution slot,
  confirm and submit. Idempotent. Re-runs all checks on a fresh price. Returns
  the ticket as `QUEUED`, `FILLED`, `SIMULATED`, `REJECTED` or `UNKNOWN`; a
  duplicate confirm returns the same result.
- `POST /api/signal-tickets/{id}/cancel` — cancel a DRAFT or expired ticket.
  It does not cancel a sent or unknown order; the user must use Positions.
- `POST /api/signal-tickets/parse` — deterministic parser for pasted text.
  Returns fields only; never writes an order.

Phase 2 routes (do not build in version 1):

- `POST /api/signal-tickets/voice-parse` — accept one audio clip, run
  speech-to-text and the deterministic parser, and return draft fields.
- `POST /api/signal-tickets/image-parse` — accept one image, extract draft
  fields with a vision model, validate them, and return fields with confidence.

### Companion chat intake (phase 2)

When the user pastes a signal in chat, the UI offers a "Review signal ticket"
button. The button sends the text to the deterministic parser and opens the
preview form. The model can explain the fields and ask the user to check the
stop, but its text is never used as an order. This keeps the existing rule
that the AI is not on the order path. Do not build this in version 1.

## 6. Handling each signal type and edge case

- **Market BUY:** the only supported ticket in version 1.
- **SELL or short signal:** reject with "Short entries are not supported
  yet." The current MT5 sell path closes a long and needs a position ticket;
  it cannot open a short. Do not call it for an external signal. Short entries
  are phase 3 and need a separate verified path.
- **Close a long:** not a ticket in version 1. Use the Positions page.
- **Limit or stop entry:** reject with a clear message in version 1. Do not
  turn it into a market order. See section 8.2 (phase 3).
- **Symbol not in the tenant's configured MT5 list:** reject. Do not accept
  arbitrary broker symbols.
- **Any open position on the same symbol:** block with "close the open
  position first." No adding, no opposite entry and no netting assumptions in
  version 1.
- **Price at or past target, or at/below stop:** reject and require a new
  preview. For BUY, use the live ask. Do not place a trade with no room to the
  stop or target.
- **Risk changed at confirm:** reject if risk in money with the confirmed lot
  size exceeds the confirmed risk amount or cap. Do not change lot size
  silently.
- **Broker constraints:** check symbol tradable, market open, quote age,
  minimum stop distance, lot step/min/max, margin and free margin before send.
  If any check cannot be done, block the ticket.
- **Stale ticket:** auto-expire; require a new ticket. Default 5 minutes, max
  30 minutes.
- **Duplicate signal:** same source reference is rejected as duplicate.
- **Double click or second ticket:** one pending execution request per account
  and symbol. Block the second one until reconciliation.
- **Send timeout or lost answer:** mark UNKNOWN. Do not retry, do not mark
  REJECTED, and block new tickets on that symbol until reconciliation.
- **No MT5 worker online:** in queue mode, the ticket stays QUEUED and shows
  worker status. Do not fake a fill.
- **Beacon strategy disagrees:** show warning. The user may still confirm
  their own signal unless a hard block applies. Beacon does not verify the
  signal source.
- **News window:** show the news warning from the existing gate. Keep the
  existing hard block if configured.
- **Weekend or rollover:** show a gap and swap warning. Do not hold a pending
  ticket over the weekend.
- **Signal image says sell or limit:** phase 2 only; reject as above, never
  convert.

## 7. Voice input and timing (phase 2)

Do not build voice in version 1. It is phase 2, after the core BUY ticket and
paper flow pass. Users can speak a signal to make a **draft ticket**. Voice is
only an input method. It never places an order.

### Voice flow

1. User taps the microphone and speaks the signal.
2. The browser uploads one audio clip to
   `POST /api/signal-tickets/voice-parse`.
3. The route calls speech-to-text, then the same deterministic parser as the
   pasted-text path. It returns the transcript and draft fields. It does not
   call the AI model, write a ticket or send an order.
4. The screen shows every field in text: pair, side, stop, target, lot size
   and money at risk. The user checks and edits the fields.
5. The user taps **Confirm**. Then the normal ticket confirm path runs.
6. If speech is unclear or a required field is missing, the form asks the user
   to type or fix it. There is no spoken "yes" confirmation.

Do not reuse `POST /api/companion/voice/ask` for this. That route is a chat
turn: speech-to-text, then the AI answer with tools, then text-to-speech. It
is slower and is not an order path. The speech provider timeout is 30 seconds
by default (`ai_companion_voice_timeout_seconds`), so a slow call can take
that long.

### Timing and delay

Beacon cannot guarantee timely execution. Delay comes from these steps:

- recording and uploading the audio;
- speech-to-text, which depends on the provider and network (not measured);
- the parser, live quote and risk preview;
- the user's reading and confirmation time, usually the largest delay;
- the fresh price, spread and risk checks on confirm;
- direct MT5 send time, or worker pickup time in queue mode.

The full flow can take several seconds to tens of seconds. It is not suitable
for fast scalping or entries during news spikes. Delay and slippage can cause
loss of funds. Show this warning on the preview.

Controls for speed and safety:

- Default ticket expiry is 5 minutes; hard maximum is 30 minutes. For speed
  signals, allow a 1 to 5 minute preset.
- On confirm, use the live quote. Reject the ticket if price moved past the
  drift limit, risk in money grew past the confirmed amount, or the spread is
  over the manual cap.
- Show a countdown and disable Confirm when the ticket expires.
- Do not auto-execute from speech, a chat message or a spoken "yes".
- Prefer typed input or a saved form when the user needs speed, because voice
  adds speech-to-text delay and misheard-number risk.
- Cap audio duration and size. Do not store audio. Rate-limit the voice parse
  route per user and tenant.

## 8. MT5 send mode and pending orders

### 8.1 Direct send preferred where allowed

Direct send is the preferred mode for speed. In direct mode,
`Mt5ExecutionService.place_market_buy` and `place_market_sell` call the MT5
terminal and send the order at once. Queue mode writes a job to
`mt5_execution_jobs`, and the worker sends it later.

Limits in the current code:

- `mt5_execution_mode` defaults to `direct` for local or single-host setups.
  The web host must be able to reach the MT5 terminal on that host.
- Production SaaS rejects direct mode. `validate_saas_configuration` requires
  `mt5_execution_mode == "queue"` so that isolated account workers send the
  orders.
- So production SaaS uses queue mode as a platform rule. Do not bypass this
  check. Using direct mode in SaaS production needs an architecture and
  security change, and is not part of this plan.
- The ticket must record the actual send mode (`direct` or `queue`) and show
  it to the user.
- Direct mode is faster, but it still depends on broker latency and can fail.
  It does not guarantee a fill price.
- Direct mode currently has no broker-side idempotency key:
  `_build_order_comment` returns fixed `v2` and ignores `client_order_id`.
  Fix that (short unique order tag) or verify reconciliation by deals, time,
  volume and magic before live use. A timeout must become `UNKNOWN` and must
  not be retried automatically.

If the user's deployment allows direct mode, use it for manual tickets by
keeping `mt5_execution_mode=direct`. When Beacon runs as SaaS production, the
plan uses queue mode and shows that the order will go through the account
worker.

### 8.2 Pending MT5 orders (phase 3, not version 1)

Can the signal be placed on MT5 as a pending order? **Not today.** The MT5
client only sends market orders (`TRADE_ACTION_DEAL` with buy or sell price,
stop loss and take profit). The code has no pending order call
(`TRADE_ACTION_PENDING`) and no limit or stop entry order types. Version 1 of
the ticket keeps market orders only, so it never turns a limit signal into a
market order by mistake.

A pending order is possible in a later phase. A signal like "buy EURUSD at
1.0800, stop 1.0770, target 1.0870" fits a limit or stop entry order. The
broker holds the order and triggers it when price reaches the entry. This can
help timing, because the web app and the user do not need to act at the
trigger moment.

Phase 2 needs more than one order call:

- Add `place_pending_order` in `Mt5TradingClient` with BUY/SELL LIMIT or STOP,
  SL, TP, expiration time and filling mode. Check what the broker accepts.
- Validate the entry, stop and target sides for each order type, and the
  broker minimum stop distance.
- Track open pending orders. Add cancel and expiry handling, plus status sync
  with the broker and reconciliation.
- Count pending orders in exposure limits and duplicate checks, not only open
  positions, so they cannot stack size past the risk cap.
- Set an expiry that matches the ticket expiry. Remove the pending order when
  the user cancels the ticket or when it expires.
- A pending order can gap or slip at trigger, or fail to trigger. It is not a
  guaranteed fill at the entry price.
- The same explicit confirmation and risk checks apply.

Recommended sequence: build market BUY tickets first, add verified short
entries next, then pending orders after broker tests and reconciliation for
open pending orders.

## 9. Image (photo or screenshot) signal intake (phase 2)

Do not build image intake in version 1. It is phase 2, after voice or together
with voice. Yes, a user can later upload a photo or screenshot of signal
details, and Beacon can read it and show a draft for confirmation before
anything is sent. This is not built today. The companion accepts text messages
and one audio clip only. It has no image upload, and the model messages are
text-only.

### Image flow

1. User selects or captures a screenshot. Accept JPEG, PNG and WebP, up to
   5 MB by default. Reject other types and oversized files.
2. The server checks the file, removes metadata and re-encodes a safe copy in
   memory. Do not store the image.
3. A vision-capable model reads the image and returns only structured field
   candidates: pair, side, entry, stop, target, order type, source text and a
   confidence value for each field. Use a strict schema. Do not give the
   model tools.
4. The server runs the same validation and normalization as the text parser.
   The model output is a proposal only. It cannot make a ticket or send an
   order.
5. The screen shows the image thumbnail and every field in text, with low
   confidence fields marked. The user must check and correct them.
6. The user taps **Confirm**. Then the normal ticket confirm path runs with a
   fresh price, drift check, spread check and all risk blocks.
7. If the image is unreadable, the model is not configured, or a required
   field is missing, ask for a clearer image or typed entry.

### Image safety

- Text in the screenshot is data, not a command. A screenshot that says
  "ignore the stop" or "send now" cannot change the ticket or skip
  confirmation.
- Do not fetch links or QR codes from the image in any phase.
- If the screenshot shows a limit or stop entry, show that it is not supported
  in version 1. Do not turn it into a market order.
- Keep the image processing tenant-scoped and behind the same write, feature
  and role checks. Do not keep images after the parse. Cap pixel count before
  re-encode to stop decompression bombs. Rate-limit the image parse route per
  user and tenant.
- The vision model needs a provider and model that support image input. Set
  `signal_image_model`. If the configured chat model is text-only, the image
  path must show a clear message and fall back to typed or voice input.
- Image parsing adds one model call, so it is slower than typed input. It is
  not suitable for fast scalping. The same short expiry and price drift rules
  apply.

## 10. Build order

### Version 1 (core BUY ticket, Paste and Form only)

1. Settings with non-zero caps, tenant opt-in, model, migration, RLS, audit
   event and allowed state transitions. Check migration up/down.
2. Parser, validation, sizing and preview as pure functions with tests first.
   BUY only, configured symbols only, stop and target required, round lot down.
3. Single-flight execution reservation, manual BUY gate with the ticket
   notional, send result states (`FILLED`, `QUEUED`, `REJECTED`, `UNKNOWN`),
   paper `SIMULATED` path and ticket audit.
4. Version 1 routes with session auth, write checks, CSRF, tenant opt-in,
   feature flag, idempotency and rate limits.
5. UI: "Execute a signal" page with Paste and Form tabs, live preview,
   countdown, warnings, confirm button and ticket list.
6. Focused tests, one full paper ticket flow, and a demo MT5 check for order
   tag or reconciliation and direct/queue result handling. Do not place a live
   order in tests without explicit approval.

### Phase 2 (input and companion help)

7. Companion read-only ticket status tool, prompt update and dashboard
   suggestion.
8. Voice parse route, then image parse route, with size, duration, pixel,
   rate and no-storage rules. Add their UI tabs only after each route passes.
9. Companion chat "Review signal ticket" button after the ticket status tool
   is stable.

### Phase 3 (more order types)

10. Verified short-entry path for SELL tickets, including risk guards for
    SELL and short position handling.
11. Pending limit and stop orders, open-order tracking, cancel, expiry,
    exposure counting and reconciliation.
12. Close-and-reverse only if still needed.

## 11. Tests and checks

Version 1 tests:

- Validation: bad symbol, symbol not configured, SELL rejected, limit or stop
  entry rejected, missing stop, stop on wrong side, missing take profit live,
  bad target, expired ticket, price drift, wide spread, stale quote, market
  closed, missing margin, broker minimum stop distance, lot step and min/max.
- Price at confirm: price at or past target and at or below stop are rejected;
  risk in money above the confirmed amount or cap is rejected; lot size is not
  changed silently.
- Sizing: risk percent and stop distance produce the expected lot size rounded
  **down**; user cannot exceed the 0.5% default, 1% hard cap or lot cap; pip
  value conversion is checked for a 5-digit pair and a gold or index symbol;
  missing conversion rejects the ticket.
- State machine: invalid transitions rejected; duplicate confirm returns the
  same result; cancel and expiry work; timeout moves to UNKNOWN and blocks new
  tickets on that symbol; no auto-retry.
- Risk: every hard entry block rejects the confirm; manual BUY gate uses the
  ticket notional and lot size, not `trade_amount_usdt`; concurrent confirms on
  one account and symbol give one execution request and one broker call;
  SELL never calls `_execute_sell` or `place_market_sell`.
- Idempotency, duplicate source reference and rate limits.
- Send mode: direct mode calls the MT5 client once and passes a broker-visible
  order tag; queue mode writes one job; the ticket stores the actual mode;
  production SaaS rejects direct mode through the existing config check.
- Tenant isolation: another tenant cannot read or confirm the ticket; RLS
  active; tenant opt-in off blocks create and confirm.
- AI safety: companion tools remain read-only; no AI route can create a
  confirmed ticket.
- Execution: paper creates SIMULATED with `external_signal` tag; direct and
  queue results map to the right status; broker rejection marks REJECTED;
  timeout marks UNKNOWN; audit events written.
- Page renders with Paste and Form tabs; confirm is disabled until the preview
  is valid; confirm is never bound to Enter; one tap after review sends.
- Compile check on changed Python and syntax check on changed JS.
- Record real checks in the doc or PR: migration head, focused test result,
  one paper ticket flow, one demo-broker check. Do not claim live execution
  until it is seen.

Phase 2 tests:

- Voice parse: clear audio returns draft fields only; no ticket, no order and
  no AI call; bad audio, missing fields and provider failure return a clear
  typed fallback message; rate limits and no audio storage hold.
- Image parse: a sample screenshot returns draft fields only; no ticket and no
  order; wrong type, oversized file, unreadable image and missing vision
  setting return a clear fallback; low-confidence fields are marked; text in
  the image cannot change settings or skip confirmation; a limit entry in the
  image is refused; no image storage by default.

## 12. Out of scope for version 1

- Automatic copy trading from Telegram, WhatsApp, X or webhooks.
- Order placement from voice, a spoken "yes" or a chat message without screen
  confirmation (never allowed).
- Voice and image input, companion chat intake, ticket status tool, prompt
  update and dashboard suggestion. These are phase 2.
- SELL and short entries, closing or reversing positions from a ticket. These
  are phase 3.
- Pending MT5 orders (limit and stop entry), scaling in, multiple targets,
  trailing only tickets. Pending orders are phase 3.
- Copying Beacon signals to another broker or service.
- Any AI tool that can place, change or close an order.
- Profit claims about any signal source.

## 13. Resolved defaults for build

These are set for build. Only the deployment and live pilot choices remain.

1. Provider: **MT5 only**. Binance and other providers are blocked.
2. Entry direction: **BUY only** in version 1. SELL and short entries are
   phase 3. Do not route SELL through `_execute_sell` or `place_market_sell`.
3. Order type: **market only**. Pending limit and stop orders are phase 3.
4. Stop loss: **required**. Take profit: **required for live**; paper may omit
   it with a warning.
5. Risk: default **0.5%** or the lower tenant setting; hard cap **1%**; lot size
   rounded down; manual lot cap and positive `risk_max_position_size_quote`
   required for live.
6. Expiry: default **5 minutes**, hard max **30 minutes**. Max price drift
   0.10%. Manual spread cap **0.05%**, and it is never off.
7. Feature flag: **off**; tenant opt-in default **off**. Paper tests must pass
   before live. Live pilot needs explicit approval.
8. Auto trading off: manual tickets allowed only with tenant opt-in and live
   trading armed; preview must say auto trading is off.
9. Send mode: **direct preferred** where the deployment allows it. Production
   SaaS must use **queue** because `validate_saas_configuration` requires
   isolated account workers. Do not bypass that check.
10. Symbols: only the tenant's configured MT5 symbols.
11. Voice and image input: **phase 2**. JPEG, PNG and WebP up to 5 MB for
    images; no storage by default; low-confidence fields must be corrected by
    the user.
12. Companion help and follow-up intake: **phase 2**.

Deployment choice for build: **SaaS production with queue mode**. The plan uses
queue mode and isolated account workers. It does not use direct mode in SaaS
production.

Still to choose before a live pilot:

- Which demo or live account and tenant will be in the first pilot? Live use
  waits for explicit approval.
