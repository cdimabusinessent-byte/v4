# RSI Pair Tuning Memory — 2026-12-25

This file records the RSI per-pair volatility filter work. Read it before you change
`RSI_PAIR_DEFAULTS` in `app/domain/strategy/modules/rsi_signal.py`.
It continues `STRATEGY_TUNING_MEMORY_2026-12-19.md` and `STRATEGY_TUNING_GUIDE.md`.

## 1. One measurement method, used everywhere

Every number below comes from the same test. Do not compare these numbers with
the quorum bench or with the paper ledger.

- Input: real MT5 H1 bars, one file per pair, 6 columns per row (index 5 = volume).
- Entry: at the close of the signal bar.
- Position: one at a time. No pyramid, no re-entry while a trade is open.
- Exit: at the first later close that crosses the module's stop or target
  (1 ATR stop, 2 ATR target).
- Cost: **none is taken off the trade return.** Every runner in section 7 records the
  raw close-to-close return. The project cost assumption is 8 bp round trip
  (5 bp spread + 3 bp slippage), so subtract 0.08 % from a raw mean to judge the net.
  Each table states its own basis; do not assume a table is net.
- Symbol match: the first six letters of the symbol. Broker suffixes (`z`, `m`)
  are ignored.
- "Accurate" = a closed trade with a positive return. With a 1:2 target a strategy
  needs more than 33.3 % accuracy just to break even.
- No paper ledger. The ledger cannot open a short, so it cannot test a counter-trend
  signal.

Runner: `C:/Users/21/scratchpad/run_pair_rsi.py` (prints trades, accurate trades,
win rate, mean return). Read bar files with that runner from the `v4` folder,
using `sqlite:///./beacon.db`. Set `SKIP_DB=1` to skip the scorecard write.

The activation gate is separate: a strategy needs 30 trades, positive expectancy
and a positive portfolio contribution. It is applied with
`C:/Users/21/scratchpad/oos/check_gate.py` (the `apply` argument performs the
transition).

## 2. Current per-pair defaults

All pairs use RSI thresholds, `atr_lookback`, `sl_atr` 1.0 and `tp_atr` 2.0 as
shown. The volatility filter is `min_volatility_ratio`: the current ATR must be at
least this many times its own median.

| Strategy name | Symbol | Long / short RSI | ATR lookback | Volatility filter |
|---|---|---:|---:|---:|
| `rsi-signal` | EURUSD | 20 / 70 | 80 | **1.2** (was 1.6) |
| `rsi-signal-gbpusdz` | GBPUSD | 20 / 80 | 50 | 1.2 |
| `rsi-signal-usdjpyz` | USDJPY | 30 / 70 | 50 | 1.2 (was 0.8) | long-only, EMA200, 2 ATR stop / 2 ATR target |
| `rsi-signal-audusdz` | AUDUSD | 25 / 75 | 50 | 1.0 |
| `rsi-signal-usdcadz` | USDCAD | 25 / 70 | 50 | 0.8 (tested 1.2, kept) |
| `rsi-signal-nzdusdz` | NZDUSD | 25 / 70 | 30 | 0.8 (tested 1.2, kept) |
| `rsi-signal-usdchfz` | USDCHF | 30 / 70 | 80 | 1.2 (was 1.6) | trend-side, EMA200, 2 ATR stop / 2 ATR target |

The engine holds the same value for `rsi-signal` in
`STRATEGY_PARAMETER_SPECS["rsi-signal"]["min_volatility_ratio"]` (`engine.py`).
Change both together, or the UI default and the module disagree.

## 3. EURUSD: why the filter moved from 1.6 to 1.2

Three separate H1 windows, same method. Each window was measured before the
others, and no window was reused after a decision.

Basis of this table: **raw, before cost.** Net is the raw mean minus 0.08 %.

| Window | Bars | Filter | Trades | Win rate | Mean return (raw) | Mean return (net) |
|---|---:|---:|---:|---:|---:|---:|
| 2021-01-03 → 2022-02-25 | 7,185 | 1.2 | 30 | 46.7 % | +0.0608 % | −0.0192 % |
| 2021-01-03 → 2022-02-25 | 7,185 | 1.6 | 30 | 38.9 % | +0.0291 % | −0.0509 % |
| 2026-07-02 → 2026-12-24 | 3,000 | 1.2 | 30 | 56.7 % | +0.0894 % | +0.0094 % |
| 2026-07-02 → 2026-12-24 | 3,000 | 1.6 | 30 | 50.0 % | +0.0583 % | −0.0217 % |
| 2022-03-01 → 2026-07-01 (capped, first 30) | 27,002 | 1.2 | 30 | 40.0 % | +0.0161 % | −0.0639 % |
| 2022-03-01 → 2026-07-01 (capped, first 30) | 27,002 | 1.6 | 30 | 30.0 % | −0.0933 % | −0.1733 % |
| 2022-03-01 → 2026-07-01 (uncapped) | 27,002 | 1.2 | 376 | 38.6 % | +0.0009 % | −0.0791 % |
| 2022-03-01 → 2026-07-01 (uncapped) | 27,002 | 1.6 | 98 | 37.8 % | +0.0006 % | −0.0794 % |

