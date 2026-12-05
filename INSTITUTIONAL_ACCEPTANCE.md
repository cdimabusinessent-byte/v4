# Institutional P0-P3 Acceptance Matrix

Verified: 2026-12-02. Profitability is not asserted. Live trading remains disabled.

| Priority | Acceptance evidence | Status |
|---|---|---|
| P0 | Signed MT5 exposure; exact-ticket exits; entry-only caps; durable emergency halt; equity/stop/tick sizing; durable daily, weekly, drawdown, and loss-streak ledger. | COMPLETE |
| P1 | Independent strategy modules and attribution; shared live/simulator decision policy; deterministic train/validation/OOS and walk-forward simulator; synchronized portfolio testing; immutable experiments; empirical provider/symbol/session TCA profiles; sample-gated calibration. | COMPLETE |
| P2 | Signed currency allocation; structured durable central risk decisions; correlation, VaR, ES, and marginal-VaR proposal gates; versioned position management; direct and durable queued exact-ticket amendments, partial exits, and closures. | COMPLETE |
| P3 | Modular operations/research/positions routers and dashboard projection; PostgreSQL live-production enforcement and readiness endpoint; durable incident/alert/deployment evidence; verified backup/restore drill; fingerprint-only secret-rotation audit; institutional dashboard summaries. | COMPLETE |

## Institutional UI acceptance

| Priority | Acceptance evidence | Status |
|---|---|---|
| UI-P0 | External assets, semantic shell, global safety state, reduced motion, typed/versioned projections, keyboard focus, and protected confirmation components. | COMPLETE |
| UI-P1 | Command/risk/execution workspaces, measured-versus-unavailable risk evidence, exact-ticket audited management, distinct execution states, pagination/filtering, and CSV exports. | COMPLETE |
| UI-P2 | Lifecycle registry/detail, scorecards with insufficient-evidence states, hierarchical timeframe roles, standalone-versus-portfolio evidence, and reproducible research disclosures. | COMPLETE |
| UI-P3 | Operations/admin workspaces, global incidents/alerts, restore/rotation evidence, separated profile test/save/activate/delete, mobile monitoring restrictions, print views, and accessibility/performance verification. | COMPLETE |

Verification: `145` automated tests pass. Playwright inspected every workspace, keyboard skip navigation, confirmation dialogs, and 375/768/1024/1440 responsive layouts with no console errors. Lighthouse Command Center scores: accessibility `1.00`, performance `0.97`; initial HTML is approximately 11 KB. No live order was authorized or placed.

## Verification boundaries

- Automated tests validate deterministic business behavior and failure modes; they do not establish strategy profitability.
- PostgreSQL enforcement and readiness are implemented, but this workspace intentionally uses SQLite for development. A real PostgreSQL environment must pass connectivity, migration, backup, and restore evidence before controlled live deployment.
- Telegram delivery uses durable attempt records, but external delivery requires configured credentials and network availability.
- All 11 strategies remain in `RESEARCH` with insufficient-evidence scorecards. Historical, OOS, walk-forward, stress, and paper stages must be populated in order.
