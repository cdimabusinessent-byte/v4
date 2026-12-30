# Beacon — Credit-Based Membership Plan

**Status:** Implemented in code (reconciled 2026-12-30 against `production-readiness` @ `9a874ba`). Core, billing top-ups, enforcement, UI, read-only referral summary/list/terms APIs and the billing-page referral progress ring are built. The 10% membership-discount referral reward is also built: migration `20261230_000070_referral_rewards` adds `referral_rewards` with forced RLS; at 10 confirmed referrals the referrer earns one 10% reward (`earned`); `app/services/billing.py` applies it to the next paid plan checkout (server-computed); `mark_reward_applied` marks it `applied` on a paid invoice; rewards expire after 365 days. The code still grants 100 bonus credits per confirmed referral. Remaining open: 30-day refund-window job, chargeback rejection, payment/device self-referral checks, audit events, and bucket choice. PostgreSQL RLS tests in `tests/test_postgres_rls.py` cover the credit tables (`credit_buckets`, `credit_transactions`, `credit_packs`) and the referral tables.
**Created:** 2026-12-29
**Baseline:** `production-readiness` branch, SaaS plan code in `app/services/plans.py`
**Related:** `SAAS_MEMBERSHIP_PLAN.md` (feature gates and billing stay), `docs/AI_COMPANION_PLAN.md` (companion costs)

---

## 1. Goal

Change the paid membership from a flat $49 per month to $15 per month.
The $15 buys a monthly credit allowance.
Each action in Beacon costs credits.
Different actions cost different amounts.
Trade actions cost more than questions to the AI companion.
When the allowance runs out, the user buys more credits for $5 or more.

---

## 2. Decisions

1. Keep the existing plan model. `PAPER` stays free. `TRADER` becomes $15.
   `DESK` and `ENTERPRISE` stay for teams and custom deals.
2. Keep feature gates. A plan still decides which features exist.
   Credits decide how much of a feature you can use this month.
3. Credits are grouped into four buckets that match the main sections of Beacon.
4. Exits, stops, emergency halt, privacy requests and reads never cost credits
   and are never blocked by an empty bucket.
5. The server is the only writer of credit balances. The browser only reads them.
6. Top-up packs start at $5. A top-up adds credits to one chosen bucket.

---

## 3. New pricing

| Plan | Price | Monthly credits (total) | Who |
|---|---|---|---|
| `PAPER` | Free | 100 trial credits | Anyone evaluating |
| `TRADER` | $15 / month | 1,000 credits | One operator |
| `DESK` | $149 / month | 6,000 credits | Small desk |
| `ENTERPRISE` | Custom | Custom | Contract |

`TRADER` price changes from 4900 cents to 1500 cents.
`DESK` keeps 14900 cents.

---

## 4. Credit buckets

Credits are split into four buckets.
Each bucket maps to one section of the project.

| Bucket code | Section | Share of $15 (1,000 credits) | Notes |
|---|---|---|---|
| `trading` | Trade automation, signals, execution | 400 (40%) | Entries and signals cost the most |
| `companion` | AI companion chat, voice, context | 300 (30%) | Questions are cheap |
| `learning` | Forex course, lessons, quizzes | 200 (20%) | Education is low cost |
| `research` | Backtests, portfolio, exports | 100 (10%) | Batch work costs more |

A bucket can run out on its own.
An empty bucket blocks only new actions in that section.
Other buckets keep working.

---

## 5. Action costs (credits)

Costs are config, not hard-coded.
They live in one place so they can change without a migration.

### 5.1 Trading bucket

| Action | Cost | Reason |
|---|---|---|
| Paper cycle run | 5 | Uses compute and risk checks |
| Receive and process one signal | 10 | Signal path and journal write |
| Open a new position (entry) | 15 | Order path and risk gate |
| Live order submit | 25 | Broker call and audit |
| Scheduled automation tick | 3 | Capped per day |
| Market snapshot refresh | 1 | Read-heavy, low cost |
| Export journal CSV | 5 | Data export |

### 5.2 Companion bucket

| Action | Cost | Reason |
|---|---|---|
| Text question | 1 | Cheapest AI use |
| Streaming reply | 2 | Longer output |
| Voice turn (speech to text + text to speech) | 8 | Audio processing |
| Context rail refresh | 0 | Read only, no model call |

### 5.3 Learning bucket

| Action | Cost | Reason |
|---|---|---|
| Lesson view | 1 | Content delivery |
| Quiz attempt | 2 | Grading and progress write |
| Save course progress | 0 | Progress write only |
| Course module completion | 0 | Reward, not a cost |

