# Beacon Market Intelligence Engine — implementation plan

Status: **completed plan record (reconciled 2026-12-29).** Phases 1 to 6 built and Phase 7 validation passed, 2026-12-28. No further engine phase is planned; the text below is the design record, and the status here is authoritative. Config,
contracts, source registry, source health, RSS/Atom collection, manual calendar
import, deduplication, the scheduled refresh loop with a manual admin endpoint,
the classifier, the impact score, currency strength, anomaly detection, the
saved strength snapshot and anomalies of one pass, the shared worker-written
candle cache, the historical event study, migrations `000054` to `000060` and
their tests are in place. No further engine phase is planned. This document turns the
product brief "Beacon — Market Intelligence Engine" into a phased plan for the
existing Beacon v4 code. Read with `ARCHITECTURE.md`, `SAAS_SECURITY.md`,
`SAAS_MEMBERSHIP_PLAN.md` and `docs/AI_COMPANION_PLAN.md`.

## 0. Decision summary

| Question | Decision |
|---|---|
| New application or new service? | No. Add modules inside `v4/app`, served by the same FastAPI app. |
| New database? | No. Use the existing SQLAlchemy and Alembic setup. |
| New queue or scheduler? | No. Reuse the existing background loops in `app/services/bot_runtime.py`. Add one loop with an advisory lock for multi-instance safety. |
| New trading engine? | No. The signal engine and risk engine stay authoritative. Intelligence is an input only. |
| Can intelligence place an order? | No. No intelligence module imports an execution or write service. |
| Where does data live? | Public market data is global. User preferences, saved views and annotations are tenant-scoped. |
| Can AI invent facts? | No. AI explains stored, verified rows only. Missing data is reported as missing. |
| Paid news vendor required? | No. Official feeds, official APIs and the existing MT5 data come first. |
| When does a source go live? | Only after its licence, terms and attribution pass review. A source can stay disabled by config. |

## 1. Architecture assessment

### 1.1 What exists and must be reused

| Need | Existing piece | Use in this plan |
|---|---|---|
| Web app and routing | FastAPI app in `app/main.py`, modular routers in `app/api/` | Add `app/api/intelligence.py` and page routes in `app/api/dashboard.py`. |
| Pages and front end | Jinja templates, `app/static/js`, `app/static/css`, design tokens | Extend `app/templates/pages/market_intelligence.html`; do not add a framework. |
| ORM and migrations | SQLAlchemy models in `app/models/`, Alembic in `alembic/versions/` | New global tables plus a small tenant table. Head is now `20261227_000055_market_intelligence_collection`. |
| Tenant isolation | `TenantScope`, `set_database_tenant`, `app/services/rls_manifest.py` | Tenant-owned tables go in the RLS manifest. Global data stays outside RLS, like `macro_snapshots`. |
| MT5 market data | MT5 snapshots in `app/domain/trading/snapshots.py`; candle reads through `MT5Service.get_klines` in `app/services/mt5.py`; execution stays in the MT5 worker | Reuse the existing snapshot and candle read paths. Candles are fetched live; there is no candle table today. Never open a second MT5 connection in the web process. |
| Macro data | `app/services/macro_data.py`, `macro_snapshots`, `macro_events` | Extend this pipeline; do not replace it. |
| News calendar | `app/services/news_calendar.py`, `macro_events` | Replace the static list with a stored calendar behind a provider interface. Keep the stand-aside API. |
| AI client and companion | `app/services/ai_client.py`, `app/services/ai_companion.py`, `ai.*` tables, tool registry, plans and quotas | Add read-only intelligence tools to `COMPANION_TOOLS`. |
| Notifications | `TenantNotification`, `app/services/notifications.py`, `app/services/push.py`, `app/services/ai_proactive.py` | Reuse for high-impact event notices. Keep opt-in and throttling. |
| Plan gates | `app/services/plans.py`, `TenantEntitlement`, `require_feature` in `app/services/entitlements.py` | Add feature codes only when the page is gated. |
| Admin area | `app/templates/pages/administration.html`, admin routers | Add source health and settings blocks. |
| Background loops | `app/services/bot_runtime.py` (`_background_macro_refresh_loop`, billing loop, reconciliation loop) | Add `_background_intelligence_refresh_loop` with one advisory lock. |
| Logging and errors | Structured `_log_event` calls and short error codes | Follow the same pattern. |

