# Beacon V4 Institutional System Audit

Date: 2026-11-18

## Executive assessment

Beacon is a functional FastAPI/SQLAlchemy application with useful broker adapters, persistence, reconciliation, operator controls, multi-symbol orchestration, and a growing automated test suite. It is not yet an institutional trading platform. The principal limitations are execution-state ambiguity, an ensemble that is not statistically calibrated, fixed MT5 sizing, a simulator that does not reproduce the production decision path, insufficient realized strategy attribution, and risk controls that remain optional or process-local.

No available evidence demonstrates positive strategy expectancy. The active database contains no completed strategy scorecards, and historical trading records lack sufficient closed outcomes for defensible inference. Strategies therefore remain `RESEARCH` unless validation evidence is explicitly recorded.

## Current architecture assessment

| Component | Current implementation | Classification | Assessment |
|---|---|---|---|
| API and administration | FastAPI routes, operator access, mobile sessions, dashboard | OPTIMIZE | Useful foundation; large `main.py` and server-rendered dashboard are tightly coupled. |
| Market data | MT5, Binance, Coinbase, Kraken, OKX adapters | KEEP | Pluggable clients are useful; normalization, quality scoring, caching, and synchronized bars are incomplete. |
| Indicators | RSI plus private EMA/MACD/ATR/VWAP implementations | OPTIMIZE | Reproducible basics, but duplicated implementations and limited property testing create consistency risk. |
| Regime detection | EMA distance, ATR, volatility, volume thresholds | REBUILD | Coarse fixed thresholds, weak directional taxonomy, no uncertainty calibration or regime validation. |
| Strategy engine | Eleven heuristic builders in one class | REBUILD | Strategies are not independent deployable modules and confidence is not calibrated probability. |
| Multi-timeframe analysis | Role-based 1D/4H/1H/15M/5M/1M hierarchy | OPTIMIZE | Hierarchy and confirmed-candle handling now exist; synchronization, structure features, and countertrend policy need expansion. |
| Signal aggregation | Regime-weighted signed vote | REBUILD | Correlated indicators are summed and capped; lacks learned reliability, freshness, and conflict/duplicate models. |
| Strategy governance | Persistent lifecycle and scorecards | KEEP | Correct safety foundation; requires automated research-result ingestion and audit history. |
| Risk management | Spread, cooldown, caps, correlation, VaR/ES options | REBUILD | Logic is scattered through `TradingService`; many controls default to disabled and MT5 sizing is fixed. |
| Portfolio management | Exposure map, correlation/VaR checks, contribution evaluator | OPTIMIZE | Marginal contribution is implemented for research; live allocation and signed factor exposure are absent. |
| MT5 execution | Direct/queued market orders, retries, reconciliation | REBUILD | SELL does not identify the position ticket and position volume loses direction; exit safety is critical. |
| Binance execution | Market orders and protection-order watchdog | OPTIMIZE | Reasonable base; partial fills, amendments, and full order-state machine need stronger treatment. |
| Trade management | Initial SL/TP, limited watchdog behavior | REBUILD | No coherent trailing, break-even, partial-profit, time-stop, or invalidation state machine. |
| Backtesting | Event loop with costs, latency, partial fills, windows, Monte Carlo | REBUILD | Does not reproduce production gates; random runs are unseeded; window labels do not represent model fitting; partial fills distort trade counts. |
| Performance analytics | Trade P&L fields and strategy scorecard metrics | OPTIMIZE | Core metrics exist; realized attribution, exposure-adjusted metrics, bootstrap confidence intervals, and regime slices are missing. |
| ML | Optional logistic-style signal service | EXPERIMENTAL | Disabled and unproven; must not activate without dataset/model lineage and baseline superiority. |
| Persistence | Alembic, SQLite operational database, journals | OPTIMIZE | Auditable schema base; SQLite is unsuitable for concurrent production workers and old/current database continuity is unresolved. |
| Reconciliation | Broker fills/positions and execution request journal | KEEP | Important safety component; signed position and order-state semantics require correction. |
| Observability | Structured events and Prometheus text metrics | OPTIMIZE | Useful counters; missing latency histograms, strategy/risk attribution, alert routing, and durable incident events. |
| Security | Control key/IP restrictions, encrypted MT5 profiles, session auth | OPTIMIZE | Good foundations; secrets remain in local environment files and formal rotation/audit procedures are absent. |
| Tests | 143 unit/integration tests after P0-P3 completion | OPTIMIZE | Strong deterministic regression base; real broker modes and external PostgreSQL/alert recovery drills still require environment evidence. |

