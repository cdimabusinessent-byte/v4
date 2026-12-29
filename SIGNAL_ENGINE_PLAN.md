# Signal-Engine Plan: High-Precision Trend Detection

> **RECONCILED 2026-12-29.** The status block below is from 2026-12-21 and the code has moved ahead: `app/domain/strategy/signal_engine.py` exists; `app/domain/strategy/feature_engineering.py` now has 46 base / 52 extended features (two causal zero-lag features added 2026-12-29, see `docs/ZERO_LAG_TREND_FEATURE.md`); and this workspace has **no `artifacts/` directory** or `signal_model.pkl`, so the model file is not present here and the retrain/walk-forward is blocked. Signal-engine gating stays shadow-only by default. The "New (not yet): v4/app/domain/strategy/signal_engine.py" line near the end is historical.

## Status (2026-12-21, signal-engine tuning)
- Signal engine module, shared feature engineering, model file, and
  `SignalEngine` loading are complete.
- Integration with `TradingService` is done but shadow-only by default.
- Tuning on 30,000 live MT5 EURUSDz H1 bars (4 walk-forward windows,
  5-bar horizon, 0.5 ATR) found that the old 64.8% accuracy came from a model
  trained on overlapping earlier data. Honest walk-forward accuracy is about
  36-41% for this target; single features top out near 41%.
- New default settings: RandomForest depth 10 / leaf 30, trained on 44 causal
  features (31 redundant hour/day one-hot features removed) and the same
  H=5 / 0.5 ATR labels, `MIN_CONFIDENCE = 0.45`, model
  saved to `artifacts/signal_model.pkl` by `scratchpad/train_signal_model.py`.
- Walk-forward result (4 windows): 591 long, 2,327 short, 23,275 flat;
  2,918 directional signals, 1,154 accurate (39.5%). Windows: 37.3%, 40.5%,
  39.2%, 43.5%. Fair baseline (GradientBoosting, threshold 0.55, causal
  retrain): 1,266 signals at 35.8%.
- LuxAlgo-style indicator test: 23 causal SMC/sweep/FVG/ADX/Stochastic/CCI/
  SuperTrend/POC features did not improve walk-forward accuracy. None were
  added; see `CHANGELOG.md` for the measured results.
  Windows: Win1 37.3%, Win2 40.9%, Win3 39.9%, Win4 40.1%.
- Live MT5 validation done: 2,000 fresh EURUSDz H1 bars gave 2 long and
  17 short signals on the last 1,000 bars. Accuracy (5-bar horizon, 0.5 ATR):
  train 73.5%, validation 66.7%, out-of-sample 66.7% (small samples, old model).
- Backtest comparison on the last 1,000 live bars shows 0 trades for both
  baseline and signal engine, because the two-contributor strategy quorum
  rarely agrees on one bar.
- Phase 0 on live MT5 data is complete: 9,000 bars gave 2 BUY and 2 SELL
  entries (0.2 per 1,000 bars each). The 10 BUY + 10 SELL target is not met.
  Phase 1 hard veto and Phase 3 flip-exit stay paused (shadow-only).
- Phase 2 (strategy tuning with signal direction) is still blocked until the
  quorum produces enough entries to measure expectancy.

## Goal
Build a separate **signal engine** layer that detects a tradable trend (long or
short) with high precision. It may abstain (flat) when unsure. It is tested
directly against candle data, not through the live strategy configuration.
Entry and exit rules are tuned only after the signal engine is validated.

## Label design (Stage 1 - done)
- For each bar t, forward return over H = 5 bars, measured in ATR units.
- long: forward return >= +0.5 ATR
- short: forward return <= -0.5 ATR
- flat: anything in between (noise)
- Labels on EURUSDz 6m H1: 1,416 long, 1,611 short, 1,408 flat (4,435 bars).
- Labels on EURUSDz 3.4y H1: 7,041 long, 7,095 short, 6,799 flat (20,935 bars).
- Labels on GBPUSDz 1y H1: 3,265 long, 3,374 short, 3,296 flat (9,935 bars).

## v2 feature set (31 features, tested)
Original (v1, 18 features): distance to EMA20/EMA50, EMA slopes, MACD histogram
and change, RSI and change, ATR ratio and change, 1/3/5-bar returns, body,
upper/lower wick, distance to VWAP, trend strength.

New in v2:
- Higher-timeframe 4H and daily EMA slopes.
- Efficiency ratio (Kaufman) over 10 bars.
- Swing high count (higher-high ratio over 10 bars).
- Price percentile in the 20-bar range.
- Bollinger bandwidth (20 bars).
- RSI divergence flag.
- Consecutive direction count.
- Session hour (sin/cos).
- Volume ratio (20-bar) and return sign consistency.

## Walk-forward results
### Hand-crafted single features and combos (EURUSDz 6m)
- Best single features: body (39.2%), macd (37.6%).
- Best 2-feature combo: macd+body (41.6% overall; W1 47.0%, W2 37.0%, W3 41.0%).
- 3-feature combos did not beat the best 2-feature combo.
- Short side is more accurate than long side.

### Learned model (v1 features, EURUSDz 6m)
- W2/W3 out-of-sample: 36-38%. Overfit W1. Did not beat 42%.

### Learned model (v2 features, EURUSDz 6m, clean W1 split)
- W1 clean: ~34% (baseline 35%). Earlier 58% was leakage.
- W2: 40-42% base; short side 48-50% with confidence >= 0.6-0.7.
- W3: 43-45% base; short side 50-57% with confidence >= 0.6.

