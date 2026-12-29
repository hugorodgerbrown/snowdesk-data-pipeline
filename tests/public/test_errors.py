"""
tests/public/test_errors.py — Tests for apps/public/errors.py (SNOW-1151).

Covers:
  - The handlers are wired in config.urls and CSRF_FAILURE_VIEW.
  - 404 / 403 / 400 / 500 / CSRF failure through the real middleware stack,
    each in its three negotiated shapes: HTML, JSON and HTMX plain text.
  - 403 and 404 render the full-site page (nav included); 400 and 500
    render the standalone shell (no nav account menu).
  - 500 and 400 render with no database access: those tests carry no
    django_db mark, so pytest-django fails any query.
  - Fallbacks: a failing full-site render drops to the standalone shell,
    and a failing standalone render drops to the literal HTML.
  - The staff-only /_errors/<kind>/ preview.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

import pytest
from django.conf import settings
from django.test import Client, RequestFactory

from apps.public import errors
from config import urls as root_urls

ERROR_URLS = "tests.public._error_urls"


@pytest.fixture(autouse=True)
def _debug_off(settings: Any) -> None:
    """Run with DEBUG off: with it on, Django shows its technical pages."""
    settings.DEBUG = False


HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
JSON: dict[str, Any] = {"HTTP_ACCEPT": "application/json"}


def test_handlers_are_wired() -> None:
    assert root_urls.handler400 == "apps.public.errors.bad_request"
    assert root_urls.handler403 == "apps.public.errors.permission_denied"
    assert root_urls.handler404 == "apps.public.errors.page_not_found"
    assert root_urls.handler500 == "apps.public.errors.server_error"
    assert settings.CSRF_FAILURE_VIEW == "apps.public.errors.csrf_failure"


class TestWantsJson:
    @pytest.mark.parametrize(
        "path", ["/api/nope/", "/oauth/nope/", "/.well-known/nope"]
    )
    def test_json_paths(self, path: str) -> None:
        assert errors.wants_json(RequestFactory().get(path))

    def test_json_accept_header(self) -> None:
        assert errors.wants_json(RequestFactory().get("/x/", **JSON))

    def test_browser_accept_is_html(self) -> None:
        request = RequestFactory().get(
            "/x/", HTTP_ACCEPT="text/html,application/xhtml+xml,*/*;q=0.8"
        )
        assert not errors.wants_json(request)

    def test_wildcard_accept_is_html(self) -> None:
        assert not errors.wants_json(RequestFactory().get("/x/", HTTP_ACCEPT="*/*"))


@pytest.mark.django_db
class TestNotFound:
    def test_html_is_full_site_page(self, client: Client) -> None:
        response = client.get("/no-such-page/at-all/")
        assert response.status_code == 404
        body = response.content.decode()
        assert "You&#x27;re off-piste" in body
        assert "<nav" in body
        assert 'href="/map/"' in body

    def test_api_path_is_json(self, client: Client) -> None:
        response = client.get("/api/no-such-endpoint/")
        assert response.status_code == 404
        assert response.json() == {"error": "not_found", "status": 404}

    def test_htmx_is_plain_text(self, client: Client) -> None:
        response = client.get("/no-such-page/at-all/", **HTMX)
        assert response.status_code == 404
        assert response["Content-Type"].startswith("text/plain")
        assert response.content.decode() == "This page does not exist."

    @pytest.mark.parametrize("headers", [{}, JSON, HTMX])
    def test_every_shape_varies_on_accept_and_htmx(
        self, client: Client, headers: dict[str, Any]
    ) -> None:
        response = client.get("/no-such-page/at-all/", **headers)
        vary = {v.strip() for v in response["Vary"].split(",")}
        assert {"Accept", "HX-Request"} <= vary

    def test_render_failure_falls_back_to_standalone(self, client: Client) -> None:
        with mock.patch.object(errors, "render", side_effect=RuntimeError):
            response = client.get("/no-such-page/at-all/")
        assert response.status_code == 404
        assert "You&#x27;re off-piste" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.urls(ERROR_URLS)
class TestThroughMiddleware:
    def test_permission_denied(self, client: Client) -> None:
        response = client.get("/_test/denied/")
        assert response.status_code == 403
        body = response.content.decode()
        assert "Piste closed" in body
        assert "You don&#x27;t have access to this page." in body
        assert "not yours" not in body

    def test_permission_denied_json(self, client: Client) -> None:
        response = client.get("/_test/denied/", **JSON)
        assert response.json() == {"error": "forbidden", "status": 403}

    def test_suspicious_is_standalone_400(self, client: Client) -> None:
        response = client.get("/_test/suspicious/")
        assert response.status_code == 400
        body = response.content.decode()
        assert "couldn&#x27;t be read" in body
        assert "Open the map" not in body

    def test_disallowed_host_is_standalone_400(
        self, client: Client, settings: Any
    ) -> None:
        settings.ALLOWED_HOSTS = ["testserver"]
        response = client.get("/", HTTP_HOST="evil.example")
        assert response.status_code == 400
        assert "couldn&#x27;t be read" in response.content.decode()

    def test_server_error_html(self) -> None:
        client = Client(raise_request_exception=False)
        response = client.get("/_test/boom/")
        assert response.status_code == 500
        body = response.content.decode()
        assert "Whiteout" in body
        assert "boom" not in body

    def test_server_error_json(self) -> None:
        client = Client(raise_request_exception=False)
        response = client.get("/api/_test/boom/")
        assert response.status_code == 500
        assert response.json() == {"error": "server_error", "status": 500}

    def test_server_error_htmx(self) -> None:
        client = Client(raise_request_exception=False)
        response = client.get("/_test/boom/", **HTMX)
        assert response.status_code == 500
        assert response.content.decode() == "Something went wrong at our end."

    def test_csrf_failure(self) -> None:
        client = Client(enforce_csrf_checks=True)
        response = client.post("/_test/form/", {"a": "b"})
        assert response.status_code == 403
        assert "This form has expired" in response.content.decode()

    def test_csrf_failure_htmx(self) -> None:
        client = Client(enforce_csrf_checks=True)
        response = client.post("/_test/form/", {"a": "b"}, **HTMX)
        assert response.status_code == 403
        assert response.content.decode().startswith(
            "Reload the page and submit it again."
        )


class TestOffTheMainSite:
    """Under another host's URL conf, 403 and 404 skip the full-site page.

    SNOW-1612's admin host, and the GPX Explorer's host and ``/gpx/``,
    where a scanner's ``/.git/HEAD`` logged a failed render on every 404.
    """

    @pytest.mark.parametrize(
        "handler", [errors.permission_denied, errors.page_not_found]
    )
    @pytest.mark.parametrize(
        "urlconf",
        ["config.admin_urls", "apps.explorer.urls", "apps.explorer.prefixed_urls"],
    )
    def test_goes_straight_to_the_shell_without_logging(
        self, handler: Any, urlconf: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No failed full-site render, so nothing at ERROR, and no database."""
        request = RequestFactory().get("/.git/HEAD")
        request.urlconf = urlconf
        with mock.patch.object(errors, "render", side_effect=AssertionError):
            response = handler(request, Exception())

        assert response.status_code in {403, 404}
        assert response.content.decode().lstrip().startswith("<!DOCTYPE html>")
        assert response.content.decode() != errors._FALLBACK_HTML
        assert not [r for r in caplog.records if r.levelname == "ERROR"]

    def test_the_main_sites_own_conf_keeps_the_full_page(self) -> None:
        """ROOT_URLCONF set explicitly is still the main site."""
        request = RequestFactory().get("/nowhere/")
        request.urlconf = "config.urls"
        assert errors._on_main_site(request)

    @pytest.mark.django_db
    def test_a_404_on_the_explorer_host_logs_nothing(
        self, client: Client, settings: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        """End to end: the explorer host's 404 is the shell, with no ERROR."""
        settings.EXPLORER_HOST = "gpx.testserver"
        settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "gpx.testserver"]
        response = client.get("/.git/HEAD", headers={"host": "gpx.testserver"})
        assert response.status_code == 404
        assert not [r for r in caplog.records if r.levelname == "ERROR"]


