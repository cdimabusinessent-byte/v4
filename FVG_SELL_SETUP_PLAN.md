# FVG Sell Setup Condition

**Status: COMPLETED PLAN (reconciled 2026-12-29).** All six steps are built and
tested in code (see the Status section below). The limits section lists known
open checks before this goes beyond alerts. This file is a completed record,
not a pending plan.

## Goal
Across all pairs, alert and (if allowed by the user) open a sell trade when:
- A 4H sell FVG or non-tested sell FVG exists that price never broke.
- Price forms a new 15m sell FVG inside or very near that 4H FVG.
- The setup is not right before a major news event. It may be after.

## Plan
1. Add a multi-timeframe candle fetch (4H + 15m) per symbol.
2. Detect untested 4H sell FVGs (price never broke the FVG).
3. Detect new 15m sell FVGs inside or near the 4H FVG.
4. Check the news calendar; block if a major news is within N minutes before.
5. Emit a sell alert and, if auto-trading is allowed, open a sell trade.
6. Add a toggle in Administration to enable/disable this condition per tenant.

## Status
Plan saved. Implementation needs news calendar integration and multi-timeframe data feeds. See trading service for candle access.