### 5.4 Research bucket

| Action | Cost | Reason |
|---|---|---|
| Single-symbol backtest | 10 | Compute |
| Portfolio or batch backtest | 25 | Heavy compute |
| Market intelligence refresh | 3 | External data |
| Strategy scorecard view | 2 | Read and rank |

### 5.5 Never costs credits

- Closing or reducing a position.
- Moving or tightening a stop.
- Emergency halt and risk exits.
- Privacy requests and account deletion.
- All read endpoints and page loads.

These stay free even when every bucket is empty.
This matches the existing rule: a downgrade never blocks an exit.

---

## 6. Top-up packs

When a bucket is empty, the user buys more credits.

| Pack | Price | Credits | Notes |
|---|---|---|---|
| Small | $5 | 250 | Minimum purchase |
| Medium | $10 | 550 | Bonus 50 credits |
| Large | $20 | 1,200 | Bonus 200 credits |

Rules:

1. Minimum purchase is $5.
2. The user picks the bucket at checkout.
3. A pack can also be `general`. General credits are split across buckets
   by the same 40/30/20/10 shares.
4. Top-up credits never expire.
5. Monthly base credits reset on renewal. Top-up credits stay until spent.
6. A user on `PAPER` can buy top-ups only if their account is active.
   `PAPER` top-ups are capped at one pack per month.

---

## 7. Referral rewards (current code state)

The code builds both the credit bonus and the membership discount:

- Built: each confirmed paid referral grants 100 bonus credits to the referrer.
  The default bucket is `general`, split 40/30/20/10 across trading, companion,
  learning and research. `grant_referral_bonus` also accepts a specific bucket,
  but no API/UI lets the referrer choose one yet.
- Built: referral credits are recorded as a `credit_transactions` row with
  reason `referral`; the grant is idempotent by invoice id.
- Built: read-only `GET /api/referrals/summary`, `GET /api/referrals` and
  `GET /api/referrals/terms`, plus the billing-page progress ring (`X / 10`),
  remaining count and terms block. Reward status is reported as `planned`,
  `earned` or `applied`.
- Built: the 10% membership discount per 10 confirmed paid referrals. Migration
  `20261230_000070_referral_rewards` adds the `referral_rewards` table with
  forced RLS. At 10 confirmed referrals the referrer earns one reward
  (`earned`); `app/services/billing.py` applies it to the next paid plan
  checkout (server-computed amount); `mark_reward_applied` marks it `applied`
  on a paid invoice (idempotent by invoice id); rewards expire after 365 days.
  See `docs/REFERRAL_REWARDS_PLAN.md`.
- Not built: 90-day expiry for bonus credits. Top-up credits never expire;
  referral credits currently have no expiry field or job.
- Still plan only: 30-day refund-window job, chargeback rejection, payment/device
  self-referral checks, reward audit events, and bucket choice.

---

## 8. Data model

New tables. All tenant-owned tables get `tenant_id`, forced RLS,
and an entry in `app/services/rls_manifest.py`.

```
credit_buckets
  tenant_id (PK part)  bucket ('trading'|'companion'|'learning'|'research')
  balance (int)  updated_at
  PK(tenant_id, bucket)

credit_transactions
  id (PK)  tenant_id  user_id  bucket  amount (signed int)
  reason (text)  ref_id (nullable)  created_at
  index(tenant_id, created_at)

credit_packs
  id (PK)  tenant_id  pack_code  bucket  credits  price_cents
  status ('pending'|'granted')  purchased_at  expires_at
```

Notes:

- `credit_buckets` is the fast balance the request path reads.
- `credit_transactions` is the audit trail.
- `credit_packs` tracks top-up purchases and expiry.
- No card data is stored. The payment provider stays the source of truth.

---

## 9. Service API

New module: `app/services/credits.py`.

```
def balance(db, scope, bucket) -> int
def balances(db, scope) -> dict[str, int]
def require_credits(db, scope, bucket, cost) -> None
    raises CreditsExhausted
def consume_credits(db, scope, bucket, cost, reason, ref_id=None) -> int
    atomic decrement; commits on success; rolls back on refusal
def refund_credits(db, scope, bucket, cost, reason, ref_id=None) -> None
def grant_monthly_credits(db, tenant_id, plan_code) -> None
def grant_topup(db, tenant_id, bucket, credits, pack_id) -> None
def grant_referral_bonus(db, tenant_id, bucket, credits) -> None
```

Rules:

1. `consume_credits` uses one conditional UPDATE, like `consume_quota_atomically`.
   Two parallel requests cannot both pass.
