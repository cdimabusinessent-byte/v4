# Beacon V4 — Mobile Redesign and Desktop Parity Plan

**Status:** Active — phase implementation started 2026-12-29.
**Branch:** production-readiness
**Stack (unchanged):** FastAPI, Jinja, plain JavaScript, SQLAlchemy, Alembic, PWA.
**Related:** `PWA_APP_INTERFACE_PLAN.md`, `UI_UX_AUDIT.md`, `UI_UX_REDESIGN_REPORT.md`, `CREDIT_MEMBERSHIP_PLAN.md`, `REFERRAL_REWARDS_PLAN.md`.

## 1. Goal

Make Beacon a purpose-built mobile trading companion while keeping one shared
server-rendered codebase. Mobile shows the same trading controls as desktop.
Capital-impacting actions are not hidden on phones. They use the same server
authorization, typed confirmation, and audit reason as desktop. A small screen
is not a reason to remove a control; it is a reason to make the control safe.

Mobile tabs (five): **Home, Markets, Signals, Positions, More**.

## 2. Rules

- One backend API. No mobile-only API and no optimistic trading updates.
- Server owns status, evidence, and freshness. The browser only renders.
- Safety paths (emergency halt, safety banner) stay free and reachable.
- Typed confirmation and audit reason for every capital-impacting action, on
  every device.
- PWA only. No store wrappers in this plan.
- Cross-pair Signals needs a new backend signal-list endpoint/aggregation.
  The current backend builds a single-pair snapshot only.

## 3. Screenshot-assessed areas and feasibility

| Area from screenshots | Feasible now | Work needed |
|---|---|---|
| AI chat / Beacon AI | Yes | Companion mobile layout (drawers, compact input, full-width transcript). Reuse existing `/ui/companion`. |
| Account overview | Yes | Home redesign with account, equity, PnL, exposure, freshness. |
| Positions | Yes | Positions tabs (Open / Orders / Closed) with card rows and management actions on mobile. |
| Markets | Yes | Market cards, watchlist swipe, regime and session chips. |
| Charts | Yes | Landscape-friendly chart height, timeframe selector, symbol search. |
| Indicators | Yes | Indicator chips and toggles in chart toolbar; server-computed values only. |
| Sentiment / regime | Yes | Sentiment and regime badges on signal and market cards. |
| Overlays | Yes | Drawing/overlay toggles as bottom-sheet controls. |
| Cross-pair Signals | Partial | Needs new backend signal-list endpoint/aggregation. |

## 4. New work not in screenshots (same design)

The referral, credit, and billing work must use the same mobile design:

- Billing page: plan cards scroll horizontally on phones; credit meters and
  used-this-month display as stacked cards.
- Referral panel: code, share link, attribution summary, bonus status.
- Credit badge: lowest bucket value, tap to billing.
- Top-up: Paper one-pack-per-month cap shown as a disabled CTA with reason.
- Monthly grants and referral bonus: idempotent, no client-side state.

## 5. Phases

### Phase 0 — Remove desktop gating (started)

- Remove the phone-only disable/inert logic for `.desktop-restricted`.
- Remove the "Available on a desktop browser" note from templates.
- Update the status sheet note to state that capital-impacting actions require
  confirmation on every device.
- Keep typed confirmation and audit reason.

### Phase 1 — Tab and navigation

- Rename the Trade tab to Signals.
- Reorganize the More sheet into groups: Monitor, Operate, Workspace, Device.
- Add billing and members to More on phones.

### Phase 2 — Home redesign

- Account strip, safety banner, emergency halt, recent activity, attention
  items, data freshness.

### Phase 3 — Positions

- Tabs: Open, Orders, Closed. Card rows. Management actions available on
  mobile with typed confirmation.

### Phase 4 — Companion mobile layout

- Drawers for context, full-width transcript, compact composer, usage panel.

### Phase 5 — Charts and indicators

- Landscape height, timeframe chips, indicator toggles, overlay sheet.

### Phase 6 — Cross-pair Signals backend + screen

- New endpoint: `/api/signals/opportunities` (or similar) aggregating
  cross-pair signal snapshots.
- Screen with opportunity cards, evidence, freshness.

### Phase 7 — Billing and credits mobile parity

- Plan cards horizontal scroll, credit meters, referral panel, top-up cap.

### Phase 8 — Verification

- Real HTTPS device checks: install, push, Lighthouse, accessibility.

## 6. Safety

- Emergency halt activation stays available on every device.
- Capital-impacting actions require typed confirmation and audit reason on
  every device.
- No optimistic updates for trading.
- No background sync for mutations.

## 7. Acceptance

- Five tabs: Home, Markets, Signals, Positions, More.
- Capital-impacting controls are usable on mobile with confirmation.
- Billing/referral/credit UI matches the mobile design.
- Cross-pair Signals works after the backend endpoint ships.
- Full test suite green (with updated expectations for removed gating).