### 1.2 Gaps this plan fills

- **No source registry.** Official sites are not tracked, polled or health-checked.
- **No stored news.** `news_bias.py` calls the model on a headline string. There is no news table, no dedupe and no source URL.
- **Calendar is static.** `news_calendar.py` holds a hard-coded 2026 list in Python.
- **No currency strength.** No relative strength service over the saved pair set.
- **No anomaly detection.** No rolling baseline, z-score or spread anomaly record.
- **No historical event study.** No event-reaction table.
- **No unified snapshot.** The AI companion reads per-tool data but has no single intelligence package.

### 1.3 Boundary rules

1. The web server never sends an order. Intelligence writes only its own rows.
2. The intelligence layer never calls the risk engine to change a limit. It may read limits and report them.
3. The signal engine keeps its current decision path. Intelligence is optional input, disabled by default.
4. If a provider fails, trading, exits and risk checks continue. Intelligence says "unavailable" or "stale".
5. No module stores or logs provider keys. Keys live in settings and env only.
6. Public data is fetched once per refresh, not per tenant or per request.

## 2. Component map

New code lives under `app/services/intelligence/` as small modules. Each module
has a provider-free interface and a unit test.

```text
app/services/intelligence/
  __init__.py
  contracts.py          # dataclasses: SourceItem, CalendarEvent, Anomaly, Snapshot
  sources.py            # source registry, fetch policy, health, backoff
  news_collector.py     # RSS/Atom/API adapters -> MarketNews rows
  calendar.py           # provider interface + adapters -> EconomicEvent rows
  classifier.py         # deterministic rules + optional AI fallback
  currency_impact.py    # transparent score and explanation
  currency_strength.py  # relative strength from MT5 candle reads
  anomalies.py          # volatility, momentum, volume, spread, correlation
  event_study.py        # historical reaction windows
  aggregator.py         # one MarketIntelligenceSnapshot per refresh
  ai_tools.py           # read-only tool functions for the companion
  notifications.py      # high-impact event and anomaly notices
```

HTTP routes:

The existing `app/api/market_intelligence.py` holds the professional-analysis
endpoints only. Add a separate data router so the two concerns stay apart:

```text
app/api/intelligence.py
  GET  /api/intelligence/snapshot
  GET  /api/intelligence/currencies
  GET  /api/intelligence/events?window=...
  GET  /api/intelligence/news?currency=...&limit=...
  GET  /api/intelligence/anomalies?symbol=...&limit=...
  GET  /api/intelligence/instrument/{symbol}
  GET  /api/intelligence/sources           # admin only
  POST /api/intelligence/refresh           # admin only, one pass
```

Page routes stay in `app/api/dashboard.py`:

- Extend `/ui/market-intelligence` with intelligence panels.
- Add `/ui/market-intelligence/sources` for administrators, or extend the
  existing Administration page. Prefer the Administration page to avoid a new
  top-level workspace.

## 3. Data model

All timestamps are UTC. All tables use the existing naming style and
`Mapped`/`mapped_column`.

### 3.1 Global tables (outside tenant RLS)

These hold public data. They are outside `RLS_TENANT_TABLES`, like
`macro_snapshots`.

