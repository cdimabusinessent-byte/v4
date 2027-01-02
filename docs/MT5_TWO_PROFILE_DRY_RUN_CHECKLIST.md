# Dry-run checklist: two MT5 profiles on one Windows host

Use this checklist to test two MT5 accounts on one Windows host before you
allow more profiles per host.

## 0. Before you start

- [ ] MetaTrader 5 is installed on this host.
- [ ] You know the tenant id and the two profile ids from the web app.
- [ ] You have the database URL and the Fernet key.
- [ ] You have a free MT5 login for each profile.

## 1. Prepare the terminal folders

Pick one root folder, for example `C:\\Beacon\\MT5`.

- [ ] Create the root folder: `C:\\Beacon\\MT5`.
- [ ] For profile 1, create `C:\\Beacon\\MT5\\<tenant_1>\\profile-<profile_1>`.
- [ ] For profile 2, create `C:\\Beacon\\MT5\\<tenant_2>\\profile-<profile_2>`.
- [ ] Copy a clean MetaTrader 5 template into each folder. Do not copy a
  logged-in terminal folder.
- [ ] In each folder, open `config\\common.ini` and set `AllowLiveTrading=1`
  under `[Experts]`.
- [ ] Log in to each terminal once with its own account.
- [ ] Turn on Auto Trading in each terminal.

## 2. Set environment variables

Set these in `.env` or in the shell before you start the worker:

- [ ] `DATABASE_URL` = your PostgreSQL URL
- [ ] `MT5_PROFILE_ENCRYPTION_KEY` = your Fernet key
- [ ] `MT5_EXECUTION_MODE=queue`
- [ ] `MT5_TERMINAL_ROOT=C:\\Beacon\\MT5`
- [ ] `MT5_TERMINAL_PATH` = path to `terminal64.exe` on this host (legacy fallback)
- [ ] `MT5_WORKER_HOST_ID` = a name for this host (for example `host-a`)

## 3. Assign host and terminal path to each profile

In Administration:

- [ ] Open profile 1 and set its worker host id to `host-a`.
- [ ] Open profile 2 and set its worker host id to `host-a`.
- [ ] Set each profile's terminal path to its own folder, or leave it blank to
  use the root-based path.
- [ ] Save both profiles.

## 4. Start the supervisor

- [ ] Run: `python -m app.mt5_supervisor`
- [ ] Confirm it starts one worker for profile 1 and one worker for profile 2.
- [ ] Confirm no worker starts for inactive profiles.

## 5. Check leases and status

- [ ] Open Operations "Server view" and confirm two leases are live.
- [ ] In Administration, confirm both profiles show Algo trading = On.
- [ ] Confirm each worker uses its own terminal path.

## 6. Run dry-run jobs

- [ ] Queue one dry-run job for profile 1.
- [ ] Confirm the job reaches the account for profile 1.
- [ ] Queue one dry-run job for profile 2.
- [ ] Confirm the job reaches the account for profile 2.

## 7. Failure checks

- [ ] Stop one worker. Confirm the other worker keeps running.
- [ ] Restart the stopped worker. Confirm it reclaims its lease.
- [ ] Deactivate one profile. Confirm its worker stops.
- [ ] Activate the profile again. Confirm its worker starts.
- [ ] Set two profiles to the same terminal path. Confirm the worker refuses
  to start with a clear error.

## 8. Done

- [ ] All checks above pass.
- [ ] Only then allow more profiles per host.
PYEOF
echo done