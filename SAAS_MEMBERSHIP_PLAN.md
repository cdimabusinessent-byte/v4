# Beacon — SaaS Membership and Plan Gating Plan

> **OBSOLETE PLAN (reconciled 2026-12-29).** This is now a design record, not the current state. Use [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md) for live deployment and [`ARCHITECTURE.md`](ARCHITECTURE.md) for the current design.
>
> **Progressed state (reconciled 2026-12-30):** current pricing is in [`docs/CREDIT_MEMBERSHIP_PLAN.md`](docs/CREDIT_MEMBERSHIP_PLAN.md): `PAPER` free (100 trial credits), `TRADER` $15/month (1500 cents, 1,000 credits), `DESK` $149/month (6,000 credits), `ENTERPRISE` custom. The $49 `TRADER` price below is historical. The core plan is built. Migrations `20261213_000027_saas_plans`, `000028_usage_counters`, `000029_billing_gateways`, and `000030_tenant_invites` exist. `app/services/plans.py` holds the plan catalog; `app/services/entitlements.py` holds `require_feature`, `require_quota`, and `PlanRequired`/`QuotaExceeded`/`SubscriptionInactive` with 402/429/403 handlers in `app/main.py`. Billing has Stripe, Paystack, Coinbase Commerce, and custom signed-gateway adapters (`app/api/billing.py`). Invites, member roles, the workspace picker, usage counters, and plan badges exist. The phrase "Only a stub exists in code today" is historical.

**Status (historical):** Proposed — design and architecture provisions. Only a stub exists in code today.
**Created:** 2026-12-13
**Baseline:** `production-readiness` @ `5085fc4`; `TenantEntitlement` already exists with `plan_code`, `max_profiles`, `max_active_workers`, `live_execution_allowed`
**Related:** [`UI_UX_DESIGN_PLAN.md`](UI_UX_DESIGN_PLAN.md), [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md) P3.2, [`SAAS_SECURITY.md`](SAAS_SECURITY.md), [`CLOUD_DEPLOYMENT_PLAN.md`](CLOUD_DEPLOYMENT_PLAN.md), [`SCALE_GROWTH_PLAN.md`](SCALE_GROWTH_PLAN.md)

---

## 1. Answers to the three open questions

1. **Is the Strategies screen for every tenant?** Yes — but most tenants get it **read-only**. The registry stays platform-owned. A tenant sees the published catalog as evidence (scorecards, lifecycle stage, allowed/not allowed to run) and can only activate strategies included in its plan. Owning and publishing a strategy is a **platform operator** action, not a tenant feature.
2. **Show an account balance?** **No balance in v1.** Balance comes from the broker, differs per account currency, and would need a new data path with a fresh exposure decision. Instead the Command Center shows *equity-equivalent open notional* and *account currency* once the profile supplies it (P4 "account currency" item). A balance card is a separate, opt-in plan feature later.
3. **Do command receipts survive a reload?** Yes. They are durable server records (`tenant_commands`), so the receipt is read back from `GET /api/tenant/commands` on page render. The receipt is the last 5 commands for the tenant, newest first, with state and time.

---

## 2. What exists today, and what is missing

| Today | Gap |
|---|---|
| `TenantEntitlement(tenant_id, plan_code, max_profiles, max_active_workers, live_execution_allowed)` | No plan catalog; `plan_code` is a free string with one value (`PAPER`) |
| `require_profile_slot`, `require_worker_slot`, `require_live_execution` raise `PermissionError` | No HTTP mapping; no stable error code for the browser |
| Registration creates a `PAPER` entitlement | No trial, no upgrade or downgrade path, no expiry |
| Membership model has `OWNER` role only in practice | No seats, invites, or role rules |
| No billing provider, no invoice or payment record | No paid plans at all |
| UI never reads the entitlement | A blocked action fails with text after the click instead of being visibly locked |

---

## 3. Plan catalog (v1)

