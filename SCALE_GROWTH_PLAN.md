# Scale and Growth Plan

**Date:** 2026-12-13
**Branch:** `production-readiness`
**Status:** **PARTLY SUPERSEDED (reconciled 2026-12-29).** Keep this as the growth-decision record; use [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md) for the current live deploy.

> **Progressed state:** the container host is now chosen: Fly.io (`fly.toml`, app `beacon-go4wealth`, region `fra`, one Machine). Netlify is **still** the current front door (`netlify.toml`, `tools/netlify_build.py`, `beacon.go4wealth.org`); Netlify removal steps N2–N5 are not done. Cloudflare in front of the container remains the preferred end state, not the current state. The "Which container host? Not chosen yet" note below is historical. Live trading and public signup stay off until P5 passes.

This file records the long-run choice between Supabase and Netlify, and plans the
removal of Netlify. It also says what to change at each growth step and what
number forces the next step.

Read it with [`CLOUD_DEPLOYMENT_PLAN.md`](CLOUD_DEPLOYMENT_PLAN.md) (how to set up
the stack today) and [`PORTABILITY_PLAN.md`](PORTABILITY_PLAN.md) (how the image
stays host-neutral).

---

## 0. Decision in short

| Question | Answer |
|---|---|
| Database | **Keep Supabase.** Start on Free for staging, move to Pro before real users. |
| Front door | **Remove Netlify from the request path.** Put Cloudflare in front of the container host. |
| Preferred end state | `app.example.com` → Cloudflare → one container (HTML and API on the same origin) → Supabase. |
| Why | Netlify counts proxied API data as billable bandwidth, and our cookies need one origin. Its free plan supports about one live dashboard user. |

The money is close between the two options. The risk is not. Netlify meters by
credit, and our app refreshes data all day.

---

## 1. Why these are two different jobs

- **Supabase** stores the data. It is PostgreSQL.
- **Netlify** serves files and forwards API calls.

Neither replaces the other. So the plan keeps one and removes the other from a
role it is bad at.

### 1.1 The numbers that decided it

Netlify's plans for new accounts are credit based. The free plan gives 300
credits a month.

| Use | Credits | Free allowance |
|---|---|---|
| Bandwidth | 20 per GB | about 15 GB |
| Web requests | 2 per 10,000 | about 1.5 million |
| Production deploy | 15 each | about 20 |

Netlify counts **proxied API responses** as bandwidth. Our `netlify.toml` sends
`/api/*` through Netlify. One dashboard user that refreshes every 5 seconds makes
about 518,000 requests and about 10 GB a month. That is almost the whole free
plan for one user.

Supabase limits for the same period (checked December 2026):

| Plan | Size | Outgoing data | Backups | Pausing |
|---|---|---|---|---|
| Free | 500 MB | 5 GB | none | pauses after 7 days of low activity |
| Pro ($25/month) | 8 GB | 250 GB | daily, kept 7 days | never pauses |

On Pro, one project on Micro compute costs about $25 a month. Outgoing data is
250 GB. Our API answers are small JSON, so 250 GB is far above our need for a
long time.

### 1.2 The second reason: cookies

The app sets a session cookie and a CSRF token. A browser only sends a cookie
back to the same site that set it. If the page comes from one domain and the API
from another, login breaks in Safari and in Chrome.

Netlify's proxy hides that problem today. But it makes Netlify a permanent part
of every request, and we pay for each byte twice: once for the API answer, once
for the proxy.

One origin removes the problem. Serve the pages and the API from the same
container, and put a CDN in front of it.

---

## 2. Preferred option: Cloudflare in front of the container

| Layer | Choice | Cost |
|---|---|---|
| DNS and TLS | Cloudflare Free (universal certificate, CDN, DDoS protection) | $0 |
| Cache and protection | Cloudflare Free. 5 custom firewall rules, 1 rate-limit rule | $0 |
| Web and API | Container host running our image (Fly.io, Render, Railway, or a small VPS) | $5–$25 |
| Database | Supabase Pro | $25 |
| Worker | Windows host for MetaTrader 5 (existing laptop or a Windows VPS) | $0–$40 |

