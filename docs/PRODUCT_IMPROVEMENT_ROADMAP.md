# Beacon — Product Improvement Roadmap

**Status:** Phases 0 to 2 are implemented in code (2026-12-31). Automated checks found one test fixture problem, now fixed; the full suite was not re-run after that fix. The Phase 0 Phase 8 real-device, Lighthouse, contrast and screen-reader checks stay manual and open. Based on a code and document review of `production-readiness`; committed work includes the PAPER trial and AI Companion changes.
**Scope:** Features, desktop UX, mobile UX, new panels, pricing and growth, and competitor gaps.
**Related:** `README.md`, `ARCHITECTURE.md`, `SAAS_MEMBERSHIP_PLAN.md`, `SAAS_SECURITY.md`, `docs/AI_COMPANION_PLAN.md`, `docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`, `docs/UI_UX_AUDIT.md`, `docs/MARKET_INTELLIGENCE_ENGINE_PLAN.md`, `docs/CREDIT_MEMBERSHIP_PLAN.md`, `docs/REFERRAL_REWARDS_PLAN.md`.

> **Research note.** Live web search and page fetching were unavailable on 2026-12-30 (re-tried during implementation, still unavailable). Competitor strengths below come from public product positioning and known product behavior, not from fresh page reads. Treat prices, tier limits, trial terms and current feature lists as **unverified** until checked on the source URLs. The recommended product lessons do not depend on those numbers.
>
> **Implementation pass (2026-12-30):** Phase 0 is complete except the real-device and Lighthouse checks. Paper Ledger was rebuilt with safe DOM rendering, account cards, server-rendered forms and no browser `prompt`/`alert`. Home and Billing show a server-computed trial countdown and PAPER sees a trial entry banner. Chart library `lightweight-charts 4.2.0` is vendored locally and CSP allows same-origin scripts only. Home has a server-derived onboarding checklist (paper account, signal review, Beacon AI question, trial). The topbar inbox shows unread count, kind, time, deep links and mark read / read all. `/ui/alerts` is the Alerts center with category tabs, snooze 1h, mark read and per-category mute stored in `notification_preferences` (migration `20261230_000069_alerts_center`). Signal cards show top strategy reasons and an Ask Beacon AI why deep link that prefills the companion question. Risk gauges read daily loss and drawdown usage from `AccountRiskLedger`; the correlation matrix now shows measured pair correlation from stored candles (`app/services/risk_correlation.py`), with a colour legend and an explicit reason when data is missing or thin. Market Intelligence has a Today strip. Home keeps one emergency halt control; the remaining browser `alert` and `prompt` were removed. Referrals include copy/share actions, the progress ring, terms and the 10% renewal reward (earned at 10 confirmed referrals, applied at checkout, marked used on a paid invoice, expires after 365 days; migration `20261230_000070_referral_rewards`). Phase 1 and Phase 2 are implemented. The referral hub records reward audit events and rejects pending referrals automatically when a paid plan is canceled. The risk what-if stress test is server-computed (`GET /api/risk/stress-test`) with a per-instrument table on Portfolio Risk; the browser does not compute risk. Automated confirmation results and the remaining manual checks are in section 9.1.

---

## 1. Executive summary

Beacon is already broad: FX signals, MT5 execution, paper trading, a paper ledger, backtests, strategy governance, portfolio risk, Market Intelligence, an AI companion with voice and a forex course, SaaS plans with credits and referrals, a PWA, push, MFA, members and platform-admin tooling. The main gap is not missing modules. The gap is **focus, first-run guidance, and the last mile of everyday workflows**.

The highest-value improvements are:

1. **Make the first 10 minutes obvious.** Add a guided setup and a visible "Today" home state. A new PAPER user should reach a first paper cycle, understand the signal, and ask Beacon AI a question without hunting through Administration.
2. **Fix trust-breaking rough edges.** The paper ledger page uses `prompt`/`alert` and raw numeric IDs. The risk page shows some gauges as "not measured". The correlation matrix is blank. Charts load from a third-party CDN. These are small fixes with large credibility gains.
3. **Build the daily habit loop.** Unified alerts, a clean journal/calendar view, a real notification inbox, and a mobile quick-action flow will bring users back more than another analysis module.
4. **Monetize the trial properly.** The PAPER trial now works, but it needs a visible countdown, a clear end-of-trial path, usage nudges, and a conversion moment tied to real value (saved strategies, journal history, alerts).
5. **Close competitor gaps that matter for retail traders.** Copy the best parts of charting/alerts (TradingView-style), journal review (TradeZella/Edgewonk-style), verified track record and accounts (Myfxbook/FX Blue-style), rationale-first AI signals (Tickeron-style), and guided education (ForexSignals-style). Do not copy broker/copy-trading models or social feeds that add compliance cost.

---

## 2. Current product snapshot (what exists in code)

