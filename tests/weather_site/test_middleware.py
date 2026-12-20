"""
tests/weather_site/test_middleware.py — routing to the storm page (SNOW-1655).

``WeatherHostMiddleware`` swaps in ``apps.weather_site.urls`` for a request
to ``WEATHER_HOST``, and ``apps.weather_site.prefixed_urls`` for the page's
own paths under ``/weather/`` when ``WEATHER_SITE_AT_PATH`` is on (SNOW-1705),
where the old ``/storms/`` paths redirect; every other request is left alone.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings

from apps.weather_site import urls as weather_urls
from apps.weather_site.middleware import (
    WEATHER_PREFIXED_URLCONF,
    WEATHER_SITE_PAGES,
    WEATHER_SITE_PREFIXES,
    WEATHER_URLCONF,
    WeatherHostMiddleware,
    is_weather_host,
    is_weather_path,
    old_path_redirect,
)

_HOSTS = override_settings(
    WEATHER_HOST="weather.example.test",
    ALLOWED_HOSTS=["weather.example.test", "snowdesk.example.test"],
)


def _run(request: HttpRequest) -> tuple[HttpRequest, HttpResponse]:
    """Pass ``request`` through the middleware; return it and the response."""
    middleware = WeatherHostMiddleware(lambda _request: HttpResponse("ok"))
    return request, middleware(request)


class TestWeatherHostMiddleware:
    """Which requests get the storm page's URL conf."""

    @_HOSTS
    def test_the_weather_host_gets_its_urlconf(self) -> None:
        """A request to WEATHER_HOST resolves against apps.weather_site.urls."""
        request, response = _run(
            RequestFactory(HTTP_HOST="Weather.example.test:8000").get("/")
        )
        assert getattr(request, "urlconf", None) == WEATHER_URLCONF
        assert response["X-Robots-Tag"] == "noindex, nofollow"

    @_HOSTS
    def test_another_host_is_left_alone(self) -> None:
        """The main site keeps ROOT_URLCONF and its indexing."""
        request, response = _run(
            RequestFactory(HTTP_HOST="snowdesk.example.test").get("/")
        )
        assert not hasattr(request, "urlconf")
        assert "X-Robots-Tag" not in response

    def test_an_empty_host_routes_nothing(self) -> None:
        """WEATHER_HOST empty, the default, is a no-op."""
        request = RequestFactory().get("/")
        assert is_weather_host(request) is False

    @_HOSTS
    def test_health_checks_keep_the_root_urlconf(self) -> None:
        """/livez on the weather host still reaches the probe."""
        request, _response = _run(
            RequestFactory(HTTP_HOST="weather.example.test").get("/livez")
        )
        assert not hasattr(request, "urlconf")

    @override_settings(WEATHER_SITE_AT_PATH=True)
    def test_the_pages_paths_get_the_prefixed_urlconf(self) -> None:
        """With WEATHER_SITE_AT_PATH, the page's own /weather/ paths are its."""
        for path in (
            "/weather/",
            "/weather",
            "/weather/hours.json",
            "/weather/wind.json",
            "/weather/air.json",
            "/weather/csp/",
        ):
            request, response = _run(RequestFactory().get(path))
            assert getattr(request, "urlconf", None) == WEATHER_PREFIXED_URLCONF
            assert response["X-Robots-Tag"] == "noindex, nofollow"

    @override_settings(WEATHER_SITE_AT_PATH=True)
    def test_other_paths_are_the_main_sites(self) -> None:
        """A place's /weather/<id>/ and /weatherfoo stay with the main site."""
        for path in ("/weather/abcdefghijk/", "/weather/42/", "/weatherfoo", "/"):
            assert is_weather_path(RequestFactory().get(path)) is False

    @override_settings(WEATHER_SITE_AT_PATH=True)
    def test_the_old_storms_paths_redirect(self) -> None:
        """/storms/… answers a 301 to the same path and query under /weather/."""
        for old, new in (
            ("/storms/", "/weather/"),
            ("/storms", "/weather/"),
            ("/storms/hours.json?run=2026-12-10", "/weather/hours.json?run=2026-12-10"),
            ("/storms/?day=2026-12-11", "/weather/?day=2026-12-11"),
        ):
            _request, response = _run(RequestFactory().get(old))
            assert response.status_code == 301
            assert response["Location"] == new
        assert old_path_redirect(RequestFactory().get("/stormsfoo")) is None

    def test_the_path_form_is_off_by_default(self) -> None:
        """Without WEATHER_SITE_AT_PATH, /weather/ and /storms/ are the main site's."""
        assert is_weather_path(RequestFactory().get("/weather/")) is False
        assert old_path_redirect(RequestFactory().get("/storms/")) is None


def test_every_page_route_is_claimed() -> None:
    """Each page_patterns route is in WEATHER_SITE_PAGES or _PREFIXES."""
    for pattern in weather_urls.page_patterns:
        route = str(pattern.pattern)
        assert route in WEATHER_SITE_PAGES or route in WEATHER_SITE_PREFIXES, route


def test_sits_before_common_middleware() -> None:
    """The swap happens before the first URL-dependent middleware."""
    chain = list(settings.MIDDLEWARE)
    position = chain.index("apps.weather_site.middleware.WeatherHostMiddleware")
    assert position == chain.index("apps.core.admin_host.AdminHostMiddleware") + 1
    assert position < chain.index("django.middleware.common.CommonMiddleware")
