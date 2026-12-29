# UI Simplification Plan

**Status: OBSOLETE PLAN (reconciled 2026-12-29).** Superseded by the implemented
`UI_UX_DESIGN_PLAN.md` and `TRADING_APP_LAYOUT_PLAN.md` work (shared shell,
tabs, dock, mobile shell, charts, command palette). The routes and pages have
changed since this note: the app has more workspaces than the four named here
(Market Intelligence, Signal Dashboard, Accounts/Billing, Members, AI Companion,
Paper Ledger, etc.). Keep this only as a historical design note.

## Goal
Make the app feel like a premium app. Show only what matters on the first screen. Move the rest into clear groups. Remove duplicate buttons and scattered sections.

## Rules
- Do not add new pages unless needed.
- Keep one main hub page (Command Center).
- Group secondary features behind a small nav row or tabs.
- Show only the active section. Hide the rest.
- Keep tests passing. Do not change routes that tests check.

## Phase 1: Today view on Command Center (done)
- Keep the hero with status, signal, and positions.
- Keep one Run button and one Emergency Halt button.
- Remove the duplicate bottom panels from the first screen.
- Add a simple nav row to Profiles, Strategies, Research, Positions.

## Phase 2: Grouped pages (no new hub page)
- Keep existing pages: Administration, Strategies, Research Lab, Positions.
- Add a consistent top nav row on every page.
- Remove repeated section headers and extra buttons.

## Phase 3: Reduce buttons
- One Save button per form.
- Move Test/Activate/Delete into a row inside the profile table.
- Hide advanced metrics behind a "Show details" toggle.

## Phase 4: Mobile
- Stack cards in one column.
- Collapse the nav row into a menu.
- Keep the signal card and Run button visible first.

## Phase 5: Check
- Run tests/test_app.py.
- Open the app and confirm the first screen is calm and clear.
- Confirm no broken links.

## What not to do
- Do not create separate Today or Manage pages.
- Do not duplicate data on two pages.
- Do not add new API endpoints for layout only.
