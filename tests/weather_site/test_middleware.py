"""
tests/weather_site/test_middleware.py — routing to the storm page (SNOW-1655).

``WeatherHostMiddleware`` swaps in ``apps.weather_site.urls`` for a request
to ``WEATHER_HOST``, and ``apps.weather_site.prefixed_urls`` for ``/storms/``
when ``WEATHER_SITE_AT_PATH`` is on; every other request is left alone.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings

from apps.weather_site.middleware import (
    WEATHER_PREFIXED_URLCONF,
    WEATHER_URLCONF,
    WeatherHostMiddleware,
    is_weather_host,
    is_weather_path,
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
    def test_storms_path_gets_the_prefixed_urlconf(self) -> None:
        """With WEATHER_SITE_AT_PATH, /storms/ and /storms are the page's."""
        for path in ("/storms/", "/storms", "/storms/partials/map/"):
            request, response = _run(RequestFactory().get(path))
            assert getattr(request, "urlconf", None) == WEATHER_PREFIXED_URLCONF
            assert response["X-Robots-Tag"] == "noindex, nofollow"

    @override_settings(WEATHER_SITE_AT_PATH=True)
    def test_other_paths_are_the_main_sites(self) -> None:
        """/stormsfoo and the main site's /weather/ are untouched."""
        for path in ("/stormsfoo", "/weather/abc/", "/"):
            assert is_weather_path(RequestFactory().get(path)) is False

    def test_the_path_form_is_off_by_default(self) -> None:
        """Without WEATHER_SITE_AT_PATH, /storms/ is the main site's."""
        assert is_weather_path(RequestFactory().get("/storms/")) is False


def test_sits_before_common_middleware() -> None:
    """The swap happens before the first URL-dependent middleware."""
    chain = list(settings.MIDDLEWARE)
    position = chain.index("apps.weather_site.middleware.WeatherHostMiddleware")
    assert position == chain.index("apps.core.admin_host.AdminHostMiddleware") + 1
    assert position < chain.index("django.middleware.common.CommonMiddleware")
