# Beacon Red-Team Review

Date: 2026-12-22
Scope: Beacon v4 web/API, authentication, tenant isolation, AI credentials, API keys, billing, members, administration, operations, deployment config.
Method: code and configuration review, plus tracing input, auth, and config paths. No intrusive or destructive tests were run against production. No secrets are printed in this report.

## Summary

The review found 8 weaknesses. One is critical and needs an immediate operational action: rotate the weak production admin password. Fixes for items 2 to 8 were started in code and config on 2026-12-22. They are not deployed yet.

## Findings

### 1. Critical - Weak production admin credential
- A production admin account was found earlier in the session with a weak, test-style password.
- The password is not repeated here.
- Fix: rotate the password now. Use a long random password in a password manager. Review sessions and audit events for that account. Remove test-style accounts from production.

### 2. High - Missing role checks on trading and settings APIs
- Roles exist (`OWNER`, `ADMIN`, `TRADER`, `VIEWER`), but many write endpoints only checked authentication and CSRF.
- A `VIEWER` (read-only member) could call write APIs such as positions management, trading settings, strategy configs, MT5 profile writes, and signal settings.
- Fix (started): added central `require_write_role` in `app/api/dependencies.py`. It allows `OWNER`, `ADMIN`, `TRADER`, and platform admin. It refuses `VIEWER` and refuses API keys with 403. Applied to tenant write routes in positions, trading settings, strategy configs, administration, research, operations events, market intelligence execution, and dashboard signal settings.

### 3. High - Server-side request forgery (SSRF) through AI URL
- The AI credential form accepted any `api_url`. The server sent requests to that URL with its network position. That allowed probing of internal services and cloud metadata.
- Fix (started): added `validate_ai_url` in `app/services/ai_client.py`. It allows only `http` and `https`, blocks user info in the URL, blocks local host names, blocks non-public IP literals, and resolves DNS before real requests to block private, loopback, link-local, reserved, and multicast targets. Redirects are not followed and proxy environment variables are ignored for the AI call. The save path in `ai_credentials.py` validates the URL too.

### 4. Medium-High - No rate limits on MFA verify and password reset; MFA challenge lockout missing
- `/api/auth/mfa/verify` had no rate limit and no lockout per challenge. An attacker who knew a password could try many codes inside the 5-minute challenge window.
- Password reset request and confirm had no rate limit, so they could be used for mail flooding and token guessing.
- Fix (started): added rate limits using the existing `AuthRateLimiter`:
  - `POST /api/auth/mfa/verify` limits per challenge token (hash) and per client IP. After the limit, the challenge is marked used, so it is a real lockout and cannot resume when the rate window ends. Success resets the token key.
  - `POST /api/auth/password-reset/request` limits per client IP only, so changing the target email does not bypass the limit.
  - `POST /api/auth/password-reset/confirm` limits per client IP. Failures count; success resets.

### 5. Medium - Missing CSRF check on signal-settings and rollback POST routes
- `POST /api/mt5/profiles/{id}/signal-settings` and `.../signal-settings/rollback` in `dashboard.py` used only the session dependency, with no CSRF check.
- `SameSite=Lax` cookies reduce exploitability, but the routes should still require the CSRF token.
- Fix (started): both routes now use `require_write_role`, which includes the CSRF dependency, and take the tenant scope from that principal.

### 6. Medium - API keys are unscoped and full-power; any member can create them
- Any member with the `api.access` feature could create a personal API key.
- Keys were not limited by role or scope. A key could act with the creator's full role.
- Fix (started):
  - Key creation now requires `OWNER` or `ADMIN`, in both the route and the service.
  - Revoking your own key stays open to every role, so a leaked key can be killed at once.
  - After review, the key rule moved to `require_csrf`, the one gate for every session write route. All API-key writes now get one 403, so keys are truly read-only. Reads still work.
  - Follow-up shipped on 2026-12-22: per-key scopes. Migration `20261222_000047_api_key_scopes` adds a `scopes` column (JSON list, default empty). Six scopes exist: `operations.write`, `trading.write`, `risk.write`, `research.write`, `strategies.write`, `settings.write`. Reads stay open for every active key. A key with a matching scope can call the opted-in write routes below; a key without it gets `403` with `API key does not have the '<scope>' scope.`. Existing keys get `[]` (read-only). Role and plan checks still apply. Key management stays session-only. Deny by default: routes not opted in stay session-only and reject all API keys. `risk.write` uses `role_required=False` to keep the emergency-stop any-member write rule.
  - Opted-in write routes: operations events create/resolve (`operations.write`); positions manage and pro analysis execute (`trading.write`); emergency stop (`risk.write`); backtest run/run-mt5-batch/portfolio and execution-cost observations (`research.write`); all six strategy-config writes (`strategies.write`); trading settings and profile signal settings (`settings.write`).

### 7. Medium - Production config arms live trading by default
- `fly.toml` had `LIVE_TRADING_ARMED = "true"` and `DRY_RUN = "false"` in the committed production config. Any deploy without extra checks starts armed for live trading.
- Fix (started): `LIVE_TRADING_ARMED` is now `"false"` in `fly.toml`. Set it to `true` only as an explicit Fly secret after staging validation.

### 8. Low - Raw exception text returned to clients
- `/api/backtest/run`, `/api/backtest/run-mt5-batch`, and `/api/backtest/portfolio` returned raw exception text.
- MT5 profile preview and mobile snapshot returned raw exception text on unexpected errors. The AI test endpoint returned raw exception text.
- Fix (started): unexpected errors now return fixed, user-safe messages. Download/profile errors and validation messages keep their controlled text. Details stay server-side.

## Controls That Look Sound

- Password hashing uses `scrypt` with a salt.
- Session tokens are stored as hashes; cookies are `HttpOnly`, `Secure`, and `SameSite=Lax`.
- CSRF tokens use HMAC over the session token.
- Login and registration have rate limits; public registration is disabled in production.
- Security headers, CORS allowlist, and trusted host checks are set.
- `.env.deploy` is untracked and ignored.
- Tenant scoping uses tenant IDs and PostgreSQL row-level security.
- Internal values are compared with constant-time helpers where it matters.

## Fix Order

1. Rotate the weak production admin credential. Check audit logs and sessions. (Owner action; not done by code.)
2. Role checks (started).
3. SSRF protection (started).
4. Rate limits for MFA and password reset (started).
5. CSRF on signal settings (started).
6. API key restriction (started; per-key scopes shipped as follow-up).
7. Live-trading arming default (started).
8. Raw error text removal (started).

## Not Covered

- Dynamic fuzzing or penetration testing of production.
- Dependency and CVE scan.
- Cloud IAM and Fly/Supabase account review.
- Exploitation attempts against production.

## Verification Note

Items 2 to 8 were changed in the working tree. Run the focused tests and a production config check before deploy. Do not deploy until the admin password rotation is complete.
