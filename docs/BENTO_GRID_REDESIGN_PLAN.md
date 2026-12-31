# Beacon — Bento Grid redesign plan and review

**Status:** Plan plus implementation pass on 16 pages (Command Center, Portfolio Risk, Billing, Research, Signals, Paper Journal, Strategies, Market Intelligence, Positions & Execution, Alerts, Account, Trade management, Operations, Members, Administration, Beacon AI), 2026-12-31.
**Scope:** Product improvement review with fresh eyes, then the 10 items in the
"Desktop density and visual hierarchy plan" from `docs/PRODUCT_IMPROVEMENT_ROADMAP.md`,
implemented as an advanced Bento Grid visual system.
**Related:** `docs/PRODUCT_IMPROVEMENT_ROADMAP.md`, `UI_UX_DESIGN_PLAN.md`,
`docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`, `app/static/css/tokens.css`.

## 1. Fresh-eyes review of the product improvement plan

What is already strong:

- Phase 0 and most of Phase 1 are shipped and tested: safe Paper Ledger, local
  chart library, Home onboarding checklist, trial countdown, measured risk
  gauges, correlation matrix, alert inbox and builder, signal rationale, member
  email invites, broker setup wizard, annual plans, credit ledger, referrals.
- Safety architecture stays clean: server-side risk and PnL, stale markers,
  paper vs live labels, no browser-computed capital state.
- The UI already has a good token system (dark and light), a responsive shell,
  and honest empty states.

What the original plan still under-serves:

- **Density without visual storytelling.** Many panels are still text lists or
  equal-weight cards. The user has to read numbers to see direction, mix, and
  urgency.
- **One visual language across pages.** Charts, gauges, rings and tables each
  have ad-hoc styles. There is no shared card grid and no shared set of compact
  data-visual patterns.
- **Bento Grid is only a bullet.** The roadmap names Bento architecture but does
  not define the grid, card anatomy, responsive spans, or the allowed visual
  patterns inside a card.
- **Mobile parity.** A dense desktop grid must reflow to one column on phones
  without losing the first actionable item.

Decision: treat the 10 principles as the delivery list, build one reusable Bento
system (CSS + small safe SVG helper), apply it first to Command Center, and keep
the existing panels until each page has a verified replacement.

## 2. Design language

- **Grid:** 12 columns on wide desktop, 6 on tablet, 1 on mobile. Cards use
  spans (`bento-card--lg`, `--md`, `--sm`) and auto-collapse in this order:
  6/4/3 columns → 2 columns → 1 column.
- **Surfaces:** layered gradient panel on `--surface`, 1 px `--border`, soft
  `--shadow`, inner top highlight, and a subtle radial accent that never
  competes with data. Light theme uses the same tokens.
- **Typography:** tight display numbers with tabular figures, small uppercase
  eyebrow labels, one short title per card, muted caption text for source and
  limits.
- **Colour coding:** blue = info/neutral accent, green = healthy/up, amber =
  warning/attention, red = critical/down. Colour is always paired with a label
  or shape, never colour alone.
- **Iconography:** existing minimalist line icons only. No new icon library.
- **Motion:** 160–200 ms ease transitions, transform only on non-data elements,
  full `prefers-reduced-motion` fallback.
- **Whitespace:** 12/16/24 px spacing ladder from existing density tokens. Every
  card has a compact header, one data zone, and an optional footer.

## 3. Visual component catalog

Reusable classes live in `app/static/css/bento.css`; safe SVG drawing lives in
`app/static/js/bento-viz.js`.

| Pattern | Class / hook | Use |
|---|---|---|
| Radial progress | `.bento-radial` with `--bento-value` | Daily loss usage, setup completion |
| Donut chart | `.bento-donut[data-bento-donut]` | Exposure mix by symbol |
| Sparkline / mini area | `.sparkline.sparkline--area[data-symbol]` | Primary pair trend |
| Heatmap strip | `.bento-heat` + `.bento-heat__cell` | Relative exposure intensity |
| Metric tiles | `.bento-metric-grid` + `.bento-tile` | Positions, gross, incidents, mode |
| Stacked bar | `.bento-stack` + `.bento-stack__seg` | Limit usage or mix share |
| Timeline | `.bento-timeline` | Attention items with severity |
| Comparison bars | `.bento-compare` | Largest exposure vs others, signal band |
| Gauge | `.bento-gauge` + marker `--bento-position` | Price position between stop and target |
| Interactive data viz | SVG `<title>` tooltips, focusable aria labels | Donut segments and bars |

