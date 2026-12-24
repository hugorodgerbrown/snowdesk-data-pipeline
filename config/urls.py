"""
config/urls.py — Root URL configuration.

Mounts the Django admin (under /admin/ only while ``ADMIN_HOST`` is empty;
SNOW-1612 serves it on its own host, from ``config/admin_urls.py``), the
accounts flow under /account/ (with a permanent
redirect from the legacy /subscribe/ prefix), the JSON API under /api/, the
django-csp-plus report endpoint under /csp/, and the public-facing bulletin
site at the root.

``/livez`` and ``/healthz`` (SNOW-565) are the infrastructure health checks,
registered ahead of everything else so ``APPEND_SLASH`` cannot hand a probe
to the ``<region_id:region_id>/`` catch-all. ``/livez`` is the path wired to
Render's ``healthCheckPath``; see ``apps/core/views.py`` for why the two are
separate.

The ``/sw.js``, ``/manifest.webmanifest``, ``/robots.txt``, ``/llms.txt``,
``/favicon.ico``, ``/.well-known/oauth-*`` and ``/oauth/`` routes are
registered before ``apps.public.urls`` so the generic ``<region_id:region_id>/``
pattern in apps.public.urls does not swallow them.

When ``settings.DEBUG`` is true, the development-only mirrors are mounted:

- ``/dev/slf-mirror/`` — SLF CAAML bulletin-list mirror (``apps.bulletins.dev_urls``,
  namespace ``dev``), so ``fetch_bulletins --source local-mirror`` can replay
  the on-disk archive end-to-end.
- ``/dev/albina-mirror/`` — ALBINA bulletin mirror
  (``apps.bulletins.dev_urls_albina``, namespace ``dev_albina``), so
  ``fetch_bulletins --source albina --local-mirror`` can replay
  ``apps/bulletins/local_mirrors/albina_archive.ndjson``.

- ``/dev/terrain-class/v1/<z>/<x>/<y>.png`` — synthetic terrain-class tiles
  around Verbier (``apps.map.dev_terrain_class``, SNOW-978), so the map's
  terrain filter can run against contract-exact tiles with
  ``TERRAIN_CLASS_TILE_URL`` pointed at the dev server.

The two mirror URL modules are kept separate so Django's namespace-uniqueness
check (``urls.W005``) is satisfied. Production never imports any mirror module.

``handler400`` / ``handler403`` / ``handler404`` / ``handler500`` point at
``apps.public.errors`` (SNOW-1151), which negotiates JSON, plain text or
HTML per request; see ``docs/error-pages.md``.
"""

from django.conf import settings
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path, re_path
from django.views.generic import RedirectView

from apps.core.views import healthz, livez
from apps.oauth.views import authorize as oauth_authorize
from apps.public.views import (
    serve_favicon,
    serve_llms_full_txt,
    serve_llms_txt,
    serve_manifest,
    serve_robots,
    serve_sitemap,
    serve_sitemap_index,
    serve_sw,
    serve_sw_kill,
)

urlpatterns: list[URLPattern | URLResolver] = [
    # Health checks (SNOW-565). Registered first, ahead of every other
    # pattern: ``APPEND_SLASH`` would otherwise redirect a probe of
    # ``/healthz`` to ``/healthz/`` and hand it to the generic
    # ``<region_id:region_id>/`` catch-all in apps.public.urls.
    path("livez", livez, name="livez"),
    path("healthz", healthz, name="healthz"),
]

# SNOW-1612: with ADMIN_HOST set, the admin is served only at the root of
# that host (config/admin_urls.py, swapped in by
# apps.core.admin_host.AdminHostMiddleware), and /admin/ here is a plain 404
# with no redirect to it. Empty — development, tests, staging — keeps it here.
if not settings.ADMIN_HOST:
    urlpatterns.append(path("admin/", admin.site.urls))

