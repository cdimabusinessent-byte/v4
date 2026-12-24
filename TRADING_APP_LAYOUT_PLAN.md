# Trading App Layout Plan — Memory File

Status: Phase 0 and Phase 1 are done. Phase 2 (chart workspace) is next.
Owner: coding agent.

This report is the exact plan produced after reviewing the running app with browser screenshots at desktop (1440 px) and mobile (390 px). Follow it without regressing existing auth, CSRF, API, tests, or safety behavior.

> Note: the server on port 8000 was stale, so `/ui/paper-ledger` returned 404 during review. That page was reviewed from its template and CSS instead.

## Screenshots reviewed

![Desktop Command Center](scratchpad/ui-desktop-command-center.png)

![Desktop Strategies](scratchpad/ui-desktop-strategies.png)

![Mobile Command Center](scratchpad/ui-mobile-command-center.png)

![Mobile Positions](scratchpad/ui-mobile-positions.png)

## Competitor reference

Use the current patterns from: TradingView, MetaTrader 5, Bloomberg-style terminals, Binance/Bybit, and Robinhood/Webull.

## What the current app does well

- Clear dark theme with tokens, badges, panels, and tables.
- The left rail groups pages well.
- Mobile already has a 5-tab bottom bar, screen tabs, swipe cards, and a bottom-sheet dialog.
- Safety banners and status badges are good trust signals.

## What is missing versus top trading apps

1. **No chart-first workspace.** Competitors put the chart in the center. Here Market Intelligence and Signal Dashboard show a chart low on the page, under a large hero.
2. **No persistent watchlist.** Traders expect a market list with price, change, and sparkline always visible.
3. **No order ticket beside the chart.** Binance, TradingView, and MT5 keep buy/sell, size, stop, and target in a fixed right panel.
4. **No bottom dock.** MT5 and TradingView keep Positions, Orders, History, and Alerts in a tabbed dock at the bottom.
5. **Large hero cards waste space.** The big "Command Center" hero and status card push real data down. Competitors use a compact account strip.
6. **Desktop feels like a SaaS dashboard, not a trading terminal.** Panels stack in one column; there is no multi-panel density or resizable split.
7. **Mobile top bar is crowded.** Status chips, role, theme, and account wrap over 2–3 rows. The safety banner takes a large block. Competitors use one compact header and move status into a sheet.
8. **Paper Ledger is not in the navigation.** It exists as a page but has no menu entry.
9. **No trade ticket on mobile.** Robinhood/Webull use a sticky Buy/Sell bar and a bottom-sheet order form.

## Target layout

### Desktop: a trading workstation

```
┌──────┬───────────────────────────────────────────────┬──────────────┐
│ Icon │ Top strip: symbol search · account equity/PnL │ Order ticket │
│ rail │           · mode badge · alerts              │  Buy / Sell  │
│      ├───────────────────────────────────────────────┤  size, SL/TP │
│      │ Watchlist │ Chart (main)          │ Book     │  risk preview│
│      │           │                       │          │              │
│      ├───────────────────────────────────────────────┴──────────────┤
│      │ Dock: Positions | Orders | History | Alerts | Logs           │
└──────┴──────────────────────────────────────────────────────────────┘
```

- Replace the wide left rail with a narrow icon rail (64 px) plus an optional secondary panel for watchlist or navigation labels.
- Add a compact top strip with symbol search, account equity, day PnL, mode, and alert count.
- Add a right-side order ticket (collapsible).
- Add a bottom dock with tabs for Positions, Orders, History, Alerts, and Logs.
- Keep the current pages as workspaces inside this shell.

### Mobile: chart-first app

```
┌───────────────────────────┐
│ Symbol   1.0850  +0.4%  ⋯ │  compact header
├───────────────────────────┤
│  15m  1h  4h  1D          │  timeframe pills
│                           │
│        CHART              │
│                           │
├───────────────────────────┤
│ Positions | Orders | News │  swipe tabs
├───────────────────────────┤
│  [ Sell ]   [ Buy ]       │  sticky action bar
└───────────────────────────┘
│ Home Markets Trade Positions More │
```