What this says:

- 1.2 wins on win rate and on mean return in all three windows. It also wins
  uncapped, where the sample is large.
- The uncapped mean return is only +0.0009 % per trade. The edge is small. The
  capped 30-trade figures are the trades the gate looks at, and those come from
  the first 30 signals of the window, not a random sample.
- After cost, only one row is positive: the recent window (+0.0094 %). On the other
  two windows filter 1.2 beats 1.6 but both are below the 8 bp cost. So the filter
  choice is measured, but EURUSD has not shown a net edge in a large sample yet.
  Treat the ACTIVE state as provisional until the forward run says otherwise.
- Selection bias is real: the filter was chosen on the first two windows and then
  confirmed on a third. Confirm it again on new candles.

Filter matrix on the same windows (1.0, 1.2, 1.4, 1.6 and raw ATR):

- 1.2 gave the best win rate and mean return on both the earlier and the recent
  window.
- 1.0 was rejected. It made more trades with lower accuracy and a negative mean
  return. The module was never left at 1.0.

Result of the change: the paper cycle on 3,000 fresh bars made 30 trades
(12 long, 18 short), 17 accurate, 56.7 % win rate, mean +0.0894 %, total +2.71 %,
`improves_portfolio=True`. The gate passed with n=30, expectancy 0.000894
(raw; net 0.000094), profit factor 2.222, win rate 56.7 % and drawdown 0.55 %.
`rsi-signal` is now ACTIVE with `enabled_for_signals=1`. The gate input was the
raw return, so the gate did not test the cost.

## 4. The pair sweep (other pairs)

Window 2022-06-01 → 2026-07-01, 25,417 bars per pair, filters 0.8 to 1.6.

| Pair | What the sweep showed | Action |
|---|---|---|
| GBPUSD | 1.2 near best | none (already 1.2) |
| USDJPY | every filter negative | none |
| AUDUSD | 1.0 weak, 1.6 best | none |
| USDCAD | 1.2 better than 0.8 | tested again, kept 0.8 |
| NZDUSD | 1.2 better than 0.8 | tested again, kept 0.8 |
| USDCHF | 1.6 worst, pair flat or negative overall | none |

The sweep alone was not enough to change a default. A sweep finds the best cell on
one window; it does not show the cell holds on another.

## 5. USDCAD and NZDUSD: 0.8 against 1.2 on a second window

Window 2026-07-01 → 2026-12-24, 3,045 bars. This window was clean for both pairs:
their paper scorecards came from 2021-01-03 → 2022-05-31.

Basis of this table: **raw, before cost.** Net is the raw mean minus 0.08 %.

| Pair | Filter | Trades | Win rate | Mean return (raw) | Mean return (net) | Total return (raw) |
|---|---:|---:|---:|---:|---:|---:|
| USDCAD | 0.8 | 141 | 36.2 % | −0.002 % | −0.082 % | −0.29 % |
| USDCAD | 1.2 | 46 | 30.4 % | −0.006 % | −0.086 % | −0.27 % |
| NZDUSD | 0.8 | 154 | 42.9 % | +0.0428 % | −0.0372 % | +6.60 % |
| NZDUSD | 1.2 | 28 | 57.1 % | +0.13 % | +0.05 % | +3.64 % |

Verdict: no change. Both pairs stay at 0.8.

- USDCAD has no edge under either filter. 1.2 is worse per trade.
- NZDUSD 1.2 is better per trade (57.1 % against 42.9 %), but 0.8 makes more total
  profit (+6.60 % against +3.64 %) because it takes five times as many trades. The
  evidence points both ways, so a default change is not justified.
- Trade counts differ a lot (141 against 46; 154 against 28). A per-trade mean on
  28 trades is noisy.
- After cost, NZDUSD 0.8 turns negative (−0.0372 %). Only the 28-trade cell is net
  positive. That is not enough evidence to move a default, but it means NZDUSD
  0.8 is not a net edge either.

## 6. Code, tests and commit

- `rsi_signal.py`: `RSI_PAIR_DEFAULTS["rsi-signal"]["min_volatility_ratio"]` is 1.2.
- `engine.py`: `STRATEGY_PARAMETER_SPECS["rsi-signal"]["min_volatility_ratio"]`
  default is 1.2.
