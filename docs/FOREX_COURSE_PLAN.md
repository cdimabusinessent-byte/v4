# Beacon AI Companion — forex course plan

Status: **version 1 built (2026-12-29) and reconciled against the code on
2026-12-30 (`production-readiness` @ `a374e29`). Pending human content review
before release. Phase 2 is not built.** Sections 2–7 are the build plan and
acceptance rules; section 8 records the build. Read it with
`AI_COMPANION_PLAN.md` and `USER_SIGNAL_EXECUTION_PLAN.md`.

## 0. Fresh-eyes review (2026-12-29)

The first plan was too large and had a few gaps. This revision fixes these
points before build:

- **Content scope is cut.** The first draft had 10 modules with about 44
  lessons, three full explanations per lesson and a quiz per lesson. Version 1
  now ships **6 modules, 17 lessons and one 2-question quiz per module**. Each
  lesson has one core explanation and a short optional "go deeper" note for
  intermediate and advanced users. Do not write three full lesson versions.
- **Later modules move to phase 2.** Modules 7 to 10 (market context, chart
  reading, indicators and Beacon tools, trading psychology) and follow-up
  reminders come after version 1 passes. Version 1 still gives a full
  beginner-to-risk path and teaches risk early.
- **Progress is simpler.** Store one progress row per user, course and
  **module**, not per lesson. Reuse `AiQuizResult` for quiz attempts. Use 4
  routes, not 6.
- **Unsafe or unclear defaults are fixed.** Quiz pass mark is 70%, with retake
  allowed and best score stored. Answer keys stay on the server. Progress is
  opt-in data with delete on user removal. The course does not call a user
  "mastered" or "certified". A visible risk warning and a content version are
  required.
- **Content quality is a gate.** A human subject review must pass before
  publish. The AI may not invent lessons, facts, broker values or outcomes.
  The model uses only the reviewed catalog.
- **Follow-up is opt-in and quiet.** Reuse the existing proactive setting and
  kinds list; both default off. No reminder during quiet hours or when the
  module is already complete. One reminder per module, at most one per day.
  No trade idea in a reminder. Follow-up ships in phase 2.

## 1. Current state (verified in code, 2026-12-30)

Version 1 of the course is built. Before the 2026-12-29 commits the companion
teached only 4 general topics and had no course; that baseline is history.

| Area | File | What exists now |
|---|---|---|
| Lesson catalog | `app/services/ai_education.py` | `COURSE_ID = "forex_foundations"`, `COURSE_VERSION = "2026-12-29.1"`, pass mark 70%. 6 modules, 17 lessons and 6 two-question quizzes. Each lesson has a risk warning. Existing 4 topics (`position_sizing`, `stop_loss`, `risk_reward`, `testing`) remain as lessons/routes. `COURSE_REVIEW` is `pending_human_review` with no reviewer, so `published` is false. |
| Companion service | `app/services/ai_companion.py` | Read-only tools only (`ALLOWED_TOOL_PREFIXES = ("get_", "list_", "explain_")`). Includes `get_course_outline` and `get_course_lesson` with source label `education`; no tool can trade or change settings. |
| Routes | `app/api/companion.py` | `GET /api/companion/course`, `GET /api/companion/course/lessons/{lesson_id}`, `POST /api/companion/course/progress`, `POST /api/companion/course/modules/{module_id}/quiz`. All use the `ai.companion` gate; writes use `write_dependency` and `require_write_allowed`. Course quiz attempts cost 2 learning credits; progress save is free. Existing `/lessons`, `/lessons/{topic}`, `/quiz`, `/quiz/answer`, `/progress` routes remain. |
| Page | `app/templates/pages/companion.html`, `app/static/js/companion.js` | Learn mode shows the course card, 6-module outline, progress, lesson view, 2-question quiz, score, retake, next lesson and the "More modules are coming next" note. |
| Suggestions | `app/api/dashboard.py` | Includes "Teach me forex step by step". |
| Progress | `AiCourseProgress`, migration `20261229_000063_ai_course_progress` | Tenant- and user-scoped table with RLS manifest entry and cascade delete. Stores module status, current lesson, best score and attempts. Quiz attempts also use `AiQuizResult` with topic `course:<module_id>:quiz`. PostgreSQL RLS test exists in `tests/test_postgres_rls.py`. |
| Follow-up | `app/services/ai_proactive.py` | Not built. Proactive events exist with throttle and quiet hours, but no course lesson follow-up. |
| Phase 2 | Modules 7–10 and reminders | Not built. |