- Top bar: brand, active symbol and price, alert icon, account sheet. Move mode/status chips into a "Status" sheet.
- Safety banner: one slim line with an expand control, not a full block.
- Chart fills most of the first screen.
- Order ticket opens as a bottom sheet with a large Buy/Sell segmented control.
- Keep the 5-tab bottom bar. Rename tabs to Home, Markets, Trade, Positions, More.
- Keep swipe watchlist cards, but make them the Markets home.

## Page-by-page changes

| Page | Change |
|---|---|
| Command Center | Compact account strip (equity, day PnL, open risk), then watchlist + chart + positions + orders. Remove the large hero. |
| Market Intelligence | Chart-first. Timeframe toolbar, right order ticket, bottom dock. Move macro bias into a tab. |
| Signal Dashboard | Same chart workspace. Put signal summary and FVG panel in a right column, not stacked full-width. |
| Strategies | Keep the table. Add filters, sort, and a side drawer for detail. |
| Positions & Execution | Full-width blotter with inline actions and a confirmation sheet. |
| Portfolio & Risk | Risk gauges at top, exposure bars, correlation matrix, and VaR/ES evidence. |
| Research Lab | Two-column: backtest form left, equity curve and trade list right. |
| Operations | Incident timeline with filters and search; keep the status cards small. |
| Administration | Tabbed settings: Profiles, Pairs, Risk, Integrations. |
| Paper Ledger | Add to navigation under Trade management. Show account cards, equity curve, and ledger table. |
| Billing / Members / Account | Keep the current clean card layout. |

## Implementation phases

**Phase 0 — Foundations**
- Add density and spacing tokens (compact/comfortable), a 4-px grid, and chart colors.
- Add layout primitives: `app-shell--terminal`, `workspace`, `panel--dock`, `order-ticket`, `watchlist`.
- Files: `tokens.css`, `base.css`, `components.css`.

**Phase 1 — Desktop shell**
- Narrow icon rail + secondary panel.
- Top strip with symbol search and account metrics.
- Bottom dock with tab switching.
- Files: `base.html`, new `shell-terminal.js`, `base.css`, `components.css`.

**Phase 2 — Chart workspace**
- Rewrite Market Intelligence and Signal Dashboard around the chart.
- Add right order ticket and dock data.
- Files: `market_intelligence.html`, `signal_dashboard.html`, `pages.css`, new `workspace.js`.
- Reuse existing `/api/signal-dashboard/signal`, positions, and execution APIs.

**Phase 3 — Mobile shell**
- Compact header, status sheet, slim safety banner.
- Sticky Buy/Sell bar and bottom-sheet order form.
- Files: `base.html`, `mobile-screens.css`, `mobile-screens.js`, `mobile-ux.js`.

**Phase 4 — Polish**
- Empty, loading, and error states in the new panels.
- Keyboard shortcuts and command palette integration.
- Accessibility pass: focus order, 44-px targets, reduced motion.
- Performance: lazy-load chart, keep panels under 60 fps on scroll.

## Guardrails

- Do not change auth, CSRF, or API contracts. The shell is presentation-only.
- Reuse existing projections and endpoints (`UiProjectionService`, signal dashboard, positions, execution).
- Keep the current tests green. Add no backend change unless a panel needs a new read model.
- Keep the "high-impact controls stay on desktop" rule, but move the note into a small info sheet.

## Suggested first slice

Start with Phase 0 + the desktop Command Center shell. It gives the biggest visual change with the least risk, and it sets the pattern for the other pages. Then move the chart workspace to Market Intelligence and Signal Dashboard, and finish with the mobile header and order sheet.

If you want, I can start with the tokens and the desktop shell, then show you before/after screenshots of Command Center.
