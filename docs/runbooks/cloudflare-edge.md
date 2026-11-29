---
name: cloudflare-edge
description: Cloudflare in front of snowdesk.info — DNS from Squarespace, DNSSEC, bot challenge and rate limit on sign-in/feedback, rollback
status: current
last-reviewed: 2026-11-29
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

**Status:** not yet run. Update this line when the switch is made.

## What never gets challenged

The rules below match only `/account/sign-in/` and `/feedback/*`. Everything
else passes untouched, in particular:

- `/api/*`, which includes `/api/mcp` and `/api/ops/mcp/`: MCP clients and
  the PWA's JSON.
- `/oauth/*` and `/.well-known/*`: the MCP OAuth flow, and Render's
  certificate renewals (`/.well-known/acme-challenge/`).
- `/robots.txt`, `/sitemap.xml` and `/llms.txt`.
- The rest of `/account/`: registration, verification, password reset, the
  emailed `/account/access/<token>/` links, passkeys, push and the HTMX
  account endpoints.
- Verified crawlers (Google, Bing and the AI assistants Cloudflare lists),
  through `not cf.client.bot`.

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
2. Check the imported records line by line against the export. The scan
   misses records, so add any it skipped by hand. In particular:
   - Resend's SPF (`TXT`), DKIM (`TXT` or `CNAME` under `resend._domainkey`)
     and DMARC (`_dmarc`) records, and any `MX`. A missed one sends sign-in
     email to spam.
   - The apex and `www`, pointing at Render.
   - `gpx`, `staging` and `build`.
   - Any verification `TXT` records (Google Search Console and the like).
3. Set **every** record to **DNS only** (grey cloud) for now. Render keeps
   issuing its own certificates while nothing is proxied.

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

1. SSL/TLS → Overview: set the mode to **Full (strict)**. Do this before the
   orange cloud, or the first proxied requests loop or fail.
2. Turn **off** everything that rewrites HTML or challenges blindly. Each
   breaks the nonce-based CSP, the MCP clients or both:
   - Speed → Optimization: **Rocket Loader** off, **Auto Minify** off (if
     the plan still shows it).
   - Scrape Shield: **Email Address Obfuscation** off.
   - Security → Bots: **Bot Fight Mode** off. It can't be scoped to paths on
     the Free plan, and it would challenge MCP and API clients.
   - Web Analytics: automatic setup **off** (fivebar is the analytics).
3. DNS: set **only** the apex `snowdesk.info` and `www` to **Proxied**
   (orange cloud). `gpx`, `staging`, `build` and every mail record stay grey.
4. Reload snowdesk.info in a private window. The response carries a
   `cf-ray` header, the page renders, and the browser console shows no CSP
   violations.

## 6. Add the rules

Every rule covers every HTTP method. A challenged GET hands the browser a
`cf_clearance` cookie, which the form POST that follows carries, so a person
sees at most one challenge. `cf.client.bot` is Cloudflare's verified-bot
flag.

### Challenge (custom rule)

Security → WAF → Custom rules → Create rule.

- Name: `Challenge sign-in and feedback`
- Expression (Edit expression, paste verbatim):

  ```
  (http.request.uri.path eq "/account/sign-in/" or starts_with(http.request.uri.path, "/feedback/")) and not cf.client.bot
  ```

- Action: **Managed Challenge**.
- Deploy.

### Rate limit (rate-limiting rule)

Security → WAF → Rate limiting rules → Create rule. The Free plan allows one.

- Name: `Rate limit sign-in and feedback`
- Expression:

  ```
  http.request.uri.path eq "/account/sign-in/" or starts_with(http.request.uri.path, "/feedback/")
  ```

- Characteristics: **IP**.
- Rate: **20 requests** per **10 seconds**.
- Action: **Block**, for **10 seconds**.
- Deploy.

A person signing in or sending feedback makes two to four requests, so only a
single source hammering the pages trips it. It is a backstop at the edge and
doesn't replace the per-view django-ratelimit limits.

### Country switch (custom rule, saved disabled)

Security → WAF → Custom rules → Create rule.

- Name: `Country challenge (off unless needed)`
- Expression:

  ```
  ip.src.country in {"PK" "BD"} and not cf.client.bot and not starts_with(http.request.uri.path, "/api/") and not starts_with(http.request.uri.path, "/oauth/") and not starts_with(http.request.uri.path, "/.well-known/") and not http.request.uri.path in {"/robots.txt" "/sitemap.xml" "/llms.txt"}
  ```

- Action: **Managed Challenge**.
- **Save as draft / leave disabled.**

It is site-wide, because the challenge rule already covers sign-in and
feedback for everyone. It stays off unless the traffic comes back (Hugo,
29 November 2026). To use it, toggle it on in the custom rules list; edit the
country set in place if the source moves.

## 7. Verify

Run every check and paste the results on SNOW-1588.

- [ ] In a normal browser: sign in by email from `/account/sign-in/` (submit
      the form, receive the email, follow the link). Submit `/feedback/`.
      Each works, with at most a brief challenge interstitial.
- [ ] The sign-in email passes SPF and DKIM (the mail client's "show
      original").
- [ ] Passkey sign-in and an `/account/access/<token>/` link work with no
      challenge.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://snowdesk.info/api/mcp`
      prints `401`, not `403` and not a challenge page.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' https://snowdesk.info/api/regions.geojson`
      prints `200`.
- [ ] `/robots.txt`, `/sitemap.xml` and `/llms.txt` each answer `curl` with
      `200`.
- [ ] The map, the service worker and an offline download work in the
      installed app.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' https://snowdesk.info/account/sign-in/`
      and the same for `/feedback/` print `403` (the challenge page), and
      Security → Events shows the challenge rule matching.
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
      it. If it shows a Cloudflare IP, roll back the orange cloud and raise a
      ticket; don't change the code here.
- [ ] DNSSEC validates (the last check in step 4).
- [ ] gpx.snowdesk.info and staging.snowdesk.info resolve and serve, and
      signing in on snowdesk.info still signs you in on the GPX Explorer.

## 8. Roll back

In order, stopping as soon as the problem is gone:

1. Disable the custom rules and the rate-limiting rule.
2. Set `snowdesk.info` and `www` back to **DNS only** (grey cloud). Traffic
   goes straight to Render again within a minute or two.
3. Only if Cloudflare DNS itself is the problem: **turn DNSSEC off in
   Cloudflare and remove the DS record at Squarespace first**, wait for the
   DS TTL, then point the nameservers back at Squarespace's and rebuild the
   zone there from the step 1 export.