Safety rules that stay in force:

- The companion never places, closes, changes or cancels an order.
- It never changes risk settings or bypasses a halt or plan gate.
- It does not promise profit. The answer post-filter rejects such claims.
- Knowledge level changes depth only. Facts and refusals stay the same.

## 2. Goal and release scope

Teach general forex step by step. The companion can suggest the course, show a
reviewed outline, teach one lesson at a time, run a module quiz and offer the
next lesson. Follow-up reminders come in phase 2.

### Course outline

| # | Module | Lessons | Release |
|---|---|---|---|
| 1 | Forex basics | What forex is and how pairs work; quotes and price movement; who trades and when | Version 1 |
| 2 | Pips, lots and costs | Pips; lots and pip value; spread, commission and swap | Version 1 |
| 3 | Leverage and margin | Leverage; margin, free margin and stop out | Version 1 |
| 4 | Orders and entries | Market, limit and stop orders; stop loss and take profit; slippage and execution | Version 1 |
| 5 | Risk management | Position sizing; stop loss; reward-to-risk (reuse the 3 existing topics) | Version 1 |
| 6 | Testing and review | Backtesting; paper trading; journal and review (reuse `testing` content) | Version 1 |
| 7 | Market context | Sessions; volatility and liquidity; news events | Phase 2 |
| 8 | Chart reading | Trends and ranges; support and resistance; candlesticks; timeframes | Phase 2 |
| 9 | Indicators and Beacon tools | Moving averages; RSI; ADX/DI; how Beacon strategies read the market | Phase 2 |
| 10 | Trading psychology | Plan before entry; tilt and revenge trading; patience and loss acceptance | Phase 2 |

Version 1 totals: 6 modules, 17 lessons, 6 module quizzes. Phase 2 adds 4
modules, 14 lessons and 4 quizzes. Full course: 10 modules, 31 lessons.

### Lesson and quiz format

- Each lesson has a title, short goal, core facts, one core explanation, one
  hypothetical example and one next step. A short optional "go deeper" note
  serves intermediate and advanced users. Facts, refusals and safety warnings
  do not change with level.
- Each module has one quiz of 2 questions. Answers and explanations are stored
  only on the server and never sent to the client before submit.
- Pass mark is 70%. A failed quiz can be retaken at any time. Store best score
  and attempt count. Do not lock the user out of lessons.
- A module is complete when the quiz passes. Wording says "completed", not
  "mastered" or "certified".
- Keep the existing 4 topics as lessons inside the course. Do not break the
  current `/lessons/{topic}` and `/quiz` routes.

Rules for content:

- Education only. No personal advice, no signal, no price prediction, no
  profit promise and no claim that learning reduces loss.
- Put a clear risk warning on the course start and on each lesson: trading
  involves risk of loss, past examples do not predict future results, and the
  user must check broker values.
- Examples use round numbers and the label "hypothetical example".
- Unknown or broker-specific values (pip value, swap, margin rate, stop-out
  level) are shown as inputs the user must check with their broker, not
  guessed.
- The catalog has a version id. A human subject review records who reviewed
  it and when. Do not publish an unreviewed lesson.
- The chat model may explain only the reviewed catalog facts. It must not
  invent a module, lesson, fact, broker rule or outcome.

## 3. Implementation steps (version 1)

### Step 1 — Course catalog and content

Extend `app/services/ai_education.py` (or a small data module it loads) with
modules 1 to 6. Store each lesson once with its optional deeper note. Store the
module quiz and answer key in server data only. Add a `course_version` field
to the catalog metadata.

### Step 2 — Store module progress

Add one tenant-scoped table (migration next after the current head) and RLS:

- `ai_course_progress`: id, tenant_id, user_id, course_id, module_id, status
  (`not_started`, `in_progress`, `completed`), current_lesson_id, best_score,
  attempts, last_viewed_at, started_at, completed_at, created_at, updated_at.
- Unique key: tenant, user, course, module.
- Add the table to `app/services/rls_manifest.py` and force RLS.
- Add the model in `app/models/ai_companion.py` with a foreign key to the user
  and delete rows when the user or tenant is removed.
- Store quiz attempts in the existing `AiQuizResult` with topic
  `course:<module_id>:quiz`. Keep `AiLearningProgress` for the existing topic
  path.

### Step 3 — Course API routes (4 routes)

In `app/api/companion.py`, behind the existing `ai.companion` feature gate:

- `GET /api/companion/course` — outline for modules 1 to 6 with module status,
  best score, current lesson and next lesson.