2. `require_credits` is read-only and raises before the action starts.
3. A failed action refunds the credits and records one failed transaction.
4. Idempotency keys reuse the existing `ai_idempotency_keys` pattern
   for credit-consuming endpoints.

New exception:

```
class CreditsExhausted(PermissionError):
    bucket, cost, balance, resets_at, topup_min_cents
```

HTTP mapping:

| Exception | Status | Body |
|---|---|---|
| `CreditsExhausted` | 402 | `{code: "CREDITS_EXHAUSTED", bucket, cost, balance, resets_at, topup_min_cents}` |

---

## 10. Enforcement points

| Endpoint / service | Bucket | Cost |
|---|---|---|
| `POST /api/companion/messages` | companion | 1 |
| `POST /api/companion/messages/stream` | companion | 2 |
| Voice turn endpoint | companion | 8 |
| `POST /api/companion/quiz/answer` | learning | 2 |
| `GET /api/companion/lessons/{topic}` | learning | 1 |
| `POST /api/companion/course/progress` | learning | 0 |
| `POST /api/companion/course/modules/{id}/quiz` | learning | 2 |
| `POST /api/billing/credits/topup` | n/a | top-up checkout; grants on paid webhook |
| `GET /api/billing/credits` | n/a | read balances and recent transactions |
| `POST /api/bot/run`, `RUN_CYCLE` | trading | 5 |
| `SET_AUTOMATION` command | trading | 3 per tick |
| Live order submission (worker) | trading | 25 |
| Signal processing path | trading | 10 |
| `POST /api/backtest/run` | research | 10 |
| `POST /api/backtest/portfolio` | research | 25 |
| CSV / audit export | research | 5 

Implementation notes (2026-12-30):

- Course quiz routes live under `/api/companion/course/...`; the earlier table
  used `/api/course/...`.
- `automation_tick` and `paper_cycle_run` are charged in `app/api/administration.py`.
- `strategy_scorecard_view` is charged when a tenant reads a strategy scorecard.
- `journal_export` is charged on CSV/audit exports (`app/api/dashboard.py`, `app/api/auth.py`).
- `market_snapshot_refresh` is charged when the companion uses the market
  snapshot tool.
- `market_intelligence_refresh` is charged when the companion uses the market
  intelligence tool.
- `companion_question`, `companion_stream`, `companion_voice_turn`, `lesson_view`,
  `quiz_attempt`, `backtest_single`, `backtest_portfolio`, `signal_process` and
  `live_order_submit` have `require_credits`/`consume_credits` calls in their routes/services.
- Built billing endpoints: `GET /api/billing/credits`,
  `POST /api/billing/credits/topup` and `GET /api/billing/referral-code`
  (alias `GET /api/referrals/code`).

Never charged and never gated:

- Closing or reducing a position.
- Moving or tightening a stop.
- Emergency halt and risk exits.
- Privacy requests and account deletion.
- All read endpoints and page loads.

These stay free even when every bucket is empty.
This matches the existing rule: a downgrade never blocks an exit.

---

## 11. Billing integration (built state)

1. `TRADER.price_cents` is `1500` in `app/services/plans.py` and migration `20261213_000027_saas_plans`. Marketing and billing pages read the plan catalog.
2. `app/services/billing.py` has `start_topup_checkout` (not `start_credit_checkout`). It validates the bucket, pack code and Paper one-pack-per-month cap, creates a `CreditPack` with status `pending`, and starts a provider checkout with `plan_code="TOPUP:<pack id>"`.
3. Webhook handling in `_apply` recognizes `TOPUP:` plan codes, calls `grant_topup` idempotently by pack id, sets pack status to `granted`, and sends a notification. Webhook events remain idempotent through `billing_webhook_events`.
4. `apply_plan` calls `grant_monthly_credits` (idempotent per plan and month via `ref_id=monthly:<PLAN>:<YYYY-MM-DD>`).
5. `GET /api/billing/credits` returns balances and the 20 most recent transactions.
6. Top-up checkout route is `POST /api/billing/credits/topup`, not `/api/billing/credits/checkout`.

---

## 12. UI changes (built state)