Cloudflare Free has no published per-GB delivery price and no request credit
meter. It also has **no uptime agreement**. If you later need one, Cloudflare
Pro is about $20–$25 a month. Buy it only when a customer asks for it in
writing.

Option for a small VPS: use **Cloudflare Tunnel**. The container can then be
reached without opening a public port on the machine.

---

## 3. Growth tiers

Each tier lists only what changes. Everything else stays the same.

### T0 — Now, staging (cost about $0)

| Part | Choice |
|---|---|
| Web | Docker image on one host, or nothing yet |
| Database | Supabase Free project, used for staging only |
| Front door | none, or the host's own hostname |
| Netlify | still present, but not the target |

Exit gate: one container talks to Supabase and `/health` passes. Migrations run
as `beacon_migrator`.

### T1 — First real users, 1 to 10 (cost about $30/month)

| Part | Choice |
|---|---|
| Web | One container, 1 process, `WEB_CONCURRENCY` empty |
| Database | Supabase Pro, Micro compute, session pooler on port 5432 |
| Front door | Cloudflare Free, one hostname, proxy on |
| Netlify | **removed** (see section 4) |
| Backups | Supabase daily backup plus our own `python -m tools.portability backup` once a day |

Exit gate: one same-origin login works through Cloudflare, and a restore drill
is recorded in `restore_drill_records`.

### T2 — 10 to 100 users (cost about $60–$120/month)

| Part | Choice |
|---|---|
| Web | Two or more containers behind the host's load balancer, or one bigger container |
| Database | Pro compute one size up. Move to the shared pooler in **transaction** mode (port 6543) |
| Driver setting | psycopg3 must not prepare statements: `prepare_threshold=None`, and use `NullPool` when a server-side pooler is in front |
| Backups | Turn on point-in-time recovery as a paid add-on |
| Front door | Cloudflare Free plus a rate-limit rule on `/api/auth/*` |

Exit gate: a load test with two containers shows no `prepared statement already
exists` error and no connection error.

### T3 — 100+ users, or many tenants on one worker host

| Part | Choice |
|---|---|
| Database | Supabase dedicated pooler, larger compute, read replicas if read load grows |
| Web | Horizontal scaling with health-gated rolling deploys |
| Worker | One Windows worker host per group of tenants. Lease and fencing tokens already stop double trading |
| Front door | Cloudflare Pro for the uptime agreement and more rules |
| Support | Write down who answers an outage, and how |

Do **not** put the MetaTrader 5 worker in a container at any tier. It needs a
Windows desktop. That rule does not change with size.

---

## 4. Netlify removal plan

Do these steps in order. Each step has a check, so you can stop after any step
and the site still works.

### N1 — Record the decision (now)

- This file is the record.
- `CLOUD_DEPLOYMENT_PLAN.md` gets a dated note that points here.
- Keep `netlify.toml` and `tools/netlify_build.py` in the repo, but mark them
  as legacy. They still work if someone needs them.
- **Check:** no code change, tests unchanged.

### N2 — Give the app its own hostname

- Point a hostname such as `app.example.com` at the container host.
- Add the domain to Cloudflare and set the record to proxied.
- Set `TRUSTED_HOSTS=app.example.com` and `CORS_ALLOWED_ORIGINS=https://app.example.com`.
- Keep the Netlify site up at its `*.netlify.app` address during this step.
- **Check:** `curl -fsS https://app.example.com/health` returns `{"status":"ok"}`.

### N3 — Prove one origin

- Log in through `https://app.example.com`.
- Open the browser developer tools and look at the cookie. The domain must be
  `app.example.com`, and `Secure` and `HttpOnly` must be set.
- Send one form that uses the CSRF token. It must return 200, not 403.
- Load one page of static files. Every file must return 200.
- **Check:** all four items pass. Write the result in `AUDIT_MEMORY.md`.

### N4 — Move the name

- Change the DNS name that users type from the Netlify address to
  `app.example.com`. Use a short time-to-live (300 seconds) for a day first.
- Keep the Netlify site alive for 30 days as a fallback.
- **Rollback:** point the name back at Netlify. Nothing else changes.

