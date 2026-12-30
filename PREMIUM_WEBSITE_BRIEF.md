# Beacon — Premium Website Brief (working reference)

**How to use this file.** This is the brief for the Beacon marketing website. Before you
say a website task is finished, read this file and check the work against it, section by
section. Section 19 holds the checklist. If a change asked for elsewhere would break a
rule in this file, do not make that change. Say what conflicts and ask.

**Where it lives.** `v4/PREMIUM_WEBSITE_BRIEF.md`. Keep it in the repo.

**Host, corrected 2026-12-14.** The original section 17 named Render. The web tier now runs
on Fly.io (`beacon-go4wealth.fly.dev`, region `fra`), with Netlify in front. Section 17 was
updated to match. No other rule changed.

**Pricing correction, 2026-12-30.** The current code (`app/services/plans.py`, reconciled with
`docs/CREDIT_MEMBERSHIP_PLAN.md`) sets `TRADER` to $15/month (1500 cents) with a 1,000-credit
monthly allowance; `PAPER` is free, `DESK` is $149/month, `ENTERPRISE` is custom. The $49
`TRADER` text in sections 11 and 19 is superseded.

**Homepage cuts, 2026-12-14.** At the owner's request the homepage was cut hard. The six-card
platform summary (section 5) was removed; the sections below it carry the same facts with more
detail. The four trust cards (section 12) became three short cards. The FAQ (section 13) went
from twelve questions to eight, and one answer now covers AI and machine learning. The team
section (section 10) stays but short: roles and workspace separation only. The payment gateway
list left the pricing note (section 11). The final call to action (section 14) is one line and
one button. AI and machine-learning language is presented as implemented features; the owner
confirmed these features will exist before the product ships to end users. Sections 5, 12, 13
and 19 below were updated to match.

---

## 1. ROLE

Act as a world-class SaaS product designer, senior UI/UX designer, fintech brand strategist and frontend architect.

Your task is to design a sophisticated, visually impressive, conversion-focused marketing website for **Beacon**, a multi-user algorithmic Forex trading platform built for MetaTrader 5 (MT5).

The website must communicate institutional-grade engineering, intelligent automation, transparency, reliability and professional trading infrastructure.

This is not a generic Forex signals website, cryptocurrency landing page or trading bot promotional website.

Beacon is a serious trading technology platform with strategy research, backtesting, portfolio management, automated execution, risk management, team collaboration and subscription-based access.

The design should resemble a premium financial technology company.

## 2. BRAND IDENTITY

Brand name: Beacon

Primary positioning:
"Intelligent Trading. Engineered for Precision."

Alternative headline:
"Your Trading Strategies. One Intelligent Platform."

Brand personality:
- Professional
- Intelligent
- Reliable
- Technologically advanced
- Transparent
- Precise
- Modern
- Confident

### Visual identity

Create a distinctive visual language.

Primary background: #080D18
Secondary background: #0D1423
Card background: #111B2D
Primary accent: #3978FF
Secondary accent: #36D9E8
Primary text: #F5F7FC
Secondary text: #929EB3
Borders: rgba(255,255,255,0.08)

Typography:
- Primary: Inter or Geist.
- Large, bold, elegant headings.
- Highly readable body text.
- Monospaced typography for trading metrics and numerical data.

Use subtle blue gradients, soft ambient lighting, glass-like dashboard elements and carefully controlled shadows.

Avoid excessive gradients, unnecessary neon effects, generic stock photography and cluttered layouts.

## 3. NAVIGATION

Create a sophisticated sticky navigation bar.

Left:
- Beacon logo and wordmark.

Center:
- Platform
- Features
- Strategy Research
- Pricing
- Documentation

Right:
- Sign In
- Get Started (prominent blue CTA)

Navigation should have a transparent dark background that becomes slightly more opaque when scrolling.

On mobile, use an elegant responsive navigation menu.

## 4. HERO SECTION

Create an exceptional first impression.

Use a two-column layout.

### Left column

Small eyebrow:
ALGORITHMIC TRADING INFRASTRUCTURE

Main headline:

"Trade Smarter.
Build Strategies.
Stay in Control."

Supporting description:

"Beacon brings intelligent trading strategies, advanced research, portfolio management and automated MetaTrader 5 execution together in one powerful platform."

Primary CTA:
Get Started

Secondary CTA:
Explore the Platform

