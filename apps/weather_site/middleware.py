"""
apps/weather_site/middleware.py — route the weather host to its URL conf (SNOW-1655).

weather.snowdesk.info is served by the same web service as snowdesk.info,
as gpx.snowdesk.info is (docs/decisions/the-explorer-is-a-host-routed-app.md).
A request whose host is ``settings.WEATHER_HOST`` gets
``request.urlconf = "apps.weather_site.urls"``; every other host is left
alone, and an empty ``WEATHER_HOST`` (the default) makes this a no-op.

``WEATHER_SITE_AT_PATH`` is the path form, for staging, which has no host
of its own for it: a request for ``/storms`` or under ``/storms/`` gets
``apps.weather_site.prefixed_urls``, the same routes under that path.

The health-check paths are never swapped, whatever the host, so Render's
deploy probe always reaches ``/livez``. It sits before ``CommonMiddleware``,
whose ``APPEND_SLASH`` check reads ``request.urlconf``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.http.request import split_domain_port

logger = logging.getLogger(__name__)

WEATHER_URLCONF = "apps.weather_site.urls"
WEATHER_PREFIXED_URLCONF = "apps.weather_site.prefixed_urls"

# The segment the page is mounted under when WEATHER_SITE_AT_PATH is on. Not
# /weather/, which the main site uses for a place's forecast.
WEATHER_SITE_PATH = "storms"


def is_weather_host(request: HttpRequest) -> bool:
    """Return whether ``request`` was made to the weather site's host.

    Compares hostnames without the port, case-insensitively.

    Args:
        request: The incoming request.

    Returns:
        True when ``WEATHER_HOST`` is set and is the request's host.

    """
    weather_host = (getattr(settings, "WEATHER_HOST", "") or "").strip().lower()
    if not weather_host:
        return False
    domain, _port = split_domain_port(request.get_host())
    return domain == weather_host


def is_weather_path(request: HttpRequest) -> bool:
    """Return whether ``request`` is for the page's path, ``/storms/``.

    Args:
        request: The incoming request.

    Returns:
        True when ``WEATHER_SITE_AT_PATH`` is on and the path is under it.

    """
    if not getattr(settings, "WEATHER_SITE_AT_PATH", False):
        return False
    path = request.path_info
    return path == f"/{WEATHER_SITE_PATH}" or path.startswith(f"/{WEATHER_SITE_PATH}/")


class WeatherHostMiddleware:
    """Serve the weather page on ``WEATHER_HOST``, or at ``/storms/`` on staging."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Keep the next handler in the chain.

        Args:
            get_response: The next middleware, or the view.

        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Swap the URL conf for a weather-site request, then carry on.

        Args:
            request: The incoming request.

        Returns:
            The response from the rest of the chain. On the weather host
            every response is marked noindex.

        """
        if request.path in settings.HEALTH_CHECK_PATHS:
            return self.get_response(request)
        routed = False
        if is_weather_host(request):
            request.urlconf = WEATHER_URLCONF
            routed = True
        elif is_weather_path(request):
            request.urlconf = WEATHER_PREFIXED_URLCONF
            routed = True
        response = self.get_response(request)
        if routed:
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response
