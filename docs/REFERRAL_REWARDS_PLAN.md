# Referral rewards plan

Status: **mostly implemented (reconciled against code on 2026-12-30,
`production-readiness`).** The referral code, signup attribution,
paid-webhook confirmation, 100-credit bonus, summary/list/terms APIs,
billing-page progress ring, terms panel, copy/share actions, and the 10%
renewal reward are built. Migration `20261230_000070_referral_rewards` adds
`referral_rewards` with forced RLS and an RLS manifest entry. At 10 confirmed
referrals the referrer earns one reward (`earned`); a paid plan checkout gets
the 10% discount from the server; a paid plan invoice marks it `applied`
once; it expires after 365 days. The automatic 30-day refund-window job,
chargeback rejection after confirmation, reward audit events, payment/device
self-referral checks and bucket choice are still plan only.

## 0. Current code state (2026-12-30)

Built:

- `app/services/referrals.py`: create one active code per tenant, attribute a
  new signup by code, block self-referral, confirm a pending referral after a
  paid plan webhook, reject a pending referral, and summarise counts.
- Signup: `app/services/auth.py` and `app/schemas.py` accept `referral_code`;
  `app/static/js/register.js` passes the `ref` query value.
- Billing hook: `app/services/billing.py` calls `confirm_paid_referral` after
  a paid invoice event. The referrer receives 100 bonus credits through
  `grant_referral_bonus` (default `general`, split 40/30/20/10 across trading,
  companion, learning and research). Grants are idempotent by invoice id.
- Referral reward (built): migration `20261230_000070_referral_rewards` creates
  the `referral_rewards` table with forced RLS, and it is in
  `app/services/rls_manifest.py`. At 10 confirmed referrals the referrer earns
  one 10% reward (`earned`); `app/services/billing.py` applies it to the next
  paid plan checkout (server-computed amount, never from the browser);
  `mark_reward_applied` marks it `applied` on a paid invoice (idempotent by
  invoice id); rewards expire after 365 days (`_expire_rewards`).
  `earned_reward`, `mark_reward_applied` and `reward_discount_cents` are the
  public helpers; `tests/test_referral_flow.py` covers earn/apply/expire and
  idempotency.
- Data: migration `20261229_000065_referral_attributions` creates
  `referral_codes` and `referral_attributions`. Migration
  `20261230_000067_referral_rls` adds forced RLS policies for both referral
  tables. Migration `20261230_000068_billing_webhook_rls` adds the billing
  lookup and unmatched inbox policies used by the paid webhook path.
- API: `GET /api/billing/referral-code` and alias `GET /api/referrals/code`.
  Read-only `GET /api/referrals/summary`, `GET /api/referrals` (masked label,
  no email) and `GET /api/referrals/terms` return server-computed progress
  (`target` 10, `left`, `progress_percent`), reward status (`planned`,
  `earned` or `applied`), and the current terms version `2026-12-30`.
- UI: Billing page "Referrals" panel shows the code, `/register?ref=<code>`
  link, pending/confirmed/total counts, accessible `X / 10` progress ring,
  remaining count, the 100-credit bonus message, the reward status, and a
  collapsible terms block.
- Tests: credit bonus/idempotency in `tests/test_credits.py`; end-to-end flow
  and reward earn/apply/expire in `tests/test_referral_flow.py`; referral
  progress/list/terms APIs and ring UI in `tests/test_referral_api.py`;
  PostgreSQL RLS webhook and referral flow in
  `tests/test_postgres_billing_webhook.py`, including signup with a referral
  code through `MobileAuthService.register_user`; referral table RLS in
  `tests/test_postgres_rls.py`.

Still plan only: the 30-day refund-window job, chargeback rejection after
confirmation, self-referral checks by payment/device, reward audit events,
and bucket choice for referral bonus credits. Sections 1–10 below describe
that remaining work. The code does not include the credit expiry or bucket
choice described in `CREDIT_MEMBERSHIP_PLAN.md`.