Prices are launch defaults and can change in one place (`plans` seed data).

| Code | Name | Price | Profiles | Live workers | Live execution | Research | Members | Purpose |
|---|---|---|---|---|---|---|---|---|
| `PAPER` | Paper | $0 | 3 | 1 | No | Backtest only, 50 runs/month | 1 | Evaluate the system with no capital at risk |
| `TRADER` | Trader | $15 / month (was $49) | 5 | 1 | Yes, one account | Backtest + portfolio, 500 runs/month | 1 | One operator, one live broker account |
| `DESK` | Desk | $149 / month | 15 | 3 | Yes, up to 3 accounts | Full lab, 5 000 runs/month | 5 | A small desk, several accounts, several people |
| `ENTERPRISE` | Enterprise | Custom | Custom | Custom | Yes | Full lab + dedicated worker host | Custom | Contract, SLA, data terms |

Annual price: 20 % off, paid up front. Every paid plan starts with a **14-day trial** of its tier. The `PAPER` plan never expires.

### 3.1 Feature catalog (stable codes)

Feature codes are the contract between backend and UI. They never change; plans change what they include.

| Code | Meaning | PAPER | TRADER | DESK | ENTERPRISE |
|---|---|---|---|---|---|
| `exec.paper` | Queued paper execution | ✓ | ✓ | ✓ | ✓ |
| `exec.live` | Live broker execution | — | ✓ | ✓ | ✓ |
| `exec.auto` | Scheduled automation | — | ✓ | ✓ | ✓ |
| `profiles.multi` | More than one MT5 profile | — | ✓ | ✓ | ✓ |
| `workers.multi` | More than one active worker | — | — | ✓ | ✓ |
| `research.backtest` | Single-symbol backtests | ✓ | ✓ | ✓ | ✓ |
| `research.portfolio` | Portfolio and batch backtests | — | ✓ | ✓ | ✓ |
| `research.export` | Artifact and dataset export | — | ✓ | ✓ | ✓ |
| `strategies.run` | Run published strategies | ✓ | ✓ | ✓ | ✓ |
| `strategies.publish` | Publish or retire strategies | — | — | — | Platform only |
| `risk.var` | Measured VaR and expected shortfall | — | ✓ | ✓ | ✓ |
| `ops.evidence` | Deployment, restore, rotation evidence | — | — | ✓ | ✓ |
| `data.export` | Journal CSV export | — | ✓ | ✓ | ✓ |
| `api.access` | Personal API keys | — | — | ✓ | ✓ |
| `support.priority` | Priority support | — | — | ✓ | ✓ |
| `branding` | Remove Beacon branding | — | — | — | ✓ |

Limits live beside features: `max_profiles`, `max_active_workers`, `max_members`, `research_runs_per_month`, `api_requests_per_minute`.

### 3.2 Rules that keep the product safe

1. **A downgrade never blocks an exit.** Position management, stops, and protective closes stay available even when the plan drops to `PAPER` or the subscription lapses.
2. **Live execution stops at once on downgrade.** The worker refuses new entries, and the tenant runtime sets `EMERGENCY_HALT` with reason `PLAN_DOWNGRADE`.
3. **Read stays open during grace.** Cancelled or past-due tenants keep read access for 30 days; writes and new commands are locked.
4. **Plan changes are audited.** Every grant, revoke, upgrade, downgrade, and trial start writes a `tenant_audit_events` row.
5. **The server is the gate.** Hiding a control is convenience. The endpoint refuses regardless of what the browser sends.

---

## 4. Data model provisions

New tables. All tenant-owned tables get `tenant_id`, a forced RLS policy, and an entry in `app/services/rls_manifest.py`.

