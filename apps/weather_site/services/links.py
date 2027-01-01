"""
apps/weather_site/services/links.py — the weather page's absolute URL (SNOW-1794).

One rule for where the page lives, shared by the page's own ``og:url``
(``apps.weather_site.views._canonical_url``) and the public MCP server's
``get_alps_week``, which links to it:

* at ``/weather/`` (``WEATHER_SITE_AT_PATH``, production and staging), or
  with no ``WEATHER_HOST`` set, it is ``SITE_BASE_URL`` + the path;
* otherwise it is the weather host's root, ``<scheme>://WEATHER_HOST/``.

The path is reversed against the weather page's own URL confs, never the
caller's: the main site's URL conf does not name ``weather_page``, so the
MCP endpoint could not reverse it there.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.urls import reverse

from apps.weather_site.middleware import WEATHER_PREFIXED_URLCONF, WEATHER_URLCONF

logger = logging.getLogger(__name__)


def weather_page_url(scheme: str) -> str:
    """Return the weather page's absolute URL.

    Args:
        scheme: The scheme to use on the weather host (``"https"``); unused
            at ``/weather/``, where ``SITE_BASE_URL`` carries its own.

    Returns:
        The URL, with no query string.

    """
    if settings.WEATHER_SITE_AT_PATH or not settings.WEATHER_HOST:
        path = reverse("weather_page", urlconf=WEATHER_PREFIXED_URLCONF)
        return f"{settings.SITE_BASE_URL}{path}"
    path = reverse("weather_page", urlconf=WEATHER_URLCONF)
    return f"{scheme}://{settings.WEATHER_HOST}{path}"