Below the buttons:
"Start free with Paper trading. Upgrade when you're ready."

Add three concise value propositions:
- Advanced Strategy Research
- Intelligent Risk Management
- Automated MT5 Execution

### Right column

Create a beautiful, realistic trading dashboard preview.

The dashboard should display:

Top metric cards:
- Account Equity
- Today's P&L
- Active Strategies
- Open Positions

Main visualization:
- Professional equity curve chart.
- Portfolio performance chart.
- Strategy allocation visualization.

Side panels:
- Active trading strategies.
- Market signals.
- Recent execution activity.
- Risk exposure.

Use realistic sample data clearly identified as illustrative.

The dashboard must look like an actual sophisticated financial application, not a decorative graphic.

Add subtle animation to chart lines, metric counters and dashboard elements.

## 5. PLATFORM INTRODUCTION — REMOVED 2026-12-14

Removed. The six feature cards repeated the lifecycle, analytics, risk, MT5 and team sections
below them. The hero value list now names the AI capabilities: AI Strategy Research,
Machine-Learning Risk Models, Automated MT5 Execution. Navigation "Features" links point to
the research section (`#research`).

## 6. STRATEGY DEVELOPMENT LIFECYCLE

This should be one of the most visually distinctive sections.

Headline:
"Every Strategy Earns Its Place."

Description:
"Beacon uses a structured strategy development and deployment process designed to encourage evidence-based trading decisions."

Create a horizontal or interconnected five-stage workflow.

STAGE 01 — RESEARCH
Develop and investigate trading strategies.

STAGE 02 — BACKTESTING
Evaluate historical performance and trading behaviour.

STAGE 03 — VALIDATION
Test robustness through walk-forward analysis, Monte Carlo simulations and reliability checks.

STAGE 04 — PAPER TRADING
Observe strategy performance in a simulated trading environment.

STAGE 05 — ACTIVE
Approve strategies for live execution after satisfying the required conditions.

Use connecting lines, stage indicators and distinctive icons.

Make the workflow visually engaging and easy to understand.

Emphasize that a strategy must demonstrate value to the overall portfolio before being approved for live deployment.

## 7. ADVANCED RESEARCH AND ANALYTICS

Headline:
"Don't Just Test Strategies. Understand Them."

Description:
"Go beyond basic historical performance with research tools designed to evaluate strategy robustness."

Create a large analytics dashboard preview featuring:

- Historical backtest results.
- Walk-forward performance.
- Monte Carlo simulation ranges.
- Drawdown analysis.
- Risk-adjusted returns.
- Strategy reliability assessment.
- Portfolio contribution.

Show sophisticated charts, distribution graphs and analytical visualizations.

Use realistic illustrative metrics without implying guaranteed returns.

## 8. RISK MANAGEMENT

Headline:
"Control Is Built Into Every Trade."

Description:
"Beacon integrates risk checks and execution safeguards into the trading workflow."

Create a visually impressive section featuring:

- Pre-trade risk validation.
- Entry, stop-loss and take-profit planning.
- Position and exposure monitoring.
- Emergency trading halt.
- Controlled order execution.

Include a highlighted feature:

EMERGENCY HALT

"Stop new entries when conditions require intervention while preserving the ability to manage and close existing positions."

Visually represent this with a trading control panel showing:
- New entries: HALTED
- Existing positions: MANAGED
- Exit operations: ENABLED

This distinction is important. Do not portray emergency halt as disabling all trading activity or blocking exits.

## 9. META TRADER 5 INTEGRATION

Headline:
"Connected to MetaTrader 5. Engineered for Controlled Execution."

Description:
"Beacon connects your trading intelligence to MetaTrader 5 through a dedicated Windows execution worker, keeping broker connectivity and order execution separate from the web application."

Create a clean architecture illustration showing:

USER
↓
BEACON WEB APPLICATION
↓
SECURE JOB QUEUE
↓
MT5 WINDOWS WORKER
↓
METATRADER 5
↓
BROKER

Use connected nodes, subtle animated data flows and clean technical illustrations.

Highlight:
- Dedicated execution worker.
- Queued trading instructions.
- Separated web and execution responsibilities.
- Automated order processing.

Do not suggest that the browser or web server directly connects to brokers to execute orders.

## 10. TEAM AND WORKSPACE MANAGEMENT

Headline:
"One Platform. Multiple Traders. Complete Visibility."

