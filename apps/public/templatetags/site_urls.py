"""
apps/public/templatetags/site_urls.py — main-site URLs on any host (SNOW-1541).

``{% url %}`` reverses against the request's URL conf, and on the GPX
Explorer's host that is ``apps.explorer.urls``, which has none of the main
site's names. The account menu is rendered on both hosts, so its links
reverse against ``ROOT_URLCONF`` through ``{% site_url %}`` instead:

* ``{% site_url "accounts:settings" %}`` — ``/account/settings/``, the
  same path ``{% url %}`` gives on the main site.
* ``{% site_url "accounts:settings" absolute=True %}`` — the same path on
  ``SITE_BASE_URL``, for the explorer's header, which links back to
  snowdesk.info.

The explorer's views build their own two links the same way
(``apps.explorer.views._site_url``).

``{% explorer_url %}`` goes the other way: the GPX Explorer's landing page,
for the main site's footer and home page. It is ``EXPLORER_HOST`` on
production, ``/gpx/`` on ``SITE_BASE_URL`` where ``EXPLORER_AT_PATH``
serves it (staging), and "" where neither does (development and tests by
default), so a caller renders no link rather than a dead one.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from django import template
from django.conf import settings
from django.urls import reverse

logger = logging.getLogger(__name__)

register = template.Library()


@register.simple_tag
def site_url(name: str, absolute: bool = False) -> str:
    """Return a main-site URL, reversed against ``ROOT_URLCONF``.

    Args:
        name: A URL name in ``ROOT_URLCONF`` (``"public:today"``).
        absolute: Prefix ``SITE_BASE_URL`` (trailing slash stripped), for a
            link rendered on another host.

    Returns:
        The path, or the absolute URL when ``absolute`` is truthy.

    """
    path = reverse(name, urlconf=settings.ROOT_URLCONF)
    if not absolute:
        return path
    return f"{settings.SITE_BASE_URL.rstrip('/')}{path}"


@register.simple_tag
def explorer_url() -> str:
    """Return the absolute URL of the GPX Explorer's landing page, or "".

    Imports nothing from ``apps.explorer``: the path segment is the
    middleware's ``EXPLORER_PATH``, repeated here as a literal because the
    main site only needs the landing page.

    Returns:
        ``<scheme>://<EXPLORER_HOST>/`` when ``EXPLORER_HOST`` is set (the
        scheme is ``SITE_BASE_URL``'s), ``<SITE_BASE_URL>/gpx/`` when
        ``EXPLORER_AT_PATH`` is on, and "" when the explorer is not served.

    """
    host = (getattr(settings, "EXPLORER_HOST", "") or "").strip().lower()
    base = settings.SITE_BASE_URL.rstrip("/")
    if host:
        scheme = urlsplit(base).scheme or "https"
        return f"{scheme}://{host}/"
    if getattr(settings, "EXPLORER_AT_PATH", False):
        return f"{base}/gpx/"
    return ""
