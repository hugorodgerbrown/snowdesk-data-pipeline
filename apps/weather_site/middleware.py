"""
apps/weather_site/middleware.py — route the weather page (SNOW-1655, SNOW-1707).

The weather page is served at ``/weather/`` on the main host when
``WEATHER_SITE_AT_PATH`` is on, as it is in production and on staging
(SNOW-1707; Hugo, 20 Dec 2026): a request for one of the page's own paths
under ``/weather/`` gets ``apps.weather_site.prefixed_urls``, the same
routes under that path (SNOW-1705). The main site keeps the rest of
``/weather/``, a place's forecast at ``/weather/<id>/``: its id is an int
or an 11-character short id, so it never names one of the page's paths.
The old ``/storms/`` paths answer a permanent redirect to the same path
under ``/weather/``.

weather.snowdesk.info, ``settings.WEATHER_HOST``, is the page's first
home, served by the same web service as snowdesk.info, as gpx.snowdesk.info
is (docs/decisions/the-explorer-is-a-host-routed-app.md). With the path
form on, a request to it answers a permanent redirect to the same path and
query under ``SITE_BASE_URL`` + ``/weather/``, except its ``/robots.txt``,
which keeps the host's own disallow-all answer. With the path form off,
the host gets ``request.urlconf = "apps.weather_site.urls"`` as before. An
empty ``WEATHER_HOST`` (the default) leaves every host alone.

The health-check paths are never swapped or redirected, whatever the host,
so Render's deploy probe always reaches ``/livez``. It sits before
``CommonMiddleware``, whose ``APPEND_SLASH`` check reads ``request.urlconf``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.http.request import split_domain_port

logger = logging.getLogger(__name__)

WEATHER_URLCONF = "apps.weather_site.urls"
WEATHER_PREFIXED_URLCONF = "apps.weather_site.prefixed_urls"

# The segment the page is mounted under when WEATHER_SITE_AT_PATH is on. The
# main site also has /weather/<id>/, a place's forecast, so only the page's
# own paths below are claimed (SNOW-1705).
WEATHER_SITE_PATH = "weather"

# The page's own paths under WEATHER_SITE_PATH: apps.weather_site.urls'
# page_patterns. A new page route joins this list.
WEATHER_SITE_PAGES = ("", "hours.json", "wind.json", "air.json", "point.json")
WEATHER_SITE_PREFIXES = ("csp/",)

# Where the page was mounted before SNOW-1705; its paths redirect.
OLD_SITE_PATH = "storms"

# The weather host's own path that is not redirected to the main host once
# the path form is on (SNOW-1707): crawlers keep its disallow-all answer.
HOST_ONLY_PATHS = ("/robots.txt",)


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
    """Return whether ``request`` is for one of the page's paths under ``/weather/``.

    Args:
        request: The incoming request.

    Returns:
        True when ``WEATHER_SITE_AT_PATH`` is on and the path is under it.

    """
    if not getattr(settings, "WEATHER_SITE_AT_PATH", False):
        return False
    path = request.path_info
    root = f"/{WEATHER_SITE_PATH}"
    if path == root:
        return True
    if not path.startswith(f"{root}/"):
        return False
    rest = path[len(root) + 1 :]
    return rest in WEATHER_SITE_PAGES or rest.startswith(WEATHER_SITE_PREFIXES)


def old_path_redirect(request: HttpRequest) -> HttpResponsePermanentRedirect | None:
    """Return a redirect from an old ``/storms/`` path to ``/weather/``, or None.

    Args:
        request: The incoming request.

    Returns:
        A 301 to the same path and query under ``/weather/`` when
        ``WEATHER_SITE_AT_PATH`` is on and the path is under ``/storms``;
        otherwise None.

    """
    if not getattr(settings, "WEATHER_SITE_AT_PATH", False):
        return None
    path = request.path_info
    old = f"/{OLD_SITE_PATH}"
    if path != old and not path.startswith(f"{old}/"):
        return None
    target = f"/{WEATHER_SITE_PATH}/" + path[len(old) + 1 :]
    query = request.META.get("QUERY_STRING", "")
    return HttpResponsePermanentRedirect(f"{target}?{query}" if query else target)


def host_redirect(request: HttpRequest) -> HttpResponsePermanentRedirect | None:
    """Return a redirect from the weather host to ``/weather/`` on the main host.

    Args:
        request: The incoming request.

    Returns:
        A 301 to ``SITE_BASE_URL`` + ``/weather/`` + the same path and query
        when the request is to ``WEATHER_HOST``, ``WEATHER_SITE_AT_PATH`` is
        on and the path is not one of ``HOST_ONLY_PATHS``; otherwise None.

    """
    if not getattr(settings, "WEATHER_SITE_AT_PATH", False):
        return None
    if not is_weather_host(request) or request.path_info in HOST_ONLY_PATHS:
        return None
    base = settings.SITE_BASE_URL.rstrip("/")
    target = f"{base}/{WEATHER_SITE_PATH}/" + request.path_info.lstrip("/")
    query = request.META.get("QUERY_STRING", "")
    return HttpResponsePermanentRedirect(f"{target}?{query}" if query else target)


class WeatherHostMiddleware:
    """Serve the weather page at ``/weather/``, and on or from ``WEATHER_HOST``."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Keep the next handler in the chain.

        Args:
            get_response: The next middleware, or the view.

        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Redirect or swap the URL conf for a weather-site request, then carry on.

        Args:
            request: The incoming request.

        Returns:
            A redirect from the weather host or an old ``/storms/`` path, or
            the response from the rest of the chain. Every response the
            weather site's URL confs route is marked noindex.

        """
        if request.path in settings.HEALTH_CHECK_PATHS:
            return self.get_response(request)
        redirect = host_redirect(request) or old_path_redirect(request)
        if redirect is not None:
            return redirect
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