- `GET /api/companion/course/lessons/{lesson_id}` — one lesson at the user's
  knowledge level, plus module quiz questions without answers.
- `POST /api/companion/course/progress` — set the current lesson and mark the
  module in progress. Use write dependency, CSRF and a row lock. Body carries
  only `module_id` and `lesson_id`.
- `POST /api/companion/course/modules/{module_id}/quiz` — submit 2 answers,
  grade on the server, store the attempt, update best score and mark complete
  at 70% or more. Use write dependency, CSRF and a row lock. Return correct
  answers and short explanations only after submit.

All reads filter by tenant and user from the session. Never accept a tenant or
user id from the request body. Reject unknown module or lesson ids. Keep the
existing quiz routes unchanged.

### Step 4 — Teach general forex in chat

- Add read-only tools `get_course_outline` and `get_course_lesson` to
  `COMPANION_TOOLS` and the handler map. Names start with `get_`, so the
  read-only tool test stays true. Add source label `education`.
- Tool input is limited to known module or lesson ids. Do not accept raw SQL,
  URLs or free-form content.
- Update `SYSTEM_PROMPT`: the companion can teach general forex, show the
  course outline, explain the current lesson and ask "Would you like me to
  teach you forex step by step?" It still cannot trade or give personal
  advice. It must use catalog text and must not invent facts or lessons.
- Add course-aware system guidance: use the stored progress and knowledge
  level. Facts do not change with level.
- Add the suggestion "Teach me forex step by step" in
  `app/api/dashboard.py` (replace or add to the current Learn suggestion).
- Keep the safety post-filter. Add patterns for forex claims such as "this
  pair will go up" or "you will win", with a test that a harmless quoted
  example of a bad claim does not block a normal lesson reply.

### Step 5 — Course UI in Learn mode

In `app/templates/pages/companion.html` and `app/static/js/companion.js`:

- Course card with the 6-module outline, module status, progress bar, current
  lesson and next lesson button.
- Lesson view: title, risk warning, facts, core explanation, optional "go
  deeper" note, hypothetical example, next step, module quiz and "Next
  lesson".
- Quiz view: 2 questions, submit, score, short feedback, retake and next
  module.
- Show "Teach me forex step by step" when no course is started.
- Show a short "More modules are coming next" note for modules 7 to 10; do
  not show empty lessons.
- Keep the existing lessons and quiz view working.

### Step 6 — Safety and content rules

- Education only. No personal advice, no price prediction, no profit promise.
- Tools stay read-only. No tool places an order, changes risk or changes a
  setting.
- Do not use the course to push a trade or bypass risk rules.
- Marketing and pricing do not claim guaranteed learning results or mastery.
- The course does not collect extra personal data. No free-text answers beyond
  quiz choices. Progress follows the user delete path.

### Step 7 — Tests and checks

- Catalog: 6 modules and 17 lessons for version 1; every lesson has a core
  explanation, hypothetical example and next step; every module has a
  2-question quiz with a server-side key; no answer key in any client
  response.
- Progress: start and view lesson; quiz pass at 70%; fail keeps
  `in_progress`; retake updates best score and attempts; next lesson works.
- Isolation and data: another tenant or user cannot read or write progress;
  RLS enabled; user delete removes progress rows.
- Tools: course tools are read-only; forbidden prefixes still rejected; tool
  cannot read an unknown lesson.
- Prompt and suggestion: companion offers the course and does not claim it can
  trade; model cannot invent a module; post-filter tests include a quoted bad
  claim.
- Page and routes render; existing topic and quiz routes still work;
  migration upgrades and downgrades.
- Compile check on changed Python files and syntax check on changed JS.
- Record the real checks and the course version in the doc or PR.

## 4. Phase 2 (after version 1 passes)

- Modules 7 to 10 content, with the same review, warning, quiz and route
  shape. Add 14 lessons and 4 module quizzes.
- Follow-up reminders in `app/services/ai_proactive.py`:
  - Reuse `proactive_enabled` and `proactive_kinds_json`; add a course kind.
    Both the global proactive flag and the user opt-in stay required, default
    off.
  - No reminder if proactive is off, during quiet hours, or when the module is
    already complete.
  - One reminder per module and at most one per day. Include a stop link or
    setting. Never include a trade idea.
  - Text: "You finished module X. Module Y is next. Continue when you are
    ready."
  - Add a "Continue to next lesson" action in the page and API, or reuse the
    existing course next-lesson link.