- `tests/test_rsi_signal.py::test_neutral_rsi_holds`: the fixture now gives the
  last 14 bars a high and low of ±1.5, so recent ATR is about 1.35 times the median
  and the bar reaches the RSI branch. The `"between"` check is unchanged.
- `tests/test_signal_contract.py::test_trend_series_produces_buys_and_no_sells`:
  reads the `trend-following` signal from `all_strategies` (absent = HOLD). Do not
  narrow the enabled strategy list instead: the quorum rule then returns HOLD on
  every bar.
- `tests/golden/signal_golden.json` matches the 1.2 output. Do not regenerate it
  without a reviewed signal change.
- Tests that pass with this work: 46 across `test_signal_contract`,
  `test_signal_parity`, `test_rsi_signal`, `test_rsi_variant_selection`,
  `test_strategy_parameters`; the 6 golden parity tests also pass.
- Commit `ecfbb13` on branch `production-readiness` ("feat: set EURUSD RSI
  volatility filter to 1.2 and show variant names in the UI"), 10 files. Not
  pushed. Untracked data and artifacts were left out on purpose.
- The `test_signal_contract.py` fix is not committed yet.

## 7. Scripts and data

| Path | Purpose |
|---|---|
| `C:/Users/21/scratchpad/mt5fetch/volfilter_matrix.py` | Filter matrix (1.0/1.2/1.4/1.6 + raw) on one window |
| `C:/Users/21/scratchpad/mt5fetch/volfilter_oos.py` | Out-of-sample filter comparison |
| `C:/Users/21/scratchpad/mt5fetch/multi_pair_sweep.py` | Six-pair sweep, 0.8 to 1.6 |
| `C:/Users/21/scratchpad/mt5fetch/usdcad_nzd_filter_test.py` | USDCAD/NZDUSD 0.8 against 1.2 |
| `C:/Users/21/scratchpad/mt5fetch/forward_run.py` | Forward run on the newest candles |
| `C:/Users/21/scratchpad/mt5fetch/make_live_file.py`, `day_test.py`, `day_gates.py` | Live bar file, day test, day gate check |
| `C:/Users/21/scratchpad/run_pair_rsi.py` | Uniform runner for one pair and one parameter set |
| `C:/Users/21/scratchpad/oos/check_gate.py` | Activation gate check and transition |
| `C:/Users/21/scratchpad/mt5fetch/fresh/eurusdz_1h_old.json` | 7,185 bars, earlier window |
| `C:/Users/21/scratchpad/mt5fetch/fresh/eurusdz_1h_live.json` | 3,000 bars, recent window |
| `C:/Users/21/scratchpad/mt5fetch/fresh/*_1h_old.json` | Per-pair bar files |

MT5 notes: `mt5.initialize(path=r"C:\Program Files\MetaTrader 5\terminal64.exe")`.
History depth is 37,263 H1 bars per pair from 2021-01-03.
`copy_rates_from_pos(..., 100000)` returns None; requests above about 50,000 fail,
so fall back to 5,000.

## 8. Strategy states (2026-12-24)

| State | Strategies |
|---|---|
| ACTIVE | `rsi-signal` (EURUSD), `-audusdz`, `-gbpusdz`, `-nzdusdz` |
| PAPER_TRADING | `-usdcadz` |
| UNDERPERFORMING | `-usdchfz`, `-usdjpyz` |

## 9. Limit: no untouched H1 window is left

Broker history starts 2021-01-03. USDCAD and NZDUSD have now used these H1 windows:
the paper window (2021-01-03 → 2022-05-31), the sweep window
(2022-06-01 → 2026-07-01) and the second test window (2026-07-01 → 2026-12-24).
Any further test on the same pair uses bars that already informed a decision, so
it is in-sample and must be labelled that way.

The only clean evidence left is forward: new candles. On 2026-12-24 the broker feed
ended at 21:00 and the market was closed for Christmas, so no forward trades exist
yet.

## 10. next steps

1. Run the forward run when the market reopens (about 2026-12-27). Report only
   when closed trades exist, and label the sample size.
2. USDCAD RSI thresholds — done, no change. See section 11. Do not retest them on
   these windows; they are in-sample now.
3. Fix the pairs that still lose (USDCHF, USDJPY, USDCAD). The plan is section 12.
4. USDCAD and NZDUSD may be tested at 1.0 as a middle value. It was not tested on
   these two pairs. It was tested on EURUSD only, and rejected there.
5. Do not change a default on one window. The rule for this work is two windows
   that agree, plus a stated sample size, plus a net mean above zero.

## 11. USDCAD RSI thresholds (same day)

USDCAD had no edge at any volatility filter, so the next test moved the two RSI
thresholds and left the filter at 0.8, lookback 50, stop 1 ATR and target 2 ATR.
Two H1 windows: W1 is the window used to tune the pair, W2 is the sweep window.
W3 is the newest window and is shown as a check only.

Method is the section 1 method. The levels and the entry bars were checked against
the production module: 12 of 12 entries, sides and levels match on a 400-bar slice.
Means are before cost. After an 8 bp round trip every cell is negative.

| long / short | W1 trades | W1 win | W1 mean | W2 trades | W2 win | W2 mean |
|---|---:|---:|---:|---:|---:|---:|
| 25 / 70 (current) | 407 | 36.4 % | −0.0086 % | 1,094 | 37.4 % | +0.0061 % |
| 20 / 70 | 342 | 34.8 % | −0.0178 % | 939 | 37.2 % | +0.0085 % |
| 30 / 70 | 466 | 36.5 % | −0.0101 % | 1,266 | 36.9 % | +0.0027 % |
| 20 / 75 | 264 | 36.0 % | −0.0099 % | 714 | 38.0 % | +0.0125 % |
| 25 / 75 | 331 | 37.5 % | −0.0006 % | 878 | 38.3 % | +0.0095 % |
| 15 / 75 | 221 | 35.3 % | −0.0130 % | 603 | 36.3 % | +0.0055 % |
| 20 / 80 | 197 | 34.0 % | −0.0284 % | 505 | 37.6 % | +0.0046 % |
| 25 / 80 | 265 | 36.2 % | −0.0126 % | 670 | 38.5 % | +0.0047 % |
| 30 / 75 | 391 | 37.3 % | −0.0033 % | 1,055 | 37.3 % | +0.0038 % |
| 15 / 85 | 110 | 32.7 % | −0.0299 % | 259 | 33.6 % | −0.0080 % |
| 30 / 80 | 328 | 36.0 % | −0.0164 % | 853 | 37.5 % | −0.0007 % |

Verdict: no setting is worth applying. USDCAD stays at 25 / 70.

- No threshold pair has a positive mean on both windows. Every W1 cell is negative.
- 25 / 75 is the closest: 37.5 % and −0.0006 % on W1, then 38.3 % and +0.0095 % on
  W2, and +0.0117 % on W3. It is still negative after 8 bp (−0.0806 % and −0.0705 %),
  and −0.0006 % on W1 is a loss, not an edge.
- The largest raw mean is +0.0125 % (20 / 75 on W2). That is one sixth of the 8 bp
  round trip, so the setting cannot pay its cost.
- The win rate stays in the 33–38 % band at every setting on W1 and W2, close to
  the 33.3 % that a 1:2 target needs just to break even. USDCAD has almost no
  distance from breakeven at any threshold.

Scripts: `C:/Users/21/scratchpad/mt5fetch/usdcad_rsi_thresholds.py` (grid, writes
`usdcad_rsi_thresholds.json` and `.log`), `usdcad_rsi_parity.py` (module check),
`fresh/usdcadz_1h_full.json` (37,263 bars). The grid copies the module series and
computes them once; the module itself recomputes ATR for every bar and is too slow
for a grid. Keep the parity check when you change the module.

## 12. Plan for the pairs that still lose

These pairs are tuned but not good enough: USDCHF and USDJPY are UNDERPERFORMING,
and USDCAD is PAPER_TRADING with no measured edge. GBPUSD, AUDUSD and NZDUSD are
ACTIVE, so they are not in this plan.

The bar for keeping a pair. A pair continues only when it passes all four on two
windows:

1. Raw mean return at least 0.08 %, so the trade can pay the 8 bp cost.
2. Net mean return above zero.
3. At least 100 closed trades per window (30 is too few to separate skill from luck).
4. Win rate above 40 %, not only above the 33.3 % breakeven.

If a pair fails these after one test round, the honest step is to retire the
variant, not to keep tuning it. RETIRED is a lifecycle state; the code stays and
can be reopened with new evidence.

Both windows available to these pairs were already used for their defaults, so
label every new test as in-sample. The only clean test is forward bars.

### Step 1 — one cheap check first, for all three pairs

Split each pair's result by side. A counter-trend RSI variant often loses all its
money on one side. USDCAD W2 took 398 long and 696 short trades; if the shorts
carry the loss, a long-only test is worth one run. Report mean return per side on
both windows before any threshold change. The runner already prints this
(`C:/Users/21/scratchpad/run_pair_rsi.py`).

### Step 1 result — the side split does not give a new lever

Run on 2026-12-25 with each pair's current defaults. Raw means; net is raw minus
0.08 %. W1 and W2 are the two windows; W3 is a check.

| Pair | Window | Side | Trades | Win | Mean (raw) | Mean (net) |
|---|---|---|---:|---:|---:|---:|
| USDCAD | W1 | long | 167 | 36.5 % | −0.0035 % | −0.0835 % |
| USDCAD | W1 | short | 240 | 36.2 % | −0.0121 % | −0.0921 % |
| USDCAD | W2 | long | 398 | 38.4 % | +0.0018 % | −0.0782 % |
| USDCAD | W2 | short | 696 | 36.8 % | +0.0085 % | −0.0715 % |
| USDCHF | W1 | long | 16 | 37.5 % | +0.0118 % | −0.0682 % |
| USDCHF | W1 | short | 14 | 21.4 % | −0.0925 % | −0.1725 % |
| USDCHF | W2 | long | 83 | 30.1 % | −0.0921 % | −0.1721 % |
| USDCHF | W2 | short | 43 | 39.5 % | +0.0151 % | −0.0649 % |
| USDJPY | W1 | long | 195 | 45.1 % | +0.0340 % | −0.0460 % |
| USDJPY | W1 | short | 302 | 26.2 % | −0.0427 % | −0.1227 % |
| USDJPY | W2 | long | 620 | 37.7 % | +0.0016 % | −0.0784 % |
| USDJPY | W2 | short | 765 | 32.4 % | −0.0037 % | −0.0837 % |

What the split shows:

- USDCAD: the better side flips between windows (long on W1, short on W2). No side
  is a lever, so the plan's step 4 item 1 does not apply. Retire it, or keep it in
  PAPER_TRADING with a review date.
- USDCHF: the better side also flips (long on W1, short on W2). W1 has only 30
  trades, so its long figure is noise. No side is a lever.
- USDJPY: the long side is better on both windows (45.1 % and 37.7 % win rate).
  This is the only consistent lead in the three pairs. Long-only still loses after
  cost on both windows (−0.0460 % and −0.0784 %), so it is a lead, not an edge.

Consequence for the plan:

- USDCHF and USDCAD have no side lever. Run no more grids on them. Retire both, or
  set a review date. That is a lifecycle decision, not a measurement.
- USDJPY gets one test: long-only, with the threshold grid of section 11. It must
  lift the raw long mean above 0.08 % on both windows to pass the bar. The current
  long mean is +0.0340 % and +0.0016 %, so the lift needed is large.

Script: `C:/Users/21/scratchpad/mt5fetch/side_split.py`, output `side_split.json`
and `side_split.log`.

### Step 2 — USDJPY

Current: 30 / 70, lookback 50, filter 0.8. The sweep found no filter that makes it
positive, so the filter is not the cause.

1. Threshold grid, the same one used on USDCAD (section 11), two windows.
2. If no cell passes the bar: test lookback 80 once, then stop.
3. If still no pass: retire `rsi-signal-usdjpyz`.

### Step 2 result — USDJPY long-only fails the bar

Run on 2026-12-25. Only the long threshold moved. Lookback 50, filter 0.8, stop
1 ATR and target 2 ATR stayed. Raw means; net is raw minus 0.08 %. Long-only has
more long trades than the side split, because a short position no longer blocks a
long signal.

| long < | W1 trades | W1 win | W1 mean | W1 net | W2 trades | W2 win | W2 mean | W2 net |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 15 | 33.3 % | −0.0382 % | −0.1182 % | 45 | 24.4 % | −0.1015 % | −0.1815 % |
| 15 | 39 | 38.5 % | +0.0149 % | −0.0651 % | 144 | 36.1 % | −0.0179 % | −0.0979 % |
| 20 | 79 | 36.7 % | +0.0096 % | −0.0704 % | 285 | 37.5 % | −0.0108 % | −0.0908 % |
| 25 | 142 | 43.0 % | +0.0316 % | −0.0484 % | 468 | 35.7 % | −0.0176 % | −0.0976 % |
| 30 (current) | 205 | 43.4 % | +0.0255 % | −0.0545 % | 657 | 37.9 % | +0.0008 % | −0.0792 % |
| 35 | 281 | 42.3 % | +0.0141 % | −0.0659 % | 861 | 38.8 % | +0.0021 % | −0.0779 % |

W3 check: long 10 gives +0.1494 % on 7 trades, long 15 +0.0714 % on 18, long 30
+0.0547 % on 70. All of those are small samples.

Verdict: no long threshold passes the bar. The best W1 cell (25, +0.0316 %) is
negative on W2 (−0.0176 %). The best W2 cell (35, +0.0021 %) is about one
fortieth of the 8 bp cost. Long-only helps, but it does not close the gap.

Consequence: retire `rsi-signal-usdjpyz`. That follows the plan's own rule: one
test round failed the bar, so the variant is retired, not tuned further. The rule
stays in the code and can be reopened with new evidence.

Script: `C:/Users/21/scratchpad/mt5fetch/usdjpy_long_only.py` (takes the filter as
an argument), output `usdjpy_long_only.json` and `.log`.

#### USDJPY long-only at filter 1.2 (requested check)

Same run with `min_volatility_ratio` 1.2 instead of 0.8. RSI period stays 14.
This moves two things at once (side and filter), so it is a combined change.

| long < | W1 trades | W1 win | W1 mean | W1 net | W2 trades | W2 win | W2 mean | W2 net |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 6 | 16.7 % | −0.1209 % | −0.2009 % | 30 | 16.7 % | −0.2100 % | −0.2900 % |
| 15 | 19 | 42.1 % | +0.0513 % | −0.0287 % | 78 | 37.2 % | −0.0257 % | −0.1057 % |
| 20 | 30 | 46.7 % | +0.0787 % | −0.0013 % | 137 | 36.5 % | −0.0329 % | −0.1129 % |
| 25 | 49 | 44.9 % | +0.0699 % | −0.0101 % | 204 | 33.8 % | −0.0417 % | −0.1217 % |
| 30 (current) | 73 | 45.2 % | +0.0743 % | −0.0057 % | 295 | 37.6 % | −0.0105 % | −0.0905 % |
| 35 | 101 | 46.5 % | +0.0649 % | −0.0151 % | 369 | 39.0 % | −0.0083 % | −0.0883 % |

W3 check: long 10 +0.2308 % on 6 trades, long 15 +0.0936 % on 14, long 30
+0.0427 % on 35. Small samples.

Verdict: filter 1.2 does not fix USDJPY. W1 improves a lot (long 30 goes from
+0.0255 % to +0.0743 %), but W2 turns negative at every threshold, and the trade
count falls by about half. The two windows disagree in sign at all six settings,
and the net mean is negative on both windows at every setting. The recommendation
to retire `rsi-signal-usdjpyz` stands. The registry still shows UNDERPERFORMING
until that transition is applied.

Script output: `usdjpy_long_only_f1.2.json` and `.log`.

### Step 3 — USDCHF

Current: 30 / 70, lookback 80, filter 1.6. This is the worst cell in the sweep and
the pair is flat overall.

1. Filter 0.8, 1.0 and 1.2 against 1.6, two windows. 1.6 was chosen early; nothing
   has confirmed it since.
2. Threshold grid on the best filter, two windows.
3. If no cell passes the bar: retire `rsi-signal-usdchfz`.

### Step 4 — USDCAD

Filter and thresholds are both tested and both fail. Do not run another grid on
these windows.

1. If step 1 shows one side is clearly worse, test that side only, once.
2. Otherwise retire `rsi-signal-usdcadz`, or leave it in PAPER_TRADING with a
   stated review date. A paper strategy with no edge is not harmless: it uses a
   slot and it can trade real risk when it is promoted.

### Step 5 — what would make a pair worth keeping

A pass on the bar in step 0, on two windows, with the numbers written in this file.
Anything less is a label change, not an edge.

Do not:
- lower the 8 bp cost to make a pair look better;
- pick the best cell of a grid and call it a result;
- keep a pair because it was already tuned;
- change two knobs (for example filter and lookback) in one test.

## 13. USDJPY character over the last 3 years, and what it implies

Measured 2026-12-25 on H1 bars from 2023-12-25 to 2026-12-24 (18,672 bars). Earlier
periods are shown because they explain why the two windows disagreed.

| Measure | 2021-01..2022-05 | 2022-06..2023-12 | last 3 years |
|---|---:|---:|---:|
| Drift per year | +17.1 % | +6.6 % | +4.4 % |
| H1 stdev of returns | 0.082 % | 0.146 % | 0.117 % |
| Median ATR% | 0.100 % | 0.165 % | 0.137 % |
| Variance ratio, 5 bars | 0.985 | 1.040 | 1.005 |
| Variance ratio, 20 bars | 0.996 | 1.035 | 1.045 |
| 1-bar autocorrelation | −0.008 | +0.012 | −0.003 |
| Median ADX | 34.8 | 35.7 | 34.3 |
| Share of bars with ADX > 25 | 81.4 % | 84.1 % | 80.8 % |
| Share of bars with RSI < 30 | 10.0 % | 12.6 % | 11.5 % |
| Share of bars with RSI > 70 | 17.9 % | 17.2 % | 16.9 % |
| Bars passing filter 1.0 | 47.4 % | 48.0 % | 47.6 % |
| Bars passing filter 1.2 | 21.3 % | 24.3 % | 22.8 % |
| Bars passing filter 1.6 | 4.2 % | 6.6 % | 6.6 % |

What the pair is:

- **An uptrend with almost no memory at H1.** The variance ratio sits at 1.0 and the
  autocorrelation at 0. H1 returns behave like a random walk with an upward drift.
  There is no statistical reason for a counter-trend RSI entry to work.
- **It is measured as trending most of the time.** ADX median 34 and above 25 on
  81 % of bars. A counter-trend entry spends its life fighting the label.
- **Overbought is more common than oversold.** RSI > 70 on 17 % of bars, RSI < 30 on
  11.5 %. With an upward drift, shorts are the crowded and losing side. That matches
  the side split: shorts lost on both windows.
- **Volatility rose.** Median ATR went from 0.100 % to 0.137 %. A fixed 8 bp cost is
  0.58 ATR at the 3-year median, so cost is more than half of the 1 ATR stop.
- **The bracket does not fit the noise.** Median favourable excursion over 20 bars
  after a signal is about 1.8 ATR, median adverse is about 1.9 ATR, on both sides.
  A 1 ATR stop sits inside normal noise and a 2 ATR target sits at the edge of it.
- **The filter is a blunt tool here.** 1.2 passes 23 % of bars, 1.6 passes 6.6 %.
  At 1.6 a two-year test has too few trades to mean anything.

Setup results on the same periods (close-based, raw):

| Setup | Period | Trades | Target hit | Mean |
|---|---|---:|---:|---:|
| long < 30, filter 1.2 | 2021-01..2022-05 | 332 | 43.7 % | +0.0621 % |
| long < 30, filter 1.2 | 2022-06..2023-12 | 479 | 35.1 % | −0.0526 % |
| long < 30, filter 1.2 | last 3 years | 835 | 40.5 % | +0.0167 % |
| short > 70, filter 1.2 | 2021-01..2022-05 | 329 | 32.8 % | +0.0013 % |
| short > 70, filter 1.2 | 2022-06..2023-12 | 392 | 34.4 % | −0.0172 % |
| short > 70, filter 1.2 | last 3 years | 637 | 37.4 % | +0.0273 % |
| long < 30, filter 0.8 | last 3 years | 1,898 | 38.5 % | −0.0038 % |

Every cell changes sign between periods. The pair has no stable edge at these
settings, and the reason is visible in the character: a random walk with a drift
cannot pay a 1 ATR / 2 ATR bracket that needs about 53 % accuracy once cost is in.

Breakeven math for this pair, last 3 years: ATR 0.137 %, cost 0.08 %, stop 1 ATR,
target 2 ATR. Breakeven hit rate = (ATR + cost) / (3 ATR) = 0.217 / 0.411 = 52.8 %.
Without cost it would be 33.3 %. The pair delivers 35–41 %. That gap is the whole
problem, and no entry threshold closes it.

### What a USDJPY setup should look like, if it is kept

1. **Trade with the drift, not against it.** Long only, and require price above a
   slow EMA (for example 200 bars) so the entry is a pullback in an uptrend.
2. **Widen the stop and shorten the target.** A 1 ATR stop is inside the noise
   (median adverse 1.9 ATR). 2 ATR stop and 2 ATR target, or a 1.5 ATR target with
   a 2 ATR stop, needs a lower hit rate than the current bracket.
3. **Keep the filter at 1.0 to 1.2.** 1.6 passes only 6.6 % of bars, which cannot
   produce a 100-trade sample.
4. **Do not tune the RSI threshold further.** It was the entry that was tested; the
   bracket is what fails the arithmetic.

None of this is tested yet. It is a specification for the next test, and that test
must run on forward bars, because all three H1 periods are now in-sample.

Script: `C:/Users/21/scratchpad/mt5fetch/usdjpy_character.py`, output
`usdjpy_character.json` and `.log`.

## 14. USDCHF character over the last 3 years, and what it implies

Measured 2026-12-25 on H1 bars from 2023-12-25 to 2026-12-24 (18,672 bars). Earlier
periods are shown because they explain why the two windows disagreed.

| Measure | 2021-01..2022-05 | 2022-06..2023-12 | last 3 years |
|---|---:|---:|---:|
| Drift per year | +6.1 % | −7.1 % | +0.5 % |
| H1 stdev of returns | 0.087 % | 0.120 % | 0.098 % |
| Median ATR% | 0.114 % | 0.147 % | 0.118 % |
| Variance ratio, 5 bars | 0.949 | 0.953 | 0.999 |
| Variance ratio, 20 bars | 0.961 | 0.917 | 1.033 |
| 1-bar autocorrelation | −0.018 | −0.030 | −0.010 |
| Median ADX | 33.7 | 33.7 | 34.6 |
| Bars with ADX > 25 | 81.6 % | 79.7 % | 81.1 % |
| Bars with RSI < 30 | 12.5 % | 14.1 % | 13.3 % |
| Bars with RSI > 70 | 14.3 % | 12.3 % | 14.3 % |
| Bars passing filter 1.0 | 48.8 % | 47.9 % | 47.3 % |
| Bars passing filter 1.2 | 22.4 % | 24.8 % | 23.9 % |
| Bars passing filter 1.6 | 2.6 % | 3.8 % | 5.3 % |

What the pair is:

- **Flat over 3 years, directional in each era.** Drift was +6.1 % per year, then
  −7.1 %, then +0.5 %. The pair reverses direction between eras, so a fixed
  long-only or short-only rule cannot work across both.
- **A random walk at H1.** The variance ratio is 1.0 and the autocorrelation is
  −0.01. There is no mean reversion edge at H1.
- **Measured as trending, but it goes nowhere.** ADX median 34.6 and above 25 on
  81 % of bars, yet the 3-year drift is 0.5 %. The trend label is volatility, not
  direction. It cannot be used as a directional edge.
- **Balanced RSI extremes.** RSI < 30 on 13.3 % of bars, RSI > 70 on 14.3 %.
  Neither side is overcrowded, so neither side has a structural advantage.
- **Quieter than USDJPY.** Median ATR 0.118 % against USDJPY's 0.137 %. The 8 bp
  cost is 0.68 ATR here, even more of the stop than on USDJPY.
- **The 1.6 filter is unusable.** It passes 5.3 % of bars, too few for a sample.

Setup results on the same periods (close-based, raw):

| Setup | Period | Trades | Target hit | Mean |
|---|---|---:|---:|---:|
| long < 30, filter 1.2 | 2021-01..2022-05 | 297 | 42.4 % | +0.0348 % |
| long < 30, filter 1.2 | 2022-06..2023-12 | 456 | 32.7 % | −0.0447 % |
| long < 30, filter 1.2 | last 3 years | 845 | 42.7 % | +0.0263 % |
| short > 70, filter 1.2 | 2021-01..2022-05 | 346 | 31.8 % | −0.0293 % |
| short > 70, filter 1.2 | 2022-06..2023-12 | 312 | 42.3 % | +0.0533 % |
| short > 70, filter 1.2 | last 3 years | 752 | 35.9 % | +0.0012 % |
| long < 30, filter 0.8 | last 3 years | 1,999 | 39.5 % | +0.0079 % |

The good side flips with the trend: longs worked in the uptrend, shorts in the
downtrend. A fixed side is wrong for this pair.

Breakeven math for this pair, last 3 years: ATR 0.118 %, cost 0.08 %, stop 1 ATR,
target 2 ATR. Breakeven hit rate = (0.118 + 0.08) / (3 × 0.118) = 0.198 / 0.354 =
55.9 %. Without cost it would be 33.3 %. The pair delivers 36–43 %. The gap is
larger than on USDJPY, and no entry threshold closes it.

### What a USDCHF setup should look like, if it is kept

1. **Pick the side from the trend, not from a default.** Only long when price is
   above a slow EMA, only short when it is below. The pair has no drift over 3 years,
   so a one-sided rule is wrong.
2. **Widen the stop and shorten the target.** Median adverse is about 1.9 ATR. A 1 ATR
   stop is inside the noise. Use 2 ATR stop with 2 ATR target, or 2 ATR stop with a
   1.5 ATR target.
3. **Keep the filter at 1.0 to 1.2.** 1.6 passes 5.3 % of bars, too few for a sample.
4. **Use 30 / 70, not 20 / 80.** The 1.2 filter with 30 / 70 already gives the best
   win rate on both sides (42.7 % and 35.9 %). Tighter thresholds give fewer trades
   with no better mean.
5. **Do not tune the RSI threshold further.** Same conclusion as USDJPY: the bracket
   is what fails the arithmetic.

None of this is tested. It is a specification for the next test, and that test must
run on forward bars, because both periods are in-sample.

Script: `C:/Users/21/scratchpad/mt5fetch/usdjpy_character.py` (run with `USDCHFz`),
output `usdchf_character.json` and `.log`.

## 15. Mistakes already made in this work

| Symptom | Cause | Fix |
|---|---|---|
| Paper ledger said a pair had a short edge, but no short could open | The ledger is long-only | Measure RSI with the bar-replay runner, not the ledger |
| Engine returned HOLD on every bar in a contract test | The test narrowed the enabled strategy list, so the two-contributor quorum never passed | Read the signal from `all_strategies`; absent = HOLD |
| A test expected HOLD for the RSI branch but the fixture never reached it | Recent ATR stayed near the median, so the volatility filter rejected the bar | Widen the last 14 bars to ±1.5 |
| A filter sweep looked like a decision | One window, many cells: the best cell is partly luck | Confirm on a second window before any change |
| Filter 1.0 looked attractive on trade count | More trades, lower accuracy, negative mean | Keep expectancy as the metric, not trade count |
