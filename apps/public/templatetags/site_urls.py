"""
apps/public/templatetags/site_urls.py — main-site URLs that resolve on any host (SNOW-1541).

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
"""

from __future__ import annotations

import logging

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
