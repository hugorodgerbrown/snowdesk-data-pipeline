"""
apps/core/admin_host.py — route the admin's host to its URL conf (SNOW-1612).

admin.snowdesk.info is served by the same web service as snowdesk.info. A
request whose host is ``settings.ADMIN_HOST`` gets
``request.urlconf = "config.admin_urls"``, so it resolves against the
admin at the root and never reaches the main site's routes. Every other host
is left alone, and an empty ``ADMIN_HOST`` — the default, in development and
test — makes this a no-op: the admin stays at ``/admin/`` on the main site.

The health-check paths (``settings.HEALTH_CHECK_PATHS``) are never swapped,
whatever the host, for the reason ``apps.explorer.middleware`` gives: Render's
deploy probe sends a Host header we do not choose.

It sits right after ``ExplorerHostMiddleware`` and so before
``CommonMiddleware``, whose ``APPEND_SLASH`` check reads ``request.urlconf``.
See docs/decisions/the-admin-is-a-host-routed-app.md.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.http.request import split_domain_port

logger = logging.getLogger(__name__)

ADMIN_URLCONF = "config.admin_urls"


def admin_host() -> str:
    """Return the configured admin host, lowercased, or "" when it is off.

    Returns:
        ``settings.ADMIN_HOST`` stripped and lowercased.

    """
    return (getattr(settings, "ADMIN_HOST", "") or "").strip().lower()


def is_admin_host(request: HttpRequest) -> bool:
    """Return whether ``request`` was made to the admin's host.

    Compares hostnames without the port, case-insensitively. ``get_host``
    validates the host against ``ALLOWED_HOSTS`` and raises
    ``DisallowedHost`` for one that is not, which Django answers with its
    400 as it would without this middleware.

    Args:
        request: The incoming request.

    Returns:
        True when ``ADMIN_HOST`` is set and is the request's host.

    """
    host = admin_host()
    if not host:
        return False
    domain, _port = split_domain_port(request.get_host())
    return domain == host


class AdminHostMiddleware:
    """Serve the Django admin at the root of ``ADMIN_HOST``."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Keep the next handler in the chain.

        Args:
            get_response: The next middleware, or the view.

        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Swap the URL conf for an admin-host request, then carry on.

        A health-check path keeps the root URL conf on every host, so the
        infrastructure probe always reaches ``/livez`` and ``/healthz``.

        Args:
            request: The incoming request.

        Returns:
            The response from the rest of the chain.

        """
        if request.path in settings.HEALTH_CHECK_PATHS:
            return self.get_response(request)
        if is_admin_host(request):
            request.urlconf = ADMIN_URLCONF
        return self.get_response(request)