Description:
"Organize trading operations with dedicated workspaces, team permissions and centralized management."

Show a workspace dashboard with:
- Workspace management.
- Member invitations.
- Four access roles.
- Personal API keys.
- In-app notices.
- Push notifications.
- PWA installation support.

Use a realistic team management interface preview.

**Shortened 2026-12-14.** The preview keeps the four roles and workspace separation only.
Invitations, in-app notices, push notifications and PWA install cards were removed as low
relevance for solo traders. Most plans allow one member.

## 11. PRICING SECTION

Headline:
"Choose Your Trading Environment."

Description:
"Start with paper trading and unlock more advanced capabilities as your operation grows."

Create four attractive pricing cards.

PAPER — FREE
For exploring Beacon and developing strategies.

TRADER — $15/month
For individual traders looking for advanced trading tools.
(With a 1,000-credit monthly allowance; see `docs/CREDIT_MEMBERSHIP_PLAN.md`.)

DESK — $149/month
For traders and teams managing more advanced operations.

ENTERPRISE — CUSTOM
For organizations requiring customized access and commercial arrangements.

Each card should have:
- Plan name.
- Price.
- Short description.
- Feature list.
- CTA button.

Make Trader or Desk the visually emphasized recommended plan, without inventing unsupported features.

Include a comparison table beneath the cards.

Clearly communicate that plan entitlements determine access to members, profiles, research runs and live trading capabilities.

Payment providers supported (not listed on the homepage since 2026-12-14):
- Stripe
- Paystack
- Coinbase
- Custom payment gateway

Do not invent unlimited usage, guaranteed returns or unsupported subscription benefits.

## 12. TRUST AND TRANSPARENCY

Headline:
"Built Around Discipline, Not Promises."

Create three short trust-focused cards (merged from four on 2026-12-14; the old titles repeated
the lifecycle, MT5, risk and portfolio sections):

01 — CHECKED BEFORE IT TRADES
Every strategy passes research, backtest, validation, and paper trading first. Beacon judges it
by its value to your whole portfolio.

02 — YOUR BROKER STAYS SEPARATE
The web app never talks to your broker. A worker on your Windows computer sends orders to
MetaTrader 5.

03 — RISK CONTROLS ON EVERY TRADE
Each trade gets pre-trade checks, stop-loss and take-profit plans, and an emergency halt that
stops new entries only.

Include an appropriate financial risk disclaimer.

Never promise profits, guaranteed returns, risk-free trading or investment success.

## 13. FAQ

Create an elegant accordion interface.

Eight questions (cut from twelve on 2026-12-14; "What is Beacon?", MT5 compatibility and the
Windows requirement merge into one answer, and backtesting versus paper trading merges into the
validation answer):

- What is Beacon?
- Does Beacon use AI and machine learning?
- Do I need a Windows computer to execute trades?
- How does automated trading work?
- What is strategy validation?
- How does Beacon protect my trading operations?
- What subscription plans are available?
- Does Beacon guarantee trading profits?

Answers should be concise, transparent and technically accurate.

## 14. FINAL CALL TO ACTION

Use a visually striking dark gradient section.

Headline:

"Your Next Trading Evolution Starts Here."

One line and one button (shortened 2026-12-14; the old description line repeated the hero):

CTA:
Get Started for Free

Include a subtle glowing Beacon brand symbol.

## 15. FOOTER

Create a sophisticated multi-column footer.

Column 1:
Beacon logo and description.

Column 2 — Platform:
- Overview
- Features
- Strategy Research
- Pricing

Column 3 — Resources:
- Documentation
- Getting Started
- FAQ
- Support

Column 4 — Legal:
- Terms of Service
- Privacy Policy
- Risk Disclosure

Bottom:
Copyright © 2026 Beacon. All rights reserved.

Include:
"Trading foreign exchange involves significant risk. Past performance does not guarantee future results."

## 16. DESIGN AND INTERACTION REQUIREMENTS

The entire website should feel like a premium fintech SaaS product.

Implement:

- Fully responsive layouts.
- Smooth scrolling.
- Sticky navigation.
- Elegant hover interactions.
- Subtle entrance animations.
- Animated dashboard charts.
- Interactive pricing cards.
- Functional FAQ accordions.
- Mobile-friendly navigation.
- Consistent spacing and typography.
- Accessible colour contrast.
- Fast-loading components.
- Clear CTA hierarchy.

