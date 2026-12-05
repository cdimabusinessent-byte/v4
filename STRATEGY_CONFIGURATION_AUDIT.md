# Strategy Configuration Audit

Audit date: 2026-12-02

## Deployment posture

The workspace is development-only and fail-closed: `DRY_RUN=true`, `LIVE_TRADING_ARMED=false`, and `AUTO_TRADING_ENABLED=false`. SQLite is retained for local research; production live startup requires PostgreSQL. No live order was placed during this upgrade.

## Registry and lifecycle

All 11 configured strategies are registered at `RESEARCH`, disabled for signals, and expose an `INSUFFICIENT_EVIDENCE` scorecard with sample size zero. There are no measured research experiments or scorecards in the current database. This is correct: no strategy is described as profitable, and none can reach `ACTIVE` without backtest, validation, and paper-trading evidence.

Configured modules: trend following, breakout, scalping, mean reversion, momentum, smart-money concepts, grid, sentiment bias, pattern heuristic, multi-timeframe confluence, and the normalized legacy alias. Configuration is only discovery scope; lifecycle governance is the activation authority.

## Gate assessment

| Control | Current setting | Assessment |
|---|---:|---|
| MT5 risk per trade | 0.5% | KEEP; broker-normalized sizing is bounded by equity and stop distance. |
| Daily loss limit / kill | 3% / 4% | KEEP; durable ledger blocks new exposure, not exits. |
| Weekly loss / total drawdown | 6% / 10% | KEEP. |
| Consecutive-loss limit | 5 | KEEP. |
| Live correlation cap | 0.85 | KEEP as an initial conservative bound; recalibrate only from portfolio evidence. |
| Portfolio VaR / ES | 2% / 3% | EXPERIMENTAL until return history and instrument coverage are adequate. |
| Marginal VaR increase | 0.5 percentage points | KEEP as a pre-trade concentration gate. |
| Activation sample floor | 30 | OPTIMIZE upward for high-turnover strategies; 30 is a minimum, not proof. |
| Minimum profit factor | 1.05 | OPTIMIZE; require confidence intervals and cost sensitivity, not a point estimate alone. |
| Maximum strategy drawdown | 20% | OPTIMIZE per mandate and strategy volatility. |
| Maximum portfolio correlation | 0.85 | KEEP as a rejection ceiling, not a diversification target. |

## Findings

- KEEP: lifecycle authority, structured scorecards, hierarchical timeframes, sample-gated probability calibration, deterministic OOS research, central entry risk, and exact-ticket exits.
- OPTIMIZE: strategy-specific sample requirements, regime-specific scorecards, empirical costs as observations accumulate, and portfolio limits based on actual mandate capital.
- EXPERIMENTAL: smart-money, sentiment, pattern, scalping, and grid modules until their hypotheses pass untouched OOS and paper evidence.
- REMOVE: none based solely on absent or recent performance. No statistically valid return sample exists yet.

The next permissible activity is research ingestion and paper trading. Activation or live scaling is not supported by current evidence.