### Learned model (v2 features, EURUSDz 3.4y H1, 6 windows)
- Base precision: overall 44-47% (baseline 34-37%), long 39-48%, short 40-52%.
- With confidence >= 0.5: 50%+ in most windows for both directions
  (e.g. Win5 long 71.5%, Win6 short 68.0%; Win3 short 70.3% at >= 0.6).

### Learned model (v2 features, GBPUSDz 1y H1, 4 windows)
- Base precision: overall 39-45% (baseline 34-35%).
- With confidence >= 0.5: reaches 50%+ only in some windows
  (Win2 long 52.0%, Win3 short 56.5%).
- Win1 and Win4 stay under 50% even at confidence >= 0.5.

## Threshold and abstention tuning (EURUSDz 3.4y)
- th=0.45: long avg 52.2%, short avg 52.7%; ~54-61 signals/month.
- th=0.50: long avg 57.2%, short avg 57.8%; ~21-33 signals/month per direction.
- th=0.60: long avg 74.7%, short avg 73.8%; drops to 1.8-3.4 signals/month
  in some windows.
- At th=0.50, signals are 42-66 per month total (both directions). The model
  abstains on ~88-92% of bars.
- No single threshold passed 50%+ in all 6 windows. Win2 short was the blocker
  (42.0%), and long Win1/Win2 were also below 50%.

## Win2 short diagnosis (bars 3550-7040)
- Win2 had a 3.3% upward drift. Long labels (1,222) outnumbered short labels
  (1,068); the base short rate was only ~30%.
- Hour of day was the strongest separator. Short signals in hours 0-3 UTC had
  0-28% precision. Hours 12-13 UTC had 62-64%; hour 5 had 55%.
- Trend context (ema20 vs ema50) and ret20 filters did not help (36-44%).
- The model fired shorts against the drift during the Asian session.

## Session filter fix (short signals only, th=0.50, all 6 windows)
- h11-18 UTC: Win1 50.0% (19.8/mo), Win2 50.5% (15.1/mo), Win3 62.1%
  (13.9/mo), Win4 59.1% (9.9/mo), Win5 64.2% (7.9/mo), Win6 73.6% (13.0/mo).
- h12-18 UTC: Win1 50.0% (15.1/mo), Win2 56.9% (9.7/mo), Win3 62.5%
  (10.6/mo), Win4 58.5% (7.9/mo), Win5 65.1% (6.4/mo), Win6 78.1% (9.6/mo).
- h5-18, h7-21, and h4-13 filters did not fix Win2 (44-46%).
- Best balanced filter: h11-18 UTC. Short precision is 50%+ in all 6 windows
  (50.5-73.6%) with ~8-20 signals/month.

## Caveats before engine work
- The h11-18 session filter was chosen after seeing Win2, so it carries some
  selection risk. It also helped other windows, which supports it, but it needs
  out-of-sample confirmation on another pair or timeframe.
- The long side was not improved by the session filter. Long Win1/Win2 are
  still below 50% at th=0.50.
- Precision is not consistent on GBPUSDz (weaker than EURUSDz).
- All results are from H1 EURUSDz/GBPUSDz only. No 15m, 4h, or 1d test yet.
- Labels use a fixed 5-bar horizon and 0.5 ATR threshold. Results depend on
  that choice; it has not been swept.

## What worked
- v2 features raised out-of-sample base precision from ~36-38% to ~40-47%.
- Confidence thresholding lifts precision to 50%+ on EURUSDz (3.4y) in most
  windows and on GBPUSDz in some windows.
- Short side is consistently more reliable than long side.
- Longer history (3.4y) gives more stable precision than the 6-month sample.
- HTF slopes, Bollinger bandwidth, volume ratio, and session hour are top
  features by importance.

## What failed
- Hand-crafted single features and combos top out at ~42% precision.
- Trailing stop, time stop, and fixed TP did not turn combo signals into
  positive expectancy (even at 2 bp cost and 1.5R/2R targets).
- Learned v1 model overfit and failed out-of-sample.
- The 6-month W1 result (58%) was leakage; clean split gives ~34%.
- Precision is not consistent on GBPUSDz (weaker than EURUSDz).

## Most valuable next step
1. Confirm the h11-18 UTC short filter out-of-sample: run it on GBPUSDz and on
   EURUSDz 15m/4h so it is not tuned only to EURUSDz H1 Win2.
2. Test a session/hours fix for the long side too, since long Win1/Win2 are
   still below 50% at th=0.50.
3. Sweep the label horizon and threshold (H and ATR threshold) to see if a
   different target raises precision.
4. Only after those, build the signal engine module that outputs direction +
   confidence with abstention, and then tune entry/exit on its output.

## Files
- `v4/scratchpad/label_trends.py` - labels (Stage 1).
- `v4/scratchpad/signal_eval.py` - single-feature precision walk-forward.
- `v4/scratchpad/combo_eval.py` - 2/3-feature combo precision.
- `v4/scratchpad/learned_model.py` - v1 model.
- `v4/scratchpad/learned_model_v2.py` - v2 features, 6m EURUSDz.
- `v4/scratchpad/long_walkforward.py` - v2 on longer EURUSDz/GBPUSDz.
- `v4/scratchpad/tune_threshold.py` - confidence threshold sweep.
- `v4/scratchpad/diag_win2_short.py` - Win2 short diagnosis.
- `v4/scratchpad/retest_session_filter.py` - session filter re-test.
- `app/domain/strategy/signal_engine.py` exists now (was "not yet" at the 2026-12-21 status).

## Success criteria
- Precision 50%+ on walk-forward windows for both directions.
- Signal count around 10+ per month.
- Positive expectancy after entry/exit tuning (later stage).