## 1. Goal

A member invites other people. When 10 invited members become confirmed paid
customers, the referrer earns a 10% discount on the next renewal of their own
membership plan. The page shows a progress ring. A member with 3 confirmed
referrals sees `3 / 10` and `7 left`. The discount is applied by the system on
the next renewal. The user does not need a code at checkout.

## 2. Rules

- One reward step is 10 confirmed paid referrals.
- The reward is 10% off the membership plan price. This is the maximum reward.
- A reward applies to one renewal. It does not stack with another referral
  reward or a manual discount.
- The discount is applied before tax and before the payment is charged. It
  never makes the price negative.
- A referral is **confirmed** only when the invited account:
  - signed up with a valid referral code;
  - has a paid membership plan (not a free plan or a trial only);
  - paid its first invoice in full;
  - is still active after the refund window (default 30 days);
  - is not the same person, email, payment method or device as the referrer.
- A refund, chargeback or fraud finding moves the referral to `rejected`. If
  the reward was already used, the system records a debt on the next invoice
  only if the plan terms allow it. Otherwise the reward is removed before use.
- A member cannot refer themselves. A referred account can be attributed once.
- The reward has no cash value. It cannot be sold or transferred.
- The program is opt-in for marketing messages. It does not send a message by
  default.
- The program does not promise income, profit or a free plan.
- The referral page and terms must show the full rule, the refund window and
  the reward expiry.

## 3. Data model

### `referral_codes`

- `id`, `tenant_id`, `user_id`, `code` (unique, short, not a guessable email),
  `status` (`active`, `disabled`), `created_at`, `updated_at`.
- One active code per user. The code is created on first use.

### `referral_attributions`

- `id`, `referrer_tenant_id`, `referrer_user_id`, `referred_tenant_id`,
  `referred_user_id`, `code`, `status` (`pending`, `confirmed`, `rejected`),
  `first_invoice_id`, `signed_up_at`, `confirmed_at`, `rejected_reason`,
  `created_at`, `updated_at`.
- Unique key: `referred_tenant_id`, `referred_user_id`. One account is
  attributed once.
- Unique key on `first_invoice_id` so one invoice cannot confirm two referrals.

### `referral_rewards`

- `id`, `tenant_id`, `user_id`, `percent` (1 to 10), `status`
  (`earned`, `applied`, `expired`, `revoked`), `earned_at`, `applied_at`,
  `expires_at`, `applied_invoice_id`, `created_at`, `updated_at`.
- A reward is `earned` when the confirmed count reaches a multiple of 10 and
  the user has no unused reward. With a 10% cap, the first 10 referrals earn the
  one reward.
- The default expiry is 365 days after `earned_at`.
- Unique key on `applied_invoice_id` so one invoice takes one reward.

Progress is computed from `referral_attributions` with `status = 'confirmed'`.
Do not store a mutable counter that can drift. The ring uses:

```
confirmed = count(confirmed attributions)
target = 10
left = max(0, target - confirmed)
percent = min(100, round(confirmed / target * 100))
```

If the program later allows more than one reward step, use
`confirmed % 10` for the next ring and cap the total discount at 10%.

## 4. Confirmation flow

1. The referrer shares a link with their code.
2. A new user signs up. The code is stored in `referral_attributions` with
   status `pending`. The API validates the code, blocks self-referral and
   stores the link to the new account. The client cannot set the referrer id.
3. Billing sends a paid-invoice event. A worker checks:
   - the invoice belongs to a pending referred account;
   - the plan is paid and active;
   - the refund window has passed;
   - the payment is not reversed.
4. The worker sets the attribution to `confirmed` and `confirmed_at`.
5. In the same transaction, the worker counts confirmed referrals. When the
   count reaches 10 and no unused reward exists, it creates one `earned` reward
   with `percent = 10`.
6. The user sees the reward on the referral page and in the next renewal
   summary.

