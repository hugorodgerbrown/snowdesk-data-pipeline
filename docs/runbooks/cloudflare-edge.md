---
name: cloudflare-edge
description: Cloudflare in front of snowdesk.info — live rules, DNS, apex CNAME to Render, DNSSEC, challenge, rate limit, country switch, cache rule
status: current
last-reviewed: 2027-01-01
---

# Runbook — Cloudflare in front of snowdesk.info

Puts snowdesk.info behind our own Cloudflare account, so suspected bots on
sign-in and feedback are challenged before they reach the app (SNOW-1588,
[why](../decisions/bot-control-lives-at-the-edge.md)). Squarespace stays the
registrar; only the nameservers move. Render keeps hosting the app, and
Render's own Cloudflare edge still sits behind ours.

Hugo runs every step in the Squarespace, Cloudflare and Render dashboards. A
nameserver change on production can't be undone quickly, so don't hurry a
step to save a day. Record the date each step is done on SNOW-1588.

**Status:** live since 30 November 2026, and every step is done. DNSSEC was
restored on 1 December 2026.
This file is the record of what is live: change it in the same breath as the
dashboard. [What is live](#what-is-live) lists every setting and rule.

Menu paths below are the Cloudflare dashboard as it was on 30 November 2026.
Cloudflare moves things often; the dashboard's search box (⌘K) finds any
setting by the name given here.

## What is live

| Setting | Where | Value |
| --- | --- | --- |
| Plan | — | Free |
| Encryption mode | SSL/TLS → Overview | Custom SSL/TLS → **Full (strict)** |
| Rocket Loader | Speed → Settings | Off |
| Bot Fight Mode | Security → Settings | Off |
| Email Address Obfuscation | Security → Settings | Off |
| Web Analytics | Account home → Analytics & Logs → Web Analytics | Not enabled |
| Apex `snowdesk.info` | DNS → Records | **CNAME** `@` → `snowdesk-data-pipeline.onrender.com`, Proxied |
| `www` | DNS → Records | CNAME to Render, Proxied |
| `gpx` | DNS → Records | CNAME to Render, Proxied |
| `admin` | DNS → Records | CNAME to Render, DNS only until Render's certificate is issued, then Proxied (SNOW-1612, [steps](../deployment.md#admin-host-adminsnowdeskinfo)) |
| Every other record | DNS → Records | DNS only |
| DNSSEC | DNS → Settings | On (DS record at Squarespace) |

Custom rules and the rate-limiting rule are on one page: **Security →
Security rules**.

| # | Rule | Type | State |
| --- | --- | --- | --- |
| 1 | Challenge sign-in and feedback | Custom rule, Managed Challenge | Deployed |
| 2 | Country challenge (off unless needed) | Custom rule, Managed Challenge | Draft (off) |
| 3 | Rate limit sign-in and feedback | Rate-limiting rule, Block | Active |

The expressions are in [step 6](#6-add-the-rules). Custom rules run before
rate limiting.

Cache rules are at **Caching → Cache Rules**.

| # | Rule | State |
| --- | --- | --- |
| 4 | Cache the map's shared feeds (SNOW-1789) | To add after the release that ships SNOW-1789 |

## What never gets challenged

Rule 1 matches only `/account/sign-in/` and `/feedback/*`. Rule 2, when
switched on, excludes the paths below by name. Everything here passes
untouched:

- `/api/*`, which includes `/api/mcp` and `/api/ops/mcp/`: MCP clients and
  the PWA's JSON.
- `/oauth/*` and `/.well-known/*`: the MCP OAuth flow, and Render's
  certificate renewals (`/.well-known/acme-challenge/`).
- `/robots.txt`, `/sitemap.xml` and `/llms.txt`.
- The rest of `/account/`: registration, verification, password reset, the
  emailed `/account/access/<token>/` links, passkeys, push and the HTMX
  account endpoints.
- Verified crawlers (Google, Bing, Meta and the AI assistants Cloudflare
  lists), through `not cf.client.bot`.

## 1. Prepare

1. In Squarespace (Domains → snowdesk.info → DNS), export or screenshot the
   **whole** zone. This is the reference for step 2.
2. Turn **DNSSEC off** at Squarespace. A DS record left pointing at
   Squarespace's keys makes the domain fail to resolve once Cloudflare
   answers.
3. Lower every record's TTL to 300 s where Squarespace allows it.
4. Wait 24 hours, so the old TTLs and the DS record have expired everywhere.

## 2. Import the zone

1. In Cloudflare, add `snowdesk.info` as a site on the **Free** plan.
2. Don't trust the scan. Convert the Squarespace export to a BIND zone file
   and import it at DNS → Records → **Import and Export**. Leave out the
   `_domainconnect` CNAME (it only works with Squarespace) and any empty
   record. Split a `TXT` value longer than 255 characters into quoted chunks.
3. Check the imported records line by line against the export. In
   particular:
   - Inbound mail is Proton: the `MX` records, the three `protonmail`
     DKIM `CNAME`s and the SPF `TXT`.
   - Outbound mail is Resend on `mail.snowdesk.info`: the `send.mail` `MX`
     and SPF, `resend._domainkey.mail`, `mail.mail` and `click`. A missed
     one sends sign-in email to spam.
   - The apex and `www`, pointing at Render.
   - `gpx`, `staging` and `build`.
   - Verification `TXT` records (Google Search Console and the like).
4. The import sets every record to **Proxied**. Set **every** record's
   **Proxy status** to **DNS only** for now, so Render keeps issuing its own
   certificates.

The `CAA` record allows Let's Encrypt only, and Cloudflare marks it with a
warning. That is expected: Cloudflare answers with extra `CAA` records for
its own certificate authorities, so nothing needs adding.

## 3. Switch the nameservers

1. At Squarespace, replace the nameservers with the two Cloudflare gives.
2. Wait until Cloudflare reports the zone **Active** (minutes to hours).
3. In Render, check that every custom domain on `snowdesk-website` and
   `snowdesk-staging` still shows **Verified** with a certificate **Issued**.
4. Load snowdesk.info, www.snowdesk.info, gpx.snowdesk.info and
   staging.snowdesk.info in a browser. Send yourself a sign-in email and
   check it arrives in the inbox.

## 4. Restore DNSSEC

Wait first. Resolvers that cached the old delegation keep asking Squarespace
until it expires, and Squarespace's answers won't validate against
Cloudflare's key: a DS published too early makes the domain and every
subdomain fail with SERVFAIL for them. Lowering record TTLs in step 1 doesn't
shorten this, because the delegation's TTL is set by the `.info` registry.

1. Read the delegation's TTL from a `.info` server:
   `dig +norecurse NS snowdesk.info @$(dig +short NS info. | head -1)`. The
   number beside each `NS` line is the TTL in seconds.
2. Wait at least that long after Cloudflare reported the zone Active, and
   never less than 24 hours. `dig +short NS snowdesk.info` through a couple
   of public resolvers (`@1.1.1.1`, `@8.8.8.8`) should show only Cloudflare's
   nameservers.

Then:

1. In Cloudflare (DNS → Settings), **enable DNSSEC**. It shows a DS record.
2. Add that DS record at Squarespace (Domains → snowdesk.info → DNSSEC).
3. Once Cloudflare reports DNSSEC active, confirm the chain validates:
   `dig +dnssec snowdesk.info` shows the `ad` flag through a validating
   resolver, or a DNSSEC analyser (such as dnsviz.net) shows no errors.

## 5. Turn on the proxy

1. **SSL/TLS → Overview**: click **Configure**, choose **Custom SSL/TLS**,
   then **Full (strict)**, and save. Do this before any record is Proxied,
   or the first proxied requests loop or fail.
2. Turn **off** everything that rewrites HTML or challenges blindly. Each
   breaks the nonce-based CSP, the MCP clients or both:
   - **Speed → Settings**: **Rocket Loader** off.
   - **Security → Settings**: **Bot Fight Mode** off. It can't be scoped to
     paths on the Free plan, and it would challenge MCP and API clients.
   - **Security → Settings**: **Email Address Obfuscation** off.
   - **Web Analytics** lives at the account, not the zone: account home →
     **Analytics & Logs → Web Analytics**. snowdesk.info should not be
     listed, or its automatic setup should be off (fivebar is the
     analytics). The page source then has no `beacon.min.js`.
3. **Point the apex at Render's hostname, not its IP.** Render is itself a
   Cloudflare for SaaS customer. A proxied `A` record to Render's address
   (216.24.57.1) reaches Render's Cloudflare without passing our zone's
   rules: the site works, and nothing is challenged. Our rules run only when
   the record is a CNAME to the `onrender.com` name. In DNS → Records:
   1. **Add record**: Type **CNAME**, Name **@**, Target
      `snowdesk-data-pipeline.onrender.com`, Proxy status **Proxied**. If
      Cloudflare refuses because the `A` record exists, do 2 first and come
      straight back.
   2. On the `A` row for `snowdesk.info`, **Edit** → **Delete**.
   3. In Render, check `snowdesk.info` still shows Verified and Issued.
4. DNS → Records: **Edit** the `www` and `gpx` CNAME rows and turn **Proxy
   status** on, so each reads **Proxied**. `staging`, `build` and every mail
   record stay **DNS only**.
5. Reload snowdesk.info in a private window. The response carries a
   `cf-ray` header, the page renders, and the browser console shows no CSP
   violations.

## 6. Add the rules

Rules 1 to 3 are at **Security → Security rules**, and each covers every
HTTP method. Rule 4 is at **Caching → Cache Rules**. A challenged GET hands the browser a `cf_clearance` cookie,
which the form POST that follows carries, so a person sees at most one
challenge. `cf.client.bot` is Cloudflare's verified-bot flag. Paste each
expression with **Edit expression**, verbatim.

### Rule 1 — Challenge (custom rule)

**Create rule → Custom rule.**

- Rule name: `Challenge sign-in and feedback`
- Expression:

  ```
  (http.request.uri.path eq "/account/sign-in/" or starts_with(http.request.uri.path, "/feedback/")) and not cf.client.bot
  ```

- Then take action: **Managed Challenge**.
- **Deploy**.

### Rule 2 — Country switch (custom rule, saved as a draft)

**Create rule → Custom rule.**

- Rule name: `Country challenge (off unless needed)`
- Expression:

  ```
  ip.src.country in {"PK" "BD" "CN" "RU" "KP" "IR" "VN" "ID" "NG" "IN" "T1"} and not cf.client.bot and not starts_with(http.request.uri.path, "/api/") and not starts_with(http.request.uri.path, "/oauth/") and not starts_with(http.request.uri.path, "/.well-known/") and not http.request.uri.path in {"/robots.txt" "/sitemap.xml" "/llms.txt"}
  ```

- Then take action: **Managed Challenge**.
- **Save as Draft**. It is not deployed.

It is site-wide, because rule 1 already covers sign-in and feedback for
everyone. The set is the 29 November sources (Pakistan, Bangladesh) plus the
common non-skiing sources of hostile traffic Hugo added on 30 November:
China, Russia, North Korea, Iran, Vietnam, Indonesia, Nigeria, India and
`T1` (Tor). It stays off unless the traffic comes back. To use it, open it
from the rules list and **Deploy**; edit the country set in place if the
source moves, and change this file to match.

### Rule 3 — Rate limit (rate-limiting rule)

**Create rule → Rate limiting rule.** The Free plan allows one.

- Rule name: `Rate limit sign-in and feedback`
- Expression:

  ```
  http.request.uri.path eq "/account/sign-in/" or starts_with(http.request.uri.path, "/feedback/")
  ```

- **With the same characteristics**: **IP**. Requests are counted per
  visitor address.
- **When rate exceeds**: **20** requests per **10 seconds**.
- **Then take action**: **Block**, **Duration** **10 seconds**.
- **Deploy**.

A person signing in or sending feedback makes two to four requests, so only a
single source hammering the pages trips it. It is a backstop at the edge and
doesn't replace the per-view django-ratelimit limits.

### Rule 4 — Cache the map's shared feeds (cache rule)

[Why these paths and no others](../decisions/shared-map-feeds-are-edge-cached.md).
Add it only once production runs the release that ships SNOW-1789: before
that, three of the feeds mark their errors as cacheable.

**Caching → Cache Rules → Create rule.**

- Rule name: `Cache the map's shared feeds`
- **Custom filter expression → Edit expression**:

  ```
  (http.host in {"snowdesk.info" "www.snowdesk.info"}
   and http.request.method in {"GET" "HEAD"}
   and http.request.uri.path in {
     "/api/ratings/" "/api/rating-subdivisions/" "/api/problem-terrain/"
     "/api/bulletin-groupings.geojson" "/api/weather.geojson"
     "/api/regions.geojson" "/api/major-regions.geojson" "/api/sub-regions.geojson"
     "/api/resorts.geojson" "/api/resorts-by-region/" "/api/places.json"
     "/api/ski-summits.json" "/api/ski-network.geojson"})
  ```

- **Cache eligibility**: **Eligible for cache**.
- **Edge TTL**: **Use cache-control header if present, bypass cache if not**.
- **Browser TTL**: **Respect origin TTL**.
- Leave the cache key alone: the query string is part of it, and has to be.
- **Deploy**, then change the rule's state under [What is live](#what-is-live).

`tests/map/test_edge_cacheable_feeds.py` holds the same list and fails when
the two differ. Change both together, then the dashboard.

**Check it**, on production only: staging is not behind our zone. Ask for each
path twice. The first answer says `MISS`, or anything but `DYNAMIC` and
`BYPASS` if a visitor got there first (`HIT`, `EXPIRED`, `REVALIDATED`,
`UPDATING`), and the second says `HIT`:

```bash
D=$(date +%F); for q in "ratings/?d=$D&country=ch" "ratings/?country=ch" "rating-subdivisions/?d=$D&country=ch" "rating-subdivisions/?country=ch" "problem-terrain/?d=$D" "bulletin-groupings.geojson?d=$D" "weather.geojson" "regions.geojson?country=ch" "major-regions.geojson?country=ch" "sub-regions.geojson?country=ch" "resorts.geojson" "resorts-by-region/" "places.json" "ski-summits.json" "ski-network.geojson?overview=1" "ski-network.geojson?bbox=7.2,46.0,7.3,46.1"; do for n in 1 2; do curl -s -o /dev/null -D - "https://snowdesk.info/api/$q" | grep -i '^cf-cache-status' | tr -d '\r\n'; printf '  '; done; echo "$q"; done
```

These must never say `HIT`, however often they are asked. The last is an
error, which carries no `Cache-Control`:

```bash
for q in "community-reports.geojson" "mcp" "ratings/?d=2026-13-99"; do for n in 1 2; do curl -s -o /dev/null -D - "https://snowdesk.info/api/$q" | grep -i '^cf-cache-status' | tr -d '\r\n'; printf '  '; done; echo "$q"; done
```

**Purge one answer** at **Caching → Configuration → Custom Purge → URL**, with
the full URL and its query string. It is needed after a forced re-fetch of a
settled day (`fetch_bulletins --force`), whose outlines stay at the edge for
up to 7 days: run `warm_map_feeds --from <day> --commit` first, then purge
`https://snowdesk.info/api/bulletin-groupings.geojson?d=<day>`. Browsers that
already hold that answer keep it for the same 7 days.

**Purge everything** (the same page) after `round_grouping_boundaries
--commit`, or after a release that raises `GROUPINGS_FEED`'s version: both
change every settled day's outlines.

**Roll back** by turning the rule off. Every request goes to Render again at
once.

## 7. Verify

Run every check and paste the results on SNOW-1588. Use a GET with
`-D -` to see headers: `curl -I` sends HEAD, which sign-in answers with 405.

- [ ] In a normal browser: sign in by email from `/account/sign-in/` (submit
      the form, receive the email, follow the link). Submit `/feedback/`.
      Each works, with at most a brief challenge interstitial.
- [ ] The sign-in email passes SPF and DKIM (the mail client's "show
      original").
- [ ] Passkey sign-in and an `/account/access/<token>/` link work with no
      challenge.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://snowdesk.info/api/mcp`
      prints `401`, not `403` and not a challenge page.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' 'https://snowdesk.info/api/regions.geojson?country=CH'`
      prints `200`. Without `?country=` the app answers `400`, which is
      correct.
- [ ] `/robots.txt`, `/sitemap.xml`, `/llms.txt` and
      `/.well-known/oauth-protected-resource` each answer `curl` with `200`.
- [ ] The map, the service worker and an offline download work in the
      installed app.
- [ ] For both `https://snowdesk.info` and `https://www.snowdesk.info`,
      `curl -s -o /dev/null -D - <host>/account/sign-in/ | grep -iE "^HTTP|cf-mitigated"`
      shows `403` and `cf-mitigated: challenge`, and Security → Events shows
      rule 1 matching. A `200` with an `rndr-id` header means the request
      skipped our zone: check the apex is a CNAME (step 5.3).
- [ ] The rate limit blocks a source that has passed the challenge. Custom
      rules run before rate limiting, so a plain `curl` is stopped by the
      challenge and never counted. Pass the challenge in a browser, copy its
      `cf_clearance` cookie and user agent from the developer tools, then from
      the same machine run
      `for i in $(seq 25); do curl -s -o /dev/null -w '%{http_code} ' -A "$UA" -b "cf_clearance=$CLEARANCE" https://snowdesk.info/feedback/; done`.
      It shows `200` and then `429` from about the 21st request.
- [ ] A Render request log line for your own visit shows your real IP as
      `clientIP`, not a Cloudflare address. `apps.core.http.client_ip` reads
      the leftmost `X-Forwarded-For`, and the django-ratelimit keys depend on
      it. If it shows a Cloudflare IP, roll back the proxy and raise a
      ticket; don't change the code here.
- [ ] DNSSEC validates (the last check in step 4).
- [ ] gpx.snowdesk.info and staging.snowdesk.info resolve and serve, and
      signing in on snowdesk.info still signs you in on the GPX Explorer.

Results: every check above passed on 30 November 2026, and DNSSEC on
1 December. The rate-limit loop gave twenty `200`s, then `429`.

## 8. Roll back

In order, stopping as soon as the problem is gone:

1. Disable the custom rules, the rate-limiting rule and the cache rule.
2. Set `snowdesk.info`, `www` and `gpx` back to **DNS only**. Traffic goes
   straight to Render again within a minute or two. The apex CNAME can stay.
3. Only if Cloudflare DNS itself is the problem: **turn DNSSEC off in
   Cloudflare and remove the DS record at Squarespace first**, wait for the
   DS TTL, then point the nameservers back at Squarespace's and rebuild the
   zone there from the step 1 export.