class TestContextFree:
    """No django_db mark: any query in these renders fails the test."""

    def test_server_error_renders_without_database(self) -> None:
        response = errors.server_error(RequestFactory().get("/x/"))
        assert response.status_code == 500
        body = response.content.decode()
        assert body.lstrip().startswith("<!DOCTYPE html>")
        assert "Whiteout" in body
        assert "css/output.css" in body

    def test_bad_request_renders_without_database(self) -> None:
        response = errors.bad_request(RequestFactory().get("/x/"), ValueError())
        assert response.status_code == 400

    def test_standalone_failure_returns_literal_fallback(self) -> None:
        with mock.patch.object(
            errors, "render_to_string", side_effect=ValueError("no manifest")
        ):
            response = errors.server_error(RequestFactory().get("/x/"))
        assert response.status_code == 500
        assert response.content.decode() == errors._FALLBACK_HTML


@pytest.mark.django_db
@pytest.mark.urls(ERROR_URLS)
class TestFivebarStatus:
    """SNOW-1180: error pages give the fivebar tag a data-status for Safari."""

    def test_full_site_404_carries_its_status(
        self, client: Client, settings: Any
    ) -> None:
        settings.FIVEBAR_DOMAIN = "snowdesk.info"
        body = client.get("/no-such-page/at-all/").content.decode()
        assert 'data-domain="snowdesk.info"' in body
        assert 'data-status="404"' in body

    def test_standalone_500_carries_its_status(self, settings: Any) -> None:
        settings.FIVEBAR_DOMAIN = "snowdesk.info"
        client = Client(raise_request_exception=False)
        body = client.get("/_test/boom/").content.decode()
        assert 'data-domain="snowdesk.info"' in body
        assert 'data-status="500"' in body

    def test_ordinary_page_has_no_status(self, client: Client, settings: Any) -> None:
        settings.FIVEBAR_DOMAIN = "snowdesk.info"
        body = client.get("/").content.decode()
        assert 'data-domain="snowdesk.info"' in body
        assert "data-status=" not in body

    def test_no_tag_without_a_domain(self) -> None:
        client = Client(raise_request_exception=False)
        assert "fiveb.ar" not in client.get("/_test/boom/").content.decode()