| Area | Current state | What works | What is missing or weak |
|---|---|---|---|
| Home / Command Center | Terminal layout with watchlist, chart, trade plan, account strip, emergency halt, scheduler, recent commands, activity dock | One-page account picture, chart, safety controls | Duplicate emergency-halt controls, heavy panel stack, no onboarding, no "today" priorities, some panels repeat |
| Markets / Market Intelligence | Chart workspace, watchlist, ticker strip, stored news, calendar, currency strength, anomalies, event study | Rich verified data and freshness labels | Weak discovery of what matters now; no calendar month view; no alert builder; no simple "why this matters" card |
| Signals | Cross-pair opportunities, execution-pair gating, remind/push, strategy rationale fields | Cross-pair list and paper gating | Limited historical context, no "what changed" view, reminder flow basic, paper one-tap is not obvious |
| Positions & Execution | Open/Orders/Closed tabs, management actions, typed confirmation, reconciliation states | Safe action model and mobile parity | No slide-over ticket, no bracket preview, no mobile sticky action bar, order status storytelling can improve |
| Paper Ledger | Server-rendered account cards, account picker, deposit/withdraw/reset forms, history table, safe DOM module JS | Safe page with no browser dialogs or raw IDs | Still missing equity curve, P&L calendar, notes/tags and weekly review |
| Research Lab | Single backtest form, experiment table, measured costs, locked portfolio/export | Honest methodology and cost evidence | Results are text/status only; no equity curve, drawdown chart, trade list, saved presets, comparison view |
| Portfolio & Risk | Risk gauges, exposure bars, VaR/ES evidence, correlation matrix, risk decision journal | Clear limits and evidence badges | Several gauges say "not measured"; correlation cells are blank; no heatmap, stress test, or risk history |
| Strategies | Lifecycle table, scorecards, strategy detail | Governance and evidence are strong | Hard to browse for a normal user; no saved strategies, no strategy library, no plain-language summary |
| AI Companion | Chat, modes, tones, knowledge level, streaming, voice, context rail, course, proactive opt-in, usage | Distinctive feature; grounded in account data; paper access now enabled | Onboarding into the feature is thin; suggested questions are generic; no deep links from answers; course UX can be richer |
| Billing & credits | Plans, 14-day PAPER→TRADER trial, Home/Billing trial banners, checkout, portal, invoices, credit buckets, top-ups, referrals | Trial state, countdown and credits are wired; server owns state | No annual plan; credit costs are not explained in context; top-up flow is basic |
| Referrals | Code, link, counts, 100-credit bonus, progress ring and terms | Simple and working | Share actions, the 10% renewal reward and email/refund-window checks are missing |
| Members & account | Invites by link, roles, API keys, MFA, notices, privacy | Core controls exist | No email invite, no session list in UI, no data-export button, no preference center |
| Admin & operations | MT5 profiles, workers, incidents, alerts, evidence endpoints | Deep operator tooling | Setup still expects technical knowledge; no guided broker/symbol mapping wizard; no "test my setup" flow |
| Platform / PWA | Service worker, offline page, push, manifest, themes, command palette, shortcuts | Solid base | Charts depend on `unpkg.com`; polling instead of live stream; skeletons only in places; Lighthouse/a11y sign-off open |
| Marketing / pricing | Public home, pricing, login, register, legal | Plans page exists | Pricing page should carry a clearer comparison, trial CTA, FAQ and trust proof |

---

## 3. Competitor research: where they are stronger, and what to build

### 3.1 Direct and adjacent competitors

Sources are listed for verification. "What to copy" means the user-facing capability, implemented inside Beacon's read-only/safe architecture.