| Table | Key fields | Notes |
|---|---|---|
| `intelligence_sources` | `id`, `code`, `name`, `kind` (`rss`,`atom`,`api`,`html`), `url`, `enabled`, `poll_seconds`, `terms_reviewed_at`, `terms_note`, `created_at`, `updated_at` | One row per source. Admin toggles. |
| `intelligence_source_health` | `source_id`, `checked_at`, `ok`, `http_status`, `items`, `error_code`, `last_success_at`, `next_attempt_at` | Append-only. Retention 30 days. |
| `market_news` | `id`, `source_id`, `external_id`, `url`, `title`, `summary`, `published_at`, `collected_at`, `currencies_json`, `category`, `sentiment`, `importance`, `confidence`, `facts_json`, `dedupe_hash` | Unique `(source_id, dedupe_hash)` and unique `url` when present. |
| `economic_events` | `id`, `provider`, `external_id`, `title`, `currency`, `country`, `category`, `importance`, `scheduled_at`, `actual`, `forecast`, `previous`, `revised_previous`, `status`, `source_url`, `collected_at`, `updated_at` | Unique `(provider, external_id)`. |
| `currency_strength_snapshots` | `id`, `as_of`, `timeframe`, `payload_json` | One row per refresh and timeframe. |
| `market_anomalies` | `id`, `detected_at`, `symbol`, `timeframe`, `kind`, `severity`, `confidence`, `measurements_json`, `expires_at`, `resolved_at` | Append-only. Dedupe by `(symbol, timeframe, kind, bucket)`. |
| `market_candle_cache` | `symbol`, `interval`, `provider`, `bars`, `payload_json`, `first_candle_at`, `last_candle_at`, `as_of`, `updated_at` | Written by the MT5 worker, read by the web process. Unique `(symbol, interval)`. |
| `historical_event_reactions` | `id`, `event_id`, `symbol`, `window_minutes`, `price_before`, `price_after`, `mfe`, `mae`, `volatility_before`, `volatility_after`, `computed_at` | Unique `(event_id, symbol, window_minutes)`. |
| `market_intelligence_snapshots` | `id`, `as_of`, `regime`, `payload_json`, `confidence`, `stale`, `created_at` | One per refresh. The page and AI read the newest. |

These tables are global because the data is public. They do not get a
`tenant_id`. They stay outside `RLS_TENANT_TABLES`, the same rule that
`macro_snapshots` and `macro_events` follow today.

### 3.2 Tenant tables (inside RLS)

| Table | Key fields |
|---|---|
| `intelligence_user_preferences` | `tenant_id`, `user_id`, `watchlist_json`, `notify_events`, `notify_anomalies`, `min_importance`, `updated_at` |

Add `intelligence_user_preferences` to `RLS_TENANT_TABLES` and the migration
guard. No other tenant table is needed for phase 1.

### 3.3 Migration plan

- `20261227_000054_market_intelligence_core`: global tables plus the tenant
  preferences table, indexes, unique constraints and RLS policy. The current
  head is `20261227_000053_ai_companion_voice`.
- Later migrations add only what a phase needs. Do not create empty tables for
  phases that are not built.
- Downgrade drops the tables in reverse order and leaves the RLS manifest
  consistent.

## 4. Provider interfaces and licensing gate

### 4.1 Interfaces

```python
class NewsProvider(Protocol):
    code: str
    async def fetch(self, since: datetime) -> list[SourceItem]: ...

class CalendarProvider(Protocol):
    code: str
    async def fetch(self, start: date, end: date) -> list[CalendarEvent]: ...
```

Adapters:

- `RssNewsProvider` for official RSS/Atom feeds.
- `HtmlAnnouncementProvider` for official pages with a stable list, only when
  the terms allow it.
- `ApiCalendarProvider` for a calendar with documented commercial rights.
- `ManualCalendarProvider` for a CSV import, as the zero-cost fallback.

### 4.2 Licensing gate

Each source row has `terms_reviewed_at` and `terms_note`. A source stays
`enabled=false` until an operator records the review. The collector refuses to
run an enabled source with no review date. This is a hard stop, not a comment.

Rules:

- Store metadata, a short permitted excerpt and the original URL. Do not store
  full copyrighted articles.
- Respect `robots.txt`, rate limits and `Retry-After`.
- One request per source per poll. Exponential backoff on failure.
- Record the collector user agent and contact.
- A source that fails three times in a row is disabled until an admin enables
  it again.

## 5. Classification and scoring

### 5.1 Classification

First pass is deterministic:

- Keyword and phrase rules map a headline to a category and a primary currency.
- A currency vocabulary covers USD, EUR, GBP, JPY, CHF, CAD, AUD and NZD.
- Surprise is computed from `actual - forecast`, scaled by the event's
  historical surprise distribution when enough rows exist.
- Missing values stay `None`; they never become zero.

Second pass is optional AI:

- Only when the deterministic pass has low confidence and the AI budget allows.
- Input is the stored title and summary plus the event row. Output is a strict
  JSON schema.
- The result is stored with `model` and `prompt_version` so it can be audited
  and re-run.
- AI output never changes a number that Beacon computed.

### 5.2 Impact score

```text
impact = importance_weight
       * surprise_factor
       * source_reliability
       * currency_relevance
       * market_confirmation
```

- Each factor is in `[0, 1]`.
- Weights are settings, documented in `docs/MARKET_INTELLIGENCE_SCORING.md`
  with the reason for each default.
- `market_confirmation` comes from observed price reaction, not from the
  headline.
- The final score is normalized to `[0, 1]` and stored with every factor so an
  answer can explain it.
- A positive number never means "bullish" by itself. Direction is a separate
  field, and a rate rise below expectation can be bearish for that currency.

## 6. Currency strength

Input: MT5 candles from `MT5Service.get_klines` for a platform pair set (the
eight majors and their crosses), not one tenant's saved pairs. Strength is
global public data, so it must not change per tenant. Candles are not persisted
today, so the refresh reads them live or the worker writes a small market-data
cache first. The web process must not open a second broker session for
execution.

Method:

1. Build a currency graph from the available pairs.
2. For each timeframe, compute log return and ATR-normalized return.
3. Solve relative strength with a least-squares fit over the pair returns.
4. Add a momentum term and a multi-timeframe agreement term.
5. Weight each pair by data quality; drop stale or thin instruments.
6. Report the ranking, the change, confidence, supporting pairs and conflicting
   pairs.

Output shape:

```json
{
  "as_of": "...",
  "timeframe": "H1",
  "currencies": {"USD": {"score": 0.72, "rank": 1, "change": 0.12, "confidence": 0.81}},
  "supporting": ["EURUSD", "GBPUSD"],
  "conflicting": ["USDJPY"],
  "missing": ["NZDUSD"]
}
```

Missing pairs are reported, never filled with zero.

## 7. Anomaly detection

Use rolling robust baselines, not fixed thresholds.

- Volatility: ATR expansion against a rolling median and MAD.
- Candle: body and range z-score against the same timeframe.
- Momentum: return acceleration and divergence across related pairs.
- Volume: tick-volume z-score, and price move without volume.
- Spread: current spread against the instrument's rolling median.
- Correlation: rolling correlation break against a longer window.
- Currency-wide: the same direction on at least three pairs that share a leg.

Every anomaly stores its measurements, threshold, baseline window, severity,
confidence, detection time and expiry. An anomaly with no expiry is a bug.
A minimum cooldown per `(symbol, timeframe, kind)` stops alert floods.

## 8. Historical event study

- Use only data that existed at the event time. No look-ahead.
- Reaction windows: 1m, 5m, 15m, 30m, 1h, 4h, 1d.
- Compute only the windows the data supports.
- Store price before, price after, MFE, MAE and volatility before/after.
- Keep overlapping events flagged; do not present them as clean single-event
  reactions.
- A reproducible run takes an `as_of` date and a fixed input set.

## 9. Aggregator and AI tools

`MarketIntelligenceAggregator.build(db)` returns one JSON-safe snapshot:

- `as_of`, `regime`, `overall_confidence`, `stale`
- `currencies`: strength, fundamental bias, confirmation, confidence
- `events`: upcoming and just released
- `news`: classified items with source URLs
- `anomalies`: active anomalies
- `risk_conditions`: event windows and stale flags
- `sources`: freshness and health summary

Every block carries `source`, `as_of` and `stale`. A missing block says
`available: false` and a reason. It is never shown as neutral.

Add these read-only tools to `COMPANION_TOOLS`:

- `get_market_intelligence`
- `get_currency_strength`
- `get_currency_outlook`
- `get_upcoming_economic_events`
- `get_recent_economic_releases`
- `get_recent_market_news`
- `get_market_anomalies`
- `get_instrument_market_context`
- `get_historical_event_reaction`
- `get_position_fundamental_exposure`

Each tool returns `{data, as_of, source, stale}` or `{error: "not_available"}`.
The existing tool-registry test must still prove no write function is
registered.

