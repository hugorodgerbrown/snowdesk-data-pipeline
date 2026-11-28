"""
apps/explorer/urls.py — the GPX Explorer's whole URL conf (SNOW-1540).

Not included from ``config/urls.py``: it is the ROOT URL conf of a request
to ``EXPLORER_HOST``, swapped in by ``apps.explorer.middleware``. So the
main site's URL names do not exist here, and a template rendered on the
explorer must not resolve one — ``includes/nav.html`` has an explorer mode
for exactly that. The one main-site route repeated here is django-csp-plus's
report endpoint, which its header middleware reverses on every response.

The error handlers are the main site's. Their full-site 403 and 404 pages
render the main nav, which does not reverse here, and they fall back to
the context-free standalone page when a render fails (apps/public/errors.py),
which is what the explorer then shows.

SNOW-1564: the routes come in two lists. ``page_patterns`` are the
explorer's pages and posts, which staging also mounts under ``/gpx/``
(``apps.explorer.prefixed_urls``). ``host_root_patterns`` are the files a
crawler or browser asks a host's root for (robots.txt, sitemap.xml,
favicon.ico): they mean something only at the root of the explorer's own
host, so ``/gpx/robots.txt`` stays a 404 and the staging root keeps the
main site's.
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.explorer import views
from apps.public.views import serve_favicon

# No app_name: this is a ROOT URL conf, never include()d, so its names are
# reversed bare (`{% url "landing" %}`), not as `explorer:landing`.

page_patterns: list[URLPattern | URLResolver] = [
    path("", views.landing, name="landing"),
    path("partials/upload/", views.upload, name="upload"),
    # SNOW-1555: the example day, downloaded for the visitor to drop.
    path("example/verbier-ski-day.gpx", views.example_download, name="example"),
    path("go/map/", views.go_to_snowdesk, name="go_to_snowdesk"),
    # SNOW-1542: the result's "Open this route in Snowdesk", a plain form
    # POST (not a fragment), so not under partials/.
    path("open-in-snowdesk/", views.open_in_snowdesk, name="open_in_snowdesk"),
    # SNOW-1560: the result's "Download trimmed GPX", a plain form POST too.
    path("download/", views.download_trimmed, name="download_trimmed"),
    # SNOW-1572: a trip's track, shared from Snowdesk: the page, its GPX
    # and Save to Snowdesk (a plain form POST, so not under partials/).
    path("t/<str:token>/", views.track_share, name="track_share"),
    path("t/<str:token>/track.gpx", views.track_share_gpx, name="track_share_gpx"),
    path("t/<str:token>/save/", views.track_share_save, name="track_share_save"),
    # django-csp-plus reverses ``csp:report_uri`` for every response's
    # header, so its report endpoint has to exist under this URL conf too,
    # at the path it has on the main site.
    path("csp/", include("csp.urls")),
]

# SNOW-1564: only at the root of the explorer's own host, never under /gpx/.
host_root_patterns: list[URLPattern | URLResolver] = [
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
    # The main site's view: a 302 to the environment's SVG favicon, which
    # the explorer's pages already name in their <head>.
    path("favicon.ico", serve_favicon, name="favicon_ico"),
]

urlpatterns: list[URLPattern | URLResolver] = [*page_patterns, *host_root_patterns]

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
