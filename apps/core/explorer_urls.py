"""
apps/core/explorer_urls.py — absolute URLs on the GPX Explorer, from any host.

Promoted from ``apps/public/templatetags/site_urls.py`` by SNOW-1572, when
a second caller needed it: the main site's ``{% explorer_url %}`` tag (the
footer's and the home page's link to the Explorer) and the trips app's
Share track, which answers the absolute address of a shared trip's track
on the Explorer (``apps.trips.views.trip_track_share_create``).

Where the Explorer is served decides the base:

* production: ``EXPLORER_HOST`` (gpx.snowdesk.info), on ``SITE_BASE_URL``'s
  scheme;
* staging: ``/gpx/`` on ``SITE_BASE_URL``, where ``EXPLORER_AT_PATH`` mounts
  it (``apps.explorer.prefixed_urls``);
* development and tests by default: neither, so the answer is "" and a
  caller renders no link rather than a dead one.

Imports nothing from ``apps.explorer``: the path segment is the
middleware's ``EXPLORER_PATH``, repeated here as a literal, and a caller
that wants one of the Explorer's pages reverses it against
``EXPLORER_URLCONF`` itself and passes the path in.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from django.conf import settings

logger = logging.getLogger(__name__)

# The Explorer's own URL conf, for reversing one of its pages from the main
# site. A string, so importing this module imports nothing of the Explorer.
EXPLORER_URLCONF = "apps.explorer.urls"


def explorer_url(path: str = "/") -> str:
    """Return the absolute URL of a path on the GPX Explorer, or "".

    Args:
        path: A path reversed against ``EXPLORER_URLCONF`` (``"/t/abc/"``),
            or "/" for the landing page.

    Returns:
        ``<scheme>://<EXPLORER_HOST><path>`` when ``EXPLORER_HOST`` is set
        (the scheme is ``SITE_BASE_URL``'s), ``<SITE_BASE_URL>/gpx<path>``
        when ``EXPLORER_AT_PATH`` is on, and "" when the Explorer is not
        served.

    """
    suffix = "/" + path.lstrip("/")
    host = (getattr(settings, "EXPLORER_HOST", "") or "").strip().lower()
    base = settings.SITE_BASE_URL.rstrip("/")
    if host:
        scheme = urlsplit(base).scheme or "https"
        return f"{scheme}://{host}{suffix}"
    if getattr(settings, "EXPLORER_AT_PATH", False):
        return f"{base}/gpx{suffix}"
    return ""


def explorer_is_served() -> bool:
    """Return whether the GPX Explorer is served anywhere on this deployment.

    Returns:
        True when ``EXPLORER_HOST`` is set or ``EXPLORER_AT_PATH`` is on.

    """
    return bool(explorer_url())
