# Signal Engine Integration Plan

> **RECONCILED 2026-12-29.** The 2026-12-21 status below remains the behavioral record: Phase 0 done on live MT5 data with the target not met, Phase 4 per-pair auto-trade toggle done, Phase 1 veto and Phase 3 flip-exit paused/shadow-only, Phase 2 not started. Code change since then: `feature_engineering.py` has 46 base / 52 extended features (two zero-lag features added 2026-12-29), and the model file `artifacts/signal_model.pkl` is not present in this workspace, so the model cannot load here until it is restored or retrained. See `docs/ZERO_LAG_TREND_FEATURE.md` and `SIGNAL_ENGINE_PLAN.md`.

## Goal
Use the signal engine (direction + confidence, about 50% precision) with the
beacon strategies so trades are profitable and never give back profit or
close at a loss when the signal engine prediction was right. Also let users
turn off auto trading for one pair while they manage that open trade by hand.

## Status (2026-12-21)
- Phase 0 (quorum engine on recorded/live bars): **done on live MT5 data.**
  9,000 fresh EURUSDz H1 bars (2025-07-10 to 2026-12-21) were fetched from
  MT5 and evaluated in 1,000-bar segments (8,460 bars after warmup). Result:
  2 BUY and 2 SELL, 0.2 per 1,000 bars each. Target (10 BUY + 10 SELL per
  1,000 bars) is not met. The two-contributor quorum is the limit, as before.
  The 4 entries had average 5-bar forward return +0.113%, 50% win rate (n=4).
- Phase 4 (per-pair auto-trade toggle): done. Persisted to JSON file. Exposed
  via API and dashboard panel.
- Phase 1 (entry veto): code in place but **paused**. The veto lives in
  `_evaluate_execution_block_reason` and is shadow-only by default
  (`signal_engine_shadow_mode` defaults to True). It logs what it would do but
  does not block entries.
- Phase 3 (profit protection / flip-exit): code in place but **paused**.
  `PositionManagementService.plan` exits a profitable trade on a signal flip
  only when shadow mode is off; by default it logs only.
- Phase 2 (strategy tuning with signal direction): not started. The strategy
  engine still fires rarely on live MT5 bars (0.4 entries per 1,000 bars), so
  the signal engine cannot yet be evaluated as a gate.
- Shadow mode and model loading: done. `TradingService` loads
  `settings.signal_model_path` (default `./artifacts/signal_model.pkl`).
- Live backtest comparison (2026-12-21): on the last 1,000 live MT5 bars,
  baseline and signal-engine runs both gave 0 trades, 0.0% ROI and 0.0%
  drawdown. Signal-engine raw directions on those bars: 2 long, 17 short,
  772 flat, 209 warmup. Signal accuracy on 2,000 live bars: train 73.5%,
  validation 66.7%, out-of-sample 66.7% (5-bar horizon, 0.5 ATR).
  Harness: `scratchpad/bt_compare_live.py` and
  `scratchpad/live_signal_accuracy.py`.

## Current state
- `app/domain/strategy/signal_engine.py` emits long/short/flat with confidence.
- `app/domain/strategy/feature_engineering.py` is the shared feature module
  used by both training and the signal engine.
- `app/services/trading.py` loads the model, caches the last signal per symbol,
  and exposes the auto-trade toggle and shadow logging.
- `app/services/position_management.py` supports `signal_flipped` exit with a
  profit guard and shadow logging.
- The signal engine is wired into the auto cycle but acts only in shadow mode.

## Phase 1 - Gate entries with the signal engine (paused)
1. Load a model file in `TradingService` (done).
2. In `_evaluate_execution_block_reason`, for BUY/SELL entries, build the
   signal-engine features from the snapshot candle history and call the engine.
3. Block the entry when the signal engine disagrees with the trade direction
   or its confidence is below `min_confidence` (paused: shadow-only by default).
4. Keep existing risk gates. The signal engine only adds a veto, it does not
   open trades on its own.

## Phase 2 - Align strategy tuning with signal direction (not started)
Blocked on Phase 0 below. Needs the strategy engine to produce trades on
recorded bars before the signal engine can be measured as a gate.
1. Use the signal engine direction as a hint for each strategy module.
2. Tune strategy parameters (ADX, lookback, thresholds) per pair so entries
   only fire when the signal engine agrees.
3. Add a per-pair confidence floor from the signal engine to the EV gate.

## Phase 3 - Profit protection on correct predictions (paused)
1. When the signal engine predicted the move correctly, do not close the
   trade early on a normal pullback.
2. Use a trailing stop that only tightens, never widens, after profit.
3. If the signal engine flips, exit at the next bar close (profit guard:
   only exits when `r_multiple > 0`).

## Phase 4 - Per-pair auto-trading deactivation (done)
1. Add a per-symbol auto-trade toggle mirroring the live-order toggle (done).
2. When off for a pair, skip new entries for that pair but keep managing the
   open trade (stops, targets, trailing) (done).
3. Expose toggle state and setter in `TradingService` and the API (done).

## Phase 0 - Get the strategy engine to produce trades on recorded bars (done on live MT5 data)
Before re-evaluating the signal engine, the quorum engine must fire regularly
on real data.
1. Confirmed default parameters: trend-following min_adx 25.0 (module band
   25-35), mean-reversion z 2.5 / max_adx 18.0, momentum min_agree 1,
   sentiment-bias min_bias 0.25, news_sentiment_bias "-0.6". No governance
   block is active by default.
2. Ran the quorum engine on live MT5 EURUSDz H1 bars: 9,000 bars in nine
   1,000-bar segments (8,460 evaluated after 60-bar warmup). Result: 2 BUY,
   2 SELL, 0.2 per 1,000 bars each. Contributors were pairs: breakout +
   momentum (BUY), and momentum + breakout or sentiment-bias (SELL).
3. Target of 10 BUY and 10 SELL per 1,000 bars is not met. Earlier tests
   lowering agreement to 0.25 did not change counts. Lowering the contributor
   minimum to 1 raised count to 313 trades over 12 months with -0.001% average
   PnL, so it was reverted to 2. No rule changed.
4. Recorded in `STRATEGY_TUNING_GUIDE.md` (Phase 0 live MT5 results).
   Scripts: `scratchpad/fetch_live_phase0.py` and `scratchpad/phase0_live.py`.
   Live data: `data/recorded/eurusdz_live_h1_9000.json`.

## Implementation order
- Phase 0 (strategy tuning) is done on live MT5 data; target not met.
- Then Phase 1 hard veto (still paused: Phase 0 shows no profit-lift evidence).
- Then Phase 3 flip-exit (still paused, shadow-only).
- Phase 4 is done; Phase 2 is blocked until entries are frequent enough.

## Success check
- Auto-trade toggle blocks new entries for the chosen pair only.
- Open trades for that pair still get stop/target management.
- Signal engine gate blocks conflicting entries without changing other gates
  (shadow mode only until Phase 0 completes).
- Shadow-mode logs show what the veto and flip-exit would do.
- A backtest on recorded bars shows whether the veto and flip-exit improve
  net profit before they are enabled.

## Settings
- `signal_model_path` (default `./artifacts/signal_model.pkl`)
- `auto_trade_state_path` (default `./artifacts/auto_trade_disabled.json`)
- `signal_engine_shadow_mode` (default True)
EOF
echo done