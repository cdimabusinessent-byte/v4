from pathlib import Path

p = Path("STRATEGY_SETUP_REVIEW_2026-12-12.md")
text = p.read_text(encoding="utf-8")

start = text.index("## 8. ")
end = text.index("## 10. ")
new_8_9 = """## 8. Phase A item 1 measurement — compression gate (2026-12-19, corrected data)

Data-order correction (2026-12-19): `scratchpad/bars.json` holds 21 chunks of
1,000 bars. Each chunk is ascending in time, but the chunks are stored newest
first. Earlier scripts used `bars[::-1]`, which reversed time inside every
chunk. The sections 8, 9 and 11 numbers below are re-measured on the bars
sorted by open time (2023-08-01 11:00 to 2026-12-16 11:00 UTC, 21,000 H1
bars). Windows by entry bar: W0 14000-20999, W1 7000-13999, W2 0-6999.
Return is the fixed 24-bar close-to-close change (signed for SELL). Cost is
8 bp per trade. Net is gross minus 0.08 %.

Breakout: the current module produces 534 entries (W2 202 / -0.1225 %,
W1 180 / -0.0358 %, W0 152 / -0.0654 %, total 534 / -0.0770 %). Every
compression threshold gives worse total net expectancy and does not lower
the 5-bar close-back-inside rate (53.1 % under 25 vs 52.7 % at 25 or more).

| Gate | Total n / net | Blocked n / avg net |
|---|---|---|
| off | 534 / -0.0770 % | - |
| percentile < 50 | 350 / -0.0910 % | 184 / -0.0504 % |
| percentile < 40 | 249 / -0.0819 % | 285 / -0.0728 % |
| percentile < 30 | 167 / -0.1016 % | 367 / -0.0658 % |
| percentile < 25 | 128 / -0.0948 % | 406 / -0.0714 % |

Decision: no compression gate on breakout. The existing percentile > 90
blow-off rejection stays.

Grid: the pre-gate module produces 4,214 entries with net -0.0754 %.

| Gate | W2 n / net | W1 n / net | W0 n / net | Total n / net | Blocked n / avg net |
|---|---|---|---|---|---|
| off | 1392 / -0.0677 % | 1451 / -0.0855 % | 1371 / -0.0726 % | 4214 / -0.0754 % | - |
| percentile < 50 | 657 / -0.0892 % | 693 / -0.0677 % | 672 / -0.0754 % | 2022 / -0.0773 % | 2192 / -0.0737 % |
| percentile < 40 | 530 / -0.0939 % | 560 / -0.0735 % | 541 / -0.0663 % | 1631 / -0.0777 % | 2583 / -0.0739 % |
| percentile < 30 | 389 / -0.0787 % | 413 / -0.0579 % | 397 / -0.0655 % | 1199 / -0.0671 % | 3015 / -0.0787 % |
| percentile < 25 | 329 / -0.0788 % | 348 / -0.0426 % | 312 / -0.0751 % | 989 / -0.0649 % | 3225 / -0.0786 % |

Decision: keep the compression gate at ATR percentile < 25 for grid only.
It improves total net expectancy from -0.0754 % to -0.0649 %, blocked
trades are worse than kept trades (-0.0786 % average), and every window
still has at least 312 trades. W2 is slightly worse; W1 and W0 are better.
The result is still net negative before real fills; this is a measured
behaviour change, not a profit claim. STRATEGY_SET_VERSION bumped to
2026-12-19.36. Flat and random-walk series stay at zero engine entries.

## 9. Phase A item 3 measurement — dead low-volatility eligibility (2026-12-19, corrected data)

Data and windows as in section 8. Each grid entry after the compression
gate (989 entries) was classified with `RegimeClassifier` on the full
history up to that bar.

By current classifier label:

| Label | n | net % | W2 n / net | W1 n / net | W0 n / net |
|---|---|---|---|---|---|
| balanced | 554 | -0.0448 % | 188 / -0.0397 % | 196 / -0.0279 % | 170 / -0.0699 % |
| range (eligible today) | 420 | -0.0904 % | 137 / -0.1318 % | 143 / -0.0576 % | 140 / -0.0834 % |
| transitional | 11 | -0.0467 % | 4 / -0.0982 % | 5 / -0.0468 % | 2 / +0.0565 % |
| trend | 4 | -0.2225 % | 0 / - | 4 / -0.2225 % | 0 / - |

By classifier volatility band: low 813 / -0.0698 %, normal 176 / -0.0422 %.

Candidate A — classifier emits `low-volatility` when volatility is low:
813 entries fall in `low-volatility` with net -0.0698 %. Of those, 470
entries were not eligible today and have net -0.0479 %. The label change
would also relabel 813 quiet bars for every other strategy, including the
343 low-volatility `range` bars that count as `range` for mean-reversion
today, and the regime weights would change. No measured gain for grid
justifies that wider effect.

Candidate B — grid stops declaring `low-volatility`: behavior does not
change today because the classifier never emitted that label. Grid already
requires a compressed market itself through the ATR percentile < 25 gate
(Phase A item 1).

Decision: remove `low-volatility` from grid's `suitable_regimes`. Grid now
declares `["range"]` only. Add a contract test that no strategy declares a
regime label the classifier cannot emit. No rule or decision changes, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.36 and the golden signals are
unchanged.

"""
text = text[:start] + new_8_9 + text[end:]

