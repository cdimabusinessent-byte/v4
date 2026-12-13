# Move Beacon to a New Computer — Step by Step

This guide moves the program and the customer data from the old computer to a
new computer. You do not need to know about computers. Just do the steps in
order. Do not skip a step.

The whole job takes about 2 hours. Do it when no trades are running.

---

## 1. Words used in this guide

| Word | What it means here |
|---|---|
| **Old computer** | The computer that runs Beacon now. |
| **New computer** | The computer that will run Beacon next. |
| **PowerShell** | The window where you type commands. Press the Windows key, type `PowerShell`, and open it. |
| **Folder** | A place that holds files. |
| **USB stick** | A small memory stick you plug into the computer. We use it to carry files by hand. |
| **Backup** | One file that holds a copy of all the customer data. |
| **Terminal (MT5)** | MetaTrader 5. The trading program. It sends the orders. |
| **Worker** | The part of Beacon that talks to the terminal and sends orders. |

Two rules for the whole job:

1. **Do not put the backup or the `.env` file on GitHub.** They hold private data.
2. **Do not delete anything on the old computer** until the end of this guide. The old computer is your way back.

---

## 2. What you need before you start

Put these things on the table:

- The old computer, switched on and working.
- The new computer, switched on and working.
- One empty USB stick with at least 8 GB free.
- Your internet connection.
- Your `.env` file. It is in the `v4` folder on the old computer. It holds the secret settings.
- The MetaTrader 5 installer file (from your broker). You need it for the new computer.
- The login name and password for your broker account. You will type them once.
- About 2 hours of quiet time.

---

## 3. On the OLD computer: stop Beacon safely

Do this first. Never copy data while the program is running.

**Step 3.1** Look at the Beacon window. If a worker is running, stop it: press `Ctrl` and `C` together in that window.

**Step 3.2** Check the Operations page in your browser. The "Server view" panel must say **"No live worker lease."**

- If it still shows a worker, wait 60 seconds and look again.

**Step 3.3** Close the browser page.

**Step 3.4** Close the window that runs the website. Press `Ctrl` and `C` together, then close the window.

You should now have no black window open. Good. The program is stopped.

---

## 4. On the OLD computer: make the backup

**Step 4.1** Plug the USB stick into the old computer.

**Step 4.2** Open PowerShell. Type this and press Enter:

```
cd "$HOME\v4"
```

If you see an error, the folder is somewhere else. Find the `v4` folder, then type `cd "` and drag the folder into the window, then type `"`.

**Step 4.3** First, note the drive letter of the USB stick. Open "This PC" and look. It is often `E:` or `F:`. In the steps below we use `E:`.

**Step 4.4** Take the backup. Type this and press Enter:

```
.\scripts\backup.ps1 -Destination "E:\beacon-backup-2026-12-13.dump" -DatabaseUrl "postgresql://beacon:beacon@localhost:5432/beacon"
```

Wait. It can take a few minutes.

**Step 4.5** You should see this line:

```
Backup written and verified: E:\beacon-backup-2026-12-13.dump
```

If you see an error instead, stop and read section 11.

**Step 4.6** If the script says it cannot find `pg_dump`, do this once, then run step 4.4 again:

```
docker ps
```

Find the line that ends with `postgres:16` or `postgres:16-alpine`, and copy its name. Then type these two lines, with that name in place of `beacon-db-1`:

```
$env:BEACON_PG_DUMP_BIN = "docker exec -i beacon-db-1 pg_dump"
$env:BEACON_PG_RESTORE_BIN = "docker exec -i beacon-db-1 pg_restore"
```

**Step 4.7** Copy the `.env` file to the USB stick. Type this and press Enter:

```
Copy-Item ".\.env" "E:\beacon-env.txt"
```

We rename it on the stick. This does not change the old copy.

**Step 4.8** Look at the USB stick in "This PC". You must see two files:

