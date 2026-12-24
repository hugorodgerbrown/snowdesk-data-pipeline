---
name: the-explorer-is-a-host-routed-app
description: GPX Explorer (gpx.snowdesk.info) is apps/explorer on the same web service, routed by host — EXPLORER_HOST, request.urlconf, owns no table
status: current
last-reviewed: 2026-12-24
---

# The GPX Explorer is a host-routed app (SNOW-1540)

**Decision.** gpx.snowdesk.info is `apps/explorer`, an app with no models,
served by the same Render web service as snowdesk.info. A request whose
host is `settings.EXPLORER_HOST` is given
`request.urlconf = "apps.explorer.urls"` by
`apps.explorer.middleware.ExplorerHostMiddleware`; every other host
resolves against `ROOT_URLCONF` as before. `EXPLORER_HOST` defaults to
empty, which turns the routing off, so development and the test suite
behave as they did unless a test sets it.

The middleware sits immediately before `CommonMiddleware`, the first
middleware whose work depends on the URL conf (its `APPEND_SLASH` check
reads `request.urlconf`).

**Why.**

- **The smallest addition.** There was no host routing in the project: no
  `django-hosts`, no `request.urlconf` anywhere. One middleware and one
  setting do the whole job, and Django's own handler honours
  `request.urlconf` from resolution through `reverse()`.
- **One service, one deploy.** The explorer reuses the GPX parser
  (`apps.routes.services.gpx.parse_gpx`), the terrain walk
  (`build_slope_samples`), the track builder (`track.render`) and the map
  modules unchanged. A second service would deploy and scale a copy of the
  same code for one page.
- **The main site's routes are unreachable from it.** A separate URL conf,
  not a prefix under the main one, means `/map/` or `/accounts/` on
  gpx.snowdesk.info is a 404, not Snowdesk under another name.

**Consequences.**

- **A template rendered on the explorer must not reverse a main-site URL
  name.** They do not exist in `apps.explorer.urls`. `includes/nav.html`
  has an `explorer=True` mode that leaves out the sync badge, the network
  menu and the admin menu. The two links back to snowdesk.info — the map
  and the privacy policy — are reversed in the view against `ROOT_URLCONF`
  and joined to `SITE_BASE_URL`. SNOW-1541 brought the account menu back,
  its links reversed the same way through `{% site_url %}`, once the
  session cookie was shared
  ([`the-session-cookie-is-shared-across-snowdesk-info.md`](the-session-cookie-is-shared-across-snowdesk-info.md)).
- **Anything a middleware reverses must exist in both URL confs.**
  django-csp-plus reverses `csp:report_uri` on every response, so
  `apps.explorer.urls` includes `csp.urls` at the same path. The error
  handlers are the main site's (`apps.public.errors`); their full-site
  pages render the main nav, fail to reverse it, and fall back to the
  context-free standalone page, which is what the explorer shows.
- **The explorer has its own shell**, `templates/explorer/base.html`, not
  `public/base.html`: no service worker, no telemetry chain, no install
  prompt, no tab bar. It keeps the theme, the stylesheet and the header at
  the same height.
- **It owns no table** (SNOW-1572 amends "no models"). A trip's shared
  track, `/t/<token>/`, reads a `TrackShare` and its `Trip` from
  `apps.trips.models`, which the trips app owns and migrates
  ([`a-track-share-is-its-own-revocable-row.md`](a-track-share-is-its-own-revocable-row.md)).
- **Nothing is stored.** An upload is analysed in memory
  (`apps.explorer.services.analyse`) and dropped, the rule of
  [`gpx-uploads-are-parsed-not-stored.md`](gpx-uploads-are-parsed-not-stored.md)
  taken one step further: not even a `Route` row. SNOW-1542's "Open this
  route in Snowdesk" is the one exception, and only when it is pressed: the
  parsed track waits in the shared session for a Save on Snowdesk's map
  ([a-pending-upload-lives-in-the-session.md](a-pending-upload-lives-in-the-session.md)).
- **Everything becomes GPX at the door.** A FIT, KML or KMZ file, or a
  zip with one track file in it, is turned into a GPX document as it is read
  (`apps.explorer.services.source.read_source`), so the analysis, the trim,
  the hand-off and the download each know one format. A new format is a
  converter there and nothing else.
- **Its numbers are its own.** fivebar counts the explorer on a site of its
  own, `EXPLORER_FIVEBAR_DOMAIN`: the head tag and the three server-side
  goals (`explorer.uploaded`, `explorer.cta_clicked` and, since SNOW-1545,
  `explorer.example_opened`, through
  `apps.analytics.fivebar.send(..., domain=…)`). There is no browser
  telemetry on the explorer.
- **Its map is drawn in 3D as /map/'s is** (SNOW-1543), from /map/'s own
  switch and compass partials and the shared 3D cores, through
  `explorer_3d.js` rather than `map_view_3d.js`, which needs /map/'s page.
  See [`a-3d-map-is-maplibre-terrain.md`](a-3d-map-is-maplibre-terrain.md).
- **The example day is a file in the repository** (SNOW-1545), handed to
  the visitor to upload (SNOW-1555). "No file? Download a day in Verbier"
  links to `example/verbier-ski-day.gpx`, which serves
  `apps/routes/fixtures/recordings/verbier-lift-served-day.gpx`
  (`apps.explorer.views.EXAMPLE_GPX`) as an attachment. The visitor drops
  it back on the page, so the sample teaches the upload instead of
  skipping it, and from there it is an upload like any other. It is the
  canonical lift-served day the lift and stop detection are calibrated
  on, so it always shows four lifts and nine stops. SNOW-1545's
  `partials/example/` fragment and `open_in_snowdesk`'s `?example=1` are
  gone.
- **A trip's page reuses its review** (SNOW-1571). A trip whose line has
  times shows the explorer's day header, legs, profile and timeline on
  snowdesk.info, read-only. Nothing crosses hosts: `apps.trips` calls
  `apps.explorer.services.analyse.analyse_recording` on the stored
  recording and render (`apps.trips.services.review.trip_review`), with no
  parse and no terrain walk, and `trips/trip.html` includes
  `explorer/partials/_review.html`, which reverses no URL name. The
  scripts both hosts share are `includes/_map_core_scripts.html`, loaded
  once per page, then each page's own partials.
- **Deploying it** takes no code: DNS and the Render custom domain
  (`render.yaml`), `gpx.snowdesk.info` in `ALLOWED_HOSTS` and
  `CSRF_TRUSTED_ORIGINS`, `EXPLORER_HOST` and `EXPLORER_FIVEBAR_DOMAIN`, the
  tile Worker's CORS allowlist, a new fivebar site, and a CSP check.
- **The health checks are never rerouted.** `ExplorerHostMiddleware`
  leaves `settings.HEALTH_CHECK_PATHS` (`/livez`, `/healthz`) on the root
  URL conf whatever the host. Render's deploy probe sends a Host header we
  do not choose. On 22 November 2026 that host matched `EXPLORER_HOST`, the
  probe got the explorer's 404, and release 78's production deploy never
  went live (release 77 kept serving).
- **Staging serves it at `/gpx/`.** Staging has no explorer host, so
  `config/settings/staging.py` turns on `EXPLORER_AT_PATH`: on any host, a
  request for `/gpx` or under `/gpx/` gets `apps.explorer.prefixed_urls`,
  the same routes included under `gpx/`. Included rather than re-rooted, so
  `{% url %}` on the explorer's pages reverses to `/gpx/…` and the links back
  to the main site, reversed against `ROOT_URLCONF`, carry no prefix.
  Production leaves it off and uses the host alone.