```
plans
  code (PK, text)  name  price_cents  currency  interval ('MONTH','YEAR')
  features_json  limits_json  is_public  sort_order  updated_at

subscriptions
  tenant_id (PK, FK tenants.id)
  plan_code (FK plans.code)  status ('TRIAL','ACTIVE','PAST_DUE','CANCELED','EXPIRED')
  provider ('stripe')  provider_customer_id  provider_subscription_id
  seats  trial_ends_at  current_period_start  current_period_end
  cancel_at_period_end  ended_at  created_at  updated_at
  UNIQUE(provider_subscription_id)

subscription_events            -- webhook inbox, replay-safe
  id (PK)  provider_event_id (UNIQUE)  event_type  received_at
  processed_at  error  payload_json

usage_counters
  tenant_id  metric  period_start  count  updated_at
  PK(tenant_id, metric, period_start)

tenant_invites
  id (PK)  tenant_id  email  role ('ADMIN','TRADER','VIEWER')
  token_hash  invited_by_user_id  expires_at  accepted_at  created_at

invoices                       -- mirror only; the provider stays the source of truth
  provider_invoice_id (PK)  tenant_id  amount_cents  currency  status
  period_start  period_end  hosted_url  pdf_url  created_at
```

`TenantEntitlement` stays as the **fast snapshot** the request path reads. It gains:

```
features_json      -- the resolved feature list, so a request needs one row
limits_json        -- max_members, research_runs_per_month, api_requests_per_minute
status             -- ACTIVE | READ_ONLY | SUSPENDED
source             -- PLAN | MANUAL_GRANT | TRIAL
updated_at
```

`plan_code` stops being a free string: it is validated against `plans.code` in `app.services.plans` and resolved to `PAPER` when unknown. The existing `tenant_entitlements` table gets no foreign key, because SQLite cannot add one without rebuilding the table; the new `subscriptions.plan_code` does carry the foreign key. A webhook or a platform-operator change rebuilds the snapshot.

Migrations, split so each phase stays small:

- **27 `20261213_000027_saas_plans`** (done): `plans` + seed, `subscriptions` + RLS, the four entitlement columns, backfill of every existing tenant.
- **28 `20261213_000028_usage_counters`** (done): metered use per tenant, metric and month, with RLS.
- **29 `20261213_000029_billing_gateways`** (done): `billing_webhook_events`, `invoices`, `subscriptions.trial_used`, with RLS.
- **30 `20261213_000030_tenant_invites`** (done): `tenant_invites`, with RLS.

---

## 5. Enforcement points

### 5.1 One helper

```python
# app/services/entitlements.py
class PlanRequired(PermissionError):
    def __init__(self, feature: str, required_plans: list[str]) -> None: ...

def require_feature(db, scope, feature: str) -> TenantEntitlement: ...
def require_quota(db, scope, metric: str, amount: int = 1) -> None: ...
def consume_quota(db, scope, metric: str, amount: int = 1) -> None: ...
```

`require_feature` reads the snapshot, checks `features_json`, and raises `PlanRequired`. `require_quota` increments `usage_counters` for the current period and raises `QuotaExceeded` when the limit is reached.

### 5.2 HTTP mapping

| Exception | Status | Body |
|---|---|---|
| `PlanRequired` | 402 | `{"code":"PLAN_REQUIRED","feature":"research.portfolio","required_plans":["TRADER","DESK","ENTERPRISE"],"message":"This feature is not in your plan."}` |
| `QuotaExceeded` | 429 | `{"code":"QUOTA_EXCEEDED","metric":"research_runs_per_month","limit":50,"used":50,"resets_at":"2027-01-01T00:00:00Z"}` |
| `Tenant read-only` | 403 | `{"code":"SUBSCRIPTION_INACTIVE","message":"Your subscription needs attention. Read access stays open."}` |

The browser shows the message from the server and the upgrade link for `PLAN_REQUIRED`. It never hides the reason.

### 5.3 Where each check goes

