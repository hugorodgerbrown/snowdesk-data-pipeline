---
name: the-session-cookie-is-shared-across-snowdesk-info
description: Shared sign-in across snowdesk.info and gpx — SESSION_COOKIE_DOMAIN .snowdesk.info, snowdesk_sessionid, staging names, window.pwaCsrf
status: current
last-reviewed: 2026-11-21
---

# The session cookie is shared across snowdesk.info (SNOW-1541)

**Decision.** In production the session and CSRF cookies are set on the
parent domain, `.snowdesk.info`, through `SESSION_COOKIE_DOMAIN` and
`CSRF_COOKIE_DOMAIN` in Render's Production env group. A reader signed in on
snowdesk.info is signed in on gpx.snowdesk.info, and the GPX Explorer's
header shows the same avatar and account menu (`includes/nav.html` in its
explorer mode). Development and tests keep Django's host-only cookies: both
settings default to empty, which is `None`.

Both cookies have Snowdesk's own names, `snowdesk_sessionid` and
`snowdesk_csrftoken` (`SESSION_COOKIE_NAME`, `CSRF_COOKIE_NAME`). Staging
sets `staging_snowdesk_sessionid` and `staging_snowdesk_csrftoken`, and a
host-only domain, in `config/settings/staging.py` rather than from its
environment.

**Why.**

- **One web service, two hosts.** The explorer is served by the same
  service and database as the main site
  ([`the-explorer-is-a-host-routed-app.md`](the-explorer-is-a-host-routed-app.md)),
  so a session row is already valid on either host. Only the cookie's
  domain kept it on one.
- **A parent-domain cookie is the smallest change.** No single-sign-on
  hop, no token handed between hosts in a URL, no second sign-in page on
  the explorer. Sign-in, sign-out and every account page stay on
  snowdesk.info; the explorer links to them.
- **The names change so the old cookies are not read.** A browser that
  signed in before this release holds a host-only `sessionid` for
  snowdesk.info. Had the name stayed, it would send that and the new
  `.snowdesk.info` one, both called `sessionid`, and Django reads whichever
  the browser lists first. Under a new name the old cookie is simply never
  read and expires. The cost: **every reader is signed out once**, on the
  release that ships this.
- **Staging is named apart.** staging.snowdesk.info is under
  `.snowdesk.info`, so production's shared cookies reach it. Under its own
  names staging never reads them as its own session or CSRF token, and with
  a host-only domain its own cookies never reach production. Both are set in
  code so a value copied into staging's env group cannot undo it. So a
  staging explorer host would not share staging's sign-in: its header
  always shows "Sign in". Production is the only place to see the shared
  sign-in.

**The trust boundary this draws.** Every host under snowdesk.info receives
the session cookie, and any of them could read it from a request or
overwrite it with a `Set-Cookie` of its own. Today the hosts that serve
pages there are ours: the web service (snowdesk.info, www, gpx) and staging.
The tiles are on another domain, `tiles.snowdesk-data.info`, so they never
see the cookie. A new
subdomain pointed at a third party would be inside the boundary; it needs
the same thought as handing that party a signed-in reader's session.
`SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` stay on and the session
cookie stays `HttpOnly`, so no script on any of those hosts reads it.

**Consequences.**

- **Scripts read the CSRF cookie by the name the page gives.** The name
  differs from Django's and between environments, so it cannot be
  hard-coded. The `csrf_cookie_name` context processor puts it in both
  shells as `<meta name="csrf-cookie-name">`, and `static/js/csrf_cookie.js`
  (`window.pwaCsrf.token()`) is the one reader. It is the first script in
  `public/base.html` and `explorer/base.html`, and falls back to
  `csrftoken` with no tag.
- **The explorer's account menu links back to snowdesk.info.** The
  explorer's URL conf has none of the main site's names, so
  `includes/_account_menu_items.html` reverses them against `ROOT_URLCONF`
  through `{% site_url %}` (`apps/public/templatetags/site_urls.py`),
  absolute on `SITE_BASE_URL` in explorer mode. Install the app is left out
  there, and Sign in carries no `?next=`, which only takes a path on the
  same host.
- **Sign out posts across hosts.** The explorer's Sign out form posts to
  snowdesk.info with the explorer's `Origin`, so production's
  `CSRF_TRUSTED_ORIGINS` lists `https://gpx.snowdesk.info`. The token in
  that form is from the shared CSRF cookie, which is why its domain is
  shared too. Logging out ends the session row, so the reader is signed out
  on both hosts. The CSP's `form-action` names `SITE_BASE_URL`'s origin
  beside `'self'` (`csp_defaults(site_origin=…)`), because on the explorer
  `'self'` is gpx.snowdesk.info and an enforcing browser would block the
  post.
- **Deploying it** is the Production env group:
  `SESSION_COOKIE_DOMAIN=.snowdesk.info`, `CSRF_COOKIE_DOMAIN=.snowdesk.info`
  and `https://gpx.snowdesk.info` in `CSRF_TRUSTED_ORIGINS`
  ([`docs/deployment.md`](../deployment.md)).
