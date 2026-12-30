# Beacon V4 — Mobile Redesign and Desktop Parity Plan

**Status:** Phases 0–4, 6 and 7 implemented in code; Phase 5 partly implemented (responsive chart height, timeframe chips, server-computed RSI chip and FVG zones, and an overlay bottom sheet with FVG and Volume toggles; full-screen chart mode and more indicators remain open); Phase 8 is the open manual device checklist. Reconciled 2026-12-30 against `production-readiness` @ `a374e29`.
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
- Cross-pair Signals uses the built backend endpoints `/api/signals/opportunities` and `/api/signal-dashboard/opportunities`. It reads the tenant's execution pairs and returns `upgrade_required: true` for pairs outside the plan.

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
| Cross-pair Signals | Yes | Built with `/api/signals/opportunities`, execution-pair gating, upgrade-to-view and 3-at-a-time pagination. |

## 4. New work not in screenshots (same design)

The referral, credit, and billing work must use the same mobile design:

- Billing page: plan cards scroll horizontally on phones; credit meters and
  used-this-month display as stacked cards.
- Referral panel: code, share link, attribution summary, bonus status.
- Credit badge: lowest bucket value, tap to billing.
- Top-up: Paper one-pack-per-month cap shown as a disabled CTA with reason.
- Monthly grants and referral bonus: idempotent, no client-side state.

## 5. Phases

### Phase 0 — Remove desktop gating (done, `a2017d4`)

- Removed the phone-only disable/inert logic for `.desktop-restricted` from `mobile-ux.js`.
- The "Available on a desktop browser" note is gone from templates; `.desktop-restricted` is dimmed on phones, not hidden.
- The status sheet note says: "Capital-impacting actions require confirmation on every device."
- Typed confirmation and audit reason apply on every device.

### Phase 1 — Tab and navigation (done, `a2017d4`)

- Mobile tab renamed to Signals (`base.html`); bottom tabs are Home, Markets, Signals, Positions, More.
- More sheet keeps grouped workspaces and adds billing and members.

### Phase 2 — Home redesign (done, `7075ccb`)

- Account strip added to Command Center (`home-account-strip`); safety banner, halt, activity, attention items and freshness remain.

### Phase 3 — Positions (done, `4094776`)

- Open, Orders and Closed tabs added to Positions & Execution with mobile labels. Management actions stay available on mobile with typed confirmation.

### Phase 4 — Companion mobile layout (done, `7075ccb`, `bd5f9fa`)

- `companion.html` has a mobile bar with Conversations and Context drawer buttons; `pages.css` turns both sidebars into slide-in drawers under 1023 px and gives the transcript and input phone-width styles under 767 px.

### Phase 5 — Charts and indicators (partly done in code, `e85ea7f` plus 2026-12-30 controls)

- Built: mobile chart heights and chart-first ordering in `pages.css`; timeframe chips/selector in Signal Dashboard and Market Intelligence.
- Built: FVG overlay uses server-computed zones from `app/services/indicators.py`; chart theme draws them. The Signal Dashboard already had an FVG overlay button.
- Built (2026-12-30): `chart_indicators()` computes RSI 14 on the server; `/api/market/candles` returns `indicators.rsi`; Signal Dashboard and Market Intelligence show an RSI chip (`RSI 14: value`).
- Built (2026-12-30): an "Indicators & overlays" bottom sheet on both chart pages holds FVG and Volume toggles. Choices persist in `localStorage` and sync with toolbar controls. Volume bars can be hidden; FVG stays server-computed.
- Still open: full-screen chart mode, more server indicators, and the Phase 8 manual device/accessibility checks.

### Phase 6 — Cross-pair Signals backend + screen (done, `11e4282`, `0904f46`, `e7323ea`, `559fa15`, `a374e29`)

- Endpoints: `/api/signals/opportunities` and `/api/signal-dashboard/opportunities` (one snapshot per available pair).
- Execution-pair gating with upgrade-to-view for pairs outside the tenant's selected pairs.
- Lazy loading and pagination of 3 cards at a time; refresh and status messages in the Signals screen.

### Phase 7 — Billing and credits mobile parity (done, `2b95f20`)

- Billing page uses stacked credit bucket cards, top-up pack chooser with disabled reason for the Paper one-pack cap, referral panel and horizontal plan cards.

### Phase 8 — Verification (open)

- Real HTTPS device checks: install, push, Lighthouse, accessibility. See `docs/PHASE_8_DEVICE_CHECKLIST.md`. No real-device results are recorded yet.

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
- Cross-pair Signals works with execution-pair gating, upgrade-to-view and pagination (in code; real-device check open).
- Full test suite green with updated expectations for removed gating (run results are recorded in the changelog/PR for each change; Phase 8 manual checks remain open).