### N5 — Remove the Netlify files

Only after 30 quiet days:

- `git rm netlify.toml tools/netlify_build.py`
- Remove `WEB_TIER_ORIGIN` from the Netlify site and from the docs.
- Delete the Netlify site.
- Update `CLOUD_DEPLOYMENT_PLAN.md` section 12 and the target-stack table.
- **Check:** fatal Ruff gate passes, the SQLite suite still passes, and no doc
  still names Netlify as the target front door.

### 4.1 What must be true before N5

| Item | Why |
|---|---|
| Cloudflare proxy is on and TLS works | Users must not see a certificate warning |
| One origin serves pages and API | Cookies and CSRF need it |
| A health check and an alert exist | Netlify gave you a stable address; you must watch the new one |
| A rollback name is written down | You need one line to undo the move |

---

## 5. Database growth plan

1. **T0–T1:** session pooler, port 5432. The app keeps its own small pool (5–10
   connections). One container fits easily under the 60-connection free limit.
2. **T2:** several containers open many short-lived connections. Move to the
   shared pooler in transaction mode on port 6543. psycopg3 prepares statements
   by itself after 5 uses, and transaction mode does not allow that. Set
   `prepare_threshold=None` and use `NullPool`. **This is the single most likely
   failure at this step**, and the error is intermittent.
3. **T3:** dedicated pooler, larger compute, and read replicas only if reads are
   the slow part.
4. **Backups:** Supabase daily backups are not enough alone. Keep the nightly
   logical dump from `tools/portability.py`, keep it off Supabase, and run a
   restore drill once a month.

**Read replica warning:** a read replica has a small delay. Do not read risk
state or lease state from a replica. Those reads must go to the primary.

---

## 6. Worker growth plan

- One Windows worker per active tenant profile. The unique lease
  (`uq_mt5_worker_lease_tenant_profile`) already enforces this.
- A second machine must take the lease, not share it. Fencing tokens stop the
  old worker from writing after it loses the lease.
- Add a worker host when the CPU or the number of terminals on one machine
  becomes a limit. Measure first; do not guess.
- The "Server view" panel shows which worker holds which lease. Use it during a
  move.

---

## 7. Cost summary at each tier

| Tier | Database | Web | Front door | Worker | Total |
|---|---|---|---|---|---|
| T0 | $0 | $0 | $0 | $0 | **$0** |
| T1 | $25 | $5–$25 | $0 | $0 | **$30–$50** |
| T2 | $25–$50 | $25–$50 | $0 | $0–$40 | **$50–$140** |
| T3 | $50–$200 | $50–$150 | $20–$25 | $40–$120 | **$160–$495** |

These are list prices checked in December 2026. They change. Check them again
before you sign anything.

---

## 8. Triggers: the number that forces the next step

| Trigger | Move to |
|---|---|
| A second real user logs in | Supabase Free → Pro |
| Any single day shows an outage you did not notice | Add a health check and an alert |
| Two containers are needed | Transaction pooler on port 6543, plus `prepare_threshold=None` |
| Database size passes 6 GB | Compute one size up, before the disk fills |
| A customer asks for a written uptime promise | Cloudflare Pro, and a host with an agreement |
| One worker host runs more than about 10 terminals | Add a worker host |
| A restore drill has never been run in production | Stop and run one |

---

## 9. What not to do

- Do not keep Netlify as the API proxy. It meters every API byte and makes the
  proxy permanent.
- Do not split the page and the API onto two hostnames. Cookies and CSRF break.
- Do not run the database on Free once real users exist. It pauses and it has no
  backups.
- Do not enable transaction mode without turning off prepared statements.
- Do not containerize the MT5 worker.
- Do not buy a bigger tier before a trigger says you need it.

---

## 10. Open questions

1. Which container host? Not chosen yet. The image is ready for any of them.
2. Which Cloudflare account owns the domain? Needed before N2.
3. Is a written uptime promise needed by any customer? If yes, Cloudflare Pro
   and a host with an agreement come before T2, not at T3.
4. Where does the nightly dump go? It must not live in the public GitHub repo.