All values come from server-rendered context. The browser never computes PnL or
risk state; it only draws supplied numbers. The SVG helper uses DOM APIs and
`textContent`/attributes, never user HTML injection.

## 4. The 10 planned items and status

| # | Planned item | Done now (verified in code and browser) | Not done yet |
|---|---|---|---|
| 1 | High-density information design | Compact Bento overview on Command Center, Portfolio Risk, Billing, Research, Signals, Paper Journal, Strategies, Market Intelligence, Positions & Execution, Alerts, Account, Trade management and Operations. Tight metric tiles and card headers on those thirteen pages. | Other workspace pages still use their old layouts. |
| 2 | Progressive disclosure | Cards link to detail pages and tables. Risk limits stay compact on Portfolio Risk. | No slide-over detail from a Bento card. |
| 3 | Bento-style dashboard architecture | Shared 12-column grid, span classes and card anatomy. Used on Command Center, Portfolio Risk, Billing, Research, Signals, Paper Journal, Strategies, Market Intelligence, Positions & Execution, Alerts, Account, Trade management and Operations. Cards go 2-up at 1180 px and below, and 1-up at 560 px and below. | Only 13 of the workspace pages are converted. No saved card order. |
| 4 | Visual-first UI | Used on the thirteen Bento pages: badges, radial rings, donut, area sparkline, heat strip, gauge, stacked bars, comparison bars and timeline. Trade management uses comparison bars for the R-multiple ladder. Operations uses metric cards and timelines. | No trend delta chips. |
| 5 | Contextual data visualization | Command Center: equity/daily-loss radial, exposure donut/heat, attention timeline, signal band gauge. Portfolio Risk: daily loss, drawdown, largest position and rejection radials, exposure donut/heat and limit tiles. Billing: research usage radial, trial countdown radial, credit balance donut, bucket usage radials/stacked bars and top-up pack cards. Research: scored experiments radial, measured cost donut and guardrail timeline. Signals: confidence radial, price-in-band gauge and reasons timeline. Paper Journal: start-balance radial, metric tiles, weekly review tiles and P&L calendar. Strategies: enabled-for-signals radial, lifecycle timeline and paper/live scorecard tiles. Market Intelligence: today cards, market metric tiles, currency strength tiles and an embedded price chart. Positions & Execution: open-position share radial, order fill stacked bar and execution safety tiles. Alerts: unread share radial, enabled-rule radial and muted-category radial with delivery tiles. Account: active API key radial and unread notice radial with key, notice and welcome-step tiles. Trade management: R-multiple comparison bars, exit-plan tiles and an exit-rule timeline. | No historical area/drawdown chart, P&L heatmap or stress visual. Correlation stays a table. |
| 6 | Minimalist information architecture | Partial. Overview card rows carry the main plan, trial, credit, risk, research, signal, paper journal, strategy, market intelligence, execution and alert summaries on 10 pages. | Legacy duplicate strips and detail panels remain. No panels removed yet. |
| 7 | Responsive component design | CSS reflows 12-column row → 2-up → 1-up. Browser-checked on Command Center, Portfolio Risk, Billing, Research, Signals, Paper Journal, Strategies, Market Intelligence, Positions & Execution, Alerts, Account, Trade management and Operations at 1440 px and about 390–424 px. | Real-device pass and 320 px check not done. |
| 8 | Micro-interaction design | Hover/focus lift, subtle glow, transitions and reduced-motion guard. Donut SVG segments have title tooltips. | No skeleton loaders, animated value refresh or keyboard-focusable chart segments. |
| 9 | Adaptive visual hierarchy | Equity and risk usage lead on Command Center. Risk usage, limits and exposure lead on Portfolio Risk. Plan, trial and credit balance lead on Billing. Scored experiments and measured costs lead on Research. Signal confidence and levels lead on Signals. Simulated P&L and account balance lead on Paper Journal. Enabled signals and the go-live path lead on Strategies. The watchlist, chart and trade plan lead on Market Intelligence. Open positions, order fills and execution safety lead on Positions & Execution. Unread alerts, alert rules and delivery rules lead on Alerts. Active API keys and unread notices lead on Account. Break-even, partial profit and trail distance lead on Trade management. | Cards are not ranked by live risk state. |
| 10 | Spatial efficiency | Dense overview rows replace the separate gauge cards on Portfolio Risk. Billing buckets, packs and plans use card grids. Research forms, tables and tools sit in full-width Bento cards. Signals, Paper Journal, Strategies, Market Intelligence, Positions & Execution, Alerts, Account and Trade management use overview cards plus full-width tool and table cards. | Duplicate stats remain on Command Center top/account strips. Legacy panels not deleted. |

## 5. What is done now (this change)