urlpatterns += [
    path("account/", include("apps.accounts.urls")),
    # SNOW-430: the accounts app moved from /subscribe/ to /account/. Redirect
    # the legacy prefix permanently so in-flight account-access email links
    # keep working. The account-access token route was also renamed
    # (account/<token>/ -> access/<token>/), so it needs its own mapping ahead
    # of the generic catch-all. SNOW-875 deleted the unsubscribe routes, so a
    # legacy /subscribe/unsubscribe/<token>/ link still 301s here and then
    # 404s — correct, since there is nothing left to unsubscribe from.
    re_path(
        r"^subscribe/account/(?P<token>[^/]+)/?$",
        RedirectView.as_view(url="/account/access/%(token)s/", permanent=True),
    ),
    re_path(
        r"^subscribe/(?P<rest>.*)$",
        RedirectView.as_view(
            url="/account/%(rest)s", permanent=True, query_string=True
        ),
    ),
    # /api/telemetry must be listed BEFORE the public api_urls include so
    # Django resolves it against the analytics namespace rather than
    # falling through to apps.public.api_urls (which does not define it).
    # SNOW-381: first-party telemetry receiver (spec §16).
    path("api/telemetry", include("apps.analytics.urls")),
    # SNOW-1631: the social briefing's staff page and render-job API, ahead
    # of api/ so its routes are matched before the public API's.
    path("", include("apps.social.urls")),
    path("api/", include("apps.public.api_urls")),
    path("csp/", include("csp.urls")),
    # Dismissal endpoint for the admin-managed site banners
    # (django-persistent-messages). One DELETE route, login_required by the
    # package: an anonymous reader's dismissal is client-side only. The
    # banners themselves need no route — a context processor puts them on
    # every page (see apps/public/banners.py).
    path("messages/", include("persistent_messages.urls")),
    path("sw.js", serve_sw, name="service_worker"),
    # Kill-switch SW (SNOW-373, spec §6.3 Mechanism B). Always present so
    # ops can point ``SW_URL=/sw-kill.js`` in Render env when the real SW
    # needs evicting cohort-wide without a code deploy.
    path("sw-kill.js", serve_sw_kill, name="service_worker_kill"),
    path("manifest.webmanifest", serve_manifest, name="web_manifest"),
    path("robots.txt", serve_robots, name="robots"),
    path("llms.txt", serve_llms_txt, name="llms_txt"),
    path("llms-full.txt", serve_llms_full_txt, name="llms_full_txt"),
    path("favicon.ico", serve_favicon, name="favicon_ico"),
    path("favicon.ico/", serve_favicon, name="favicon_ico_slash"),
    # SNOW-1193: OAuth 2.1 for the MCP endpoints is mcp-auth on
    # django-oauth-toolkit — the discovery documents at /.well-known/ and
    # authorize/token/register/revoke under /oauth/. Snowdesk's consent gate
    # (verify your email first) is registered at mcp-auth's authorize path
    # FIRST, so it answers that path and hands on to mcp-auth's own view.
    path("oauth/authorize/", oauth_authorize, name="oauth_authorize"),
    path("", include("mcp_auth.urls")),
    path("oauth/", include("apps.oauth.urls")),
]

# Dev-only routes must register BEFORE ``apps.public.urls`` because that
# include's generic ``<region_id:region_id>/`` pattern would otherwise swallow
# the prefix. Production never imports these modules.
if settings.DEBUG:
    # Imported here, not at the top, so a production process never loads it.
    from apps.map.dev_terrain_class import terrain_class_tile

    urlpatterns.extend(
        [
            path("dev/slf-mirror/", include("apps.bulletins.dev_urls")),
            path("dev/albina-mirror/", include("apps.bulletins.dev_urls_albina")),
            path(
                "dev/terrain-class/v1/<int:z>/<int:x>/<int:y>.png",
                terrain_class_tile,
                name="dev_terrain_class_tile",
            ),
        ]
    )

# SNOW-1178: an index and one file per content type, each cached for its
# own lifetime (``apps.public.sitemaps.SITEMAP_FILES``).
urlpatterns += [
    path("sitemap.xml", serve_sitemap_index, name="sitemap"),
    path("sitemap-<slug:name>.xml", serve_sitemap, name="sitemap_file"),
]
# observations/ partials must be registered BEFORE ``apps.public.urls`` because
# the generic ``<region_id:region_id>/`` catch-all in apps.public.urls would otherwise
# swallow ``partials/report/…`` and resolve "partials" as a region_id.
urlpatterns.append(path("", include("apps.observations.urls")))
# favourites/ must likewise be registered BEFORE ``apps.public.urls`` — the
# generic ``<region_id:region_id>/`` catch-all would otherwise swallow the
# "favourites" prefix and resolve it as a region_id.
urlpatterns.append(path("favourites/", include("apps.favourites.urls")))
# routes/ (SNOW-685) — same ordering constraint as favourites/ above: the
# public catch-all would otherwise resolve "routes" as a region_id.
urlpatterns.append(path("routes/", include("apps.routes.urls")))
# trips/ (SNOW-819) — same ordering constraint as routes/ above: the public
# catch-all would otherwise resolve "trips" as a region_id.
urlpatterns.append(path("trips/", include("apps.trips.urls")))
# l/ (SNOW-1733) — a line's one permanent link, for trips and routes alike.
# Same ordering constraint: the public catch-all would otherwise take "l".
urlpatterns.append(path("l/", include("apps.trips.line_link_urls")))
# downloads/ (SNOW-749) — same ordering constraint as favourites/ and
# routes/ above: the public catch-all would otherwise resolve "downloads"
# as a region_id.
urlpatterns.append(path("downloads/", include("apps.downloads.urls")))
# feedback/ (SNOW-1503) — same ordering constraint: the public catch-all
# would otherwise resolve "feedback" as a region_id.
urlpatterns.append(path("feedback/", include("apps.feedback.urls")))
# suunto/ (SNOW-1535) — same ordering constraint: the public catch-all would
# otherwise resolve "suunto" as a region_id.
urlpatterns.append(path("suunto/", include("apps.suunto.urls")))
urlpatterns.append(path("", include("apps.public.urls")))

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