## Existing strategy inventory

| Strategy | Hypothesis | Classification | Primary weakness |
|---|---|---|---|
| trend-following | EMA20/EMA50 continuation | EXPERIMENTAL | Always directional; no ADX/strength validation or independent OOS evidence. |
| breakout | Recent range boundary continuation | EXPERIMENTAL | Boundary includes the current bar and threshold is heuristic. |
| scalping | EMA5/EMA13 with volume | REMOVE from 1H; EXPERIMENTAL on lower frames | Timeframe mismatch and no spread/latency-specific expectancy evidence. |
| mean-reversion | RSI plus two-standard-deviation reversion | EXPERIMENTAL | No stationarity/regime half-life validation. |
| momentum | MACD histogram plus relative volume | EXPERIMENTAL | Scale-sensitive MACD confidence and strong overlap with trend strategy. |
| smart-money-concepts | Liquidity sweep and rejection | EXPERIMENTAL | Simplified proxy does not establish BOS/CHOCH/order-block validity. |
| grid | Reversion around rolling mean | REMOVE from live; EXPERIMENTAL in research | Unbounded adverse inventory risk and no explicit grid portfolio controls. |
| sentiment-bias | Manual directional macro input | REMOVE when neutral | Static manual input is not a validated data feed. |
| pattern-heuristic | Drift/volatility/volume formula | EXPERIMENTAL | Untrained arbitrary formula, not predictive-model evidence. |
| multi-timeframe-confluence | EMA stack within one series | REMOVE | Name is misleading and duplicates the genuine timeframe hierarchy. |
| pivot-breakout | Confirmed pivot break plus volume oscillator | EXPERIMENTAL | Plausible structure but no sensitivity/OOS evidence. |

## Critical bugs and vulnerabilities

1. MT5 SELL requests omit `position`, so a hedging account can open an opposite position instead of closing the intended long.
2. MT5 position volume is summed without direction, making long and short exposure indistinguishable.
3. The active-position cap applies to SELL, so reaching the cap can block strategy exits.
4. Fixed MT5 lots make risk inconsistent across FX, JPY crosses, and gold; the professional risk recommendation is not applied to execution.
5. Confidence sums correlated votes and saturates near 0.99; it must not be interpreted as win probability.
6. The production backtest bypasses important live confidence, session, multi-timeframe, portfolio, and execution gates.
7. SQLite plus process-local locks/anchors cannot provide strong multi-worker production guarantees.
8. Daily-loss anchors reset in memory and are not a durable account-day risk ledger.
9. Historical records contain insufficient closed outcomes for expectancy claims.
10. Existing local credential storage and database copies require explicit backup, access, and rotation procedures.

## Quantitative weaknesses

- No statistically defensible evidence identifies a consistently negative or positive strategy; sample sufficiency is absent.
- Strategy returns are not independently attributed from signal through realized exit.
- No multiple-testing correction, deflated Sharpe, probabilistic Sharpe, or bootstrap uncertainty.
- No deterministic event ordering for same-bar SL/TP ambiguity.
- No synchronized portfolio backtest across instruments and strategies.
- Regime thresholds are hard-coded heuristics rather than validated stable parameters.
- Transaction costs are broad assumptions instead of symbol/session-specific empirical estimates.
- Survivorship is not addressed because instrument-universe history is not versioned.
- Walk-forward output does not currently refit or select a model inside each training fold.