- Added `app/static/css/bento.css` with the grid, card anatomy and all visual
  component styles, including light-theme and reduced-motion support.
- Added `app/static/js/bento-viz.js` to draw donut charts safely from data
  attributes and add SVG tooltips.
- Extended `sparkline.js` so a `.sparkline--area` element draws a filled area
  chart in addition to the line.
- Added the Bento overview to `Command Center`:
  - Account pulse card: equity, day PnL, daily loss usage radial, pair area chart.
  - Exposure card: donut chart, heat strip, legend.
  - Attention card: severity timeline.
  - Metric tiles: positions, gross, incidents, rejections, mode, freshness.
  - Setup card: onboarding radial and plan/trial link.
  - Signal band card: gauge and stop/entry/target comparison.
- Added the Bento overview to `Portfolio Risk`:
  - Daily loss and drawdown usage cards with radials and limit badges.
  - Largest position and rejected decision cards with radials.
  - Exposure mix card with donut, heat strip and legend.
  - Risk limits card with metric tiles and evidence badges.
- Added Bento layouts to `Billing`:
  - Overview cards for current plan and research usage, trial/renewal countdown, and credit balance donut.
  - Four credit bucket cards with usage radials and stacked used/balance bars.
  - Top-up bucket picker card and three pack cards.
  - Plan control card and six plan cards with limits and actions.
  - Fixed the correlation matrix template access and the annual plan descriptions.
- Added Bento layouts to `Research`:
  - Overview cards for scored experiments radial, measured cost donut and guardrail timeline.
  - Full-width Bento cards for the backtest form, saved presets and experiment comparison.
  - Full-width Bento cards for the experiments table and measured costs table, keeping pager and filter hooks.
  - Mobile tables now grow to fit their card instead of clipping rows.
- Added Bento layouts to `Signals`:
  - Overview cards for signal confidence radial, trade levels gauge and reasons timeline.
  - Bento watchlist and chart cards, plus FVG setup, cross-pair signals and detail cards.
  - Mobile order puts the chart before the watchlist, and watchlist rows fit their sparkline.
- Added Bento layouts to `Paper Journal`:
  - Overview cards for simulated P&L radial, journal tools timeline and paper rules tiles.
  - Bento account cards, manage-account action cards, journal cards, history, create account and track record.
  - Account and weekly review cards keep the same structure when the page redraws them in script.
  - Fixed the mobile equity chart resize so it draws when the Journal tab opens.
- Added Bento layouts to `Strategies`:
  - Overview cards for the strategy catalog radial, go-live lifecycle timeline and paper strategy summary.
  - Bento results table card, live Beacon default card and paper strategy cards with scorecard tiles.
  - Bento paper setup form with a choice grid for radio options, plus a Bento fact sheet with metric tiles.
  - Moved the fact sheet into the main content block and kept sorting, filtering, drawer and paper form hooks.
- Added Bento layouts to `Market Intelligence`:
  - Today cards for next event, currency strength, top anomaly and fresh news, plus a calendar reminders card.
  - Bento chart workspace with watchlist, price chart and read-only trade plan cards. The chart comes first on tablet and phone.
  - Bento intelligence cards for filters and market tiles, currency strength, anomalies, economic calendar, news, instrument context and the admin source health table.
  - Bento details card for macro bias, timeframes and instruments tabs.
- Added Bento layouts to `Positions & Execution`:
  - Overview cards for open positions with an open-share radial, orders and fills with a fill stacked bar and status tiles, and execution mode with safety tiles.
  - Bento blotter card with the Positions, Orders and fills, and Closed tabs and tables. Kept the filter, export, pager and journal hooks.
  - Bento signal engine card with direction badges, and a Bento admin card for per-pair auto trading.
  - Kept `data-recheck` hooks, IDs and all table hooks. The open-positions hero now shows the open count, while the meta line shows the tracked total.
- Added Bento layouts to `Alerts`:
  - Overview cards for unread alerts with an unread share radial, alert rules with an enabled share radial, and delivery rules with a muted-category radial and quiet-hours tiles.
  - Full-width Bento inbox card with category links, tabs and read/snooze hooks. Added `data-mobile-screens-root` so phones get Summary, Inbox, Alert builder and Preferences screens.
  - Full-width Bento alert builder card with the rule form and rules table.
  - Full-width Bento preferences card with a choice grid for category mutes.