| Endpoint / service | Check |
|---|---|
| `POST /api/bot/run`, `RUN_CYCLE` command | `exec.paper` (always true) |
| Live order submission (worker path) | `exec.live` + `require_live_execution` (keep both: plan and safety) |
| `SET_AUTOMATION` command | `exec.auto` |
| `POST /api/mt5/profiles` | `require_profile_slot` (existing) + `profiles.multi` when count > 1 |
| Worker lease claim | `require_worker_slot` (existing) + `workers.multi` |
| `POST /api/backtest/run` | `research.backtest` + `require_quota("research_runs_per_month")` |
| `POST /api/backtest/portfolio`, `run-mt5-batch` | `research.portfolio` |
| `GET /api/ui/export/*.csv`, `/api/me/audit/export` | `data.export` |
| `/api/strategies/{id}/lifecycle` | `strategies.publish` (platform scope only) |
| `POST /api/me/privacy-requests` | always allowed (legal right, never gated) |
| Position management, stops, exits | **never gated** |

---

## 6. Membership and roles

Roles inside one tenant: `OWNER`, `ADMIN`, `TRADER`, `VIEWER`. Today the code has only the `OWNER` membership role plus the separate `PLATFORM_ADMIN` role; the table below is the target.

| Capability | OWNER | ADMIN | TRADER | VIEWER |
|---|---|---|---|---|
| Read workspaces | ✓ | ✓ | ✓ | ✓ |
| Run cycle, automation | ✓ | ✓ | ✓ | — |
| Manage positions | ✓ | ✓ | ✓ | — |
| Manage profiles | ✓ | ✓ | ✓ | — |
| Invite or remove members | ✓ | ✓ | — | — |
| Change plan, billing | ✓ | — | — | — |
| Export data | ✓ | ✓ | ✓ | — |
| Delete tenant / privacy requests | ✓ | — | — | — |

Seat rules: seats come from the plan. Inviting past the seat count returns `QUOTA_EXCEEDED` for `max_members`. Removing a member keeps the audit trail and revokes their sessions at once.

---

## 7. Billing

**Provider choice: Stripe.** The plan needs hosted Checkout, a customer portal, proration, trials, tax, and webhooks. No billing service in the tool catalog covers it, so this is a direct integration, not a managed pick from the catalog.

**Decision (M4, done):** the plan is not tied to one payment company. One interface, four adapters: Stripe, Paystack, Coinbase Commerce, and a custom signed gateway for Bybit Pay or an own checkout. A gateway opens when its own keys are set.

| Piece | Decision |
|---|---|
| Checkout | The server asks the chosen provider for a hosted page and returns the link. Plan, tenant and price are in the request; the browser never gets a key. |
| Portal | Stripe Billing Portal where the provider has one. Paystack and Coinbase send the customer to their own receipt. A custom gateway can set `CUSTOM_GATEWAY_PORTAL_URL`. |
| Webhooks | `POST /api/billing/webhook/{provider}`, signature verified over the raw body, `billing_webhook_events` inbox, idempotent by `(provider, provider_event_id)` |
| Trial | 14 days, no card, one per tenant (`subscriptions.trial_used`). The maintenance job ends it to `PAPER` + `READ_ONLY`. |
| Tax | Set at the provider. Beacon shows the plan price. |
| Dunning | A failed payment keeps the plan for `BILLING_DUNNING_GRACE_DAYS` (7), then the job sets `READ_ONLY` |
| Refunds | Manual, audited; no in-app refund button |
| Secrets | Provider keys in env only: `STRIPE_*`, `PAYSTACK_*`, `COINBASE_COMMERCE_*`, `CUSTOM_GATEWAY_*`; never in the database or the browser |

Card data never reaches Beacon. The webhook is the only writer of subscription state, except a platform-operator manual grant, which writes `source=MANUAL_GRANT` and an audit row.

---

## 8. UI provisions

These answer the "visible or unlocked" question. **Locked features stay visible.** A hidden feature cannot be wanted.

### 8.1 Locked state component

```
locked_panel(feature, required_plans)
  eyebrow: "Trader plan"
  title:   "Portfolio backtests"
  body:    "Run many symbols together with shared costs. Included from Trader."
  action:  "Compare plans" → /pricing        secondary: "See a sample" (where a sample exists)
```

