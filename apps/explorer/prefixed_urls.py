"""
apps/explorer/prefixed_urls.py — the GPX Explorer under a path, for staging.

Staging has no explorer host, so ``EXPLORER_AT_PATH`` (on there) serves
the explorer at ``/gpx/`` on the staging host instead. This URL conf mounts
``apps.explorer.urls``'s routes under ``EXPLORER_PATH``, and
``apps.explorer.middleware`` swaps it in for a request whose path is under
it. Because the routes are included, not re-rooted, ``{% url %}`` on
the explorer's pages reverses to ``/gpx/…`` and the main site's
``ROOT_URLCONF`` reverses as it always does. See
docs/decisions/the-explorer-is-a-host-routed-app.md.

SNOW-1564: it mounts ``page_patterns`` only, not the host-root files
(robots.txt, sitemap.xml, favicon.ico). Under ``/gpx/`` they would mean
nothing to a crawler, and the staging host's own root serves the main
site's.
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.explorer import urls as explorer_urls
from apps.explorer.middleware import EXPLORER_PATH

urlpatterns: list[URLPattern | URLResolver] = [
    path(
        f"{EXPLORER_PATH}/",
        include(explorer_urls.page_patterns),
    ),
]

handler400 = explorer_urls.handler400
handler403 = explorer_urls.handler403
handler404 = explorer_urls.handler404
handler500 = explorer_urls.handler500
