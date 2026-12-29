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

## Status (2026-12-29)
All six steps are done.

1. Done: `TradingService.check_fvg_sell_setup` fetches 4H and 15m candles
   with `get_market_candles` (100 bars each).
2. Done: `app/domain/strategy/fvg_sell_setup.py` `untested_4h_sell_fvgs`.
3. Done: `new_15m_sell_fvg_near` (tolerance 0.001 by default).
4. Done: `news_blocks` blocks when a major event is 0 to 60 minutes ahead.
   `NewsCalendarService` supplies the FOMC, CPI and NFP list, from the
   database when rows exist, else the static list.
5. Done: `run_fvg_sell_setup_for_tenants` in `app/services/bot_runtime.py`
   sends the alert through `operations.route_alert`. A sell trade runs
   `run_paper_cycle_for_symbol` only when `auto_trade_enabled` and the
   global FVG execution toggle are both on.
6. Done (2026-12-29): the new Administration "Conditions" tab has the
   "FVG sell setup condition" switch. It is stored per tenant in
   `tenant_runtime_state.fvg_sell_setup_enabled` (default off, migration
   `20261229_000061_fvg_sell_setup_toggle`). API: `GET` and `POST`
   `/api/fvg-sell-setup/settings`. The bot loop skips a tenant while the
   switch is off.

## Limits and next checks
- The news block reads the static/database calendar only. It does not fetch
  a live feed. The 60-minute window is fixed in `news_blocks` and does not
  read the `news_stand_aside_minutes_before` setting.
- The detector looks at the last closed 15m bar only. A setup that forms on
  an earlier 15m bar is not found.
- The 4H "untested" test marks a gap broken when any later candle's range
  overlaps the gap, not only its close.
- No backtest of the setup with real spreads yet. Run one before the
  condition goes beyond alerts.
