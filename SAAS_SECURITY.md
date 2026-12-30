# Beacon SaaS Tenant-Isolation Security Model

Design implemented as a foundation: 2026-12-02. Applies to migration `20261202_000018` and later. Enforcement status is stated below.

> **Status (reconciled 2026-12-30 against `production-readiness` @ `a374e29`): P0 authorization boundary verified; P1 RLS/worker fencing verified in CI; P2 tenant isolation verified on CI/local evidence (managed Supabase re-run pending); P3 built; P4.1/P4.2/P4.4/P4.5 done; P5 open.** Live deployment and publishing steps are in [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md).
> P0 is complete and its exit gate passed: tenant/position/execution paths are scoped, anonymous private routes fail closed in production posture, emergency and runtime halts are tenant-isolated, and the negative suites pass. P1 is verified (`06ad5fc` through `274457c`): `beacon_migrator` owns DDL, `beacon_app` runs `NOBYPASSRLS`, the manifest/startup guard match the schema (tenant-table manifest in `app/services/rls_manifest.py`; it includes `ai_course_progress`, `credit_buckets`, `credit_transactions`, `credit_packs`, and the `referral_codes` and `referral_attributions` tables given forced RLS policies by migration `20261230_000067_referral_rls`), migration `20261230_000068_billing_webhook_rls` adds the billing lookup and unmatched inbox policies, and worker claim/heartbeat/complete paths are fenced in tenant transactions. P2 is verified at `ff607a4` (CI run `48770689333`): migrations 19–23 upgrade/downgrade on SQLite and PostgreSQL, legacy halt rows keep `local` ownership, tenant projections omit the global strategy registry, and costs are tenant-scoped with cohort-gated anonymized aggregates. P1 and P2 have not yet been re-run against the managed Supabase project. Execute `PRODUCTION_READINESS_PLAN.md` managed staging → P3 and the release gates before claiming the full boundary is enforced. The deployment rules in this document are mandatory, not optional.

## Security boundary

Every user receives an opaque personal tenant and an `OWNER` membership. Web and mobile requests resolve a `CurrentPrincipal` from a hashed, expiring, revocable session. Tenant identity is never accepted from headers, query parameters, route payloads, browser storage, email prefixes, or MT5 account identifiers.

Private lookups combine `tenant_id` and resource ID in one query. Missing and foreign resources return the same `404`. PostgreSQL production deployments additionally enable and force row-level security using transaction-local `app.tenant_id`; the application service role must not own or bypass those policies.

## Authentication controls

- Web sessions use Secure, HttpOnly, SameSite cookies; native clients may use bearer tokens.
- Cookie-authenticated mutations require an HMAC-derived CSRF token.
- Session tokens are stored only as SHA-256 hashes and support expiry, logout, revocation, device listing, and revoke-others.
- Password hashes are versioned scrypt hashes; legacy PBKDF2 values are transparently rehashed after successful login.
- Login/register rate limiting remains enforced, public registration defaults off, and production configuration fails closed without authentication, Secure cookies, a CSRF signing key, PostgreSQL, and queued MT5 execution.
- Platform control keys are restricted to platform operations and cannot select or impersonate a tenant. In production `LEGACY_CONTROL_API_ENABLED=false`; the shared key is a development/CI compatibility path, not a production authorization mechanism.

## MT5 and runtime isolation

API profile activation is a database selection only. It never copies user credentials into global application settings. One worker process is launched with one explicit tenant/profile pair. The worker acquires a renewable lease with a fencing token, decrypts credentials only into its process-local settings, and claims only jobs matching both tenant and profile.

Tenant runtime controls are durable commands with tenant-qualified idempotency. Selected symbols, volume overrides, emergency halt, automation state, and active profile live in `tenant_runtime_state`; SaaS browser controls do not call the legacy singleton bot controls.

## Threat controls

| Threat | Control |
|---|---|
| IDOR / tenant enumeration | Principal-derived scope, composite lookups, generic `404`, two-user regression matrix |
| Header/body ownership spoofing | `X-Owner-Id` removed; deprecated `owner_id` values ignored |
| CSRF | SameSite session cookie plus required HMAC CSRF header |
| Session theft/fixation | Random tokens, hashed persistence, expiry/revocation, new token per login |
| Cache/export leakage | Tenant-scoped projections, journals, CSV sources, and commands |
| Queue poisoning | Tenant/profile job keys, tenant idempotency, worker lease and fencing |
| Cross-account MT5 switching | Dedicated process per active profile; no web-process activation |
| Secret leakage | Encrypted password storage, masked serializers, sanitized connection errors, no terminal paths in API payloads |
| Resource abuse | Per-tenant profile and active-worker entitlements; bounded pagination |
| Destructive privacy action | Audited asynchronous export/deletion request rather than immediate irreversible deletion |

## Deployment rules

Public signup and live trading remain disabled by default. Production must use a non-bypass PostgreSQL application role and set `SAAS_AUTH_REQUIRED=true`, `LEGACY_CONTROL_API_ENABLED=false`, `SAAS_COOKIE_SECURE=true`, a random `SAAS_CSRF_SIGNING_KEY`, and `MT5_EXECUTION_MODE=queue`. Launch one `python -m app.mt5_worker --tenant-id ... --profile-id ...` process/container per active account. Never colocate two active MT5 accounts in one worker process.

Use two PostgreSQL roles: a `beacon_migrator`/owner for Alembic DDL and a `beacon_app` login with `NOBYPASSRLS` and DML-only grants. The application must refuse production startup if it connects as a superuser or a role with `rolbypassrls=true`. Startup must also verify that forced RLS policies exist on every tenant-private table. `deploy/postgres/roles.sql`, `deploy/supabase/bootstrap.sql`, and the `assert_rls_ready()` startup guard exist in the repo.

External email verification, password-recovery delivery, billing provider integration, and optional MFA delivery are deployment integrations; they must be connected before enabling public registration. Their absence does not relax profile/session/tenant isolation, and registration remains disabled until they are supplied. Personal API keys (`api.access`, DESK+) log in through the same principal path: every key login re-checks the plan, and a key can never create or revoke keys.
