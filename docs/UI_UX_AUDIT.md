# Beacon v4 — UI/UX Audit (whole project)

> **HISTORICAL AUDIT (reconciled 2026-12-29).** The ratings and defect list are from 2026-12-23. Some defects were fixed since then (theme toggle, command palette, charts, newer pages, mobile shell updates), and the open improvement plan still names the remaining work. Re-check any defect in the current templates before acting on it; this is not a live defect register.

**Date:** 2026-12-23
**Branch:** production-readiness
**Scope:** Templates, CSS, JS, pages, navigation, accessibility, and chart areas.

This audit builds on `UI_UX_REDESIGN_REPORT.md`. It lists concrete issues found
in the current code and a prioritized replacement/improvement plan.

## Ratings (current)

| Area | Score | Note |
|---|---|---|
| Visual system / tokens | 7.5 | Strong token layer, dark + light themes |
| Navigation / shell | 7 | Rail, topbar, mobile tabbar, command palette |
| Charts | 5 | Working candlestick + volume, selector + search |
| Data tables | 6.5 | Responsive cards, sticky columns, filters |
| Accessibility | 6 | Good roles/labels, but duplicate IDs and encoding issues |
| Performance feel | 4 | 30s polling, text loaders, no live stream |
| Consistency | 5.5 | Some inline styles, mojibake, hardcoded colors |
| Mobile | 7 | Tabbar + more sheet, tall card tables |

## Concrete defects found (fix first)

1. **Text encoding (mojibake) in templates.** UTF-8 characters were saved as
   Latin-1, so the UI shows `Â·`, `â€”`, `â€¦`, `Ã—` instead of `·`, `—`, `…`, `×`.
   Affected: `base.html`, `login.html`, `command_center.html`,
   `market_intelligence.html`, `positions_execution.html`,
   `portfolio_risk.html`, `signal_dashboard.html`.
   Fix: normalize files to UTF-8 and replace the bad sequences. Ensure
   responses carry `charset=utf-8` (FastAPI HTMLResponse default is UTF-8, so
   the files themselves are the problem).

2. **Duplicate `id="run-result"` in `command_center.html`.** It appears in the
   hero (line 14) and in the Scheduler panel (line 63). `data-result="#run-result"`
   buttons always write to the first one, so the Scheduler result stays empty.
   Fix: give the Scheduler panel its own id (e.g. `scheduler-result`) or remove
   the duplicate.

3. **`<meta name="color-scheme" content="dark">` is fixed** in `base.html`,
   `login.html`, `register.html`, `marketing/base.html`. In light theme the
   browser chrome, scrollbars, and native controls still render dark.
   Fix: `content="dark light"` and/or update it from `theme-toggle.js`.

4. **Leftover hook on `<body>`:** `data-compat-refresh="void refreshStatus();"`.
   It is an inline-code-style hook. Remove it or replace with a real event.

5. **Inline styles in templates** (e.g. `style="max-width:180px;"`,
   status-orb inline styles, chart heights). Move them to component classes so
   the theme tokens can control them.

## Replacement opportunities

| Area | Current | Replace with |
|---|---|---|
| Pair search | Native `<select>` + hidden options + `showPicker()` | Accessible combobox (input + filtered listbox) that works in all browsers |
| Live updates | 30s polling | SSE/WebSocket tick stream with subtle price flash |
| Loaders | "Loading…" text | Skeleton loaders for tables, cards, and chart |
| Metrics | 8-box grids | KPI cards with sparklines + trend delta |
| Risk limits | Grid of numbers | Risk gauges with limit bars |
| Correlation | Evidence badge | Heatmap |
| Positions/Orders/Signals | Stacked panels | Tabs with count badges (already on Positions & Execution) |
| Repeated panels | Open positions / recent orders on several pages | One shared widget + links |
| Order entry | Full page | Slide-over ticket |
| Command Center | Panel stack | 12-column widget grid (drag + saved layout) |

## Improvement plan (priority)

1. **P0 — correctness:** fix mojibake, duplicate id, color-scheme meta, leftover body hook.
2. **P0 — chart polish:** replace native-search select with a combobox; keep
   URL persistence; add loading/empty/error states in the chart panel.
3. **P1 — consistency:** remove inline styles; add missing token usage
   (hardcoded colors in CSS that ignore light theme).
4. **P1 — live feel:** ticker strip and SSE candle updates; flash on change.
5. **P1 — loaders:** skeletons for table and chart async loads.
6. **P2 — workflow:** tabs on more pages; command palette actions for symbols;
   alert builder; slide-over order ticket.
7. **P2 — personalization:** save widget layout; recent pairs; pinned symbols.
8. **P2 — mobile:** swipe watchlist, bottom sheet for details, sticky action bar.

## Do not

- Do not compute risk, PnL, or positions in the browser.
- Do not cache projections in localStorage.
- Do not show stale numbers without a stale marker.
- Do not merge submit, fill, and reconciliation into one "success" state.
- Do not move auth or tenant scoping into the browser.
