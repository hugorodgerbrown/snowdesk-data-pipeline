"""
tests/explorer/test_middleware.py — host routing to the explorer (SNOW-1540).

``ExplorerHostMiddleware`` swaps in ``apps.explorer.urls`` for a request to
``EXPLORER_HOST`` and leaves every other request alone; an empty
``EXPLORER_HOST`` is a no-op, which is how development and test run.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory, override_settings

from apps.explorer.middleware import (
    EXPLORER_PREFIXED_URLCONF,
    EXPLORER_URLCONF,
    ExplorerHostMiddleware,
    is_explorer_host,
    is_explorer_path,
)

_HOSTS = override_settings(
    EXPLORER_HOST="gpx.example.test",
    ALLOWED_HOSTS=["gpx.example.test", "snowdesk.example.test"],
)


def _run(request: HttpRequest) -> HttpRequest:
    """Pass ``request`` through the middleware and return it."""
    middleware = ExplorerHostMiddleware(lambda _request: HttpResponse("ok"))
    response = middleware(request)
    assert response.status_code == 200
    return request


class TestExplorerHostMiddleware:
    """Which requests get the explorer's URL conf."""

    @_HOSTS
    def test_explorer_host_gets_the_explorer_urlconf(self) -> None:
        """A request to EXPLORER_HOST resolves against apps.explorer.urls."""
        request = _run(RequestFactory(HTTP_HOST="gpx.example.test").get("/"))

        assert getattr(request, "urlconf", None) == EXPLORER_URLCONF

    @_HOSTS
    def test_the_port_and_case_do_not_matter(self) -> None:
        """The host is compared without its port, case-insensitively."""
        request = _run(RequestFactory(HTTP_HOST="GPX.example.test:8000").get("/"))

        assert getattr(request, "urlconf", None) == EXPLORER_URLCONF

    @_HOSTS
    def test_main_host_keeps_the_root_urlconf(self) -> None:
        """Any other host is left on ROOT_URLCONF."""
        request = _run(RequestFactory(HTTP_HOST="snowdesk.example.test").get("/"))

        assert not hasattr(request, "urlconf")

    @_HOSTS
    def test_health_checks_keep_the_root_urlconf_on_the_explorer_host(self) -> None:
        """/livez and /healthz are never routed to the explorer's URL conf."""
        for path in settings.HEALTH_CHECK_PATHS:
            request = _run(RequestFactory(HTTP_HOST="gpx.example.test").get(path))

            assert not hasattr(request, "urlconf"), path

    @_HOSTS
    def test_livez_answers_200_on_the_explorer_host(self, client: Client) -> None:
        """Render's deploy probe gets 200 from /livez whatever its Host header."""
        response = client.get("/livez", HTTP_HOST="gpx.example.test")

        assert response.status_code == 200

    @override_settings(EXPLORER_HOST="")
    def test_empty_explorer_host_is_a_no_op(self) -> None:
        """With no EXPLORER_HOST, no request is routed to the explorer."""
        request = _run(RequestFactory().get("/"))

        assert not hasattr(request, "urlconf")
        assert is_explorer_host(request) is False

    @override_settings(EXPLORER_HOST="", EXPLORER_AT_PATH=True)
    def test_the_gpx_path_gets_the_prefixed_urlconf(self) -> None:
        """With EXPLORER_AT_PATH on, /gpx and /gpx/… get the prefixed URL conf."""
        for path in ("/gpx", "/gpx/", "/gpx/partials/upload/"):
            request = _run(RequestFactory().get(path))

            assert getattr(request, "urlconf", None) == EXPLORER_PREFIXED_URLCONF, path

    @override_settings(EXPLORER_HOST="", EXPLORER_AT_PATH=True)
    def test_other_paths_keep_the_root_urlconf(self) -> None:
        """/gpxfoo, / and the health checks are not the explorer's path."""
        for path in ("/gpxfoo", "/", *settings.HEALTH_CHECK_PATHS):
            request = _run(RequestFactory().get(path))

            assert not hasattr(request, "urlconf"), path

    @override_settings(EXPLORER_AT_PATH=False)
    def test_the_gpx_path_is_off_by_default(self) -> None:
        """With EXPLORER_AT_PATH off, /gpx/ is not the explorer's."""
        assert is_explorer_path(RequestFactory().get("/gpx/")) is False

    def test_sits_before_common_middleware(self) -> None:
        """The swap happens before the first URL-dependent middleware."""
        chain = list(settings.MIDDLEWARE)

        assert chain.index("apps.explorer.middleware.ExplorerHostMiddleware") < (
            chain.index("django.middleware.common.CommonMiddleware")
        )
