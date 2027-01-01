---
name: deployment
description: Path-to-live: main→staging, release→production, auto-release after staging smoke test, release App, cut-release, Deploy-Step, CalVer
status: current
last-reviewed: 2026-12-20
---

# Deployment / path-to-live

Snowdesk runs on [Render](https://render.com). Deploys are split across two
long-lived branches so changes reach a staging environment automatically
and production on a release, cut by one button press once staging passes its
smoke test ([Automatic releases](#automatic-releases)).

```
feature/SNOW-xxx ──PR──▶ main ──────────────▶ Staging   (auto, 1 web dyno)
                          │                      │ smoke test passes
 release PR (VERSION) ────┤◀─────────────────────┘ (staging-release.yml)
                          └──fast-forward──▶ release ───▶ Production (3 services)
                            (release-sync)                + GitHub Release (CalVer tag)
```

| Branch    | Deploys to | When                                   | Services |
|-----------|------------|----------------------------------------|----------|
| `main`    | Staging (<https://staging.snowdesk.info>) | every merge (the default branch) | 1 web |
| `release` | Production | when the release PR merges to `main`   | web + scheduler + task worker |

`main` is the GitHub default branch; feature PRs target it. `release`
behaves like a tag that moves with `main`: it advances **only** by a
fast-forward to the current `main` tip (no merge commit, no divergence), so
the production commit is byte-identical to the `main` commit already
verified on staging. The "Release branch" GitHub ruleset enforces this —
the tip's required checks must already be green (reused from `main`), and
force-pushes and deletion are blocked, so `release` can only ever move
forward.

The ruleset requires **only checks that report on a `main`-tip commit via a
`push` trigger** (`Run tests`, `Static analysis`, `Playwright smoke
tests`, `Security audit`, and the rest). A `pull_request`-only check —
notably `Audit public pages` (Lighthouse, see
[`lighthouse.yml`](../.github/workflows/lighthouse.yml)) — is deliberately
**excluded** from this ruleset: the fast-forward is a direct push with no PR,
so that check never reports on the `release` ref and would leave the gate
permanently at "Expected", forcing a bypass on every release. It stays
required on the "Main branch rules" ruleset, where PRs into `main` produce
it, so coverage is unchanged. Do not add PR-only checks to the Release-branch
ruleset.

## Why a branch split

Production is three services — the website
(`snowdesk-website`), the APScheduler worker (`snowdesk-scheduler`), and
the django-tasks-db worker (`snowdesk-background-tasks`). All three share one
Postgres database, so they must run the **same commit**. Pinning all three
to the `release` branch (`autoDeployTrigger: checksPass`) guarantees that:
one fast-forward redeploys all three from the same ref, once CI has gone
green. Because the advance is a fast-forward, that ref is a commit that was
already on `main` and green on staging. The topology is the source of truth in
[`render.yaml`](../render.yaml) — Blueprint auto-sync is enabled and reads
that file from `main`, so any change to services, plans, domains, or deploy
branches lands via a PR. Databases and env-group contents remain
dashboard-managed (no `databases:` block; env vars grouped via
`fromGroup`).

## One migrator: the web service

All three production services deploy from the same `release` commit, and
Render builds them **concurrently** against one shared Postgres. Only the
web service may write to that database during a deploy.

| Service | Build script | Migrates? |
|---|---|---|
| `snowdesk-website` | [`build.sh`](../bin/build.sh) | **Yes** — `migrate` + `sync_waffle_flags --commit` |
| `snowdesk-scheduler` | [`build_headless.sh`](../bin/build_headless.sh) | No — dependencies only |
| `snowdesk-background-tasks` | [`build_headless.sh`](../bin/build_headless.sh) | No — dependencies only |

Both workers used to run `migrate` too, so every deploy raced three
processes through the same DDL. Django holds no cross-process lock, so
nothing serialised them: all three read `django_migrations`, all three
attempted the same statements, and the losers failed or deadlocked.

Render does not order the three builds, so a worker can boot on new code
while the web service is still migrating. That is acceptable **only**
because both workers are asynchronous and retried — the scheduler's next
tick fires on its interval, and a `django-tasks` job that raises stays
queued for the next pass. Neither serves a request, so no user sees the
window. Two consequences follow:

- **Deploy the web service.** A single-service redeploy of a worker from
  the Render dashboard applies no migrations. If that worker's commit needs
  a schema it does not have, redeploy `snowdesk-website` too.
- **A failed web deploy is a schema failure.** The workers will happily run
  new code against the old schema until it is fixed, rather than failing
  their own builds and making the problem obvious.

Adding a worker that must be correct the instant it boots means adding a
real ordering mechanism — a Render pre-deploy command on the web service,
or a start-up gate that waits on `showmigrations` — not relying on timing.

## Separate databases (important)

Staging and production use **separate Postgres databases**: `snowdeskdb`
and `snowdesk_staging`, both on the one Render Postgres instance,
`snowdesk-database`. (The `snowdesk-staging-db` instance in the dashboard is
suspended and holds nothing staging uses.) Separate databases are not
optional: [`build.sh`](../bin/build.sh) runs `migrate` on every deploy, so a
staging deploy applies migrations to whatever database the staging service
is wired to. If staging pointed at the production database,
every merge to `main` would mutate the production schema. Staging therefore
has its own `DATABASE_URL`, `SECRET_KEY`, `ALLOWED_HOSTS`, and email target
(its own env group in Render).

Staging has **no scheduler and no task worker**, so its database does not
ingest bulletins on its own. Day to day, the `snowdesk-staging-data-pull`
cron job runs `pull_reference_data --commit` at 07:20 UTC (SNOW-1200,
SNOW-1272). It reads production's HTTPS data feed at `/api/data/v2/`: the
curated estate whole, with its tombstones, and the last 14 days of
bulletins, day ratings and weather. Every apply is idempotent and nothing is
cleared ([`data-feed.md`](data-feed.md)). No user data crosses.
[`bin/sync-staging-data`](../bin/sync-staging-data) (SNOW-729/736) stays as
the manual wholesale reset, a `pg_dump`/`psql` copy of the provider-derived
tables; it no longer runs on a schedule. Setup and triage:
[`runbooks/refresh-staging-from-production.md`](runbooks/refresh-staging-from-production.md). A manual `fetch_bulletins` run against
staging still works, but is no longer the way staging gets its data. Because there is no `db_worker` to consume the
django-tasks-db queue, staging runs `config.settings.staging`
(`DJANGO_SETTINGS_MODULE` pinned in [`render.yaml`](../render.yaml)), which
inherits production's hardening but overrides the task backend to
`ImmediateBackend` so subscription email is sent **inline on the request**.
Under production's `DatabaseBackend`, staging would enqueue email that no
worker ever sends — persisted silently, with no error in the logs.

## Open-Meteo: free tier by default, paid tier by env var

`OPEN_METEO_API_BASE_URL` and `OPEN_METEO_API_KEY` (SNOW-577) default to the
free public host, which needs no key. The free per-IP quota is 600/minute,
5,000/hour, 10,000/day.

Two callers, with very different profiles:

- **Elevation** (`apps.ingest.sources.open_meteo.fetch_elevation`)
  resolves a `Location`'s height once and stores it — a handful of calls
  when a favourite is created or a backfill runs, not a scheduled load.
- **Forecast** (`apps.weather.services.fetch`, SNOW-759) runs on a schedule:
  one call per active location, four times a day. **That is the number to
  size the plan against.** Today it is the resort estate; giving all 461
  micro-regions a centroid `Location` adds roughly 1,800 calls a day on top
  — see
  [`runbooks/region-centroid-backfill.md`](runbooks/region-centroid-backfill.md)
  and confirm headroom before running that backfill in production.

`OPEN_METEO_HISTORY_BASE_URL` is the third setting: the historical-forecast
host `backfill_weather` (SNOW-731) reads when filling past days. The old
`OPEN_METEO_ARCHIVE_BASE_URL` went with the weather app SNOW-762 stripped and
is no longer read.

Cutting over to a paid subscription is an env-group edit, not a deploy: set
the variables on the `Production` group (web, scheduler, and worker all read
it via `fromGroup`) and on `Staging`. The documented customer host is
`https://customer-api.open-meteo.com/v1`; confirm it against the subscription
confirmation rather than assuming the prefix. Set the key at the same time —
a customer host without a key fails auth on every call, and
`apps.core.checks.check_open_meteo_key_host_pairing` raises an `Error` at
deploy time for either half of that mistake.

## `SITE_BASE_URL` is checked at deploy time

Every service must set `SITE_BASE_URL` to its own public origin. It has a
`http://localhost:8000` default in [`base.py`](../config/settings/base.py) so
local development needs no `.env` entry, and that default is silently wrong
everywhere else — absolute URLs still render, they just point at a machine the
visitor doesn't have: `og:image` / `twitter:image` on every page, the
`Sitemap:` line in `robots.txt`, the links in `llms.txt`, and the `id` /
`start_url` / `scope` fields in the PWA manifest. None of it shows up in logs
or in a browser.

`apps.core.checks.check_site_base_url` (SNOW-554) raises an `Error` when `DEBUG` is
off and the value still resolves to `localhost` / `127.0.0.1` / `::1`, or isn't
an absolute URL at all. `build.sh` runs `migrate`, which runs system checks
first, so a service missing the variable fails its deploy instead of shipping
the broken configuration.

The check is host-shape-only — it never asks whether the origin is the *right*
domain, because staging and production legitimately differ.
`config/settings/perf.py` is the one environment that runs `DEBUG=False`
against localhost on purpose (Lighthouse), and silences the check by id.

## Health checks: `/livez` and `/healthz`

Two endpoints (SNOW-565, [`apps/core/views.py`](../apps/core/views.py)), because
the two questions they answer have different consequences when the answer is
"no". Both return a one-word `text/plain` body and are `no-store`.

| Path | Asserts | Consumer |
|------|---------|----------|
| `/livez` | The WSGI process is alive. No database, no session, no cache. | Render `healthCheckPath` |
| `/healthz` | `/livez` plus one read of `auth_user`. 503 when the database is unreachable. | External monitoring |

Render's `healthCheckPath` points at **`/livez`, not `/healthz`**. Render uses
that path to gate deploy promotion and instance health, so it has to answer
"should this instance be replaced?" — a database-coupled probe there turns a
transient Postgres blip into a blocked deploy or a restart of an instance that
was still serving. `/healthz` is the right check for a monitor, which alerts a
human instead of taking action.

`/healthz` reads a real table rather than issuing `SELECT 1`: a bare ping only
proves the socket answers, while reading `auth_user` also proves migrations have
run and the connected role can read the application schema. An empty table is
still healthy — the assertion is that the query completes.

Neither worker declares a health check. Render background workers cannot take an
HTTP probe; scheduler and `db_worker` liveness needs a heartbeat mechanism and is
not built.

One setting exists only to keep the probes answerable, derived from
`settings.HEALTH_CHECK_PATHS` so it cannot drift from the URLconf (a second,
PostHog's middleware exemption, went with SNOW-1182):

- `SECURE_REDIRECT_EXEMPT` ([`production.py`](../config/settings/production.py))
  — the prober reaches the instance behind the TLS-terminating proxy, so it
  sends no `X-Forwarded-Proto` and `SECURE_SSL_REDIRECT` would answer it with a
  301 that Render scores as a failure.

**Verify on staging before the first release.** `ALLOWED_HOSTS` is read from an
env var, so if Render's prober sends a `Host` that isn't listed, Django answers
400 and every later deploy fails its health check. Staging auto-deploys from
`main`, which gives a free gate: confirm the staging deploy goes healthy and
both paths answer 200, then merge the release PR.

## Database connections

Every thread of the web service keeps its own Postgres connection. One
older than 10 minutes (`conn_max_age=600`) is replaced at that thread's next
request, so the web service holds up to `threads` of them
(`gunicorn.conf.py`, four), as many again for staging, and the scheduler and
the task worker hold their own. Production and staging share one instance and
its limit.

Before raising `threads`, run `SHOW max_connections;` and read the peak of
Render's active-connections graph over the last 7 days. The peak plus the added
connections should be at most half the limit. Results: SNOW-1790.

## Renaming or moving an authentication backend logs everyone out

Django stores the **dotted path** of the backend that authenticated a session
in the session itself, under `_auth_user_backend`. On every subsequent request
`django.contrib.auth.get_user()` checks that stored path against
`settings.AUTHENTICATION_BACKENDS` and returns `AnonymousUser` when it is not
found — so moving or renaming a backend module silently invalidates **every
live session** on deploy, even though nothing about the user rows changed.

This bit the `apps/` restructure (SNOW-557), which changed
`accounts.backends.TokenBackend` to `apps.accounts.backends.TokenBackend`.
Sessions are DB-backed (`SESSION_ENGINE = django.contrib.sessions.backends.db`),
so the stale rows sit in `django_session` until they expire.

There is nothing to fix — signed-in users simply request a new magic link, and
passkey holders re-authenticate in one tap. But treat any deploy that moves
`AUTHENTICATION_BACKENDS` entries as a **forced re-login event**: announce it if
the timing matters, and don't ship it alongside a change whose rollout you want
to measure by session continuity.

## One sign-in across snowdesk.info and gpx.snowdesk.info

Production shares the session and CSRF cookies with every host under
snowdesk.info (SNOW-1541,
[why](decisions/the-session-cookie-is-shared-across-snowdesk-info.md)). The
code reads it from the **Production** env group, which needs, before the
release that ships it:

- `SESSION_COOKIE_DOMAIN=.snowdesk.info`
- `CSRF_COOKIE_DOMAIN=.snowdesk.info`
- `https://gpx.snowdesk.info` added to `CSRF_TRUSTED_ORIGINS`, beside
  `https://snowdesk.info` and `https://www.snowdesk.info`. The explorer's
  account menu posts Sign out from gpx to snowdesk.info, and without it
  that post is refused with a 403.

`SESSION_COOKIE_NAME` and `CSRF_COOKIE_NAME` need no value: they default to
`snowdesk_sessionid` and `snowdesk_csrftoken`. The **Staging** env group
needs nothing: `config/settings/staging.py` sets a host-only domain and its
own names whatever the env says, so production's shared cookie is never read
as a staging session.

The new names mean **every reader is signed out once** when the release goes
live: the browser's old `sessionid` is no longer read. Like
[renaming an authentication backend](#renaming-or-moving-an-authentication-backend-logs-everyone-out),
it is a forced re-login event; the release PR that carries SNOW-1541 says so.

## Admin host: admin.snowdesk.info

Production serves the Django admin at the root of admin.snowdesk.info, not
at snowdesk.info/admin/ (SNOW-1612,
[why](decisions/the-admin-is-a-host-routed-app.md)). Until `ADMIN_HOST` is
set the admin stays at `/admin/`, so the code can ship first. In order:

1. **Cloudflare** (DNS → Records): add a CNAME `admin` →
   `snowdesk-data-pipeline.onrender.com`, **DNS only** for now.
2. **Render**: add `admin.snowdesk.info` as a custom domain on the
   `snowdesk-website` service and wait until its certificate is issued.
3. **Cloudflare**: switch the `admin` record to **Proxied**, and update the
   DNS table in
   [`runbooks/cloudflare-edge.md`](runbooks/cloudflare-edge.md#what-is-live).
4. **Production env group**: append `admin.snowdesk.info` to
   `ALLOWED_HOSTS`, then set `ADMIN_HOST=admin.snowdesk.info`. The service
   redeploys on each change. `CSRF_TRUSTED_ORIGINS` needs nothing: the
   admin's forms post to their own host.
5. **Check**: https://admin.snowdesk.info/ shows the admin login,
   https://snowdesk.info/admin/ is a 404, and the nav's "Django admin" link
   goes to the new host.

To roll back, unset `ADMIN_HOST`. The admin is back at
snowdesk.info/admin/ on the next deploy; the DNS record and the Render
domain can stay.

## Weather host: weather.snowdesk.info

Since SNOW-1707 production serves the weather page at snowdesk.info/weather/
(`WEATHER_SITE_AT_PATH`, on in `config/settings/production.py`), as staging
serves it at staging.snowdesk.info/weather/ (/storms/ redirects there).
Staff always see it; anyone else only while the `weather_page` waffle flag is
on for them ([`feature-flags.md`](feature-flags.md)), and a 404 otherwise
([why](decisions/the-weather-site-is-a-host-routed-app.md)).

weather.snowdesk.info, its first home (SNOW-1655), now answers a 301 to the
same path and query under `SITE_BASE_URL`/weather/, except its health checks
and its own `robots.txt`, which still disallows everything. Keep the custom
domain, the DNS record and `WEATHER_HOST` so old links keep landing. With
`WEATHER_HOST` unset the host is not served at all. To set the host up, in
order:

1. **Cloudflare** (DNS → Records): add a CNAME `weather` →
   `snowdesk-data-pipeline.onrender.com`, **DNS only** for now.
2. **Render**: add `weather.snowdesk.info` as a custom domain on the
   `snowdesk-website` service and wait until its certificate is issued.
3. **Cloudflare**: switch the `weather` record to **Proxied**, and update
   the DNS table in
   [`runbooks/cloudflare-edge.md`](runbooks/cloudflare-edge.md#what-is-live).
4. **Production env group**: append `weather.snowdesk.info` to
   `ALLOWED_HOSTS`, then set `WEATHER_HOST=weather.snowdesk.info`.
5. **Check**: https://weather.snowdesk.info/ answers a 301 to
   https://snowdesk.info/weather/, which shows staff the weather page and,
   with the `weather_page` flag off, is a 404 signed out;
   https://weather.snowdesk.info/robots.txt is not redirected.

To stop serving the host, unset `WEATHER_HOST`. To hide the page from
everyone but staff, turn the `weather_page` flag off in the admin.

## Edge: Cloudflare in front of snowdesk.info

Since 30 November 2026 snowdesk.info's DNS is in our own Cloudflare account,
which proxies the apex, `www` and `gpx` and challenges suspected bots on
`/account/sign-in/` and `/feedback/*` before they reach Render (SNOW-1588,
[why](decisions/bot-control-lives-at-the-edge.md)). Squarespace stays the
registrar. `staging`, `build` and the mail records stay DNS only. The apex
is a CNAME to `snowdesk-data-pipeline.onrender.com`, never an `A` record to
Render's IP, or requests skip our rules.

Every step, the three rule expressions, verification and rollback:
[`runbooks/cloudflare-edge.md`](runbooks/cloudflare-edge.md). Its Status line
says what is live. A DNS record or a rule changes in the Cloudflare
dashboard, not at Squarespace, and never by a deploy.

## Social briefing publishing

SNOW-1631. The daily social briefing is prepared and posted by the
production scheduler and photographed by GitHub Actions
([why](decisions/the-social-briefing-is-photographed-in-ci.md)). Nothing
posts until every step below is done; the switches go on last.

**The R2 bucket.** Create the bucket `snowdesk-social` in Cloudflare R2 and
give it a public custom domain (for example `social.snowdesk.info`), so Meta
can fetch each image by URL. Mint an R2 API token with object write on that
bucket only; its access key, secret and the account's S3 endpoint
(`https://<account id>.r2.cloudflarestorage.com`) are the `R2_*` secrets
below.

**Render environment** (production web service and scheduler; the worker
runs Publish now):

| Variable | Value |
|----------|-------|
| `META_PAGE_ID` | The Facebook Page's id |
| `META_IG_USER_ID` | The Instagram professional account's id (linked to the Page) |
| `META_PAGE_TOKEN` | A long-lived Page access token with `instagram_content_publish`, `instagram_basic`, `pages_manage_posts`, `pages_read_engagement` |
| `META_GRAPH_VERSION` | `v26.0` unless Meta retires it |
| `SOCIAL_RENDER_TOKEN` | A long random string, the same as the GitHub secret |
| `SOCIAL_IMAGE_BASE_URL` | The bucket's public origin, e.g. `https://social.snowdesk.info` (also joins `img-src` for the staff page's thumbnails) |
| `SOCIAL_RENDER_DISPATCH_TOKEN` | SNOW-1647. A fine-grained GitHub token, resource owner `hugorodgerbrown`, this repository only, with the repository permission **Actions: read and write** and nothing else. Prepare and Re-render use it to start the render at once. Needed on the scheduler (prepare) and the web service (Re-render). Empty in production mails admins each day that the render was not started. A start that fails is not retried by prepare; the crons still render the day |
| `ADMINS` | Who is mailed about failures and the token, comma-separated. The mail is sent from `DEFAULT_FROM_EMAIL` |

**GitHub secrets** (repository, for `.github/workflows/social-briefing.yml`):
`SOCIAL_RENDER_TOKEN`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`,
`R2_ENDPOINT` and `SOCIAL_IMAGE_BASE_URL`. The repository variable
`SNOWDESK_BASE_URL` overrides the site rendered (default
`https://snowdesk.info`).

**Check, then switch on.**

1. `check_social_token` on production: the token is valid.
2. Run the workflow by hand with `dry_run` on and read the five slides in
   its artifact.
3. Turn on, in the admin's waffle switches, `schedule_prepare_social_briefing`,
   `schedule_publish_social_briefing` and `schedule_check_social_token`.
4. The next morning, watch `/_social/`: prepared at 07:05, ready by about
   07:15 (the prepare starts the render), posted at 08:15 Swiss time.

To pause posting, turn `schedule_publish_social_briefing` off, or Hold the
day on `/_social/`.

To photograph a day again (images wrong, or missing from the bucket), press
**Re-render** on `/_social/`: a `READY` row goes back to `PENDING` with its
image URLs cleared, and Snowdesk starts the render at once (SNOW-1647). If
that fails, admins are mailed, and the next render run, scheduled or run by
hand with `dry_run` off, uploads and reports it again. The render job
photographs only a `PENDING` row, so re-running the workflow alone does
nothing.

A day photographed before SNOW-1637 shipped holds four image URLs, not five.
It still publishes, or finishes a retry, with those four
(`PUBLISHABLE_IMAGE_COUNTS`). To post it with the snow slide, press
**Re-render** while it is `READY`.

`R2_ENDPOINT` is the bare account endpoint, never ending in the bucket's
name: the upload names the bucket itself, so an endpoint ending in
`/snowdesk-social` puts every image under a second `snowdesk-social/`
folder, where the public URLs do not reach.

With `ADMINS` empty nobody is mailed about a failure: a warning is logged,
and the row is not marked as told, so a later failure still mails once
`ADMINS` is set.

**A crash can post to Facebook twice.** If the process dies between Meta
accepting the Facebook `/feed` post and its id being saved, the row has no
post id and a retry posts to the Page again; delete the duplicate by hand.
Instagram is protected: Meta refuses to publish the same container twice, and
the container ids are saved before publishing.

## Automatic releases

Since SNOW-1639 a release takes one button press. Once a commit on `main` is
deployed to staging, run
[`staging-release.yml`](../.github/workflows/staging-release.yml) smoke tests
staging and, on a pass, opens the release PR and merges it. From that merge on,
the path is the one in "Cutting a release" below.

```
merge to main ─▶ CI green ─▶ staging deploys ─▶ bin/staging-smoke ─pass─▶ release PR
                                                       │                 opened + merged
                                                     fail                     │
                                                       ▼                      ▼
                                              status + email,         release-sync.yml
                                              nothing ships           ─▶ production
```

**To release:** Actions → **Staging release** → **Run workflow**. It has no
schedule: GitHub ran an hourly one 10 to 17 hours late, and Hugo ruled out
polling (12 December 2026). It ships only a commit that staging already runs
and that passes the smoke test. It hands everything to
[`bin/auto-release`](../bin/auto-release):

1. **`check` looks at `main`'s tip and never waits.** It does nothing unless
   all of these hold: production does not run the tip yet, the tip is not a
   release's own merge (a `VERSION`-only diff), staging runs it
   (`/api/version`), no release PR is open, and its smoke test has not
   already failed.
2. **It smoke tests staging once per commit** with
   [`bin/staging-smoke`](../bin/staging-smoke): `/api/version` names the
   commit, and `/healthz`, `/`, `/map/` and yesterday's Martigny–Verbier
   bulletin answer 200, with no redirect. The result is recorded on the
   commit as the status `Staging smoke test`. A failure turns that run red
   (GitHub emails the owner) and nothing ships. Later runs skip the commit
   until a newer one lands.
3. **`release` opens the release PR** with
   `bin/cut-release --commit --unsigned`. GitHub signs the squash-merge it
   makes, so `main` still gets a signed commit. If the previous release is
   still syncing, it waits for that to finish.
4. **It merges the PR once its required checks are green**, passing the PR's
   head sha so GitHub refuses a moved PR. It does not wait for Codex's
   review, which the release PR is exempt from (`AGENTS.md` → Merging). A
   failed check, or no merge within 40 minutes, leaves the PR open and the
   run red: merge it by hand.

**Why it never waits for the deploy.** A workflow run holds a check on
`main`'s tip, and Render deploys staging only once every check on the commit
is green. A run that waited for staging would hold up the deploy it was
waiting for. A run with nothing to do ends in seconds.

**Only the newest commit is released.** Only the tip is ever looked at, so
several merges close together make one release. Once the release PR is open,
every poll reads `main`'s tip. If another merge lands, the run closes the PR
and deletes its `release-vNN` branch; run it again to release the newer
commit. An unreadable tip counts as neither a newer commit nor the same one:
the run asks again. The one gap is the API round trip between the last read
and the merge: a merge landing inside it ships along with the release
([why](decisions/a-smoke-tested-staging-deploy-ships-itself.md)).

**Post-deploy steps still need a person.** Nobody reads an automatic release
PR, so [`release.yml`](../.github/workflows/release.yml) copies the steps from
the released `DEPLOY_STEPS` into the GitHub Release, under "Run after this
deploys".

### The release App (one-time setup)

A PR opened, or a merge made, with the workflow's own `GITHUB_TOKEN` starts no
other workflows. The release PR's required checks would never report, and the
merged bump would never reach `release-sync.yml`. So the release job acts as
a GitHub App:

1. github.com → avatar → **Settings** → **Developer settings** → **GitHub
   Apps** → **New GitHub App**. Any name, homepage `https://snowdesk.info`,
   **Webhook → Active** unticked.
2. **Repository permissions:** Contents *Read and write*, Pull requests
   *Read and write*, Checks *Read-only*, Commit statuses *Read-only*
   (Metadata *Read-only* is automatic). Nothing else.
3. **Only on this account** → **Create GitHub App**. Note the **App ID**,
   then **Private keys** → **Generate a private key**.
4. **Install App** → this repository only.
5. Repository → **Settings** → **Secrets and variables** → **Actions**:
   `RELEASE_APP_ID` (the App ID) and `RELEASE_APP_PRIVATE_KEY` (the whole
   `.pem`).

Without both secrets the release step logs a notice and the run ends green.
The smoke test still runs and records its status. Removing either secret switches automatic releases
off. The manual path below keeps working either way.

## Cutting a release

The manual path, for when the automation is off or a release needs a person:
two commands and one click.

```bash
bin/cut-release            # dry run — prints the version, tickets and PR body
bin/cut-release --commit   # pushes release-vNN and opens the release PR
```

The script opens a PR against `main` carrying a single commit — the `VERSION`
bump — with the release note in the description: every `SNOW-xx` ticket on
`main` that production has not yet seen, each under its own commit subject.
Nothing has shipped at that point; read the list and merge when you want to
ship.

**The staging check.** Before opening the release PR, the agent cutting it checks
staging (<https://staging.snowdesk.info>; take hosts from this file, never
guess one) and reports the result; Hugo decides whether to ship. A cloud
session reaches it only if the host is in its environment's allowed domains:

- `bin/staging-smoke <main's head sha>` passes: staging runs that commit,
  and `/healthz`, `/`, `/map/` and a dated bulletin page answer 200. It is
  the same check the automatic release runs.
- The `main` workflows on that commit are green.

**Merging the PR is the release.**
[`release-sync.yml`](../.github/workflows/release-sync.yml) sees `VERSION`
change on `main` and then:

1. waits for that commit's required checks — by retrying the ref update,
   since the "Release branch" ruleset rejects it until they are green;
2. fast-forwards `release` to the commit, which redeploys all three
   production services on Render;
3. dispatches [`release.yml`](../.github/workflows/release.yml), which tags
   the commit CalVer and creates the GitHub Release.

Staging gets only the `VERSION` diff (it already has everything else);
production gets the bump and every commit since the last release; and the two
refs end up identical.

**Squash or merge-commit both work.** `release` is always an ancestor of
`main`, so advancing it to `main`'s tip is a fast-forward whichever way the PR
lands. (Rebase merging is disabled on `main` by the ruleset.)

The script derives the next ordinal itself, so `VERSION` can no longer be
forgotten or mistyped — the bump and the release are now the same act. It
refuses to open a second release while `VERSION` differs between `main` and
`release`, which is the signature of a release PR that merged while the sync
had not finished.

**The bump commit names only one release number.** Render's deploy list
renders subject and body flattened onto a single line, so a message that also
described what the *previous* release shipped produced "Bump VERSION to 27 …
Release 26 shipped …" against the live deploy, and a reader could not tell
which was running. That happened on 2026-08-30. What the last release
contained belongs in the PR description and the GitHub Release, both of which
are read on their own.

### Post-deploy steps: the `Deploy-Step:` trailer

Some of what a release ships needs an operator to run a command once
production is up — a backfill is the usual case. Nothing carried that fact
from the ticket that introduced the command to the person merging the
release, because `cut-release` reads commit *subjects* only, so the step had
to be remembered rather than read.

Write it as a trailer on the commit that introduces it:

```
SNOW-42: backfill resort slugs

Deploy-Step: backfill_resort_slugs --commit
```

`cut-release` collects every `Deploy-Step:` across
`origin/release..origin/main`, de-duplicates them, and renders a **"Run after
this deploys"** section in the release PR body. A squash-merge keeps the full
commit body, so a trailer written on the feature branch reaches the range the
script reads. A release with no steps gets no section — an always-present
heading would invite the operator to hunt for something that is not there,
which is how a real one stops being noticed.

**A commit may carry more than one.** Within one commit the trailers keep
the order they are written in (across commits the newest comes first), so
write them in the order an operator should run them. A
`RENDER_MODEL_VERSION` bump is the standing case (SNOW-1341): production is
also the reference-data service, so both stores of render models are
rebuilt — ingest's `SourceBulletin` rows, which the feed serves, then the
app's `Bulletin` rows —

```
Deploy-Step: rebuild_source_render_models --commit
Deploy-Step: rebuild_render_models --commit
```

Since SNOW-1346 both steps only **enqueue** — one task per stale bulletin
on the `db_worker` runner, at priority -50 — so each returns in seconds and
the rebuild finishes in the background; re-run either command without
`--commit` to read how many rows are still stale. Their order is
convention, not a dependency: the instance rebuild builds from the
service's stored CAAML (`SourceBulletin.caaml`, SNOW-1337), never from the
service's model, and the two write different tables
([why](decisions/day-ratings-are-recomputed-inside-each-rebuild-task.md)).

**Withdrawing a step.** A trailer cannot be edited once its commit has
merged. When a step turns out to be wrong — SNOW-1674's case was a bare
`loaddata`, which the ops MCP server cannot run, so the release's own guard
test refused it — a later commit names it exactly in a `Deploy-Step-Drop:`
trailer and adds its replacement:

```
Deploy-Step-Drop: loaddata eaws_AT eaws_IT
Deploy-Step: load_region_fixtures AT IT --commit
```

`cut-release` removes every dropped step from both the PR body and
`DEPLOY_STEPS`, wherever in the range it was named.

**The examples, once per environment.** The example route (SNOW-1230) and
the example trip (SNOW-1604) are user data, never synced between
environments, so each environment sets its own. Run both once on staging
and once on production after the deploy that ships them, in a Render shell;
re-running either is a no-op that prints its "up to date" sentence:

```bash
uv run python manage.py set_example_route --commit
uv run python manage.py set_example_trip --commit
```

Production gets the trip's run as a `Deploy-Step:` on the SNOW-1604 commit.
Staging has no release PR to carry it, so it is run by hand after `main`
deploys. See [management-commands.md](management-commands.md#set_example_trip--set-the-sample-shared-trip-the-homepage-opens).

**Rebuilding the storm candidates (SNOW-1694).** The release that finds
storms on the whole grid deletes every `StormCandidate` in its migration:
the old rows were keyed by country, and the new key is (run, first day).
Its commit carries

```
Deploy-Step: detect_storms --last-runs 7 --commit
```

which rebuilds the last seven daily runs, oldest first, because each run
links to the candidates of the run before it. One step, not seven dated
ones, since `deploy_steps_status` matches a step by its command alone and
the dates are not known when the commit is written. Re-running it changes
nothing; a run among the seven whose grid fetch never landed makes it exit
non-zero, naming that run, after the others are written. Staging copies
production's candidates rather than detecting its own, so it needs no
step: until production has shipped, its pull skips the old country rows
([data-feed.md](data-feed.md)).

**Loading resort weather points (SNOW-1786).** Its commit carries, in order,

```
Deploy-Step: import_resorts --mode pins --commit
Deploy-Step: import_locations --mode add --commit
Deploy-Step: fill_location_elevations --commit
Deploy-Step: link_snow_station_locations --commit
```

Run each dry first and read it: the pins run should place 31 pins and move
8, re-keying 12 resorts to the region their pin falls in; the locations run
should add 141 locations and 168 links, and delete nothing, since
`--mode add` never deletes. More than 141 means production lacks one of the
six rows kept from before (Mont Fort, the Schilthorn, four villages) under
its sheet uuid: stop and check before committing.
The pins run leaves each placed or moved pin's height empty rather than
the resort's base height, so `fill_location_elevations` resolves those 39
pins too. It only enqueues, so the last step waits until
`task_queue_health` shows its tasks drained: run earlier, it would skip the
new points while their elevation is still null. Staging copies the points
and pins from production and needs no step.

**Shipping the list.** The same steps go into a tracked `DEPLOY_STEPS`
file beside `VERSION`, written into the bump commit by `cut-release` and
rewritten on every release (header only when a release has none), so the
deployed build carries its own list. The ops MCP tool `deploy_steps_status`
(SNOW-1192, [mcp-server.md](mcp-server.md#the-ops-server-staff-only))
compares it with the command run register: a step is `DONE` once a
successful run (a `COMMIT` run, if the step passes `--commit`) is stamped
with the release now deployed. Runs on an earlier build do not count.

**Recording that a step ran.** Every run of a project command lands in the
command run register (`CommandRun`, SNOW-1189) with the git SHA and release
number it ran on, dry runs included. Before running a step in a Render
shell, `export SNOWDESK_OPERATOR=<your name>` so the row says who ran it —
every shell runs as the same OS user. See
[management-commands.md](management-commands.md#the-command-run-register).

**Backstop.** Because that still depends on somebody remembering, the script
also looks for files added in the range matching
`apps/*/management/commands/{backfill,fill,link,import}_*.py` — the prefixes
this codebase uses for a command an operator runs once against an
environment. If no trailer mentions one, it prints a warning to stderr naming
the command. A warning, never a refusal: such a command can legitimately ship
without needing a production run, and a script that blocked a release on that
guess would be worse than one that reports what it noticed.

The prefix list is `ONE_SHOT_PREFIXES` in the script, and it is meant to be
extended. It read `backfill_` alone until SNOW-889, which is why v33's
`fill_location_elevations` and `fill_what3words` — two estate walks
production needed — drew no warning at all.

### Why the sync dispatches rather than relying on a push

A push made with `GITHUB_TOKEN` does not trigger other workflows. If
`release-sync.yml` left `release.yml` to fire on its `push:` trigger,
production would deploy with no CalVer tag and no GitHub Release, and nothing
would report the omission. So it dispatches `release.yml` explicitly.
`release.yml` keeps its `push:` trigger for a human pushing `release` by hand;
only one of the two paths runs for any given release.

### Why the release PR skips the test suites

A release PR's diff is `VERSION` and `DEPLOY_STEPS`, on a tree `main` has
already been tested on. Without a gate the same code would be tested three
times: on the push that merged the last feature PR, again on the release PR,
and again on the push of the merged release commit.

The middle run is the redundant one, so a release PR skips it:

- **Python.** The `Detect skippable diff` job in
  [`ci`](../.github/workflows/ci.yml) sets `release=true` when the diff is
  `VERSION` plus at most `DEPLOY_STEPS`. `Static analysis` skips, and
  `Run tests` runs one file, `tests/core/test_remote_commands.py`, because its
  check that every deploy step can be run remotely is the only test that reads
  either file (v61 shipped two steps that could not be). A PR touching
  `VERSION` *and* anything else runs the full suite. From SNOW-1192, when
  `DEPLOY_STEPS` joined the release commit, until 25 November 2026 the gate
  knew only `VERSION`, so every release PR ran the whole suite again;
  `tests/bin/test_cut_release.py` now holds the gate to the files
  `bin/cut-release` commits.
- **Browser, JS and Lighthouse.** [`e2e`](../.github/workflows/e2e.yml),
  [`js`](../.github/workflows/js.yml) and
  [`lighthouse`](../.github/workflows/lighthouse.yml) skip a PR whose head
  branch starts `release-v`, with a job-level `if`. That needs no gate job and
  no runner, so it costs nothing on the PRs that do run them
  ([why that matters](decisions/ci-jobs-are-billed-by-the-whole-minute.md)).
  It trusts the branch name; the push run on
  the merged commit runs `e2e` and `js` in full whatever the branch was called.

A skipped job still reports a check run, which satisfies the "Main branch
rules" ruleset. `Offline maps assurance` skips every PR, release PRs
included: it runs weekly on `main` and reports through an issue, because only
the Playwright smoke tests may fail a release
([why](decisions/only-smoke-tests-fail-a-release.md)). `security-audit` still
runs.

[`dependency-audit`](../.github/workflows/dependency-audit.yml) audits only
when a diff touches a dependency file, so a release PR and its merge push
report `Security audit` as skipped. Until 2 December 2026 a `VERSION` diff
also ran it, so a new advisory could block a release; the daily run now
reports one through its issue instead
([why](decisions/only-smoke-tests-fail-a-release.md)). Every other PR reports
that check as skipped (SNOW-1209, see
[the decision](decisions/dependency-audits-run-on-a-schedule-not-on-every-pr.md)).

The first run earns its place. `strict_required_status_checks_policy` is
`false`, so a PR can merge without being current with `main`, which makes the
push run the first test of the actually-merged state.

The third run, on the merged release commit, skips when it can prove the
code was tested. [`bin/ci-release-already-tested`](../bin/ci-release-already-tested)
answers "tested" only for a push to `main` of a one-parent commit that changes
`VERSION` and at most `DEPLOY_STEPS`, whose parent's latest `Static analysis`,
`Run tests`, `Playwright smoke tests` and `JS unit tests and type check` runs
all concluded `success`. `Static analysis` then skips through
`Detect skippable diff`, and `Run tests` runs only
`tests/core/test_remote_commands.py`, the one test that reads `DEPLOY_STEPS`:
the release PR ran it against the PR's base, and `main` may have moved since,
renaming a command a deploy step names. The e2e and JS jobs skip their steps
and report success. A failed, cancelled, skipped or unfinished parent run, or any API
error, means the suites run as before. So the "Release branch" ruleset still
reads a check that stands for a full green run of the same code, and
`release-sync.yml` advances `release` in about a minute instead of the
eleven a full run took on v81. `Security audit`, `Secret scan (gitleaks)` and
`Run lint guards` still run on the release commit.

### Why the sync waits by retrying the ref update

The "Release branch" ruleset already names the contexts that gate a release.
Listing them again in the workflow would duplicate that list and rot the day
someone edits the ruleset, so the workflow retries the update and lets the
ruleset decide. Waiting on *all* check runs instead would deadlock on the sync
job's own check run, and would block on non-gating ones such as `Dependency
audit (dev + npm)`, which is detection-only.

The advance is a GitHub ref update rather than a `git push`: `actions/checkout`
leaves a shallow clone that git can refuse to push from, the remote already
holds every object (the commit is on `main`), and the API rejects a
non-fast-forward unless `force` is passed, which it is not.

### One-time reset after the old merge-into-release flow (historical)

This was done once, before `release` began fast-forwarding; it is recorded
here for the case where `release` ever diverges again.

The fast-forward only works when `release` is an ancestor of `main`. The
old flow merged into `release` directly, leaving merge commits on it that are
not on `main`, so
the first switch needs a one-time reset of `release` to the `main` tip. This
is a non-fast-forward update, which the ruleset blocks for everyone except a
bypass actor (a repo admin), so it must be done deliberately by an admin:

```bash
git fetch origin
git push origin origin/main:refs/heads/release --force-with-lease
```

This advances production to the current `main` tip (a normal production
deploy of whatever is on `main` but not yet released), and from then on
every `bin/cut-release --commit` is a clean fast-forward. Run it as, or in
place of, the next release.

## Two version numbers, and why

The app carries two, for two different readers. Conflating them is the
mistake this section exists to prevent.

| | `APP_VERSION` | `APP_RELEASE` |
|---|---|---|
| Value | git SHA (`RENDER_GIT_COMMIT`) | release ordinal (`24`) |
| Source | Render's build environment | the tracked `VERSION` file |
| Changes | every deploy | every production release |
| Read by | the PWA update check, `APP_BLOCKED_VERSIONS`, ETags | people |
| Surfaced as | `X-App-Version`, `<meta name="pwa-app-version">` | "v24" in the account menu |

`APP_VERSION` has to change on every deploy and name one build exactly, or
the update check cannot tell a stale shell from a current one and
`APP_BLOCKED_VERSIONS` cannot name a build to retire. A SHA is right for
that and unreadable for anything else.

`APP_RELEASE` answers "which version are you on?". It is rendered by
[`apps/public/release.py`](../apps/public/release.py): `v24` on production,
`v24 · fce4f14` on every other tier, since staging deploys on every merge
to `main` and therefore sits between releases — there the build id is the
part that identifies what is actually running.

**Why a tracked file and not the CalVer tag.** Three things rule out
deriving it at build time:

* Render's build gets `RENDER_GIT_COMMIT` and no tag context.
* `release.yml` creates the CalVer tag *after* the push to `release`, which
  is the same event that starts the deploy — so at build time the tag for
  the release being deployed does not exist yet.
* A commit redeployed later (a Render rollback or a manual redeploy) would
  see a different set of tags than its first deploy did, so any count would
  disagree with itself.

A file in the tree has none of those problems: present, identical and
unambiguous at build time on every tier, and reviewable in the PR that
changes it. The cost is that it is a hand-maintained number, which is why
`bin/cut-release` derives the next ordinal and writes it into the release PR
rather than leaving it to be remembered — a forgotten bump has no other
symptom, since the deploy is green either way and only the menu is wrong.

## Versioning and Releases

Each production deploy is tagged **CalVer**: `YYYY.MM.DD`, with a `.N`
suffix when more than one release ships in a day (`2026.06.22`,
`2026.06.22.2`, …). The tag and the GitHub Release are created
automatically by `release.yml`; the release notes are auto-generated from
the merged PRs since the previous release. Because PR titles carry the
`SNOW-xx:` prefix, the GitHub Release is the record of which tickets
reached production. Note categorisation/exclusions live in
[`.github/release.yml`](../.github/release.yml).

The CalVer tag and `APP_RELEASE` are separate identities on purpose: the
tag is how a release is looked up in GitHub, the ordinal is how a user
names it. Nothing links them automatically today — if that matters, the
place to reconcile it is `release.yml`, which computes the tag and could
equally read the number the deploy shipped with.

This is distinct from Linear status: a ticket goes **Done** in Linear when
its PR merges to `main` (work complete, on staging). The GitHub Release is
the separate "shipped to production" record — see
[`linear-workflow.md`](linear-workflow.md).

## One-time setup (Render dashboard + GitHub)

Order matters — switch production onto `release` **before** the next merge
to `main`, or that merge deploys to production.

1. Create the `release` branch at the current `main` HEAD and push it, so
   `release` equals what production already runs (first prod deploy is a
   no-op):
   ```bash
   git branch release origin/main
   git push origin release
   ```
2. Render dashboard: change each production service's auto-deploy branch
   from `main` to `release` (`snowdesk-website`, `snowdesk-scheduler`,
   `snowdesk-background-tasks`).
3. Render dashboard: create the staging web service tracking `main`, wired
   to its own database and env group.
4. GitHub: protect `release` with the "Release branch" ruleset — require
   status checks, block force-pushes (`non_fast_forward`) and deletion, and
   do **not** require a pull request (a fast-forward advance is a direct
   push, not a PR merge). Require only checks that run on a `push` to
   `main` (so they have a result on the fast-forwarded commit); leave
   `pull_request`-only checks such as `Audit public pages` off this ruleset
   — see "Why a branch split" above.
