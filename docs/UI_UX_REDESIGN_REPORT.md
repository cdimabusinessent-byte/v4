# Beacon v4 — UI/UX Redesign Report

> **HISTORICAL REPORT (reconciled 2026-12-29).** This 2026-12-23 rating and gap list is superseded in part by later code: charts (candlestick + volume), light theme, command palette, tabs, watchlist, mobile app shell, and AI companion/Market Intelligence pages exist now. See `docs/UI_UX_AUDIT.md` for the later audit. Keep this as a historical record; do not treat its "no charts" or "dark only" statements as current.

**Date:** 2026-12-23
**Branch:** production-readiness
**Scope:** Analysis of the Beacon v4 web app UI/UX, rating vs. modern trading apps, and a redesign plan.

## Rating: 5.5 / 10

Fair for a functional trading tool. Weak for a modern trading product. The
engineering layer is solid (tokens, responsive tables, accessibility, empty
states, trust badges). The information-design layer is the gap: it reads like
an admin console, not a trading terminal.

### Breakdown

| Area | Score |
|---|---|
| Visual polish / consistency | 7 |
| Information hierarchy | 4 |
| Data visualization (charts) | 1 |
| Trading workflow fit | 5 |
| Responsiveness / mobile | 7 |
| Accessibility | 7 |
| Performance feel / real-time | 3 |
| Personalization | 2 |
| Overall | 5.5 |

## What works

- Dark theme with a consistent token system (blue accent, semantic green/amber/red).
- Responsive: rail collapses to a tabbar, tables become cards on phones.
- Sticky headers and first column; inline scroll caps (4 rows).
- Empty states include a reason and a next step.
- Trust layer: freshness chips and evidence badges (no greenwashing).
- Safety banners for live execution; plan gating; system health dialog.
- PWA and offline handling.

## What hurts

1. No charts anywhere. Modern trading apps are chart-first. Beacon has zero price charts, equity curves, sparklines, or heatmaps.
2. Panel stacking. Each page is a vertical pile of panels with equal weight. No focal point.
3. Repeated panels. Open positions, recent orders, and recent commands appear on multiple pages.
4. Tables do everything. Even KPIs and risk limits are tables or 8-box grids.
5. No progressive disclosure. Everything is always open. No tabs, no collapsible sections.
6. No live feel. No price ticker, no streaming flash, no real-time chart.
7. Weak hierarchy. All h2 titles are the same size. The hero repeats on every page.
8. No personalization. Fixed layout, no widget rearrangement, no command palette.
9. No theme toggle. Dark only.
10. Mobile tables become very tall cards.

## Redesign plan (professional / current standard)

### Information architecture

- One primary chart per key page: candlestick + volume on Market Intelligence and Signal Dashboard; equity curve + drawdown on Portfolio & Risk.
- Command Center becomes a widget grid (12 columns): market overview chart, positions widget, risk gauge, alerts feed, recent activity, watchlist. Drag to rearrange, saved per user.
- Tabs inside pages: "Positions / Orders / Signals" instead of three stacked tables.
- Collapsible "Advanced" sections for raw tables and audit data.

### Visual system

- Keep the dark theme. Add a light theme toggle.
- One accent (blue) plus semantic colors only for status. Reserve gradients for the single hero chart card.
- Stronger type scale: display 32, title 20, body 14, caption 11. Tabular nums already good.
- Sparklines inside metric cards and watchlist rows.
- Heatmap for the correlation matrix instead of a text badge.

### Trading-specific patterns

- Watchlist with price, change %, and a 1-day sparkline; star to favorite (server-side persistence already done).
- Live price ticker strip at top of app, subtle flash on update.
- Order ticket as a slide-over panel, not a full page.
- Chart with drawing tools, indicators, timeframe selector, and symbol search (command palette).
- Position card with P&L, entry/stop/target drawn on the chart.
- Alert builder with price levels and push notifications.

### Interaction

- Command palette (Cmd/Ctrl+K) for navigation, symbols, and actions.
- Keyboard shortcuts for buy/sell/cancel.
- Hover tooltips on chart data points.
- Skeleton loaders instead of "Loading..." text.
- Optimistic updates with rollback on failure (commands stay server-truth).

### Mobile

- Bottom sheet for order entry and details.
- Swipeable watchlist cards.
- Horizontal scroll for the metric strip.

## Delivery order (planned)

1. Add a chart library (Lightweight Charts) and put one chart on Market Intelligence + Signal Dashboard. (started)
2. Add sparklines to metric cards and the watchlist.
3. Replace Command Center panel stack with a widget grid.
4. Add tabs on Positions & Execution (Positions / Orders / Signals).
5. Add light theme toggle and command palette.

## Do not

- Do not add client-side risk, PnL, or position calculation.
- Do not cache projections in localStorage.
- Do not show a stale number without the stale marker.
- Do not merge submission, fill, and reconciliation into one "success" state.
- Do not move authorization or tenant scoping into the browser.