Avoid:
- Generic AI-generated landing page aesthetics.
- Excessive rounded cards.
- Unnecessary animations.
- Excessive gradients.
- Fake testimonials.
- Fake customer logos.
- Unsupported trading performance claims.
- Unsubstantiated security certifications.
- Cryptocurrency-style visual clutter.

## 17. TECHNICAL IMPLEMENTATION CONSTRAINTS

IMPORTANT: This is primarily a marketing website design task.

The existing Beacon application uses:

- FastAPI.
- Jinja server-rendered templates.
- Plain JavaScript.
- SQLAlchemy.
- Alembic.
- PostgreSQL in production.
- SQLite for local development.

Do not redesign the application architecture or introduce an unnecessary frontend framework.

The marketing pages should integrate naturally with the existing FastAPI/Jinja application.

Use:
- Semantic HTML5.
- Modern CSS.
- Plain JavaScript.
- Reusable Jinja components and template inheritance.
- Lightweight charting libraries where needed.

Maintain compatibility with the existing application.

The deployment environment includes:
- Docker.
- Fly.io for the web tier (`beacon-go4wealth.fly.dev`, region `fra`, one 512 MB Machine).
- Netlify as the frontend-facing layer.
- Supabase PostgreSQL.
- beacon.go4wealth.org.

Do not create a separate frontend deployment architecture that conflicts with the existing infrastructure.

## 18. FINAL DESIGN OBJECTIVE

Deliver a visually exceptional, conversion-focused website that makes Beacon look and feel like a serious, established algorithmic trading technology company.

The first impression should communicate:

"This is more than a trading bot. This is a complete environment for researching, managing, validating and executing algorithmic trading strategies."

Prioritize visual hierarchy, professional financial dashboards, precise messaging, intuitive navigation and a premium user experience.

The final result should be comparable in design quality to leading fintech and professional trading SaaS platforms.

## 19. COMPLETION CHECKLIST

Check each line before you call a website task done. If a line cannot be met, say so and
stop, do not work around it.

**Structure**
- [ ] Sticky navigation with Platform, Features, Strategy Research, Pricing, Documentation.
- [ ] Sign In and a blue Get Started button.
- [ ] Hero in two columns, with the eyebrow, headline, two CTAs and three value points (AI Strategy Research, Machine-Learning Risk Models, Automated MT5 Execution).
- [ ] Platform summary removed 2026-12-14 (it repeated the sections below it). Hero value list names the AI capabilities.
- [ ] Five-stage strategy lifecycle, wired as one flow.
- [ ] Research and analytics section with the listed charts.
- [ ] Risk section with the emergency halt panel: entries halted, positions managed, exits enabled.
- [ ] MT5 architecture diagram with the six nodes in order, user on top, broker at the bottom.
- [ ] Short team and workspace section: four roles and workspace separation only (preview cards cut 2026-12-14).
- [ ] Four pricing cards, then a comparison table.
- [ ] Three short trust cards and a risk disclaimer (merged 2026-12-14).
- [ ] FAQ accordion with the eight questions in section 13, including the AI and machine-learning answer.
- [ ] Final call to action with the beacon symbol.
- [ ] Four-column footer with the copyright and the risk line.

**Brand**
- [ ] The exact colours in section 2.
- [ ] Inter or Geist, plus a monospaced face for numbers.
- [ ] Sample dashboard data marked as illustrative.

**Honesty**
- [ ] No profit promises, no guaranteed returns, no fake clients, no invented features. AI and machine-learning claims are owner-confirmed shipped features (2026-12-14).
- [ ] Pricing matches `app/services/plans.py`. PAPER free (100 trial credits), TRADER $15 (1,000 credits), DESK $149 (6,000 credits), ENTERPRISE custom.
- [ ] The web tier never appears to talk to a broker directly.
- [ ] Emergency halt is shown as stopping new entries only.

**Technical**
- [ ] FastAPI and Jinja templates, plain JavaScript, no new frontend framework.
- [ ] Template inheritance used, not copied markup.
- [ ] Semantic HTML5, accessible contrast, keyboard-friendly accordion and menu.
- [ ] Works with the current Docker image on Fly.io and the Netlify proxy.
- [ ] Pages load without a JavaScript error in the console.

**No regress**
- [ ] Existing app routes, auth, tenant checks and tests still pass.
- [ ] `pytest -q` is green.
- [ ] No secret or `.env` file is committed.