All steps are idempotent. A repeated webhook does not create a second
attribution or reward. Use the invoice id as the idempotency key.

## 5. Renewal application

1. Before a renewal invoice is created, the billing service asks the referral
   service for one usable reward for the tenant.
2. The reward must be `earned`, not expired, and not already applied.
3. The invoice line shows `Referral reward -10%`. The discount is capped at
   10% of the plan price and applied before tax.
4. On successful payment, the reward becomes `applied` with
   `applied_invoice_id`.
5. If the payment fails, the reward stays `earned` and is offered on the next
   renewal attempt.
6. If the user changes plan, the discount applies to the new plan price, still
   capped at 10%.
7. If the gateway cannot accept a negative line, store the reward as a credit
   on the subscription and apply it to the next invoice. Do not bypass the
   gateway with an unrecorded price change.

The billing path must use a row lock on the reward row and a transaction. A
retry must not apply the same reward twice.

## 6. API and page

Read-only endpoints, behind the existing auth and plan gates:

- `GET /api/referrals/summary` - code, link, confirmed count, target, left,
  progress percent, reward status, reward percent, expiry, next renewal date.
- `GET /api/referrals` - list of attributions with status and dates. Do not
  show the referred person's email or private data. Show a short masked label.
- `GET /api/referrals/terms` - current terms version and text.

No public endpoint accepts a referrer id, reward percent or confirmed count.
The server computes all values.

Page section in the membership or account area:

- Progress ring with `confirmed / 10` in the centre.
- Text: `7 more confirmed referrals to earn 10% off your next renewal`.
- Reward card: `10% off` with status (`earned`, `applied`, `expired`).
- Copy-link button and a short share message.
- Small print: paid referrals only, refund window, expiry, one reward per
  renewal, no cash value, terms link.
- When the ring is full: `Reward earned. It will apply to your next renewal.`

The ring is a simple SVG or CSS circle. It must show a text value for screen
readers, not colour alone.

## 7. Security and fairness

- Block self-referral by user id, email, payment fingerprint and device signal.
- Rate-limit code lookup and signup attempts.
- Do not confirm a referral from a free plan, a trial, a failed payment or a
  refunded payment.
- Do not let a user edit attribution rows. Only the billing worker can confirm
  or reject.
- Keep an audit event for each confirmation, rejection, reward earned and
  reward applied.
- RLS on all three tables. Every query filters by tenant and user.
- Delete rows when the user or tenant is removed, through the privacy delete
  path.
- The program must follow local marketing and discount rules. Legal review is
  required before launch.

## 8. Tests

- Progress: 3 confirmed shows `7 left` and 30%. 10 confirmed shows 0 left and
  one 10% reward. A second reward is not created.
- Confirmation: pending stays pending before payment, after the refund window
  becomes confirmed, refund or chargeback rejects it.
- Idempotency: repeated paid-invoice events do not duplicate rows or rewards.
- Renewal: the reward reduces the invoice by 10%, applies once, and stays
  earned after a failed payment.
- Isolation: another tenant cannot read or change a code, attribution or
  reward.
- Delete: user or tenant delete removes all referral rows.
- UI: progress ring shows the count, text and reward state; the page works
  without JavaScript for the summary.
- Migration: upgrade and downgrade on SQLite; PostgreSQL RLS test in the
  PostgreSQL suite.

## 9. Build order

1. Tables, models, RLS and migration.
2. Referral service: code creation, attribution, confirmation worker.
3. Reward service: earn, expiry, lookup and apply.
4. Billing hook: apply reward to the next renewal invoice.
5. API and page progress ring.
6. Terms, audit events and delete path.
7. Tests and a small pilot with a manual review of the first rewards.

## 10. Out of scope

- Cash payouts, crypto rewards, multi-level referrals or network marketing.
- A public leaderboard.
- Rewards for free-plan signups.
- Automatic marketing messages without opt-in.
- Changing plan prices or bypassing the payment gateway.
