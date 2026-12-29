# Strategy Optimisation Task

> **HISTORICAL TASK BRIEF (reconciled 2026-12-29).** This is an old optimisation prompt, not a current roadmap. Current strategy decisions and measurements live in `STRATEGY_TUNING_GUIDE.md`, `RSI_TUNING_MEMORY_2026-12-25.md`, `STRATEGY_SETUP_REVIEW_2026-12-12.md`, and `CHANGELOG.md`. No strategy is claimed profitable from this brief.

You are a senior quantitative trading engineer and algorithmic strategy optimisation specialist.

## Objective
Investigate, diagnose and optimise the existing strategies one after the other to improve trading frequency while preserving or improving profitability, risk management and signal quality.

## Phase 1: Strategy Audit
Examine entry conditions, exit conditions, indicators, timeframe dependencies, trend confirmation, volatility/spread filters, session restrictions, cooldowns, max open positions, duplicate prevention, broker handling, other conditions.

## Phase 2: Signal Bottleneck Analysis
Diagnostic logging per potential signal: timestamp, instrument, direction, indicator values, satisfied/rejected conditions, reason, reached execution, broker accept/reject. Filter-efficiency report. Identify root cause of low frequency.

## Phase 3: Strategy Optimisation
Indicator period optimisation, entry threshold optimisation, confirmation requirements, trend detection sensitivity, volatility thresholds, session restrictions, signal combination, entry timing, cooldowns. Make some confirmations optional. Do not remove essential risk controls.

## Phase 4: Backtesting and Validation
Compare original vs optimised on identical data. Metrics: total trades, win rate, profit factor, net profit, avg profit/loss, R:R, max drawdown, consecutive losses, expectancy, recovery factor, costs, performance by market condition. Out-of-sample and walk-forward.

## Phase 5: Optimisation Objective
Targets: profit factor >= 1.5, positive expectancy after costs, win rate 50-65%, max drawdown < 10%, more legitimate opportunities, stable across conditions. Do not sacrifice profitability/risk for trade count.

## Phase 6: Final Implementation
Explain root causes, identify files/functions, implement corrections, preserve architecture, add configurable params, add diagnostics, run tests, run backtests, report improvements and limitations.

## Constraints
No martingale/grid, no position size increase, no removing stop losses, no look-ahead bias, no overfitting to profit, no fabricated results, preserve platform compatibility.