Rules: the lock sits where the control would be; it never covers a number; the underlying endpoint is still refused (defence in depth).

### 8.2 New screens

| Screen | Path | Contents | Data |
|---|---|---|---|
| Plan & usage (Billing) | `/ui/billing` | current plan, status, renewal date, seats, usage meters, invoices, "Manage billing" (Stripe portal), "Change plan" | `GET /api/billing/plan`, `GET /api/billing/invoices` |
| Pricing | `/pricing` | four plan columns, feature table, annual toggle, trial note | `GET /api/plans` (public) |
| Members | `/ui/members` | current members, roles, pending invites, seat usage | `GET/POST /api/tenant/members`, `/invites` |
| Invite accept | `/invite/{token}` | sign in or sign up, then join | `POST /api/invites/accept` |
| Platform plans | `/ui/administration` (platform scope) | set a tenant plan, extend trial, manual grant, view usage | `GET/PUT /api/platform/tenants/{id}/plan` |

### 8.3 Placed in the existing shell

- **Top bar:** plan badge (`PAPER`, `TRADER`…), subscription state chip when not `ACTIVE`, and a "Days left" count during trial.
- **Command Center:** one card that names the plan and the two cheapest upgrades for the capabilities the tenant used and lost (for example live execution after a downgrade).
- **Navigation:** locked workspaces stay in the rail with a small lock icon and a tooltip naming the plan. Clicking opens the locked panel, not a 404.
- **Real-time refusal:** a `402` opens the same locked panel inline, with the server's `code` and `required_plans`.

### 8.4 Usage meters

Only where a limit exists and the number is real: research runs this month, profiles, active workers, seats, API rate. A meter with no server number is not shown.

---

## 9. Other features a product like this needs

Grouped by why they matter. Each one is a provision, not a promise.

**Access and identity**
- Email verification. Password-reset tokens already exist (`password_reset_tokens`, migration 26); what is missing is the delivery provider (Resend or Postmark), so the token never reaches the inbox yet.
- Optional TOTP second factor, recovery codes, enforced for `OWNER` on `DESK`+.
- Session list with device labels and "revoke all other sessions" (endpoint exists).
- Invites with role, expiry, single use.
- SSO later for `ENTERPRISE` only.

**Trust and legal**
- Terms, privacy policy, DPA, subprocessor list, cookie notice (only what is used).
- Data export and deletion (endpoints exist; export must include plan and invoice references).
- Retention policy per plan; state it plainly.
- Status page and incident history; use the existing `incidents` evidence.
- Security page: what is encrypted, what is logged, what is never stored.

**Product**
- Onboarding checklist: connect a profile → run a paper cycle → read one backtest → choose a plan.
- Empty states that teach the next step.
- In-app changelog.
- Notification preferences (email, push later) for incidents, alerts, plan events.
- Referral or trial extension codes (one coupon table, audited).
- API keys per tenant on `DESK`+, hashed at rest, scoped, revocable, last-used timestamp.

**Operations**
- Usage metering and rate limits per tenant and per IP.
- Plan-aware worker scheduling: a `PAPER` tenant's worker never receives a live job.
- Abuse guards: one trial per email domain pattern, signup throttles, disposable-email block.
- Revenue reporting: MRR, churn, trial conversion, from `subscriptions` + `invoices`.
- Support: in-app "contact" with tenant id and plan prefilled, no secrets.

**Deliberately out of v1**
- Team chat, mobile app store builds, marketplace for strategies, affiliate program, multi-currency beyond USD/EUR, usage-based metering on broker volume.

---

## 10. Phases

