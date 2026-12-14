# Beacon — Premium Website Brief (working reference)

**How to use this file.** This is the brief for the Beacon marketing website. Before you
say a website task is finished, read this file and check the work against it, section by
section. Section 19 holds the checklist. If a change asked for elsewhere would break a
rule in this file, do not make that change. Say what conflicts and ask.

**Where it lives.** `v4/PREMIUM_WEBSITE_BRIEF.md`. Keep it in the repo.

**One fact is out of date.** Section 17 names Render as the host. The web tier now runs on
Fly.io (`beacon-go4wealth.fly.dev`, region `fra`), with Netlify in front. The rest of
section 17 still holds. Read "Render" as "the current container host".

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

## 5. PLATFORM INTRODUCTION

Headline:
"Everything Your Trading Workflow Needs."

Description:
"From strategy research to live execution, Beacon provides an integrated environment for managing your entire algorithmic trading operation."

Create six feature cards:

### Intelligent Trading
RSI-driven trading signals with multi-timeframe analysis across six timeframes, from M1 to D1.

### Advanced Research
Backtesting, walk-forward analysis, Monte Carlo simulations and strategy reliability assessment.

### Portfolio Intelligence
Evaluate strategies based on their contribution to overall portfolio performance, diversification and risk.

### Automated Execution
Connect MetaTrader 5 through a dedicated Windows execution worker.

### Risk Management
Pre-trade risk checks, controlled order execution, stop-loss and take-profit planning, and emergency trading controls.

### Team Collaboration
Manage workspaces, members, invitations, permissions and trading operations from one platform.

Use elegant icons and interactive hover effects.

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

## 11. PRICING SECTION

Headline:
"Choose Your Trading Environment."

Description:
"Start with paper trading and unlock more advanced capabilities as your operation grows."

Create four attractive pricing cards.

PAPER — FREE
For exploring Beacon and developing strategies.

TRADER — $49/month
For individual traders looking for advanced trading tools.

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

Payment providers supported:
- Stripe
- Paystack
- Coinbase
- Custom payment gateway

Do not invent unlimited usage, guaranteed returns or unsupported subscription benefits.

## 12. TRUST AND TRANSPARENCY

Headline:
"Built Around Discipline, Not Promises."

Create four trust-focused cards:

01 — STRUCTURED STRATEGY APPROVAL
Strategies pass defined research and validation stages before activation.

02 — EXECUTION SEPARATION
Broker connectivity and order execution are handled by a dedicated Windows worker.

03 — RISK-AWARE OPERATIONS
Pre-trade checks and emergency controls help manage trading exposure.

04 — PORTFOLIO-LEVEL EVALUATION
Strategies are evaluated based on their contribution to the broader portfolio.

Include an appropriate financial risk disclaimer.

Never promise profits, guaranteed returns, risk-free trading or investment success.

## 13. FAQ

Create an elegant accordion interface.

Questions:

- What is Beacon?
- Is Beacon compatible with MetaTrader 5?
- Do I need a Windows computer to execute trades?
- How does automated trading work?
- What trading strategies does Beacon support?
- What is strategy validation?
- What is the difference between backtesting and paper trading?
- Can I manage multiple trading strategies?
- How does Beacon protect my trading operations?
- What subscription plans are available?
- Can I manage a team?
- Does Beacon guarantee trading profits?

Answers should be concise, transparent and technically accurate.

## 14. FINAL CALL TO ACTION

Use a visually striking dark gradient section.

Headline:

"Your Next Trading Evolution Starts Here."

Description:

"Research smarter. Validate strategies. Manage risk. Execute with Beacon."

CTA:
Get Started for Free

Secondary:
Explore the Platform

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
- Render. *(Out of date: the web tier now runs on Fly.io, `beacon-go4wealth.fly.dev`, region `fra`. Netlify stays in front.)*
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
- [ ] Hero in two columns, with the eyebrow, headline, two CTAs and three value points.
- [ ] Platform section with exactly six feature cards, using the given copy.
- [ ] Five-stage strategy lifecycle, wired as one flow.
- [ ] Research and analytics section with the listed charts.
- [ ] Risk section with the emergency halt panel: entries halted, positions managed, exits enabled.
- [ ] MT5 architecture diagram with the six nodes in order, user on top, broker at the bottom.
- [ ] Team and workspace section with a management preview.
- [ ] Four pricing cards, then a comparison table.
- [ ] Four trust cards and a risk disclaimer.
- [ ] FAQ accordion with all twelve questions.
- [ ] Final call to action with the beacon symbol.
- [ ] Four-column footer with the copyright and the risk line.

**Brand**
- [ ] The exact colours in section 2.
- [ ] Inter or Geist, plus a monospaced face for numbers.
- [ ] Sample dashboard data marked as illustrative.

**Honesty**
- [ ] No profit promises, no guaranteed returns, no fake clients, no invented features.
- [ ] Pricing matches `app/services/plans.py`. PAPER free, TRADER $49, DESK $149, ENTERPRISE custom.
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
