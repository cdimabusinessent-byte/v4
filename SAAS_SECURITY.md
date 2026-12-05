# Beacon SaaS Tenant-Isolation Security Model

Implemented: 2026-12-02. Applies to migration `20261202_000018` and later.

## Security boundary

Every user receives an opaque personal tenant and an `OWNER` membership. Web and mobile requests resolve a `CurrentPrincipal` from a hashed, expiring, revocable session. Tenant identity is never accepted from headers, query parameters, route payloads, browser storage, email prefixes, or MT5 account identifiers.

Private lookups combine `tenant_id` and resource ID in one query. Missing and foreign resources return the same `404`. PostgreSQL production deployments additionally enable and force row-level security using transaction-local `app.tenant_id`; the application service role must not own or bypass those policies.

## Authentication controls

- Web sessions use Secure, HttpOnly, SameSite cookies; native clients may use bearer tokens.
- Cookie-authenticated mutations require an HMAC-derived CSRF token.
- Session tokens are stored only as SHA-256 hashes and support expiry, logout, revocation, device listing, and revoke-others.
- Password hashes are versioned scrypt hashes; legacy PBKDF2 values are transparently rehashed after successful login.
- Login/register rate limiting remains enforced, public registration defaults off, and production configuration fails closed without authentication, Secure cookies, a CSRF signing key, PostgreSQL, and queued MT5 execution.
- Platform control keys are restricted to platform operations and cannot select or impersonate a tenant.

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

Public signup and live trading remain disabled by default. Production must use a non-bypass PostgreSQL application role and set `SAAS_AUTH_REQUIRED=true`, `SAAS_COOKIE_SECURE=true`, a random `SAAS_CSRF_SIGNING_KEY`, and `MT5_EXECUTION_MODE=queue`. Launch one `python -m app.mt5_worker --tenant-id ... --profile-id ...` process/container per active account. Never colocate two active MT5 accounts in one worker process.

External email verification, password-recovery delivery, billing provider integration, and optional MFA delivery are deployment integrations; they must be connected before enabling public registration. Their absence does not relax profile/session/tenant isolation, and registration remains disabled until they are supplied.
