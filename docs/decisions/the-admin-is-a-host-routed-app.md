---
name: the-admin-is-a-host-routed-app
description: Django admin at admin.snowdesk.info, not /admin/ — ADMIN_HOST, AdminHostMiddleware, config/admin_urls.py, admin_url, View on site
status: current
last-reviewed: 2026-12-02
---

# The admin is a host-routed app (SNOW-1612)

**Decision.** On production the Django admin is served at the root of
admin.snowdesk.info, by the same Render web service as snowdesk.info. A
request whose host is `settings.ADMIN_HOST` is given
`request.urlconf = "config.admin_urls"` by
`apps.core.admin_host.AdminHostMiddleware`. With `ADMIN_HOST` set,
`config/urls.py` does not mount `admin/`, so snowdesk.info/admin/ is a plain
404 with no redirect to the new host. `ADMIN_HOST` defaults to empty, which
keeps the admin at `/admin/` on the main site, so development, the test
suite and staging behave as they did.

It is the GPX Explorer's pattern
([`the-explorer-is-a-host-routed-app.md`](the-explorer-is-a-host-routed-app.md))
applied to the admin: one setting, one middleware, one URL conf.

**Why.**

- **The admin is off the public site.** A crawler or a curious reader
  probing snowdesk.info/admin/ finds nothing, not a login form. The public
  `robots.txt` no longer names `/admin/` once it is gone, and the admin
  host's own `robots.txt` disallows everything.
- **The admin's looser rules stay on its own origin.** The admin is exempt
  from the site's CSP (`_csp_filter_request` in `config/settings/base.py`)
  because it relies on inline scripts. On its own host, that exemption
  covers a separate origin, not a path under the public one.
- **The smallest addition.** The explorer already showed that
  `request.urlconf` set before `CommonMiddleware` is all Django needs. No
  `django-hosts`, no second service.

**Consequences.**

- **The middleware sits right after `ExplorerHostMiddleware`**, and so
  before `CommonMiddleware`, whose `APPEND_SLASH` check reads
  `request.urlconf`. It skips `settings.HEALTH_CHECK_PATHS` on every host,
  for the reason the explorer gives: Render's deploy probe sends a Host
  header we do not choose.
- **A main-site template must not use `{% url "admin:…" %}`.** With
  `ADMIN_HOST` set, the root URL conf has no `admin` namespace. Links into
  the admin go through `apps.core.admin_urls.admin_url` (or the
  `{% admin_url %}` tag in `apps/public/templatetags/site_urls.py`): an
  absolute URL on `ADMIN_HOST` when set, the `/admin/…` path otherwise. The
  nav's "Django admin", the bulletin error card's "Inspect in admin →", the
  ingest report's run links and the feedback email use it.
- **Main-site staff pages use `apps.core.admin_urls.staff_member_required`**,
  not Django's. Django's reverses `admin:login` against the main site's URL
  conf, so with `ADMIN_HOST` set a signed-out visit to `/_components/` or
  `/_push-demo/` would answer 500. Ours sends it to the admin host's login.
- **The admin's links to public pages are absolute on `SITE_BASE_URL`.** A
  bare path on the admin host would resolve against `config.admin_urls`.
  `get_absolute_url` on `Location`, `MicroRegion` and `Resort` reverses
  against `ROOT_URLCONF`; their ModelAdmins' `view_on_site` and
  `RouteAdmin.terrain_detail_link` put the path on `SITE_BASE_URL`
  (`apps.core.admin_urls.site_link`). `admin.site.site_url` ("View site")
  is `SITE_BASE_URL`, set in `CoreConfig.ready()`.
- **Anything a middleware reverses must exist in both URL confs.**
  django-csp-plus reverses `csp:report_uri` on every response, so
  `config/admin_urls.py` includes `csp.urls` at `csp/`, the path it has on
  the main site. The error handlers are the main site's, but a 403 or 404
  under `config.admin_urls` goes straight to the standalone shell
  (`apps.public.errors._negotiate`): the full-site page reverses main-site
  names this URL conf lacks, and would log a failed render every time.
- **No service worker on the admin host.** `templates/admin/base_site.html`
  loads `sw_register.js` and `i18n_strings.js` only while the admin is on
  the main site (`{% admin_has_own_host %}`). admin.snowdesk.info is
  another origin from the site's worker and serves no `/sw.js`.
- **Sign-in is the admin's own.** The admin host has the admin's login at
  `/login/`. The production session cookie is shared across `.snowdesk.info`
  ([`the-session-cookie-is-shared-across-snowdesk-info.md`](the-session-cookie-is-shared-across-snowdesk-info.md)),
  so staff signed in on snowdesk.info are signed in on the admin host too.
- **Deploying it takes no code**: DNS, the Render custom domain, the host in
  `ALLOWED_HOSTS`, then `ADMIN_HOST`. Unsetting `ADMIN_HOST` rolls it back.
  The steps are in
  [`deployment.md`](../deployment.md#admin-host-adminsnowdeskinfo).