- Added Bento layouts to `Account`:
  - Overview cards for active personal API keys with an active share radial, and account notices with an unread share radial and key, notice and welcome-step tiles.
  - Full-width Bento cards for the welcome steps, personal API keys (create form, scope choice grid, key table and revoke hooks), notices, multi-factor authentication, notification preferences with a category choice grid and quiet-hours fields, and privacy links.
  - Added `data-mobile-screens-root` so phones get Summary, Get started, API keys, Notices, MFA, Preferences and Privacy screens.
  - Fixed the broken heading class in the API keys card.
- Fresh-eyes review of Account: fixed the phone tab strip so it sits below the
  page heading when a page groups its heading inside the mobile-screens root
  (Account and Alerts). Kept the key, notice and MFA hooks and scripts as-is.
- Added Bento layouts to `Trade management`:
  - Overview cards for the R-multiple ladder with comparison bars, the current
    exit plan with metric tiles (partial size, max hold, trail mode, trend
    break), and the exit sequence timeline (or an honest paused state when the
    automatic plan is off).
  - Full-width Bento cards for the exit plan form, the exit-check notes and
    device alerts. Kept all form IDs and the save/result hooks.
  - Added `data-mobile-screens-root` so phones get Summary, Exit plan, Exit
    checks and Device alerts screens.
- Added Bento layouts to `Members`:
  - Overview cards for seats used with a used-share count, free seats, and open invites.
  - Full-width Bento cards for the invite form, the member list with role change and remove hooks, open invites with resend and revoke hooks, and the role permissions table. Kept all member, invite and result hooks.
  - Added `data-mobile-screens-root` so phones get Summary, Invite, Members, Invites and Permissions screens.
- Added a full Bento layout to `Administration`: a three-card overview (Profiles, AI news bias, Setup health card), a 12-column grid for each tab panel, and card grids for the profile intake, actions, account status, plan limits and saved profiles. Kept the single-child mobile-screens root so the admin tabs keep working. Desktop checked at 1440 px with no horizontal overflow; the Pairs and Profiles tabs were viewed.
- Added Bento layouts to `Operations`:
  - Overview cards for database readiness, open incidents, failed alerts and
    deployment stage.
  - Full-width Bento cards for the incident timeline, the incident register
    with its record-incident form, alert history and release checks, running
    workers, and restore drills with secret changes. Kept all incident, journal,
    pager and form hooks.
  - Added `data-mobile-screens-root` so phones get Summary, Timeline,
    Incidents, Alerts and release checks, Running workers and Restore and
    secrets screens.
- Fixed the shared chart renderer so the chart sizes itself to its container and redraws when the container width changes. This fixes a blank chart on Market Intelligence and resizes the Signal Dashboard chart too.
- Constrained `.cc-terminal` grid columns to the page width so the terminal bar wraps on phones.
- Linked the new stylesheet and script from `base.html`.
- Kept all existing panels, IDs and data hooks so current tests and scripts
  continue to work.
- Browser-checked all converted pages at 1440 px desktop width and about
  390–424 px mobile width. Fixed grid spans, tile truncation, overflow, table
  clipping and chart sizing. Strategies was checked on all five mobile tabs,
  Market Intelligence on all five mobile tabs with chart drawing, Account
  on all seven mobile tabs, Trade management on all four mobile tabs, and
  Operations on all six mobile tabs.

## 6. What can be achieved after the full plan

- One consistent Bento language on every workspace page (Command Center,
  Portfolio Risk, Billing, Research, Signals, Paper Journal, Strategies, Market
  Intelligence, Positions & Execution, Alerts, Account, Trade management and
  Operations are converted first).
- Compact/comfortable density toggle stored per user, plus saved card order.
- Live card updates over SSE with a polling fallback, keeping trading mutations
  off the stream.
- Richer visual patterns from real stored series: equity area charts, drawdown
  envelopes, P&L calendar heatmap, correlation heatmap, strategy comparison
  bars, and risk history.
- Interactive drill-downs (keyboard and touch) that open slide-over details
  without leaving the page.
- Verified mobile layout and accessibility after the Phase 8 device checks.

## 7. Open work and checks

- Portfolio Risk now has a server-computed what-if stress card (`GET /api/risk/stress-test`) with a per-instrument exposure table.
- Browser visual review is done for Command Center, Portfolio Risk, Billing,
  Research, Signals, Paper Journal, Strategies, Market Intelligence,
  Positions & Execution, Alerts, Account, Trade management and Operations at
  desktop and mobile widths. Other workspace pages are not converted yet.
- Phase 8 real-device, Lighthouse, contrast and screen-reader checks remain
  manual.
- The remaining private resources without tenant JSON endpoints are listed in
  `PRODUCTION_READINESS_PLAN.md` P2/P5; the two-tenant matrix now covers 39
  scenarios and stays explicitly incremental.