## 10. Integration with signals and risk

Intelligence is off by default. When on, each strategy config can choose:

- `off`
- `informational`
- `confirmation`
- `risk_modifier`
- `eligibility_filter`

The current `strategy_configs` table has no intelligence field. Phase 5 adds a
nullable `intelligence_mode` column in a separate migration. Until then, the
global switch is the only control.

Rules:

- The existing risk engine and emergency halt remain authoritative.
- No intelligence rule can raise a risk limit.
- A filter is deterministic, logged with its inputs, and backtestable.
- No filter goes live without the existing strategy lifecycle and
  out-of-sample evidence.
- A conflicting signal is flagged, not automatically rejected.
- The snapshot stores the intelligence version used, so a later review can
  reproduce the decision.

## 11. Dashboard and admin

Extend `app/templates/pages/market_intelligence.html` with panels, not a new workspace:

- Market overview: regime, volatility, freshness.
- Currency strength grid: eight currencies, rank and change.
- Economic calendar: upcoming, released, importance, actual vs forecast.
- News intelligence: source, currency, category, sentiment, confidence, link.
- Anomalies: active, severity, evidence.
- Instrument panel: fundamental context, events, news, anomalies, signal
  context.
- Source health: admin only.

Visual rules:

- The page already loads `lightweight-charts` from unpkg for the price chart.
  Phase 6 either vendors that file under `/static/` or the test allows this one
  existing script. Do not add another external script.
- Verified fact, analytical interpretation and unconfirmed observation get
  different labels, not only different colours.
- Every card shows `as_of` and a stale marker.
- Missing data says "Not available" with a reason.
- Mobile uses the existing drawer and table-card behaviour.

## 12. Scheduling and reliability

- One new loop in `bot_runtime.py`: `_background_intelligence_refresh_loop`.
- It runs only when `intelligence_enabled` is true.
- A PostgreSQL advisory lock and a process lock stop duplicate passes.
- Each source poll has a timeout, a retry cap and a circuit breaker.
- The loop writes source health even when it fails.
- No HTTP request waits for a provider. Page reads use stored rows only.
- Cache the snapshot and serve it with its `as_of` until the next pass.
- The chart endpoints `/api/market/candles` and
  `/api/market/candles-batch` read three layers in order: the 60 s in-process
  cache, then the shared worker-written `market_candle_cache`, then the live
  provider. A chart load for a cached pair therefore opens no MT5 session in
  the web process. A broker name such as `EURUSDz` finds the plain `EURUSD`
  row. A miss, a stale row or a request for more than 100 bars falls through
  to the live read.
- On deployment MT5 is the market data for every broker account. The primary
  source for the analysis is the shared candle cache: the MT5 worker writes
  `market_candle_cache` every `intelligence_candle_cache_interval_seconds`
  (240 s) and the web process reads it with
  `intelligence_candle_cache_max_age_seconds` (900 s). The pass then runs with
  no broker session of its own. A cache miss or a stale row is reported in
  `analysis.cache` (`missed`, `stale`, `fresh`, `live`), never filled with
  zero.
- A live read is only a fallback. It uses the normal market-data path, which
  is safe for the web process: `Mt5TradingClient` holds one module lock around
  each `initialize`/`shutdown` session, so the chart endpoint and the pass
  never open two sessions at the same time. An operator can turn it off with
  `intelligence_analysis_allow_mt5=false`; the pass then reads the cache only
  and reports `live_read: mt5_read_disabled`.
- The shared MT5 session lock has a bounded wait. A waiting read takes the
  lock for `mt5_session_lock_timeout_seconds`, or half the operation timeout
  when that value is 0, between 0.5 and 30 s. After that it raises
  `Mt5SessionBusyError` and logs `mt5_session_busy`, so one hung terminal read
  cannot block market data for ever. `mt5_session_state()` reports `busy`,
  `age_seconds`, `thread` and `stuck` (held longer than 60 s). A truly hung
  MT5 call keeps its thread, so a process restart is the only recovery that
  clears it; every reader fails fast until then.