1. Pricing page and billing plan cards read the plan catalog and show $15 for `TRADER`.
2. Billing page shows one stacked credit card/meter per bucket with balance and used-this-month values.
3. Billing page has a "Top up credits" panel with bucket select and pack cards. Disabled buy buttons show the Paper one-pack-per-month reason when the cap applies.
4. `app/static/js/plan-error.js` handles `CREDITS_EXHAUSTED` (and plan/quota refusals) with a locked panel that shows the bucket, balance, cost, reset time and a "Top up $5" link to `/ui/billing?topup=<bucket>`.
5. The top bar shows the lowest credit bucket balance as a link to billing.
6. Billing page has a Referrals panel with code, share link, pending/confirmed/total counts, the 100-credit bonus text, an accessible progress ring (`X / 10`), remaining count, a note that the 10% renewal reward is planned and not active yet, and a collapsible terms block.
7. Not built: a referral reward card, bucket choice for referral bonus credits, or 90-day bonus expiry.

---

## 13. Migration and backfill (built state)

1. Migration `20261229_000064_credit_buckets` creates `credit_buckets`, `credit_transactions` and `credit_packs`, enables and forces RLS on PostgreSQL, and has a SQLite/PostgreSQL-compatible downgrade that drops the tables.
2. Backfill: for every existing tenant, it creates four bucket rows with the base allowance for that tenant's plan (`PAPER` 100, `TRADER` 1000, `DESK` 6000, `ENTERPRISE` 0; split 40/30/20/10, rounding remainder to trading).
3. The three tables are added to `RLS_TENANT_TABLES` in `app/services/rls_manifest.py`.
4. Migration 27 seed updates `TRADER` to 1500 cents.
5. Credit costs, bucket shares, monthly credits and top-up packs live in `app/services/credits.py`, not in the database.
6. Migration `20261229_000065_referral_attributions` adds `referral_codes` and `referral_attributions`. Migration `20261230_000067_referral_rls` adds forced RLS policies for both and lists them in the manifest. Migration `20261230_000068_billing_webhook_rls` adds the billing webhook tenant lookup and unmatched inbox policies. Migration `20261230_000070_referral_rewards` adds `referral_rewards` with forced RLS and lists it in the manifest.

---

## 14. Phases

| Phase | Scope | Ends with |
|---|---|---|
| C1 — Pricing and config | Change TRADER price to $15; add credit cost table in code | `test_saas_plans` passes with 1500 |
| C2 — Data model | Migration 64, three tables, RLS, backfill | Migration up/down on SQLite and Postgres |
| C3 — Credit service | Balance, require, consume, refund, grant functions | Unit tests for atomic decrement and refund |
| C4 — Enforcement | Gates on endpoints in section 10 | 402 on empty bucket; safety paths free |
| C5 — Billing top-up | Pack checkout, webhook grant, monthly grant | Paid pack adds credits once; replay adds nothing |
| C6 — UI | Meters, top-up chooser, locked panel | Browser check at desktop and mobile |
| C7 — Referral bonus | 100 credits per confirmed referral | Referral test updated |
| C8 — Tests and RLS | Cross-tenant, RLS, safety exemptions | Full suite green |

Current phase status (2026-12-30): C1–C7 are built in code. C8 has `tests/test_credits.py`, `tests/test_credit_gating.py`, `tests/test_credit_topup.py`, `tests/test_referral_flow.py` and `tests/test_referral_api.py`; PostgreSQL RLS coverage lives in `tests/test_postgres_rls.py` and `tests/test_postgres_billing_webhook.py`. The full suite was not re-run for this docs pass.

---

## 15. Tests (actual files)

1. `tests/test_credits.py`: monthly split, grants, consume, insufficient balance, refund, zero-cost consume, top-up/referral bonus idempotency.
2. `tests/test_credit_gating.py`: signal processing and live order submission are blocked when trading credits are empty.
3. `tests/test_credit_topup.py`: paid pack grants once; replay grants nothing.
4. `tests/test_postgres_rls.py` and `tests/test_postgres_billing_webhook.py`: PostgreSQL RLS coverage for the credit tables, referral tables, billing webhook tenant scoping, top-up webhook, failure retry and the referral flow, including signup with a referral code through `MobileAuthService.register_user`. `tests/test_credit_rls.py` does not exist.
5. `tests/test_referral_flow.py`: end-to-end referral signup, paid webhook confirmation, 100-credit bonus once, replay, self-referral and rejected referral.
6. `tests/test_referral_api.py`: referral summary/list/terms APIs, masked list labels and the billing-page progress ring and terms block.
7. Plan price tests are in the existing plan/billing suites (not re-run for this docs pass).

---

## 16. Resolved decisions

1. `PAPER` users can buy top-ups, capped at one pack per month.
2. General credits use the fixed 40/30/20/10 split. The user can still pick
   a specific bucket at checkout.
3. Top-up credits never expire.
4. The top bar badge shows the lowest bucket balance.
5. Referral bonus credits default to `general` in code; the referrer cannot
   choose a bucket at claim time yet (planned).
