"""
apps/explorer/urls.py — the GPX Explorer's whole URL conf (SNOW-1540).

Not included from ``config/urls.py``: it is the ROOT URL conf of a request
to ``EXPLORER_HOST``, swapped in by ``apps.explorer.middleware``. So the
main site's URL names do not exist here, and a template rendered on the
explorer must not resolve one — ``includes/nav.html`` has an explorer mode
for exactly that.

The error handlers are the main site's. Their full-site 403 and 404 pages
render the main nav, which does not reverse here, and they fall back to
the context-free standalone page when a render fails (apps/public/errors.py),
which is what the explorer then shows.
"""

from django.urls import URLPattern

app_name = "explorer"

urlpatterns: list[URLPattern] = []

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