| Competitor | Stronger at | What to copy (not copy wholesale) | Beacon implementation path | Priority |
|---|---|---|---|---|
| **TradingView** ([pricing](https://www.tradingview.com/pricing/), [features](https://www.tradingview.com/features/)) | Charting, indicators, drawing tools, flexible alerts, watchlists, ideas and social discovery, cross-device continuity | Fast chart workflow, saved layouts, rich price/signal alerts, symbol-first navigation, mobile chart gestures | Self-host Lightweight Charts; add indicator chips, drawing/overlay sheet, saved chart layouts, alert builder on signals/prices; keep server-only data | P0–P1 |
| **MetaTrader 5 / MQL5 Signals** ([terminal](https://www.metatrader5.com/en/terminal), [signals](https://www.mql5.com/en/signals)) | Broker-native execution, familiar FX order ticket, signal marketplace with provider history and subscription preview | Clear order ticket, visible position modification, provider track record and transparent subscription terms | Improve positions ticket, add "strategy/account track record" preview cards, optional paper-copy of a signal, no marketplace billing at first | P1–P2 |
| **cTrader / cTrader Copy** ([site](https://ctrader.com/)) | Execution-native charting and copy-trading workflows | Execution clarity: order states, fill quality, clear copy/follow semantics | Better execution timeline, fill/reconciliation explanation, account/strategy comparison in Paper Ledger | P1–P2 |
| **Myfxbook** ([site](https://www.myfxbook.com/)) | Account analytics, verified history, public/private sharing, community discovery | Verified account stats, shareable track record, drawdown/performance breakdown, opt-in privacy | Add "verified track record" panel computed server-side, opt-in public share card, account stats export | P1 |
| **FX Blue** ([site](https://www.fxblue.com/)) | Trade analytics, reporting, history import and account monitoring | Clean reports, date-range filters, broker history import review, performance summaries | Journal date filters, CSV import/sync review, downloadable performance report for `data.export` | P1–P2 |
| **Darwinex** ([site](https://www.darwinex.com/)) | Formal strategy track records and investor-facing risk framing | Strategy fact sheet: risk, drawdown, sample size, monthly returns, plain-language caveats | Strategy detail "fact sheet" with equity curve, drawdown, sample size, cost assumptions | P1 |
| **Capitalise.ai** ([site](https://capitalise.ai/)) | Natural-language, no-code strategy/automation creation | Plain-English rule building with preview before activation | AI companion can draft a paper strategy config from plain English, then show a validation preview and require explicit save; never auto-activate live | P2 |
| **Tickeron** ([site](https://tickeron.com/)) | AI signal/pattern discovery with rationale and confidence presentation | Signal cards that answer "what, why, confidence, risk, history" at a glance | Redesign signal card with rationale, gate reasons, confidence, regime, recent hit rate, and "Ask Beacon AI why" | P0 |
| **eToro** ([site](https://www.etoro.com/trading/)) | Social/copy discovery and low-friction onboarding | Guided first run, clear risk disclosure, progress milestones | Guided onboarding checklist and demo/paper-first path; avoid uncritical social copy features | P0 onboarding only |
| **TradeZella** ([site](https://tradezella.com/)) | Journaling, tagging, review workflows, habit and performance tracking | Trade notes/tags, calendar P&L, weekly review, mistake patterns, filters | Rebuild Paper Ledger as a journal: notes/tags, calendar heatmap, weekly digest, filters, data export | P1 |
| **Edgewonk** ([site](https://edgewonk.com/)) | Structured journal review and performance coaching | Review templates, R-multiple analysis, rule-compliance tracking | Risk-decision review and "did you follow your plan?" scorecard in journal | P2 |
| **ForexSignals** ([site](https://www.forexsignals.com/)) | Education, live-market content and community | Contextual lessons beside real screens; simple next lesson; welcome series | Course "continue learning" card on Home, lesson links from signal reasons, weekly market recap, opt-in community later | P1 |

### 3.2 Table-stakes patterns in modern trading SaaS

- **Desktop:** persistent chart + watchlist + account context, fast symbol switch, keyboard-first actions, saved layouts, slide-over tickets, alert builder, clear paper-vs-live state, exportable history.
- **Mobile:** five tabs or fewer, one-handed actions, bottom sheets instead of long pages, full-screen chart in landscape, pull-to-refresh, push deep links, fast return to the last screen, clear confirmation for capital actions.
- **First run:** connect or choose paper, a working sample or immediate cycle, one small checklist, plain explanation of permissions and execution.
- **Trust:** stale markers, evidence labels, order state separated from "success", transparent methodology, clear pricing and cancellation.
- **Learning and community:** contextual help beside unfamiliar terms, transparent track records, and clear separation between education, signals and financial advice.
- **Notifications:** user-selected event types, channels, quiet hours, and links back to the exact item.

### 3.3 Where Beacon can differentiate

Beacon should not try to beat TradingView on charts or compete with brokers on execution. Its edge is the **combination** of:
- Beacon-grounded AI explanations with citations of account and market facts;
- paper-first strategies with governance and measured costs;
- a risk engine that blocks bad trades and explains why;
- Market Intelligence tied to the same signal path;
- honest evidence labels and safety controls on every device.

The product should make those four things visible in the first session and in every daily workflow.

## 4. Feature improvements by area

Each item lists the user problem, the upgrade, and an acceptance check.

### 4.1 Onboarding and activation

**Problem:** New users land in a dense terminal. `Welcome steps` live on the Account page, not where users start. Setup needs Administration knowledge.

**Upgrades:**
- Add a **Home checklist card** for new tenants: (1) open a paper cycle, (2) review a signal, (3) ask Beacon AI one question, (4) set one risk limit, (5) start the Trader trial. Store completion server-side. (Implemented with four actionable steps: paper account, signal review, Beacon AI question, trial. Risk limits are still server settings with no tenant UI, so the risk-limit step waits for that control.)
- Add a **3-step setup wizard** on first login: choose experience level, set risk preset (Conservative / Balanced / Aggressive, with a preview of limits), confirm a paper account and primary symbol.
- Let PAPER users run a **sample cycle** without a broker profile when demo market data is available; otherwise explain exactly what is missing and link to the setup field.
- Add contextual empty states everywhere: one sentence of why, one primary action.
- Add a **demo tour** of the AI companion with three prefilled, grounded questions.

**Acceptance:** A new PAPER account can complete steps 1–3 in under 10 minutes on desktop and phone; checklist state survives reload and is tenant-scoped.

### 4.2 Signals

**Problem:** The signal exists, but the "why" and "what should I do next" are split across panels and pages.

**Upgrades:**
- Redesign each signal card: direction, confidence, regime, session, **top 2 reasons**, **blocking gates**, spread/news warnings, freshness, and action buttons (`Review on chart`, `Ask Beacon AI why`, `Remind me`, `Paper copy` where available).
- Add a **What changed** strip: last cycle vs this cycle (bias flip, confidence shift, new gate, new pair).
- Add **pair detail** with mini chart, last 5 outcomes or evaluated signals, and strategy votes.
- Make "Remind me" a real alert preference (price/signal/time) with push deep link to the pair.
- Preserve filters and selected pair in the URL.

**Acceptance:** Each signal view answers what/why/risk/next in one screen; paper reminder creates a notification and push when enabled.

### 4.3 Positions and execution

**Problem:** Actions are safe but the ticket and status story are basic, especially on phones.

**Upgrades:**
- Convert order entry to a **slide-over ticket** on desktop and **bottom sheet** on mobile, with symbol, side, size, stop, target, risk preview, and confirmation.
- Show a **position timeline**: queued → submitted → filled/partial → reconciled → closed, with timestamps and actor.
- Add **bracket preview** showing stop/target distance in R and money risk before submit.
- Add partial close and stop modification in one sheet, with typed confirmation for capital actions.
- Mobile: sticky primary action bar on the position detail, large tap targets, and a clear "Paper" or "Live" ribbon.

**Acceptance:** Desktop and mobile use the same preview data from the server; no optimistic trading updates; every state shows a timestamp and source.

### 4.4 Paper Ledger → Paper Journal

**Problem:** The page is functional but looks unfinished: `prompt`, `alert`, raw account IDs, no chart, inline script. It is the first place a PAPER user forms an impression.

**Upgrades:**
- Rebuild the page with server-rendered account cards, an account picker, deposit/withdraw form, and inline status messages.
- Add an **equity curve** and **drawdown chart** per account, plus a compare view with P&L, return %, max drawdown, win rate and trade count.
- Add **trade notes and tags** (for example: breakout, news, revenge, followed plan), date filters, and a P&L calendar.
- Add **weekly review** card: best/worst trade, rule violations, most-used tag, one suggested focus.
- Replace `prompt`/`alert` and template-string HTML with module JS and safe DOM writes.
- Add a clear "Simulated results. Not real trading results." label to every card and export.

**Acceptance:** No browser `prompt`/`alert`; no inline scripts with user text; keyboard and screen-reader operable; mobile layout is card-based.

### 4.5 Research Lab

**Problem:** Results are mostly text, and the only test is a single form.

**Upgrades:**
- Show result summary cards (net PnL, ROI, win rate, max drawdown, trade count) plus **equity curve** and drawdown chart.
- Add **run comparison** (select two experiments) and saved parameter presets.
- Add a **trade list** sample with entry/exit/reason, and a plain-language trust summary (in-sample vs out-of-sample vs walk-forward passed or failed).
- Add a **parameter sweep** for Desk/Enterprise, with quota estimates shown before running.
- Link results to Strategy detail and "Save as paper config".

**Acceptance:** Each experiment produces a readable result page; cost and trust assumptions stay visible; locked panels stay truthful.

### 4.6 Portfolio and risk

**Problem:** Some risk panels admit they do not measure current values. A blank correlation matrix reads as broken.

**Upgrades:**
- Compute and show **daily loss usage** and **drawdown usage** from the risk ledger, with the same server source the engine uses.
- Fill the **correlation matrix** with measured values; use a heatmap color scale with a legend and "insufficient data" state.
- Add **risk history** (daily limit usage over time) and a simple **what-if stress** card: "If EURUSD falls 1%, estimated impact is X".
- Add plain-language explanations for VaR and expected shortfall via a tooltip and the AI companion.
- Clarify "limit" vs "current usage" in labels and add links to the pre-trade rejection list.

**Acceptance:** No "not measured" text when data exists; missing data shows an explicit reason; values match the risk engine.

### 4.7 AI Companion and course

**Problem:** The companion is strong technically but weak at introducing itself and turning answers into next steps.

**Upgrades:**
- Add **role-based starter cards** on first open: "Explain my last blocked trade", "What is my risk right now?", "Teach me the RSI rule".
- Add **deep links in answers**: account, position, signal, lesson or journal link where relevant.
- Add a **weekly recap** prompt (opt-in): account change, key signals, one lesson, one journal prompt.
- Show **usage and cost** clearly: messages left, credits used, BYOK state, reset date.
- Make the **course** a first-class path: continue card on Home, progress ring per module, quiz explanations, and a certificate-style completion summary (no trading promises).
- Mobile: keep the drawer layout, add a compact context summary above the input, and make voice hold-to-talk larger and thumb-reachable.
- Add guardrails tests for "missing fact stays missing" and citation labels on every answer type.

**Acceptance:** A first-time user can ask a grounded question from a starter card and reach the referenced page in one tap; usage is visible before limits are hit.

### 4.8 Market Intelligence

**Problem:** Data depth is high, but "what matters now" needs better packaging.

**Upgrades:**
- Add a **Today strip**: next high-impact events with countdown, currency strength leaders/laggards, top anomaly, freshest news.
- Add **calendar week/month** views with filters and "Remind me" on events.
- Convert news into scannable cards with source, time, importance, currencies and a short "why it matters" line (stored facts only).
- Add a **currency strength heatmap** and per-pair instrument page.
- Add a **watchlist alert** for price levels and event windows.
- Keep all intelligence read-only and visibly separate from order actions.

**Acceptance:** A user can scan the page in 30 seconds and identify the next event that can affect their pairs.

### 4.9 Alerts and notifications

The current push is a generic wake-up, and notices live only on the Account page.

**Upgrades:**
- Create an **Alerts center** (`/ui/alerts`) with tabs: Signal, Price, Event, Risk, Billing, System.
- Add an **alert builder**: condition, pair, threshold, channels (in-app, push, email), quiet hours, expiry.
- Add a **notification inbox** in the top bar with unread count and deep links.
- Server-side throttling and dedupe; never put balance or position details in a push payload.
- Allow "snooze 1h", "mark all read", and per-category opt-out.

**Acceptance:** Every alert has a source, time, severity and link; delivery respects quiet hours and opt-outs; tests cover dedupe.

### 4.10 Billing, credits, trial, referrals

**Problem:** The 14-day trial now works, but the value moment and conversion path are under-designed.

**Upgrades:**
- Show a **trial banner/countdown** on Home and Billing for TRIALING accounts with days left, features unlocked, and one-click "Keep Trader".
- For PAPER, show **"Try Trader free for 14 days"** in the Home checklist and on locked panels, not only Billing.
- Add an **annual plan** option (two months free is a common pattern) and a clear plan comparison table with feature limits.
- Explain **credit costs in context**: before a costly action, show "uses 10 research credits; 90 left" and link to top-up.
- Add a **credit ledger** history and low-balance warnings at 20% and 0%.
- Rebuild **Referrals** as a hub: progress ring to 10 confirmed referrals, copy/WhatsApp/Telegram/X share buttons, terms, and the 10% renewal reward once the remaining plan work is built (plus RLS for referral tables).
- Add **post-trial email/in-app nudges** (day 7, day 12, expired) with real usage numbers.
- Make the 30-day money-back guarantee and cancellation path easy to find.

**Acceptance:** A PAPER user sees trial entry on Home and Billing; a TRIALING user sees days left; no action spends credits without a server-side gate and visible cost.

### 4.11 Members, account, security

**Upgrades:**
- Invite by email through the existing email service, with resend/expire states.
- Role permission matrix on the Members page; ownership transfer flow with confirmation.
- Show **active sessions** in Account with device/time and "revoke others".
- Add **export my data** and a clear privacy request flow in Account.
- Add a notification preference center (channels, categories, quiet hours) shared by alerts and companion notices.

**Acceptance:** Owners can explain each role from the UI; session revoke ends only that workspace's sessions; exports are audit-logged.

### 4.12 Administration and operations

**Upgrades:**
- Add a **Broker profile wizard**: broker, login, server, terminal path, symbol discovery, primary symbol, test connection.
- Add a **symbol mapping preview** that shows broker symbols vs signal symbols before saving.
- Add a **Setup health** card: database, MT5 worker heartbeat, queue age, market data freshness, with one next action per warning.
- Add an incident timeline and links from each alert to the relevant runbook.

**Acceptance:** A non-expert can add an MT5 profile with validation errors shown inline; operator health view matches `/metrics` and reconciliation status.

### 4.13 Platform, performance, accessibility

**Upgrades:**
- **Self-host chart assets** instead of loading from `unpkg.com`. This removes a runtime third-party dependency and helps offline/PWA behavior. Keep the version pinned and vendored.
- Add **SSE/WebSocket updates** for prices, positions and notifications where it is safe; fall back to polling. Never stream trading mutations.
- Add skeleton loaders for charts, tables and cards; remove remaining "Loading…" text where a layout is known.
- Add a saved **layout preference** (compact/comfortable density) and persist chart/timeframe preferences server-side or in safe local storage.
- Complete the Phase 8 real-device checklist: install, push, offline page, Lighthouse, keyboard, screen reader, contrast.
- Fix any remaining mojibake, duplicate IDs, inline styles and hardcoded colors that ignore the light theme.
- Make all user-derived text render with escaped DOM APIs. Audit the paper ledger and any inline scripts first.

**Acceptance:** No runtime CDN dependency for core charts; Lighthouse has no red items on Home, Signals and Positions; light and dark themes both pass contrast checks.

---

## 5. Desktop UX / UI upgrades

**Design direction:** a dense but calm trading terminal. Keep the current token system, dark/light themes and safety colors. Do not add a new framework.

1. **Three-zone workspace:** left watchlist, center chart + signal summary, right trade plan/ticket. On wide screens, allow collapsing the right column for more chart.
2. **One primary focal point per page.** Command Center should lead with the chart or the "Today" summary, not a stack of equal panels.
3. **Slide-over details** for order ticket, signal rationale, position timeline and alert builder. Preserve context and avoid full-page navigation.
4. **Saved layouts:** let a user pick a default workspace preset (Trading, Research, Risk, Learning) and remember the last symbol/timeframe.
5. **Command palette actions:** not just navigation. Add "Ask Beacon AI", "Set alert on EURUSD", "Run paper cycle", "Open journal" with clear labels.
6. **Data density:** a compact/comfortable toggle; tabular numbers; sparklines in metric cards; consistent date/time local formatting.
7. **Tabs over stacks:** Positions/Orders/History, Signals/Opportunities, Journal/Trades/Review, Intelligence/News/Calendar. Keep counts in tab labels.
8. **Consistent loading and empty states:** skeletons for known layouts; every empty state has a reason and one action.
9. **Keyboard-first:** visible shortcut hints, `/` to search, `Ctrl/Cmd+K` palette, `Esc` closes sheets, no shortcuts while typing.
10. **Trust layer:** keep freshness chips and evidence badges; add a small "server as of" timestamp on every derived number.
11. **Reduce duplication:** maintain one emergency halt control on Home (with reason), one shared positions widget, one notice inbox.
12. **Billing layout:** plan cards side by side, trial callout at the top, credits and invoices under tabs, referral hub separate.

**Do not:** compute PnL/risk in the browser, hide stale data, merge submit/fill/reconcile states, or make decorative animation compete with trading data.

---

## 6. Mobile UX / UI upgrades (separate design)

**Design direction:** a fast companion app, not a squeezed desktop terminal. Keep the five tabs (Home, Markets, Signals, Positions, More) and full parity for capital actions with safe confirmation.

1. **Home as a feed of cards:** account strip, attention items, today's signals, next event, paper journal prompt, companion shortcut. One primary action per card.
2. **Bottom sheets, not long pages:** trade plan, order ticket, signal rationale, alert builder, position actions and filters open as sheets with a drag handle and sticky confirm.
3. **Chart mode:** full-screen chart with pinch zoom, timeframe chips, symbol combobox, and an "Indicators" chip that opens a bottom sheet (indicator chip and bottom sheet are built; full-screen chart mode is still open). Landscape-supported height and safe-area padding.
4. **Sticky trade bar** on Markets and Signals with Buy/Sell or Paper action; never hidden by the keyboard.
5. **Swipe actions** on alerts and watchlist rows: remind/snooze and remove; always provide a visible button as fallback.
6. **Push deep links** open the exact pair, position, alert or lesson. Add an in-app notification badge on the topbar.
7. **Offline behavior:** last readable snapshot with a clear stale marker; no queued mutations; the offline page explains that trading is paused.
8. **One-handed controls:** bottom-anchored primary buttons, minimum 44 px targets, safe-area insets, and no hover-only controls.
9. **Companion on mobile:** full-width transcript, compact context summary, larger hold-to-talk, and a "New chat" button within thumb reach.
10. **Paper Journal on mobile:** account cards, equity sparkline, quick note/tag action after a close, and a weekly review card.
11. **Billing on mobile:** horizontal plan cards with snap, trial countdown card first, stacked credit bucket cards, top-up sheet, and a share button for referrals.
12. **Performance:** avoid loading desktop-only modules on phones; lazy-load charts; keep the first view interactive quickly on mid-range devices.

**Do not:** hide exits, halt or risk controls on phones; rely on hover; put two primary buttons side by side with small tap targets; or put sensitive data in push payloads.

## 7. New panels and functions users will ask for

Ranked by likely value and fit with the current architecture.

| Panel / function | What it does | Why users like it | Build notes | Priority |
|---|---|---|---|---|
| **Alerts center** | One place for signal, price, event, risk and billing alerts | Users stop refreshing and trust the app to tell them when something matters | New tenant-scoped table or extend notifications; alert builder; push deep links; quiet hours | P0 |
| **Today dashboard** | Next event, top signal, account risk, open positions, companion prompt, checklist | Answers what should I look at now in one screen | Compose from existing projections on Command Center; mobile first | P0 |
| **Paper Journal** | Journal with notes, tags, equity curve, P&L calendar, weekly review | Turns paper trading into learning, not just simulation | Rebuild Paper Ledger; link trades to entries; export for Trader+ | P0–P1 |
| **Trial and usage hub** | Trial countdown, plan value, credit forecast, top-up suggestions | Removes surprise limits and makes upgrading feel fair | Extend Billing and Home banner; server-computed state | P0 |
| **Verified track record** | Opt-in shareable account or strategy fact sheet with drawdown, sample size and costs | Builds trust and gives users something to share | Server-side metrics; privacy opt-in; watermark simulated vs live | P1 |
| **Economic calendar** | Week/month view with countdown, filters, reminders | FX traders plan around news | Extend Market Intelligence stored calendar; no new vendor required | P1 |
| **Goal tracker** | Optional profit target, max loss and trade-count goals with guardrail warnings | Gives structure without promising returns | Tenant settings; must never bypass risk limits; show as informational | P1 |
| **Notification preference center** | Channels, categories, quiet hours, digest frequency | Users control noise | Reuse notifications and push; expose in Account | P1 |
| **Broker setup wizard** | Guided MT5 profile, symbol discovery and test | Cuts the biggest setup hurdle | Extend Administration and mt5_profiles service | P1 |
| **Strategy library** | Browse Beacon strategy presets and user paper configs with plain summaries and fact sheets | Users want a starting point, not a blank form | Reuse governance, scorecards and strategy configs; read-only presets | P1–P2 |
| **Natural-language strategy draft** | Companion turns plain English into a paper strategy config preview | Lowers the skill barrier | Companion tool returns a draft only; explicit save; paper-only; validate via existing config rules | P2 |
| **Community / ideas (opt-in)** | Share a trade idea or track record; comment and follow | Social proof and discovery | High moderation and compliance cost; start with share cards, not a feed | P2–P3 |
| **Referral hub** | Progress ring, share buttons, reward history and terms | Makes referral program understandable | Referral RLS policies and tests are built; finish the remaining reward plan | P1 |

## 8. Competitor playbook: how to implement the top advantages

### 8.1 TradingView-style charts and alerts
- Vendor Lightweight Charts locally under `app/static/vendor/` and version it.
- Add indicator and overlay chips (EMA, RSI, session shading, FVG already server-computed) with server-supplied series where possible.
- Add an alert builder on the chart and signal card. Alert types: price crosses level, signal direction/confidence change, event in watchlist, risk limit near.
- Save the last symbol, timeframe and chart layout server-side per user where simple, otherwise safe local storage.
- Acceptance: chart loads offline/without CDN, alerts fire once, and deep links restore the context.

### 8.2 Myfxbook / FX Blue-style verified analytics
- Build one server-side analytics module for an account or paper account: return %, max drawdown, win rate, profit factor, expectancy, average R, trade count, date range.
- Add an opt-in share card page with a signed token, privacy toggle, and a clear SIMULATED or LIVE label.
- Add date-range filters and CSV export behind the existing `data.export` feature.
- Acceptance: numbers match the ledger and risk services; sharing is revocable.

### 8.3 TradeZella / Edgewonk-style journal
- Add note, tags, emotion and followed-plan fields to trade or journal rows (migration plus RLS manifest).
- Build the P&L calendar and weekly review from stored trades; do not compute in the browser.
- Add a rule-compliance view built from risk decisions and journal tags.
- Acceptance: a user can explain their best and worst trade from the journal alone.

### 8.4 Tickeron-style rationale-first signals
- Keep the existing signal engine as the source of truth.
- Expand the signal card from raw fields to a structured rationale: top drivers, blocking gates, regime, session, confidence, recent evaluated outcomes.
- Add an Ask Beacon AI why button that opens the companion with the symbol and signal context preloaded.
- Acceptance: every claim on the card links to a stored field or evidence label.

### 8.5 Capitalise.ai-style plain-English setup
- Add a companion tool that maps a sentence to an existing strategy config schema and returns a draft.
- Show a diff and a backtest preview; require an explicit Save as paper config action.
- Never allow the AI to activate, run live, or change risk settings.
- Acceptance: adversarial prompts cannot produce a live action; drafts are tenant-scoped and audited.

### 8.6 MQL5 / Darwinex-style track record and strategy fact sheet
- Strategy detail gets a fact sheet: sample size, in/out-of-sample, walk-forward, Monte Carlo band, drawdown, costs, and current lifecycle stage.
- Add paper performance by strategy config so users can compare without live trading.
- Acceptance: no strategy can be presented as proven without the existing trust gates.

### 8.7 ForexSignals / eToro-style onboarding and education
- Add the Home checklist, a three-step setup wizard, and a first paper cycle path.
- Surface the forex course on Home and link lesson topics from real rejection reasons and signal terms.
- Keep education clearly separate from advice and from signals.
- Acceptance: measured time-to-first-paper-cycle drops and new-user support questions about getting started fall.

## 9. Prioritized roadmap

Effort: S = under 3 days, M = 1 to 2 weeks, L = 3 to 6 weeks. Order is a recommendation, not a commitment. Each phase should ship with tests and a short changelog entry.

### Phase 0 — Trust and first impression (next 30 days)

| Item | Area | Effort | Done when |
|---|---|---|---|
| Rebuild Paper Ledger as a safe, card-based page; remove prompt/alert and raw IDs | Paper Journal | M | **Done 2026-12-30:** server-rendered account cards, safe DOM JS, no browser dialogs, no inline user HTML; focused tests added |
| Vendor chart library locally | Platform | S | **Done 2026-12-30:** `lightweight-charts 4.2.0` stored under `app/static/vendor`; CSP is `script-src 'self'`; phase 6 tests updated |
| Build Home onboarding checklist and empty-state links | Onboarding | M | **Done 2026-12-30:** server-derived steps from tenant activity (paper account, signal review, Beacon AI question, trial); browser-verified card shows progress and links |
| Trial countdown banner on Home and Billing | Billing | S | **Done 2026-12-30:** server-computed days left for TRIALING; PAPER sees trial entry on Home; trial button handler restored |
| Show measured daily loss and drawdown usage; fill or explain correlation matrix | Risk | M | **Done 2026-12-30:** gauges read `AccountRiskLedger` daily loss and drawdown and explain when no row exists; correlation matrix is measured from stored candles with a legend and an explicit reason when data is missing or thin |
| Unified notification inbox and alert basics | Alerts | M | **Done 2026-12-30:** topbar inbox plus `/ui/alerts` Alerts center with category tabs, unread count, deep links, mark read / read all, snooze 1h and per-category mute stored server-side; automatic rule-based alert builder is Phase 1 |
| Signal card rationale + Ask Beacon AI why | Signals / AI | M | **Done 2026-12-30:** ticket and cross-pair cards show top strategy reasons; Ask Beacon AI why links to `/ui/companion?symbol=...&ask=...` and prefills/focuses the question |
| Fix remaining UI audit defects and finish Phase 8 checks | Platform | M | **Code done 2026-12-31; manual checks open:** one Home emergency halt control, browser `prompt`/`alert` removed from the audited pages, auto-trade status moved inline. Phase 8 real-device and Lighthouse checks remain manual checklist items (install, push, offline page, Lighthouse, keyboard, screen reader, contrast) that cannot run in this environment. |
| Finish referral hub polish (share actions, progress ring, terms) | Billing | M | **Done 2026-12-30:** progress ring, terms, copy code/link and WhatsApp, Telegram and X share actions are on Billing; the 10% renewal reward is earned at 10 confirmed referrals, applied at checkout and marked used on a paid invoice; reward audit events are recorded for confirmation, rejection, earn, apply and expiry; canceled paid plans reject pending referrals automatically; referral RLS tests pass |

### Phase 1 — Daily habit loop (30 to 90 days)

| Item | Area | Effort | Done when |
|---|---|---|---|
| Paper Journal upgrades: equity curve, P&L calendar, notes and tags, weekly review | Journal | L | **Done 2026-12-30:** stored ledger entries drive an equity curve, current-month P&L calendar, seven-day weekly review with best/worst trade and most-used tag, plus note/tag editing; values are server-computed and labelled simulated |
| Research Lab result page with charts, comparison and saved presets | Research | L | **Done 2026-12-30:** backtest runs now show summary cards, equity and drawdown charts, an out-of-sample trade list, trust and cost details; stored experiments can be compared side by side; form presets save and load in the browser; focused tests and browser checks pass |
| Alert builder with price, signal and event alerts plus quiet hours | Alerts | L | **Done 2026-12-30:** Alert rules (price/signal/event) with CRUD API, UI builder, delivery respecting quiet hours; tests cover CRUD, isolation, quiet hours, triggering |
| Desktop slide-over tickets and saved layout presets | Desktop UX | M | **Done 2026-12-30:** command center now has a slide-over trade ticket that opens without leaving the chart, plus browser-saved layout presets that show or hide watchlist, ticket, and lower dock regions; focused render and JS checks pass |
| Mobile bottom sheets, indicator sheet, full-screen chart, sticky trade bar | Mobile UX | L | **Done in code 2026-12-31:** bottom sheets, indicator sheet with FVG and Volume toggles, full-screen chart, and sticky trade bar exist. Phase 8 real-device checks remain manual and open; device tests are not verified. |
| Market Intelligence Today strip and calendar reminders | Intelligence | M | **Done 2026-12-30:** Today strip shows next event, currency strength leader/laggard, top anomaly and fresh news; calendar reminders now use per-tenant preferences (enable, importance, lead time), fire automatically during cycles within the lead window, and are configurable via /api/intelligence/preferences and the Market Intelligence page |
| Annual plan, plan comparison table, credit cost hints and credit ledger | Billing | M | **Done 2026-12-30:** annual plan variants, plan comparison table, credit cost hints and a tenant credit ledger API/UI are added |
| Referral hub with progress ring, reward rules and terms | Billing | M | **Done 2026-12-30:** progress ring, terms, copy/share actions, 100-credit referral bonus, and 10% renewal reward with earn/apply/expiry audit events and automatic rejection on canceled paid plans are implemented; focused referral tests pass |
| Members email invite and role matrix | Members | M | **Done 2026-12-30:** invites send email when SMTP is configured, with best-effort delivery and a fallback link; resend and expire-state polish added; a role permission matrix is shown; focused email tests pass with and without SMTP |
| Broker setup wizard and Setup health card | Admin | L | **Done 2026-12-30:** profile intake wizard and a setup health card show encryption, profile count, active profile and test results |

### Phase 2 — Depth and differentiation (90 to 180 days)

| Item | Area | Effort | Done when |
|---|---|---|---|
| SSE or WebSocket updates for prices, positions and notifications with polling fallback | Platform | L | **Done 2026-12-31:** `/api/stream` sends summary (`update`), `price` (from stored candles), and `notifications` events; `live-updates.js` updates status, positions, incidents, quote price and unread count, with polling fallback. |
| Verified track record share card with privacy control | Trust / Growth | M | **Done 2026-12-31:** revocable server share link with create/revoke API and public page `/share/track-record/{token}`; labels simulated results. |
| Strategy library and strategy fact sheet | Strategies | L | **Done 2026-12-31:** fact sheet shows per-strategy metrics, paper config comparison table, catalog presets and a Paper Ledger link. |
| Companion weekly recap, deep links, course progress ring and richer quizzes | AI / Education | L | **Done 2026-12-31:** deep links, grounded weekly recap, course progress ring on the Companion page, and quiz per-question feedback with explanations. |
| Natural-language paper strategy draft | AI / Research | L | **Done 2026-12-31:** deterministic draft validates catalog strategy, previews, and saves only on explicit action. |
| Risk history and stress-test card | Risk | M | **Done 2026-12-31:** daily snapshots are stored and shown as a 14-day table; the what-if stress test is server-computed per instrument and for all open exposure through `GET /api/risk/stress-test`, with a table on Portfolio Risk and no browser risk math (`tests/test_risk_stress.py`). |
| Parameter sweep and batch results comparison | Research | L | **Done 2026-12-31:** `/api/backtest/sweep` and a Research Lab form compare up to 10 parameter variants within quota. |
| Notification preference center and digest email | Platform | M | **Done 2026-12-30:** Account page controls categories, quiet hours and digest; backed by `/api/me/notification-preferences` |
| Goal tracker and review prompts | Engagement | M | **Done 2026-12-31:** informational tenant goals with account UI; no risk-limit override. |

### Phase 3 — Consider later

- Opt-in community ideas or leaderboard, only after moderation and compliance review.
- Broker history import/sync for journal completeness, only after security review and provider terms check.
- More languages and regional payment methods.
- Webhooks or personal API for alerts (Desk and Enterprise).

### 9.1 Phase 0 to 2 confirmation (2026-12-31)

Status: **Phases 0 to 2 are implemented in code. Automated confirmation is not yet a clean full-suite run.**

What was verified:

- Full suite from `v4/`: 1105 passed, 35 skipped, 1 failed in 707.79 seconds.
- The failure was `tests/test_app.py::test_backtest_mt5_batch_endpoint_returns_results`. Its shared fixture spent research credits across tests and did not refill them. The fixture now refills the research bucket to 5000 before each test.
- After the fixture fix, `tests/test_app.py` passed 42 tests. The focused risk stress, route security and web sign-in run passed 15 tests.
- The full suite was not run again after the fixture fix.
- The new stress test API and service are covered by `tests/test_risk_stress.py` and `tests/test_route_security_matrix.py`.
- The Portfolio Risk stress card was not viewed in a browser.

Open manual Phase 0 checks: real-device install, push, offline page, Lighthouse, keyboard, screen reader and contrast. These need real devices and a browser audit.

## 10. Metrics to watch

Track these server-side, without adding sensitive data to analytics payloads.

| Goal | Metric | Target direction |
|---|---|---|
| Activation | Share of new PAPER tenants that finish setup and one paper cycle within 24 hours | Up |
| Time to value | Median minutes from signup to first signal view and first companion question | Down |
| Engagement | Weekly active users who view Signals, Journal or Alerts | Up |
| Companion value | Share of companion sessions ending with a deep-link click or follow-up question | Up |
| Trial conversion | PAPER trial starts to paid Trader within 14 days | Up |
| Retention | D7 and D30 return rate for paper and paid users | Up |
| Mobile | Share of sessions on phones and completion rate of mobile capital actions | Up |
| Billing clarity | Support questions about credits, trial or limits | Down |
| Reliability | Stale-data events, failed alerts and chart load failures | Down |
| Quality | Lighthouse, accessibility findings and open device-checklist failures | Down |

Run small experiments on the checklist, trial banner copy, starter questions and annual pricing. Stop any pattern that needs dark UI or hidden limits.

## 11. Constraints and risks

- **Safety first.** The AI never trades. The browser never computes risk or PnL. Stale data stays marked. Order states stay separate.
- **No new frameworks.** Use FastAPI, Jinja, vanilla JS and the existing CSS tokens. New charts can use the already chosen Lightweight Charts library once vendored.
- **Tenant isolation.** Any new tenant table needs `tenant_id`, forced RLS and an entry in `app/services/rls_manifest.py`.
- **Provider cost.** Live updates and AI features must respect quotas, caching and rate limits so usage cost stays bounded.
- **Compliance.** Avoid income claims, copy-trading promises or public performance marketing without review. Label simulated results clearly.
- **Migration discipline.** One small migration per feature; keep downgrade and tests in the same change.
- **Uncommitted work.** The working tree also contains earlier Markdown reconciliation edits and the PAPER companion/trial changes. Keep this doc separate from code changes when committing.

## 12. Open research to verify before building

1. Confirm current competitor pricing, free-tier limits, trial lengths and mobile app availability on the listed source pages.
2. Review TradingView alert and chart features that are table stakes versus paid-tier only.
3. Confirm which TradeZella and Edgewonk journal features users mention most in reviews.
4. Confirm regulatory wording for track-record sharing and any leaderboard in target markets.
5. Check real-device results for iOS Safari PWA install, push behavior and safe-area layout.
6. Ask 5 to 10 PAPER users where they got stuck in the first session; use the answers to refine the checklist.

## 13. Recommended first step

Start with Phase 0. It improves trust, fixes visible rough edges and gives the new PAPER trial and AI Companion a clear path to value. The first three items to schedule are the Paper Journal rebuild, the Home checklist with trial entry, and the measured risk/usage fixes. These are small, testable and visible to every new user.


---

## Desktop density and visual hierarchy plan

Apply these principles to the Command Center and desktop workspace:

1. High-density information design: compact terminal bar and watchlist rows.
2. Progressive disclosure: summary first, details on demand.
3. Bento-style dashboard architecture: responsive card grid.
4. Visual-first UI: badges, sparklines, status dots over text.
5. Contextual data visualization: charts and gauges matched to data.
6. Minimalist information architecture: one summary, one workspace.
7. Responsive component design: 4 -> 2 -> 1 column reflow.
8. Micro-interaction design: subtle hover, focus, and loading states.
9. Adaptive visual hierarchy: system health and incidents first.
10. Spatial efficiency: remove duplicate panels and tighten spacing.

Implementation order: terminal bar and watchlist, workspace grid, progressive disclosure, micro-interactions. Check with desktop tests and manual resize.