@pytest.mark.django_db
class TestIllustrations:
    """403, 404 and 500 carry a drawing; the other statuses do not."""

    @pytest.mark.parametrize("kind", ["403", "404", "500"])
    def test_illustrated_pages_draw_their_scene(
        self, client: Client, kind: str
    ) -> None:
        response = errors.error_response(RequestFactory().get("/x/"), kind)
        body = response.content.decode()
        assert '<svg class="block w-full h-auto text-text-1"' in body
        assert 'aria-hidden="true"' in body
        assert f'tracking-wider mb-1">{kind}</p>' in body

    @pytest.mark.parametrize("kind", ["400", "csrf", "410"])
    def test_other_pages_have_no_drawing(self, kind: str) -> None:
        assert errors.ERROR_PAGES[kind].illustration == ""

    def test_full_site_404_bleeds_the_drawing(self, client: Client) -> None:
        body = client.get("/no-such-page/at-all/").content.decode()
        assert '<div class="-mx-8 -mt-8 mb-5">' in body
        assert "overflow-hidden" in body

    def test_500_offers_the_homepage_not_a_retry(self) -> None:
        body = errors.server_error(RequestFactory().get("/x/")).content.decode()
        assert "Go to the homepage" in body
        assert "Try again" not in body

    def test_fallback_matches_500_copy(self) -> None:
        assert "Whiteout" in errors._FALLBACK_HTML
        assert "Something went wrong at our end." in errors._FALLBACK_HTML