- A slow provider cannot stall the pass. Each pair read has
  `intelligence_analysis_pair_timeout_seconds`, and the whole read has
  `intelligence_analysis_budget_seconds`. A pair that times out is reported
  in `timed_out_pairs`. Pairs left when the budget runs out are reported in
  `skipped_pairs`, and `budget_exceeded` is true. When five pairs in a row
  fail or time out, the pass stops early: the rest go to `skipped_pairs` and
  `stopped_early` is true. A live 28-pair H1 read on the local terminal took
  0.4 s in total. An empty series is reported in `missing_pairs`, not as a
  provider failure.
- Data retention: news 90 days, anomalies 90 days, source health 30 days,
  snapshots 30 days, event reactions kept. Settings control each value. The
  built part runs in the maintenance loop: `purge_intelligence_data` deletes
  news by `collected_at`, anomalies by `detected_at` and source health by
  `checked_at`. The loop starts when billing or intelligence retention is
  enabled, so retention does not depend on billing. Event reactions are kept.

## 13. Configuration

Add to `app/config/__init__.py`:

```text
intelligence_enabled: bool = False
intelligence_refresh_seconds: int = 300
intelligence_news_retention_days: int = 90
intelligence_anomaly_retention_days: int = 90
intelligence_source_health_retention_days: int = 30
intelligence_snapshot_retention_days: int = 30
intelligence_source_timeout_seconds: float = 15.0
intelligence_source_max_retries: int = 2
intelligence_ai_enabled: bool = False
intelligence_ai_daily_tokens: int = 20000
intelligence_ai_min_confidence: float = 0.55
intelligence_event_window_minutes_before: int = 60
intelligence_event_window_minutes_after: int = 60
intelligence_anomaly_cooldown_minutes: int = 30
intelligence_calendar_provider: str = "manual"
intelligence_analysis_enabled: bool = True
intelligence_analysis_allow_mt5: bool = True
intelligence_candle_cache_enabled: bool = True
intelligence_candle_cache_max_age_seconds: int = 900
intelligence_candle_cache_interval_seconds: int = 240
intelligence_analysis_pair_timeout_seconds: float = 4.0
intelligence_analysis_budget_seconds: float = 45.0
intelligence_analysis_max_pairs: int = 28
intelligence_news_sources: str = ""   # comma list of source codes
intelligence_user_agent_contact: str = "ops@beacon.local"  # contact shown in collector User-Agent
```

Secrets stay in env only: `INTELLIGENCE_CALENDAR_API_KEY` if a provider needs
one. No key in the database or in a page.

## 14. Phases

### Phase 1 — Foundation (built 2026-12-27)

- Contracts, source registry, health table, config, logging.
- Migration `20261227_000054` with the global tables and tenant preferences.
- RLS manifest entry.
- Admin page block to list sources and health.
- Tests: source registry, disabled-by-default, health write, migration up/down.
- Built in `app/models/intelligence.py`, `app/services/intelligence/`,
  `app/config/__init__.py`, `app/services/rls_manifest.py`,
  `alembic/versions/20261227_000054_market_intelligence_core.py` and
  `tests/test_market_intelligence_phase_1.py` (8 tests). The admin page block
  is deferred to Phase 6; Phase 1 exposes `source_status()` for it.

### Phase 2 — Collection (built 2026-12-27)

- RSS/Atom adapters, manual calendar import, dedupe, normalization.
- News and event persistence with UTC timestamps and source URLs.
- Source health and backoff.
- Tests: feed parsing fixtures, dedupe, bad feed, timeout, retry cap.
- Built in `app/services/intelligence/feeds.py` (RSS/Atom parser),
  `app/services/intelligence/news.py` (collector, dedupe, health),
  `app/services/intelligence/calendar.py` (CSV import),
  `app/models/intelligence.py` (news and event tables),
  `alembic/versions/20261227_000055_market_intelligence_collection.py` and
  `tests/test_market_intelligence_phase_2.py` (11 tests).
- The collector never raises a provider error to the caller. A failed fetch,
  bad status or bad XML writes a health row and returns an error code.
- A repeated feed item is skipped by `(source_id, dedupe_hash)`. A calendar row
  is upserted by `(provider, external_id)`.

