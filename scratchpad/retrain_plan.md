# Plan: Retrain the signal model on multi-asset H1 data with per-asset-class calibration

## Goal

Replace the single-asset (EURUSDz) signal model with one trained on all 314 MT5 symbols, so the signal engine can run across the live universe instead of abstaining on every non-EURUSD symbol.

## Phase 1 — Data collection

1. Script `scratchpad/collect_mt5_h1.py`:
   - Initialize MT5, iterate `mt5.symbols_get()`.
   - For each symbol, `symbol_select`, fetch H1 bars (target 8000 bars, ~11 months).
   - Save per-symbol JSON to `data/recorded/mt5_h1/<symbol>.json` with `{symbol, asset_class, bars:[[time,o,h,l,c,v],...]}`.
   - Asset class from symbol name / `symbol_info.path` (FX, crypto, metals, indices, stocks, energy).
2. Run in background (~10-20 min). Verify file count and bar counts.

## Phase 2 — Dataset build

1. New script `scratchpad/build_multiaset_dataset.py`:
   - Load all per-symbol JSONs.
   - For each symbol, compute features via `compute_feature_matrix` (single source of truth).
   - Labels: forward return over H=5 bars, threshold 0.5 ATR -> long/short/flat.
   - Save pooled dataset `data/recorded/multiaset_h1.npz` (X, y, asset_class, symbol, timestamp).
   - Print class balance per asset class.

## Phase 3 — Training

1. New script `scratchpad/train_signal_multiaset.py`, based on `learned_model_v3.py`:
   - Walk-forward: 4 windows, edges `[60 + k*(n-60)//4]`.
   - Train a GradientBoostingClassifier on pooled data (all asset classes) with asset-class one-hot features added to FEATURE_NAMES.
   - Report per-asset-class accuracy and abstention rate at threshold 0.55.
   - Save model bundle to `artifacts/signal_model_v2.pkl` with keys: model, scaler, feature_names (incl. asset-class flags), classes, calibrators.

## Phase 4 — Per-asset-class calibration

1. On the validation window, fit an isotonic calibrator per asset class on the model's raw probabilities.
2. Store calibrators in the bundle under `calibrators: {asset_class: isotonic}`.
3. Report calibrated vs uncalibrated reliability (ECE) per class.

## Phase 5 — Inference wiring

1. Extend `feature_engineering` / `extract_features` to accept an optional `asset_class` and append one-hot flags.
2. Extend `SignalEngine.evaluate` to accept optional `asset_class` (or `symbol`) and pass it to feature extraction.
3. Update `load_signal_scorer` to apply the per-asset-class calibrator when present.
4. Update callers (`TradingService`, signal dashboard) to pass the symbol/asset class.
5. Keep backward compat: if no asset class, use uncalibrated model.

## Phase 6 — Validation

1. Re-run `scratchpad/run_signal_engine_mt5.py` on all 314 symbols with the new model.
2. Target: fewer abstentions than before, calibrated confidences in 0.3-0.8 range, no class with ECE > 0.1.
3. Compare against old model on EURUSDz (no regression).

## Risks

- Data volume: 314 symbols x 8000 bars ~ 2.5M rows; memory and training time.
- Survivorship/liquidity: some symbols have short history or zero volume.
- Label noise: forward returns over 5 bars are noisy; expect modest accuracy (~55-60%).
- Overfitting across asset classes; use walk-forward and per-class holdout.

## Files to create/modify

- Create: `scratchpad/collect_mt5_h1.py`, `scratchpad/build_multiaset_dataset.py`, `scratchpad/train_signal_multiaset.py`
- Modify: `app/domain/strategy/feature_engineering.py`, `app/domain/strategy/signal_engine.py`, `app/services/trading.py`
- Output: `data/recorded/mt5_h1/*.json`, `data/recorded/multiaset_h1.npz`, `artifacts/signal_model_v2.pkl`
