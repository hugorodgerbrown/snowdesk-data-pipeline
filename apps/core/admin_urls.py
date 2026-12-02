"""
apps/core/admin_urls.py — links into the Django admin, from any host (SNOW-1612).

Where the admin is served decides the answer:

* production: the root of ``ADMIN_HOST`` (admin.snowdesk.info), so a link
  is absolute — ``https://admin.snowdesk.info/bulletins/bulletin/42/change/``
  — reversed against ``config.admin_urls``, on ``SITE_BASE_URL``'s scheme
  and port;
* development, tests and staging by default: ``/admin/`` on the main site,
  so a link is the path reversed against ``ROOT_URLCONF``, or that path on
  ``SITE_BASE_URL`` when the caller asks for an absolute one (an email).

The template tag ``{% admin_url %}`` (``apps.public.templatetags.site_urls``)
calls this, so a main-site template never reverses ``admin:`` against its own
URL conf, which has no admin once ``ADMIN_HOST`` is set.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.admin.views.decorators import (
    staff_member_required as django_staff_member_required,
)
from django.urls import reverse
from django.utils.functional import lazy

from apps.core.admin_host import ADMIN_URLCONF, admin_host

logger = logging.getLogger(__name__)


def admin_url(name: str, *args: Any, absolute: bool = False) -> str:
    """Return the URL of an admin page, wherever the admin is served.

    Args:
        name: An admin URL name (``"admin:index"``,
            ``"admin:bulletins_bulletin_change"``).
        *args: Positional arguments for the URL (the object's pk).
        absolute: With no ``ADMIN_HOST``, prefix ``SITE_BASE_URL`` (for a
            link read off the site, such as an email). With ``ADMIN_HOST``
            set the answer is always absolute.

    Returns:
        ``<scheme>://<ADMIN_HOST>[:<port>]<path>`` when ``ADMIN_HOST`` is
        set (scheme and port are ``SITE_BASE_URL``'s),
        otherwise the ``ROOT_URLCONF`` path (``/admin/…``), on
        ``SITE_BASE_URL`` when ``absolute`` is true.

    """
    base = settings.SITE_BASE_URL.rstrip("/")
    host = admin_host()
    if host:
        path = reverse(name, urlconf=ADMIN_URLCONF, args=args or None)
        parts = urlsplit(base)
        scheme = parts.scheme or "https"
        # The admin host shares the site's port: a local run at
        # http://localhost:8000 serves admin.localhost on :8000 too.
        port = f":{parts.port}" if parts.port else ""
        return f"{scheme}://{host}{port}{path}"
    path = reverse(name, urlconf=settings.ROOT_URLCONF, args=args or None)
    return f"{base}{path}" if absolute else path


def site_link(path: str) -> str:
    """Return a main-site path as the admin should link to it.

    On ``ADMIN_HOST`` a bare path would resolve against the admin's own URL
    conf, so the admin's links out to the public site (View on site, a
    route's terrain page) carry ``SITE_BASE_URL``.

    Args:
        path: A path reversed against ``ROOT_URLCONF``.

    Returns:
        ``path`` on ``SITE_BASE_URL``, or "" for an empty path (an object
        with no public page).

    """
    if not path:
        return ""
    return f"{settings.SITE_BASE_URL.rstrip('/')}{path}"


def staff_member_required(view_func: Callable[..., Any]) -> Callable[..., Any]:
    """Guard a main-site staff page, sending everyone else to the admin login.

    Django's own decorator reverses ``admin:login`` against the request's URL
    conf. Once ``ADMIN_HOST`` is set the main site's conf has no admin, so a
    signed-out visit to a staff page (``/_components/``, ``/_push-demo/``)
    would raise ``NoReverseMatch`` and answer 500. This one hands it the
    login URL from ``admin_url``, resolved per request, so the redirect goes
    to the admin host's login there and to ``/admin/login/`` everywhere else.

    Args:
        view_func: The view to guard.

    Returns:
        The view, wrapped.

    """
    return django_staff_member_required(
        view_func, login_url=lazy(admin_url, str)("admin:login")
    )
