---
name: bot-control-lives-at-the-edge
description: Bot challenges, rate limits and country rules live in our Cloudflare zone, not Django — no geo-block or per-IP throttle middleware
status: current
last-reviewed: 2026-11-29
---

# Bot control lives at the edge

**Decision.** Challenging bots, rate-limiting abusive sources and acting on a
visitor's country happen in our own Cloudflare zone in front of
snowdesk.info ([runbook](../runbooks/cloudflare-edge.md)). Django gets no
country blocking and no site-wide per-IP throttle middleware. The per-view
django-ratelimit limits on form posts stay as they are.

**Why.**

- On 29 November 2026 a headless scraper sent about 13,000 requests through
  a residential proxy pool: one request per IP, from 99 countries, with
  Pakistan and Bangladesh only about a fifth of it. A per-IP limit in the app
  never sees the same IP twice, and a country block would have missed most
  of it while catching real people.
- A challenge needs a browser to run JavaScript and prove it isn't
  automated. Cloudflare does that before the request costs anything; Django
  could only do it by building its own CAPTCHA.
- Cloudflare knows which crawlers are verified (`cf.client.bot`), so Google,
  Bing and the AI assistants are excluded by one clause rather than a
  hand-kept user-agent list that anyone can spoof.
- Render already fronts the app with its own Cloudflare edge, but it can't be
  configured. Putting snowdesk.info's DNS in our own account (where the tiles
  domain already lives) is the only way to get rules in front of it.
- The scraper's harm was small (CPU peaked at 2.6% of a core), and the link
  loop that multiplied it was fixed in the app by SNOW-1587; the chains
  crawlers had already collected now answer a 301 to the unwrapped URL
  (`apps.core.http.nested_origin_url`, December 2026). What remains is
  a policy question about who reaches the site, which belongs in front of
  the app.

**Consequences.**

- A rule change is a dashboard change, not a deploy. The runbook holds every
  expression verbatim, and is the record of what is live.
- The rules match only `/account/sign-in/` and `/feedback/*`. A new page
  that attracts bots gets a path added to the rule, not middleware.
- Nothing under `/api/`, `/oauth/` or `/.well-known/`, and none of
  robots.txt, the sitemap or llms.txt, is ever challenged: MCP clients,
  OAuth and certificate renewals can't pass a browser challenge.
- Features that rewrite HTML (Rocket Loader, minification, email
  obfuscation) stay off, because they break the nonce-based CSP. Bot Fight
  Mode stays off, because on the Free plan it can't be scoped to paths.
- `apps.core.http.client_ip` keeps reading the leftmost `X-Forwarded-For`.
  Cloudflare keeps the visitor's IP leftmost, which the runbook checks
  against a Render log line after the switch.
- Bot traffic that isn't challenged still reaches fivebar and the logs. That
  is accepted: the edge is for stopping load and abuse, not for clean
  analytics.
