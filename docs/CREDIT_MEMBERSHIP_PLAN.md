# Beacon — Credit-Based Membership Plan

**Status:** Implemented in code (core complete; some planned enforcement points remain reserved).
**Created:** 2026-12-29
**Baseline:** `production-readiness` branch, current SaaS plan code in `app/services/plans.py`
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

## 7. Referral rewards

Keep the existing rule: up to 10% membership discount per 10 confirmed paid referrals.
Add a credit bonus on top:

- Each confirmed paid referral grants 100 bonus credits to the referrer.
- The referrer chooses the bucket for the bonus.
- Bonus credits expire after 90 days.
- The discount and the bonus stack.
- Referral credits are recorded as a transaction with reason `referral`.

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
  status ('pending'|'paid'|'expired')  purchased_at  expires_at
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
| `POST /api/course/progress` | learning | 0 |
| `POST /api/course/modules/{id}/quiz` | learning | 2 |
| `POST /api/bot/run`, `RUN_CYCLE` | trading | 5 |
| `SET_AUTOMATION` command | trading | 3 per tick |
| Live order submission (worker) | trading | 25 |
| Signal processing path | trading | 10 |
| `POST /api/backtest/run` | research | 10 |
| `POST /api/backtest/portfolio` | research | 25 |
| CSV / audit export | research | 5 

Implementation notes (2026-12-30):

- `automation_tick` is charged when automation is turned on through a tenant command.
- `strategy_scorecard_view` is charged when a tenant reads a strategy scorecard.
- `market_snapshot_refresh` is charged when the companion uses the market
  snapshot tool.
- `market_intelligence_refresh` is charged when the companion uses the market
  intelligence tool.

Never charged and never gated:

- Closing or reducing a position.
- Moving or tightening a stop.
- Emergency halt and risk exits.
- Privacy requests and account deletion.
- All read endpoints and page loads.

These stay free even when every bucket is empty.
This matches the existing rule: a downgrade never blocks an exit.

---

## 11. Billing integration

1. Change `TRADER.price_cents` from 4900 to 1500 in `app/services/plans.py`
   and in migration `20261213_000027_saas_plans`.
2. Add credit pack products to the billing service.
   New function: `start_credit_checkout(db, settings, tenant_id, email, pack_code, bucket, provider)`.
3. Add a webhook handler for credit pack payments.
   On success, call `grant_topup` and write an invoice mirror row.
4. Monthly renewal webhook calls `grant_monthly_credits` for the new period.
5. Add `GET /api/billing/credits` returning balances and recent transactions.
6. Add `POST /api/billing/credits/checkout` for top-up packs.

---

## 12. UI changes

1. Pricing page: show $15 for `TRADER` and the monthly credit allowance.
2. Billing page: show one meter per bucket with used and remaining credits.
3. Billing page: show a "Top up" button that opens the pack chooser.
4. Insufficient credits: show a locked panel with the bucket, the cost,
   the balance, and a "Top up $5" action.
5. Top bar: show the lowest bucket balance as a small badge.
6. Referral page: show bonus credits earned and pending.

---

## 13. Migration and backfill

1. New migration `20261229_000064_credit_buckets` creates the three tables
   and their RLS policies.
2. Backfill: for every existing tenant, create four bucket rows with the
   base allowance for their plan.
3. Add the three tables to `RLS_TENANT_TABLES`.
4. Update the seed in migration 27 for the new `TRADER` price.
5. Add credit cost config to `app/services/credits.py` (not the database).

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

---

## 15. Tests to add

1. `test_credits.py`: balance, consume, refund, atomic limit, expiry.
2. `test_credit_gating.py`: empty bucket returns 402; safety paths stay free.
3. `test_credit_topup.py`: paid pack grants once; replay grants nothing.
4. `test_credit_rls.py`: tenant A cannot read tenant B balances or transactions.
5. Update `test_saas_plans.py` for the new TRADER price.
6. Update `test_billing_gateways.py` for the 1500 cent value.

---

## 16. Resolved decisions

1. `PAPER` users can buy top-ups, capped at one pack per month.
2. General credits use the fixed 40/30/20/10 split. The user can still pick
   a specific bucket at checkout.
3. Top-up credits never expire.
4. The top bar badge shows the lowest bucket balance.
5. Referral bonus credits default to `general`; the referrer can choose a
   bucket at claim time.