start11 = text.index("## 11. ")
new_11_12 = """## 11. Phase A item 5 measurement — SMC structure shift (2026-12-19, corrected data)

Configuration check on 2026-12-19: `smart-money-concepts` is in the engine
registry, enabled by default, declared for 15m/1h/4h and regimes
breakout/volatile/transitional, and eligible on 1h in those regimes. Its
contract, setup, structure-stop and parity tests pass (45 tests). The
measurement evaluates the live module directly on a 140-bar trailing window;
the module reads at most the last 27 bars, so the window is exact.

Data: 21,000 EURUSDz H1 bars sorted chronologically (not reversed chunks;
see section 8). Return is the fixed 24-bar close-to-close change (signed for
SELL). Cost is 8 bp. Windows by entry bar: W0 14000-20999, W1 7000-13999,
W2 0-6999.

Baseline step counts over 20,940 evaluated bars: 20,049 no sweep, 695 sweep
with no displacement bar, 139 refused for the 2 ATR risk cap, 1 refused for
a wrong-side structural stop, 56 entries (26 BUY, 30 SELL). Baseline net:
W2 12 / -0.0449 %, W1 16 / +0.1206 %, W0 28 / -0.2006 %, total
56 / -0.0755 %.

Structure shift was tested as: the displacement close also breaks the most
recent prior structure before the sweep bar (for BUY, above the most recent
swing high; for SELL, below the most recent swing low). The swing is a
confirmed pivot with 1, 2 or 3 bars on each side, scanned 5, 10, 20 or 50
bars before the sweep. Break variants were tested against the highest high
(BUY) or lowest low (SELL) of the 2, 3, 4, 5, 10 or 20 bars before the
sweep, the sweep bar extreme, and the prior bar extreme.

| Variant | Entries kept | W2 | W1 | W0 | Net (kept) |
|---|---|---|---|---|---|
| Swing pivot, p=1/2/3, lookback 5/10/20/50 (all 12) | 1 / 56 | 0 | 1 | 0 | -0.2165 % |
| Pre-sweep K-bar break, K=10 or 20 | 0 / 56 | 0 | 0 | 0 | - |
| Pre-sweep K-bar break, K=5 | 1 / 56 | 0 | 1 | 0 | -0.2165 % |
| Pre-sweep K-bar break, K=4 | 2 / 56 | 1 | 1 | 0 | -0.2879 % |
| Pre-sweep K-bar break, K=3 | 5 / 56 | 1 | 1 | 3 | -0.0915 % |
| Pre-sweep K-bar break, K=2 | 13 / 56 | 2 | 2 | 9 | -0.1684 % |
| Prior bar extreme break (current confidence +0.06 condition) | 31 / 56 | 6 | 7 | 18 | -0.1570 % |
| Sweep bar extreme break | 48 / 56 | 10 | 14 | 24 | -0.0620 % |

The prior-bar variant blocks trades with a positive average (+0.0257 %),
and the K=2 variant keeps trades that lose more than the baseline
(-0.1684 % vs -0.0755 %). Only the sweep-bar-extreme variant keeps most
entries with a slightly better total (-0.0620 %), but it is a one-bar
confirmation, not a structure shift, and it still loses in W2 and W0.

Why pivot structure shift is silent: the setup sweeps a 25-bar extreme and
then allows one displacement bar. After a sweep of the low, that one bar
usually closes below the prior swing highs (mirror for SELL), so a close
beyond prior structure on the same bar is rare. Requiring more bars for the
shift would change the entry timing and is a different rule.

Decision: drop the structure-shift filter. The SMC rule stays as sweep,
rejection and next-bar displacement. No behaviour change, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.37 and the golden signals are
unchanged.

## 12. Phase A item 6 measurement — prior-session levels for pivot-breakout (2026-12-19)

Data: 21,000 EURUSDz H1 bars sorted chronologically (2023-08-01 to
2026-12-16). Return is the fixed 24-bar close-to-close change (signed for
SELL). Cost is 8 bp. Windows by entry bar: W0 14000-20999, W1 7000-13999,
W2 0-6999.

Baseline: the current pivot-breakout module (confirmed 15/15 pivots,
candle anatomy, false-break guard, structural stop with 2 ATR cap).

Candidate: when the pivot path returns HOLD, the same candle anatomy and
false-break guard are checked against the prior UTC day's high and low
(PDH/PDL). The stop sits beyond the 5-bar swing or the rejected level, under
the same structural guard and 2 ATR cap.

Baseline: 953 entries (W2 362 / +0.0051 %, W1 323 / -0.0568 %, W0 268 /
-0.0869 %, total -0.0417 %).

Candidate session steps: 11,324 HOLD (no level touched), 4,004 BUY break
candidates, 3,895 SELL break candidates, 389 BUY rejection candidates, 351
SELL rejection candidates. Refused: 1,204 false breaks, 4,643 over the
2 ATR cap, 151 wrong-side stops. Added entries that pass the cap: 2,641.

| Set | W2 n / net | W1 n / net | W0 n / net | Total n / net |
|---|---|---|---|---|
| baseline | 362 / +0.0051 % | 323 / -0.0568 % | 268 / -0.0869 % | 953 / -0.0417 % |
| added (PDH/PDL fallback) | 883 / -0.1383 % | 864 / -0.1089 % | 894 / -0.0767 % | 2641 / -0.1078 % |
| combined | 1245 / -0.0966 % | 1187 / -0.0947 % | 1162 / -0.0790 % | 3594 / -0.0903 % |
| added, break only | 740 / -0.1552 % | 721 / -0.1121 % | 759 / -0.0777 % | 2220 / -0.1147 % |
| added, rejection only | 143 / -0.0505 % | 143 / -0.0925 % | 135 / -0.0710 % | 421 / -0.0714 % |
| added, volume confirmed | 22 / -0.1687 % | 19 / -0.0012 % | 18 / +0.0751 % | 59 / -0.0404 % |
| added, break + volume confirmed | 16 / -0.2208 % | 9 / -0.0045 % | 8 / +0.0229 % | 33 / -0.1028 % |

Decision: drop prior-session levels for pivot-breakout. The candidate does
add 2,641 entries that pass the 2 ATR cap. But every added subset is net
negative in total, added entries lose in all three windows, and combined
net expectancy worsens from -0.0417 % to -0.0903 %. The tuning guide says
trade count is not the goal; expectancy is. No behaviour change, so
`STRATEGY_SET_VERSION` stays at 2026-12-19.37 and the golden signals are
unchanged.
"""
text = text[:start11] + new_11_12

old6 = "6. **Prior-session levels for pivot-breakout (#6).**\n   Hypothesis: prior-day high/low is a stronger level than a 15/15 pivot alone.\n   Measure: bench trigger count and the median stop distance under the 2 ATR cap.\n   Done when it adds entries that pass the cap, or it is dropped."
new6 = old6 + "\n\n   Measured 2026-12-19: dropped. It adds 2,641 entries that pass the cap, but they lose in every window. See section 12."
if old6 in text:
    text = text.replace(old6, new6)
else:
    print("WARN: item 6 text not found")
p.write_text(text, encoding="utf-8")
print("doc updated, sections:", [line for line in text.splitlines() if line.startswith("## ")])