- `beacon-backup-2026-12-13.dump`
- `beacon-env.txt`

If both are there, click "Eject" on the USB stick, then pull it out.

---

## 5. On the NEW computer: install the programs

Do these steps on the new computer, one at a time. Restart the computer after
each install if the installer asks.

**Step 5.1 Install Git.** Open https://git-scm.com/download/win in a browser. Download and run the file. Click "Next" on every screen. The default choices are fine.

**Step 5.2 Install Python.** Open https://www.python.org/downloads/ and get Python 3.12. Run the file.

**Important:** on the first screen, tick the box **"Add python.exe to PATH"**. Then click "Install Now".

**Step 5.3 Install Docker Desktop.** Open https://www.docker.com/products/docker-desktop/ and download it. Run the file and click "OK" each time. Restart the computer when it asks.

After the restart, start "Docker Desktop" from the Start menu. Wait until it says **"Engine running"**.

**Step 5.4 Install MetaTrader 5.** Run your broker's installer file. Click "Next" each time. Do not log in yet.

**Step 5.5 Check that the tools work.** Open PowerShell and type these three lines, one at a time:

```
git --version
python --version
docker --version
```

You should see three version numbers. If one line says "not recognized", that program is not installed. Do that step again.

---

## 6. On the NEW computer: get the program files

**Step 6.1** In PowerShell, type this and press Enter:

```
cd $HOME
```

**Step 6.2** Copy the program from GitHub. Type this and press Enter:

```
git clone https://github.com/cdimabusinessent-byte/v4.git
```

**Step 6.3** Go into the new folder, then switch to the correct version:

```
cd v4
git checkout production-readiness
```

**Step 6.4** Make the private settings file. Plug in the USB stick. Then type:

```
Copy-Item "E:\beacon-env.txt" ".\.env"
```

**Step 6.5** Open the `.env` file to fix the paths for this computer. Type:

```
notepad .env
```

Change these lines, then save with `Ctrl` and `S`, then close Notepad:

- `DATABASE_URL` must be `postgresql://beacon:beacon@localhost:5432/beacon`
- `MT5_TERMINAL_PATH` must be the new path of `terminal64.exe` on this computer. It is usually `C:\Program Files\MetaTrader 5\terminal64.exe`.
- `ENVIRONMENT` must stay as it was on the old computer.
- `MT5_PROFILE_ENCRYPTION_KEY` must stay exactly the same as on the old computer. **Do not change it.** Without the old key, the saved broker passwords cannot be read.

**Step 6.6** Install the Python packages. Type:

```
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

This takes several minutes. Wait for the last line to say "Successfully installed".

---

## 7. On the NEW computer: start the database

**Step 7.1** Check that Docker Desktop is running. The whale icon at the bottom right must not be red.

**Step 7.2** In PowerShell, inside the `v4` folder, type:

```
docker compose up -d db
```

**Step 7.3** Wait 30 seconds. Then type:

```
docker compose ps
```

You should see one line for `db` with the word **healthy**.

---

## 8. On the NEW computer: put the data in

**Step 8.1** Check that the restore tool is on this computer. Type:

```
pg_restore --version
```

If you see a version number, go to step 8.2.

If you see `not recognized`, the tool is not installed. Use the copy inside the database container instead. Type `docker ps` and read the name of the line that ends with `postgres:16`. Then type these two lines with that name in place of `beacon-db-1`:

```
$env:BEACON_PG_DUMP_BIN = "docker exec -i beacon-db-1 pg_dump"
$env:BEACON_PG_RESTORE_BIN = "docker exec -i beacon-db-1 pg_restore"
```

These two lines work only in this window. If you open a new PowerShell window, type them again.

The container has version 16 tools, which match the version 16 database. A newer tool must not be used: it sends a setting that version 16 rejects.

**Step 8.2** Type the restore command. The word `restore` at the end is your confirmation. The script refuses to run without it:

```
.\scripts\restore.ps1 -Backup "E:\beacon-backup-2026-12-13.dump" -DatabaseUrl "postgresql://beacon:beacon@localhost:5432/beacon" -ConfirmText restore
```

Wait. Do not close the window.

**Step 8.3** The script needs an empty database. If it stops and says the database is not empty, do this: `docker compose down -v` then `docker compose up -d db`, wait 30 seconds, and run step 8.2 again. Warning: `-v` deletes the data in Docker. Only do this on the new computer, before the restore.

**Step 8.4** Update the database structure to the latest version. (The start script in step 9.1 also does this, but do it now so you see the result.) Type:

```
.\.venv\Scripts\python.exe -m alembic upgrade head
```

You should see one or more lines that end with `Running upgrade`. The last line must not be an error.

**Step 8.5 (only for real customers)** If this computer will serve paying customers, use the two database accounts that the production design needs. One account builds and changes the tables. The other account runs the program and obeys the tenant rules. Do not skip this on a customer machine, because one account cannot do both jobs safely.

Do this step **after** step 8.4 (the migration). The roles file gives rights to the tables that exist when it runs, and the migration creates those tables. If you run it before step 8.4, the tables get no rights and the program will be refused.

Create the two accounts. Type this line, and put your own two passwords in place of the capital letters:

```
Get-Content deploy\postgres\roles.sql | docker exec -i beacon-db-1 psql -U beacon -d beacon -v app_password='YOUR-APP-PASSWORD' -v migrator_password='YOUR-MIGRATOR-PASSWORD'
```

The file `deploy/postgres/roles.sql` makes these two accounts:

- `beacon_migrator` — changes the table structure. Use it only for step 8.4.
- `beacon_app` — runs the website and the worker. It cannot see the rows of another customer.

Then change two settings in `.env`:

- `DATABASE_URL` for the program: `postgresql://beacon_app:YOUR-APP-PASSWORD@localhost:5432/beacon`
- the migration command in step 8.4 must use the other account: `postgresql://beacon_migrator:YOUR-MIGRATOR-PASSWORD@localhost:5432/beacon`

If you keep the single `beacon` account, the program can see all customers. That is fine for your own test on one computer. It is not fine for customers.

After step 8.5, run step 8.4 again with the `beacon_migrator` URL, because step 8.4 now builds the tables that the two accounts own. Then start the website in step 9.1.

---

## 9. On the NEW computer: start the website and check it

**Step 9.1** Start the website. Type:

```
.\start_Beacon_V4.ps1 -BindAddress 127.0.0.1 -Port 7860
```

Leave this window open. It is the website. Do not close it.

**Step 9.2** Open a second PowerShell window. In it, type:

```
cd $HOME\v4
.\scripts\health.ps1 -Url http://127.0.0.1:7860
```

You should see JSON text that contains `"status": 200`. The number 200 means OK. The word `unreachable` means the website is not running; go back to step 9.1.

**Step 9.3** Open your browser and go to `http://127.0.0.1:7860`. Log in.

**Step 9.4** Open the **Operations** page. Look at these things:

- The "Database readiness" card says **READY**.
- The "Server view" panel says **"No live worker lease."** This is correct. The worker is not started yet.
- The restore drill list shows the old evidence. The data came across.

**Step 9.5** Open the **Administration** page. Your MT5 profiles must be there. Do not click "Test" yet.

---

## 10. On the NEW computer: start the terminal and the worker

**Step 10.1** Open MetaTrader 5 from the Start menu. Log in with your broker login and password. Tick "Save password".

**Step 10.2** In MetaTrader 5, open Tools, then Options, then Expert Advisors. Tick **"Allow algorithmic trading"**. Click OK.

**Step 10.3** Close MetaTrader 5. This saves the login.

**Step 10.4** Look up the two numbers that the worker needs. In the second PowerShell window, type this on one line:

```
docker exec -it beacon-db-1 psql -U beacon -d beacon -c "select id, tenant_id, label from mt5_profiles;"
```

You get a small table. The number under `id` is the profile number. The text under `tenant_id` is the tenant ID (often `local`).

If PowerShell says the container is not found, type `docker compose ps`, read the name of the `db` service in the first column, and use that name instead of `beacon-db-1`.

**Step 10.5** In the second PowerShell window, type this, with your own two values:

```
.\.venv\Scripts\python.exe -m app.mt5_worker --tenant-id YOUR-TENANT-ID --profile-id YOUR-PROFILE-NUMBER
```

Leave this window open. It is the worker.

**Step 10.6** Go back to the Operations page in the browser, and reload it. The "Server view" panel must now show **one worker**. It shows the new computer name, a recent heartbeat, and a lease that expires in less than 60 seconds.

This is the proof that the new computer is now the only machine that trades.

---

## 11. Switch the website to the new computer

Do this only after step 10.6 works.

**Step 11.1** Open your Netlify account in a browser.

**Step 11.2** Find the redirect or proxy rule that sends `/api` and the app pages to your tunnel address.

**Step 11.3** Change that address to the new computer's tunnel address.

**Step 11.4** Open your public website in a browser. Log in. Check that the Operations page loads.

**Caution:** the website and the API must use the same address in the browser. Do not send the page from one address and the API from another. Cookies will stop working and the login will break.

---

## 12. Final checks

Tick each line only when you see it with your own eyes.

- [ ] The public website loads and the login works.
- [ ] The Operations page shows READY for the database.
- [ ] The Server view shows one worker, on the new computer.
- [ ] The worker window shows no red error text.
- [ ] A test order in DRY RUN mode is accepted.
- [ ] The old computer is still switched on and untouched.

Keep the old computer switched on, but with Beacon stopped, for 7 days.
That is your way back.

---

## 13. If something goes wrong

**Go back to the old computer.** Start it as before. Move the website address back in Netlify. You lose nothing, because you did not delete anything.

| What you see | What it means | What to do |
|---|---|---|
| `The system cannot find the path specified` | You are in the wrong folder. | Type `cd $HOME\v4` and try again. |
| `pg_dump is not available` | The backup tool is not installed. | Use the two `$env:` lines in step 4.6. |
| `pg_restore failed` or `pg_restore: not recognized` | The restore tool is not installed, or the wrong version is used. | Use the two `$env:` lines in step 8.1. |
| `the target database is not empty` | The new database already has tables. | Do step 8.3. |
| `could not execute query: ERROR: unrecognized configuration parameter "transaction_timeout"` | The backup tools are a newer version than the database. | Use the tools inside the container, as in step 4.6. |
| `MT5 terminal not found` | The path in `.env` is wrong. | Fix `MT5_TERMINAL_PATH` in `.env`. Use the real path on this computer. |
| The Server view stays empty | The worker is not running or the lease is old. | Look at the worker window. Read the last line. Start the worker again. |
| `Active worker quota reached` | An old lease is still alive. | Wait 60 seconds. Then start the worker again. |

---

## 14. Things you must never do

- Never put the backup file or the `.env` file on GitHub, on a public drive, or in a chat.
- Never copy `terminal_path` from the old computer into a profile. Set `MT5_TERMINAL_PATH` for the machine instead.
- Never run the worker on both computers at the same time. The lease stops double orders, but do not test it.
- Never change `MT5_PROFILE_ENCRYPTION_KEY` on the new computer. Use the old value.
- Never restore over a database that holds live data. Restore only into an empty database.

---

## 15. Write down the result

When every box in section 12 is ticked, add a short note to
`AUDIT_MEMORY.md`:

- The date.
- The name of the new computer.
- The backup file name.
- The worker ID that the Server view showed.
- Any step that did not work as written.

That note is the proof that the swap was done once, by hand, from this guide.