| Phase | Scope | Ends with |
|---|---|---|
| **M1 — Catalog and snapshot** | **Done.** `plans` + seed, `subscriptions`, the four `tenant_entitlements` columns, migration 27, `app/services/plans.py`, `GET /api/plans`, `GET /api/billing/plan`, `tests/test_saas_plans.py` | PAPER/TRADER/DESK/ENTERPRISE resolve from one row; migration backfills an existing tenant; upgrade and downgrade proven on SQLite |
| **M2 — Enforcement** | **Done.** `app/services/entitlements.py` (`require_feature`, `require_quota`, `consume_quota`, `require_write_allowed`), the 402/429/403 handlers, gates on research, exports, automation commands and the second profile, `tests/test_plan_gating.py` | A PAPER tenant gets 402 on portfolio backtests, CSV export and automation; a full quota gets 429 with `resets_at`; a read-only membership keeps reads; the emergency halt is never gated |
| **M3 — UI lock layer** | **Done.** Plan badge in the top bar, `partials/locked_panel.html`, locked panels on Command Center (`exec.auto`), Research Lab (`research.portfolio`, `data.export`), Positions (`data.export`) and Administration (`profiles.multi`), public `/pricing`, read-only `/ui/billing`, and a "Plan & usage" nav entry | Locked features are visible and name the plan that unlocks them; the billing page shows the same payload as `GET /api/billing/plan` |
| **M4 — Billing** | **Done.** Checkout, portal, webhook inbox, trial, dunning and the invoice mirror behind four gateways: Stripe, Paystack, Coinbase Commerce and a custom signed gateway. Module `app/services/billing.py` and `app/services/billing_gateways.py`; migration 29. | A signed webhook changes the snapshot once; a replay changes nothing; a trial or a failed payment reaches `READ_ONLY` through the maintenance job |
| **M5 — Members and seats** | **Done.** Invites, roles, seat quotas, member screen. `app/services/members.py`, `app/api/members.py`, migration 30, `/ui/members`, `/invite/{token}`, `tests/test_members.py` | A DESK tenant invites 3 people; a PAPER tenant is refused at 1 |
| **M6 — Product extras** | onboarding, notifications, API keys, status page, legal pages | Checklist and notifications live; API key works for DESK |

M1–M3 can ship before Stripe, with plans granted by a platform operator (`source=MANUAL_GRANT`).

---

## 11. Acceptance tests

| Test | Expected |
|---|---|
| PAPER tenant calls `POST /api/backtest/portfolio` | 402, `code=PLAN_REQUIRED`, no run created |
| PAPER tenant opens 2nd profile | 403, profile quota message |
| TRADER tenant submits live order | allowed only when `LIVE_TRADING_ARMED` and execution mode allow it — plan alone is never enough |
| Downgrade DESK → PAPER with an open position | entry halted, exit still executes |
| `research_runs_per_month` at limit | 429 with `resets_at`; no partial run |
| Trial expire job | snapshot `READ_ONLY`, banner in UI, commands refused, reads fine |
| Stripe webhook replayed twice | one subscription change, one audit row |
| Cross-tenant | tenant A cannot see tenant B's plan, usage, or invoices |
| Two tenants, one plan change | only the target tenant's entitlement changes |
| UI | a locked panel appears instead of a hidden control; the 402 shows the same panel inline |

---

## 12. Do not

- Do not gate exits, stops, privacy requests, or account deletion.
- Do not trust the browser to enforce a plan.
- Do not store card data, or write subscription state from a client callback.
- Do not hard-code plan names in templates; read `features_json` and the plan catalog.
- Do not build a second permission system beside `TenantScope`; plan checks are additive to tenant isolation.
- Do not show a usage meter from local counting.
- Do not let a plan change break the RLS guard: every new table needs a policy and a manifest entry in the same migration.

---

## 13. Open decisions

1. Currency: USD only at launch, or USD + EUR?
2. Does `TRADER` allow one live account or one live worker (the plan says one worker, so one live account at a time)?
3. Trial with or without a card up front? (No card raises abuse; card raises friction.)
4. Should expired tenants keep read access longer than 30 days before data deletion, and does the retention promise differ per plan?