## Risk-management deficiencies

- Several portfolio and loss limits can be disabled with zero values.
- No durable weekly-loss, total-drawdown, consecutive-loss, leverage, or emergency-liquidation controller.
- No central pre-trade `RiskDecision` object with an auditable list of passed and failed rules.
- Correlation checks operate mainly on symbol returns, not strategy/factor/directional risk contributions.
- Position caps count positions but do not distinguish entry, reduction, exit, hedge, or liquidation intent.
- Account equity, margin, contract value, stop distance, and currency conversion are not combined into MT5 execution size.

## Recommended target architecture

1. `market_data`: normalized bars/ticks, quality checks, confirmed-candle synchronization, immutable datasets.
2. `regimes`: directional and volatility state with uncertainty and versioned features.
3. `timeframes`: hierarchical market context and synchronized feature snapshots.
4. `strategies`: independent strategy interface returning versioned structured signals.
5. `signals`: calibrated aggregation, conflict resolution, expiry, deduplication, and attribution.
6. `research`: deterministic simulator, dataset splits, walk-forward, bootstrap, sensitivity, and experiment registry.
7. `performance`: standalone and portfolio scorecards with confidence intervals.
8. `portfolio`: allocation, signed exposures, marginal risk, concentration, and capital budgets.
9. `risk`: centralized durable pre-trade/post-trade controller and emergency state.
10. `execution`: broker-neutral order state machine with explicit intent and position tickets.
11. `trade_management`: versioned exit policy, stop amendments, partial targets, and time/invalidation exits.
12. `operations`: reconciliation, metrics, alerts, audit events, backups, and recovery.

## Prioritized implementation roadmap

### P0: capital and execution safety

1. Make MT5 exposure signed and require a position ticket for exits. **Implemented 2026-11-18.**
2. Ensure position/exposure caps block only risk-increasing orders. **Implemented 2026-11-18.**
3. Add a durable emergency kill switch that blocks entries while preserving exits. **Implemented 2026-12-01.**
4. Replace fixed MT5 lots with stop-distance/equity/contract-aware risk sizing. **Implemented 2026-12-01.**
5. Persist daily/weekly/drawdown risk state. **Implemented 2026-12-01.**

### P1: research correctness

1. Create independent strategy interfaces and outcome attribution. **Implemented 2026-12-02.**
2. Rebuild the simulator for deterministic production-path parity. **Implemented 2026-12-02.**
3. Add synchronized multi-instrument portfolio backtesting and empirical costs. **Implemented 2026-12-02.**
4. Automate lifecycle scorecard ingestion with OOS, walk-forward, sensitivity, and bootstrap evidence. **Implemented 2026-12-02.**
5. Calibrate strategy probabilities rather than summing heuristic confidence. **Implemented 2026-12-02.**

### P2: portfolio and trade management

1. Add signed currency/factor exposure and risk-budget allocation. **Implemented 2026-12-02.**
2. Add centralized risk decisions and marginal contribution gates to live proposals. **Implemented 2026-12-02.**
3. Implement explicit position-management state machines and broker amendments. **Implemented 2026-12-02.**

### P3: operations and interface

1. Split the API, orchestration, and dashboard modules. **Implemented 2026-12-02.**
2. Move production persistence to PostgreSQL. **Enforced for live production 2026-12-02; environment deployment evidence remains mandatory.**
3. Expand strategy/risk/research dashboards and alerting. **Implemented 2026-12-02.**
4. Add backup/restore drills, secret rotation, incident audit, and staged deployment evidence. **Implemented 2026-12-02.**

## Phase acceptance rule

A phase is complete only when its interfaces, migrations, tests, documentation, and operational failure modes are verified. Profitability is never inferred from unit tests or fabricated scorecards. Live activation remains governed by explicit validation and paper-trading evidence.
