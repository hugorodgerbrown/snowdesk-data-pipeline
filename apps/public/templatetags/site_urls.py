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
default), so a caller renders no link rather than a dead one. SNOW-1572
moved the rule to ``apps.core.explorer_urls``, which this tag calls.

``{% admin_url %}`` (SNOW-1612) is a link into the Django admin: absolute on
``ADMIN_HOST`` when that is set, ``/admin/…`` on the main site otherwise
(``apps.core.admin_urls.admin_url``). ``{% url "admin:…" %}`` would fail on
the main site once the admin has its own host. ``{% admin_has_own_host %}``
tells the admin's own base template which of the two it is on.
"""

from __future__ import annotations

import logging

from django import template
from django.conf import settings
from django.urls import reverse

from apps.core.admin_host import admin_host
from apps.core.admin_urls import admin_url as core_admin_url
from apps.core.explorer_urls import explorer_url as core_explorer_url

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

    SNOW-1572: the rule is ``apps.core.explorer_urls.explorer_url``, which
    the trips app's Share track calls too.

    Returns:
        ``<scheme>://<EXPLORER_HOST>/`` when ``EXPLORER_HOST`` is set (the
        scheme is ``SITE_BASE_URL``'s), ``<SITE_BASE_URL>/gpx/`` when
        ``EXPLORER_AT_PATH`` is on, and "" when the explorer is not served.

    """
    return core_explorer_url()


@register.simple_tag
def admin_url(name: str, *args: object) -> str:
    """Return the URL of a Django admin page, wherever the admin is served.

    Args:
        name: An admin URL name (``"admin:index"``).
        *args: Positional URL arguments (an object's pk).

    Returns:
        The absolute URL on ``ADMIN_HOST`` when it is set, else the
        ``/admin/…`` path on the main site.

    """
    return core_admin_url(name, *args)


@register.simple_tag
def admin_has_own_host() -> bool:
    """Return whether the admin is served on ``ADMIN_HOST`` (SNOW-1612).

    ``templates/admin/base_site.html`` reads it to leave the service-worker
    scripts out where the admin is another origin from the site.

    Returns:
        True when ``ADMIN_HOST`` is set.

    """
    return bool(admin_host())