- Optional advanced practice questions only after the core course is stable.

## 5. Order of work (version 1)

1. Catalog data for modules 1 to 6, content review and catalog tests. No DB
   change.
2. Migration, model, RLS and progress service.
3. Four API routes with write checks, CSRF and row locks.
4. Companion tools, prompt and dashboard suggestion.
5. Page UI in Learn mode.
6. Focused test pass, page render and one companion reply. Record the checks.
7. Phase 2 starts only after version 1 passes.

## 6. Out of scope

- Live classes, video hosting, certificates, paid course products and
  gamified streaks.
- Personalized trade recommendations or signals.
- Replacing the trading engine or strategy logic.
- Translations.
- AI-generated lessons or answers outside the reviewed catalog.
- The final 4 modules and follow-up reminders in version 1. They are phase 2.

## 7. Verification note

When built, record the real checks run: migration head, focused tests, page
render and one companion reply. No profitability or learning outcome is
claimed from this plan.

## 8. Content review and build log

### Catalog review (2026-12-29)

The automated review checked the version 1 catalog against the content rules:

- Every lesson has a goal, facts, one core explanation, a hypothetical example
  and a next step. Examples use round numbers and the "Hypothetical example:"
  label.
- Every lesson has a risk warning. The warning says trading involves risk of
  loss, past examples do not predict future results, and broker values must be
  checked.
- Broker values (pip value, swap, margin rate, stop-out level, execution) are
  shown as values to check, not guessed.
- No lesson gives personal advice, a signal, a price prediction, a profit
  promise, or a claim that learning reduces loss.
- Quiz answer keys stay on the server. Public quiz data has no `correct` or
  `explanation` field.
- The catalog has a version id. The review record is
  `pending_human_review`; the catalog is not marked published until a human
  subject review records a reviewer and date. Human review is still required
  before release.
- The catalog does not call a user mastered or certified.

### Build log

- Step 1 (2026-12-29): added 6 modules, 17 lessons and 6 module quizzes in
  `app/services/ai_education.py`. Pushed commit `035a69a`.
- Step 2 (2026-12-29): added `ai_course_progress` model, migration
  `20261229_000063_ai_course_progress`, RLS manifest entry and cascade delete
  path. Tests cover tenant scope, user delete and migration up/down on SQLite.
  PostgreSQL RLS test is separate and needs the PostgreSQL test environment.
- Step 3 (2026-12-29): added 4 course routes: `GET /course`,
  `GET /course/lessons/{lesson_id}`, `POST /course/progress` and
  `POST /course/modules/{module_id}/quiz`. Writes use `require_write_role`
  (CSRF and role), `require_write_allowed`, the `ai.companion` gate and a row
  lock. Tests cover progress, quiz pass/fail, tenant isolation, CSRF refusal
  and the existing lesson and quiz routes. Commit `84a31e0`.
- Step 4 (2026-12-29): added read-only `get_course_outline` and
  `get_course_lesson` tools, the course system prompt, the dashboard
  suggestion and forex-claim safety patterns. Quoted examples are ignored by
  the safety check. Commit `17b3e02`.
- Step 5 (2026-12-29): added the Learn-mode course card, outline, progress
  bars, lesson view, quiz view, retake and next-lesson action, and the
  "More modules are coming next" note. The page test checks the course panel
  and the start text. Existing lesson and quiz routes are unchanged. Commit
  `3d3cecf`.
- Step 6 (2026-12-29): the safety check ignores double-quoted examples, so a
  normal lesson can quote a bad claim. A single apostrophe in a normal word
  does not hide a claim. "This pair will go up", "This trade will win" and
  "You will win" are blocked. The course remains education only and never
  trades or changes risk settings.
- Step 7 (2026-12-29): focused course tests passed. The full non-PostgreSQL
  suite ran 966 passed and 4 failed. The 4 failures are outside the course
  code: market intelligence calendar import, market intelligence page filter,
  the MT5 profile `terminal_path` response, and the administration reload
  count. PostgreSQL RLS needs the PostgreSQL test environment and was not run
  here.
- Later note (2026-12-30): commit `7f62383` added course click handling checks
  and a PostgreSQL course progress RLS test; commit `2d8d3a4` fixed the safety
  filter for apostrophes; the market intelligence failures were fixed in
  `ca56777`; profile/notification test expectations were updated in `ed7e862`.
  Migration head is now `20261230_000068_billing_webhook_rls` (the course migration is
  `20261229_000063_ai_course_progress`). The course review is still
  `pending_human_review`.
