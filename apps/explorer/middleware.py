"""
apps/explorer/middleware.py — route the explorer's host to its URL conf (SNOW-1540).

gpx.snowdesk.info is served by the same web service as snowdesk.info. A
request whose host is ``settings.EXPLORER_HOST`` gets
``request.urlconf = "apps.explorer.urls"``, so it resolves against the
explorer's few routes and never reaches the main site's. Every other host
is left alone, and an empty ``EXPLORER_HOST`` — the default, in development
and test — makes this a no-op.

The health-check paths (``settings.HEALTH_CHECK_PATHS``) are never swapped,
whatever the host. Render's deploy probe calls ``/livez`` with a Host header
we do not choose; when that host was the explorer's, the probe resolved
against the explorer's routes, got a 404, and release 78's production deploy
never went live.

``EXPLORER_AT_PATH`` is the path form, for staging, which has no explorer
host: on any host, a request for ``/gpx`` or under ``/gpx/`` gets
``apps.explorer.prefixed_urls``, the same routes mounted under that path.
Off, the default here and in production, it routes nothing.

It sits before ``CommonMiddleware`` in ``MIDDLEWARE``: that is the first
middleware that does URL-dependent work (the ``APPEND_SLASH`` check reads
``request.urlconf``), so the swap has to have happened by then. See
docs/decisions/the-explorer-is-a-host-routed-app.md.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.http.request import split_domain_port

logger = logging.getLogger(__name__)

EXPLORER_URLCONF = "apps.explorer.urls"
EXPLORER_PREFIXED_URLCONF = "apps.explorer.prefixed_urls"

# The segment the explorer is mounted under when EXPLORER_AT_PATH is on.
EXPLORER_PATH = "gpx"


def is_explorer_host(request: HttpRequest) -> bool:
    """Return whether ``request`` was made to the explorer's host.

    Compares hostnames without the port, case-insensitively. ``get_host``
    validates the host against ``ALLOWED_HOSTS`` and raises
    ``DisallowedHost`` for one that is not, which Django answers with its
    400 as it would without this middleware.

    Args:
        request: The incoming request.

    Returns:
        True when ``EXPLORER_HOST`` is set and is the request's host.

    """
    explorer_host = (getattr(settings, "EXPLORER_HOST", "") or "").strip().lower()
    if not explorer_host:
        return False
    domain, _port = split_domain_port(request.get_host())
    return domain == explorer_host


def is_explorer_path(request: HttpRequest) -> bool:
    """Return whether ``request`` is for the explorer's path, ``/gpx/``.

    Matches the bare ``/gpx`` (which ``APPEND_SLASH`` then redirects to
    ``/gpx/``) and every path under ``/gpx/``, and nothing else: ``/gpxfoo``
    is the main site's.

    Args:
        request: The incoming request.

    Returns:
        True when ``EXPLORER_AT_PATH`` is on and the path is the explorer's.

    """
    if not getattr(settings, "EXPLORER_AT_PATH", False):
        return False
    path = request.path_info
    return path == f"/{EXPLORER_PATH}" or path.startswith(f"/{EXPLORER_PATH}/")


class ExplorerHostMiddleware:
    """Serve the explorer on ``EXPLORER_HOST``, or at ``/gpx/`` on staging."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Keep the next handler in the chain.

        Args:
            get_response: The next middleware, or the view.

        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Swap the URL conf for an explorer request, then carry on.

        A health-check path keeps the root URL conf on every host, so the
        infrastructure probe always reaches ``/livez`` and ``/healthz``.

        Args:
            request: The incoming request.

        Returns:
            The response from the rest of the chain.

        """
        if request.path in settings.HEALTH_CHECK_PATHS:
            return self.get_response(request)
        if is_explorer_host(request):
            request.urlconf = EXPLORER_URLCONF
        elif is_explorer_path(request):
            request.urlconf = EXPLORER_PREFIXED_URLCONF
        return self.get_response(request)
