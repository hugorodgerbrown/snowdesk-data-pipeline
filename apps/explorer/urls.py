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
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.explorer import views

# No app_name: this is a ROOT URL conf, never include()d, so its names are
# reversed bare (`{% url "landing" %}`), not as `explorer:landing`.

urlpatterns: list[URLPattern | URLResolver] = [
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
    # django-csp-plus reverses ``csp:report_uri`` for every response's
    # header, so its report endpoint has to exist under this URL conf too,
    # at the path it has on the main site.
    path("csp/", include("csp.urls")),
]

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