### Phase 3 — Intelligence (built 2026-12-27)

- Deterministic classifier and currency impact score.
- Currency strength from MT5 candle reads.
- Anomaly detection.
- Tests: known headlines, surprise sign, no zero for missing data, strength on
  synthetic pairs, anomaly thresholds.
- Built in `app/services/intelligence/classifier.py` (phrase rules, currency
  vocabulary, confidence, `ai_recommended`), `currency_impact.py` (the five
  factors, every factor stored), `currency_strength.py` (ridge least-squares
  over pair returns, missing pairs reported), `anomalies.py` (robust median and
  MAD baselines, expiry and cooldown bucket), `app/models/intelligence.py`
  (`currency_strength_snapshots`, `market_anomalies`),
  `alembic/versions/20261227_000056_market_intelligence_analysis.py` and
  `tests/test_market_intelligence_phase_3.py` (18 tests).
- The scheduled loop and the manual run are also built:
  `app/services/intelligence/refresh.py` (`refresh_once`),
  `run_intelligence_refresh_once` and `_background_intelligence_refresh_loop`
  in `app/services/bot_runtime.py` (process lock plus PostgreSQL advisory lock),
  and `POST /api/intelligence/refresh` for a platform administrator in
  `app/api/intelligence.py`. Both paths run the same function.
- One pass now saves its analysis too. `app/services/intelligence/analysis.py`
  reads candles once with the caller's reader, fits the strength, stores one
  `currency_strength_snapshots` row and stores the new `market_anomalies`
  rows. An unavailable result is not stored, and a repeated save of the same
  `as_of` and timeframe adds no duplicate. The pass reports the analysis block
  (`available`, `strength_saved`, `anomalies_saved`, `failed_pairs`).
- `POST /api/intelligence/refresh` gets its own database session from
  `SessionLocal`, so the pass never closes the request's session.

### Phase 4 — Historical analysis (built 2026-12-27)

- Event reaction table and computation.
- Repro run with `as_of`.
- Tests: no look-ahead, missing window skipped, overlap flagged.
- Built in `app/services/intelligence/event_study.py` (windows 1m to 1d,
  `compute_reactions`, `usable_candles`, `overlapping_event_times`,
  `save_reactions`, `run_event_study`), `app/models/intelligence.py`
  (`historical_event_reactions`), `alembic/versions/20261227_000057_market_intelligence_event_study.py`
  and `tests/test_market_intelligence_phase_4.py` (17 tests, including the
  MT5 read guard and the read timeout and budget).
- No look-ahead: a candle after `as_of` is never read. A window is computed
  only when the candles reach its end and `as_of` is at or after it. A thin
  baseline leaves `volatility_before` as `None`.
- Overlap: `overlapping` is stored per row, and `overlapping_event_times`
  reports the nearby events. An overlapping reaction is never shown as a clean
  single-event reaction.
- Reproducible run: `as_of` is stored with each row, and the unique key
  `(event_id, symbol, window_minutes)` updates a row on a rerun.

### Phase 5 — Integration (built 2026-12-27)

- Aggregator and companion tools.
- Optional signal context fields, off by default.
- High-impact event notification through the existing notification service.
- Tests: tool registry read-only, companion answer cites source, notification
  opt-in and throttle.

### Phase 6 — Dashboard and admin (built 2026-12-28)

- Panels on the existing page, source health, filters.
- Tests: page 200, no external script, missing data text, admin permission.
- Built in `app/services/intelligence/dashboard.py` (URL filters and instrument
  context), `app/api/intelligence.py` (stored-data endpoints, admin source list
  and source control), `app/api/dashboard.py` (page and admin context),
  `app/templates/pages/market_intelligence.html` (overview, currency strength,
  calendar, news, anomalies, instrument and source-health panels),
  `app/templates/pages/administration.html` plus
  `app/static/js/administration.js` (source health, controls, and a clear
  skipped-pass message when the engine is off), and
  `tests/test_market_intelligence_phase_6.py` (6 tests).
- The page keeps the one existing `lightweight-charts` script and adds no other
  external script. Source health and source controls appear only for a platform
  administrator when `SAAS_PLATFORM_ADMIN_ENABLED=true`.
