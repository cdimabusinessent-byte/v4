# Plan for TODO item 2: per-profile MT5 terminal folders

This plan lets one Windows host run multiple MT5 accounts safely.

## 1. Terminal folder layout

Use one fixed root folder on each Windows host, for example:

`C:\Beacon\MT5`

Give each active profile its own folder:

`C:\Beacon\MT5\<tenant_id>\profile-<profile_id>\terminal64.exe`

Rules:
- One profile maps to one terminal folder.
- Two active profiles cannot use the same folder.
- The folder contains its own MT5 terminal, data, logs, and `config\common.ini`.
- Set `AllowLiveTrading=1` under `[Experts]` in that profile's `common.ini`.
- Provision folders from a clean template. Do not copy one logged-in terminal folder to another profile.

## 2. Terminal path rule

Add a host setting `MT5_TERMINAL_ROOT`. Use this order:

1. If the profile has a saved `terminal_path` and the file exists, use it.
2. Else build the path from `MT5_TERMINAL_ROOT` plus tenant and profile IDs.
3. Use the machine `MT5_TERMINAL_PATH` only for legacy local single-user mode.

For hosted multi-user mode, the profile path must win. The machine path must not hide the profile path.

Fail closed:
- If the profile path is missing, stop the worker with a clear error.
- Do not fall back to the shared machine terminal.
- If two active profiles resolve to the same path, refuse to start.
- Keep the old machine-path rule only for local or single-user installs, so current portability behavior and tests stay intact.

## 3. Worker startup

For each active profile:

1. Supervisor starts one worker: `python -m app.mt5_worker --tenant-id <tenant> --profile-id <profile>`
2. Worker acquires its lease.
3. Worker builds settings for that profile.
4. Worker resolves and validates its own terminal path.
5. Worker starts or connects to that terminal only.
6. Worker checks Auto Trading status.
7. Worker stops with a clear error if the terminal is missing, the path is shared, login fails, or Auto Trading is off.
8. Worker processes only jobs for its own tenant and profile.

Use a dedicated Windows login and Task Scheduler at logon, or a Windows service wrapper. Keep the desktop session available. Do not sign out of the session; disconnect from Remote Desktop instead.

A terminal path change should require a worker restart. Do not hot-switch a worker to another terminal folder.

## 4. Supervisor filtering for active profiles

Change the supervisor to manage only active profiles:

- Query only `Mt5Profile.is_active == true`.
- Start a worker when an active profile has no running worker.
- Stop a worker when its profile becomes inactive, is deleted, or is no longer assigned to this host.
- Do not start workers for inactive profiles.
- Keep the existing lease and fencing check. The lease remains the final guard against two workers running the same profile.
- For more than one Windows host, add a host assignment field or `MT5_WORKER_HOST_ID` filter. Otherwise every host's supervisor will try every active profile, and the lease will reject most of them.

## 5. Safety checks

Before a worker runs a job:

- Confirm the terminal path belongs to that profile.
- Confirm the path is under `MT5_TERMINAL_ROOT`.
- Confirm the terminal path is not used by another active worker.
- Confirm the profile is active.
- Confirm the worker lease and fencing token are valid.
- Confirm the terminal is connected to the expected login and server.
- Confirm Auto Trading is on.

## 6. Tests

Terminal path:
- In multi-user mode, a profile path wins over the machine path.
- In legacy mode, the machine path still wins as before.
- A missing profile path fails closed and does not use the shared machine path.
- A path outside `MT5_TERMINAL_ROOT` is refused.
- Two active profiles with the same path are refused.

Worker startup:
- Two profiles start with two different terminal paths.
- Worker stops with a clear error when the terminal is missing.
- Worker stops with a clear error when Auto Trading is off.
- Worker stops with a clear error when login fails.
- Worker does not use another profile's terminal path.

Supervisor:
- Only active profiles get workers.
- Inactive profiles do not start.
- Deactivating a profile stops its worker.
- Activating a profile starts its worker.
- Deleting a profile stops its worker.
- A second worker for the same profile is blocked by the lease.

Windows integration check:
- Two profiles, two terminal folders, two broker accounts.
- Run one dry-run job for each profile.
- Confirm each job reaches the correct account.
- Stop one worker and confirm the other worker keeps running.

## 7. Rollout order

1. Add the terminal root setting and path rule. (done)
2. Add per-profile folder validation and fail-closed checks. (done)
3. Change the supervisor to start only active profiles. (done)
4. Add the tests above. (done)
5. Test two accounts on one Windows host in dry-run mode. (requires a real Windows host with MT5; not run here)
6. Only then allow more profiles per host.
PYEOF
echo done