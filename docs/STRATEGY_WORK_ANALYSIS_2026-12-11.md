> **Historical audit snapshot.** This document was written on the date in its title against commit `53cb741` of `cdimabusinessent-byte/v4` (migration head `20261202_000022`, about 183 tests passing). It is preserved as reference. The current codebase is at commit `486e903` on branch `production-readiness` (migration head `20261230_000075`, about 308 tests passing). Several items listed below as open defects have since been resolved in code. See the "Reconciliation with current code" section at the end of this file and `PRODUCTION_READINESS_PLAN.md`. Statements here describe the state at the audit date, not the current code. Do not treat them as the current state of the project.

# Beacon V4 — analysis of the strategy work (2026-12-11)

**Branch:** `freebuff/908e03dbea1a0c380fd80bc1`, head `816e25b`, working tree clean.
**Base:** `53cb741` (the commit the audit read). 22 commits, 61 files, +5622 / −1981.
**Method:** re-ran `tools/strategy_bench.py`, the full test suite, and one extra pass that
groups the engine's block reasons. Nothing was changed for this analysis.

---

## 1. What was built

| Step | Commit | Effect on behaviour |
|---|---|---|
| Phase 0 contract, quorum, dedupe | `…6c45614`…`b1c2f53` | Random walk 65 % → 0 % directional |
| Tuning guide, bench, golden tool | `043984a` | Repeatable measurement |
| Outcome labels, per-cell `p_hit` | `d0d7aee`, `36441f8`, `71bd86b`, `be6a13d` | Calibration ready, waiting for data |
| 1d coverage | `6cf0148` | 1d trades 0 → 0.5 % / 1.8 % |
| Structure stops + 2 ATR cap | `bca1cea`, `4a2a550` | Stop follows structure, not 1 ATR |
| Three legacy setups | `739b151` | SMC / pivot / sentiment get trigger + filter |
| SMC displacement on next bar | `816e25b` | 1 of 18 → 5 of 18 sweeps pass |

Code dedupe is real: `strategy_engine.py`, `strategy_modules.py` and `pro_analysis.py` are
13, 12 and 12 lines of re-export over a 394-line domain engine.

## 2. Measured effect (current bench, 1100 evaluations per row)

| Series | 1h BUY / SELL | 1m BUY / SELL |
|---|---|---|
| flat (random walk) | 0.0 / 0.0 | 0.0 / 0.0 |
| up-trend | 0.5 / 0.0 | 2.7 / 0.0 |
| down-trend | 0.0 / 1.8 | 0.0 / 1.4 |
| strong up-trend | 0.0 / 0.0 | 21.8 / 0.0 |
| strong down-trend | 0.0 / 0.0 | 0.0 / 24.1 |

The audit's first defect — trading a zero-drift random walk — is **fixed and held**: 65 %
directional before, 0 % now, on every timeframe tested. Cost of the fix: 1h participation
fell from 10.5 % to 0.5 % on a trend series. That trade was accepted on purpose.

## 3. Where the gates actually bite (new measurement)

| Timeframe | HOLD, no setup proposed | Blocked by EV gate | Blocked by correlation / quorum | Entries |
|---|---:|---:|---:|---:|
| 1h | 1095 | 0 | 0 | 5 |
| 1m | 901 | 88 | 6 | 105 |

Read this carefully. On **1h the engine is limited by the setups, not by the gates**: on
99.5 % of bars no strategy proposes a trade at all. On **1m the EV gate does the work**:
it removes 88 of the 94 blocked 1m entries. The correlation rule is a small trim
(21 of 516 entries over ten seeds), because few 1m pairs reach 0.5.

(Exact counts from a grouped pass over the same five series. The bench prints percentages
rounded to one decimal, so its 1m entries read as about 110 instead of 105.)

So "the gates work" is true, but the binding constraint on 1h is the strictness of the
five setups. That is not measured against expectancy, so it is not yet known to be right.

## 4. Process quality

- **Tests:** 254 → 308 passing, 13 skipped (Docker-only: PostgreSQL/RLS, worker fencing).
  321 collected. Every step added its own test file; no test was weakened.
- **Goldens:** unchanged for the last four steps, and `tools/gen_golden.py` reproduces the
  committed file byte for byte. Decisions changed only when the rule changed.
- **Versioning:** `STRATEGY_SET_VERSION` moved at every rule change (`…10.2` … `…10.6`),
  so new cells never inherit old outcomes.
- **One knob per commit.** The SMC commit moved one thing and kept the 2 ATR cap.
- **Rejected change is recorded.** A follow-through rule was tried and removed with its
  measurement (2 of 18), instead of being left in.

This part is the strongest result of the work: the loop is now auditable and repeatable.

## 5. Gaps and risks, ranked

1. **No expectancy number.** The audit gate for Phase 2 ("positive expectancy after costs
   per regime") is still unmeasured. Every table above is a behaviour count on seeded
   synthetic data. Trading less is not the same as trading better.
2. **No holdout.** The bench series is both the tuning set and the check. The regime gate
   (85.7 % accuracy) and the signal mix are measured on data the thresholds were tuned on.
   A held-out seed block would cost little and would remove this doubt.
3. **Calibration is inert.** Zero cells have 30 closed trades, so the EV gate still uses
   mean confidence. The whole `p_hit` path is tested but not exercised in practice.
4. **The three upgraded legacy strategies barely vote:** SMC 1, pivot-breakout 18,
   sentiment-bias 18 per 1100 bars (sentiment was 515 before its upgrade). They cannot
   corroborate a quorum at these rates, so their upgrades are unproven in the ensemble.
5. **1d is nominal.** The bench series is timeframe-agnostic, so 1d numbers equal 1h
   numbers. Coverage is proven; a daily edge is not.
6. **13 skipped tests and unapplied migrations.** The PostgreSQL paths (RLS, worker
   fencing, the two new migrations) are parsed and imported, not run.
7. **Two strategies still use fixed stops** (`pattern-heuristic`,
   `multi-timeframe-confluence`). They produce no bench entries, so this is low risk today.
8. **Guide items 4 and 7 are not started:** correlated-weight cap (needs position sizing)
   and the scalping time stop (needs the executor).

## 6. Recommendation

Do **item 2 (real-series validation) next**, before item 4 or 7. It is the only step that
turns the current numbers into evidence, and it is the precondition for judging whether
the 1h setup strictness and the three legacy rates are right. A cheap first move: add a
held-out seed block to `tools/strategy_bench.py` so the tuning data and the check data are
not the same bars.

Do not loosen the SMC, pivot or sentiment filters until that comparison exists. Their low
vote counts are the honest result of the rules, not a bug.
---

## Reconciliation with current code (2026-12-31)

This document analyses strategy work up to commit `816e25b`. The strategy code has not changed since then in the current branch; the subsequent commits on `production-readiness` add the Bento grid redesign (15 pages), Members and Administration layouts, and documentation plans. Current head is `486e903`. Test count is about 308 passing; migration head is `20261230_000075`.

Cross-reference: `STRATEGY_TUNING_GUIDE.md`, `docs/BENTO_GRID_REDESIGN_PLAN.md`.