- Filters use URL query parameters: `currency`, `importance`, `event_window`
  and `anomaly_severity`. A missing block shows "Not available" with its reason.

### Phase 7 — Validation (passed 2026-12-28)

- Full suite, migration up/down, tenant isolation, provider outage.
- Backtest comparison only if a strategy filter is enabled.
- Documentation and licence review.
- Validated on SQLite: the full test suite passes; Alembic upgrades from the
  base schema to `20261227_000060_strategy_intelligence_mode`, downgrades to
  `20261227_000053_ai_companion_voice`, and upgrades again. The SQLite
  migration tests cover `000054` to `000060`; PostgreSQL RLS tests cover
  `intelligence_user_preferences` and remain gated by `RUN_POSTGRES_TESTS=1`.
- Provider outage: a failed fetch writes a `fetch_failed` health row and no
  news row; a failed aggregator read returns no signal context, so signal and
  risk logic continue without intelligence.
- Disabled by default: `intelligence_enabled=false` returns no mode and no
  signal context. Context attachment is informational only and adds no action
  or order field. High-impact notices are opt-in and throttled.
- No strategy filter is enabled by default (`intelligence_mode` stays null or
  off), so the backtest comparison gate does not apply yet.
- Licence review: official sources stay disabled until an operator records
  `terms_reviewed_at`; the manual calendar stays the default provider; no paid
  news vendor is required; stored rows keep metadata, a short excerpt and the
  original URL only.
- Validation tests live in `tests/test_market_intelligence_phase_7.py`, with
  RLS checks in `tests/test_rls_manifest.py` and `tests/test_postgres_rls.py`.

## 15. Testing plan

Unit:

- Feed and API parsers with fixtures.
- Event normalization, timezone conversion, dedupe hash.
- Classifier and score factors.
- Strength solver on synthetic pairs.
- Anomaly detection on synthetic series.
- Event-study windows and no look-ahead.

Integration:

- SQLite and PostgreSQL migrations.
- RLS on `intelligence_user_preferences`.
- Collector with a fake fetcher.
- Aggregator with stale and missing blocks.
- Companion tools with a fake service.
- Admin permission checks.

Trading safety:

- Intelligence disabled: signal output is byte-identical to today.
- Provider outage: risk checks and exits still run.
- Conflicting intelligence: no automatic order, only a logged context.
- Emergency halt: intelligence cannot bypass it.

## 16. Acceptance mapping

| Brief item | Plan section |
|---|---|
| Official sources | 4, phase 2 |
| Calendar interface | 4, phase 2 |
| Normalize and dedupe | 3, phase 2 |
| Classify by currency | 5, phase 3 |
| Explainable impact score | 5.2 |
| Strength from MT5 data | 6 |
| Anomalies without news | 7 |
| Historical reactions | 8, phase 4 |
| AI companion retrieval | 9, phase 5 |
| Signal engine consumption | 10, phase 5 |
| Dashboard | 11, phase 6 |
| Admin source control | 11, phase 6 |
| Tenant isolation | 3.2, 15 |
| Trading continues in outage | 12, 15 |
| Tests and docs | 15 |
| No unauthorised redistribution | 4.2 |
| No paid news subscription | 4, 13 |

## 17. Open decisions

1. Calendar provider: manual CSV first, or a licensed free tier first? Default:
   manual CSV until a provider's commercial terms are reviewed.
2. Whether the market intelligence page gets its own plan feature code, or
   stays available on all plans. Default: available on all plans for public
   data; only AI explanation uses the existing `ai.companion` gate.
3. How long to keep raw news excerpts. Default: 90 days, metadata kept longer.
4. Whether the first strength release uses H1 only or H1 and H4. Default: H1
   and H4, because both are already collected.
5. Whether event windows are tenant-configurable in phase 5 or global first.
   Default: global settings first, tenant override later.

## 18. Non-goals

- No new frontend framework.
- No second MT5 connection or trading engine.
- No paid news vendor at launch.
- No automatic trading change from intelligence without lifecycle evidence.
- No full-text redistribution of copyrighted articles.
