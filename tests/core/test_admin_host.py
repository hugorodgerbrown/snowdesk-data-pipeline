"""
tests/core/test_admin_host.py — host routing to the admin (SNOW-1612).

``AdminHostMiddleware`` swaps in ``config.admin_urls`` for a request to
``ADMIN_HOST`` and leaves every other request alone; an empty ``ADMIN_HOST``
is a no-op, which is how development and test run. The health checks keep
the root URL conf on every host.
"""

from __future__ import annotations

import logging
import re

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory, override_settings
from pytest_django.fixtures import Settings

from apps.core.admin_host import (
    ADMIN_URLCONF,
    AdminHostMiddleware,
    admin_host,
    is_admin_host,
)
from apps.feedback.models import FeedbackMessage
from tests.factories import FeedbackMessageFactory, UserFactory

_HOSTS = override_settings(
    ADMIN_HOST="admin.example.test",
    ALLOWED_HOSTS=["admin.example.test", "snowdesk.example.test", "testserver"],
)


def _csrf_token(html: str) -> str:
    """Return the CSRF token rendered in a page's form."""
    match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _run(request: HttpRequest) -> HttpRequest:
    """Pass ``request`` through the middleware and return it."""
    middleware = AdminHostMiddleware(lambda _request: HttpResponse("ok"))
    response = middleware(request)
    assert response.status_code == 200
    return request


@pytest.fixture
def staff(db: None) -> User:
    """Return a signed-in-able superuser."""
    return UserFactory.create(
        email="staff@example.com", is_staff=True, is_superuser=True
    )


class TestAdminHostMiddleware:
    """Which requests get the admin's URL conf."""

    @_HOSTS
    def test_admin_host_gets_the_admin_urlconf(self) -> None:
        """A request to ADMIN_HOST resolves against config.admin_urls."""
        request = _run(RequestFactory(HTTP_HOST="admin.example.test").get("/"))

        assert getattr(request, "urlconf", None) == ADMIN_URLCONF

    @_HOSTS
    def test_the_port_and_case_do_not_matter(self) -> None:
        """The host is compared without its port, case-insensitively."""
        request = _run(RequestFactory(HTTP_HOST="ADMIN.example.test:8000").get("/"))

        assert getattr(request, "urlconf", None) == ADMIN_URLCONF

    @_HOSTS
    def test_main_host_keeps_the_root_urlconf(self) -> None:
        """Any other host is left on ROOT_URLCONF."""
        request = _run(RequestFactory(HTTP_HOST="snowdesk.example.test").get("/"))

        assert not hasattr(request, "urlconf")

    @_HOSTS
    def test_health_checks_keep_the_root_urlconf_on_the_admin_host(self) -> None:
        """/livez and /healthz are never routed to the admin's URL conf."""
        for path in settings.HEALTH_CHECK_PATHS:
            request = _run(RequestFactory(HTTP_HOST="admin.example.test").get(path))

            assert not hasattr(request, "urlconf"), path

    @_HOSTS
    def test_livez_answers_200_on_the_admin_host(self, client: Client) -> None:
        """Render's deploy probe gets 200 from /livez whatever its Host header."""
        response = client.get("/livez", HTTP_HOST="admin.example.test")

        assert response.status_code == 200

    @override_settings(ADMIN_HOST="")
    def test_empty_admin_host_is_a_no_op(self) -> None:
        """With no ADMIN_HOST, no request is routed to the admin."""
        request = _run(RequestFactory().get("/"))

        assert not hasattr(request, "urlconf")
        assert is_admin_host(request) is False

    @override_settings(ADMIN_HOST="  Admin.Example.Test ")
    def test_the_setting_is_normalised(self) -> None:
        """Stray spaces and capitals in the setting do not matter."""
        assert admin_host() == "admin.example.test"

    def test_sits_after_the_explorer_and_before_common_middleware(self) -> None:
        """The swap happens before the first URL-dependent middleware."""
        chain = list(settings.MIDDLEWARE)
        position = chain.index("apps.core.admin_host.AdminHostMiddleware")

        assert position == (
            chain.index("apps.explorer.middleware.ExplorerHostMiddleware") + 1
        )
        assert position < chain.index("django.middleware.common.CommonMiddleware")


@pytest.mark.django_db
class TestTheAdminOnItsHost:
    """The whole chain, on the admin host."""

    @_HOSTS
    def test_the_root_is_the_admin_index(self, client: Client, staff: User) -> None:
        """Signed-in staff get the admin index at the host's root."""
        client.force_login(staff)

        response = client.get("/", HTTP_HOST="admin.example.test")

        assert response.status_code == 200
        assert b"Site administration" in response.content

    @_HOSTS
    def test_a_signed_out_visitor_is_sent_to_the_admin_login(
        self, client: Client
    ) -> None:
        """The login is the admin's own, at /login/ on the same host."""
        response = client.get("/", HTTP_HOST="admin.example.test")

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    @_HOSTS
    def test_a_main_site_page_is_not_served(
        self,
        client: Client,
        staff: User,
        settings: Settings,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The main site's routes are unreachable, and the 404 logs no ERROR.

        SNOW-1612: the full-site error page reverses main-site names, so on
        this host it used to fail, log a traceback, then fall back.
        """
        settings.DEBUG = False
        client.force_login(staff)

        with caplog.at_level(logging.WARNING):
            response = client.get("/account/settings/", HTTP_HOST="admin.example.test")

        assert response.status_code == 404
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @_HOSTS
    def test_signed_out_a_main_site_path_is_never_the_public_page(
        self, client: Client
    ) -> None:
        """Signed out, a public path is the admin's login redirect, nothing else."""
        response = client.get("/account/settings/", HTTP_HOST="admin.example.test")

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")
        assert b"subscriber-menu" not in response.content

    @_HOSTS
    def test_staff_sign_in_through_the_admin_login(self, staff: User) -> None:
        """The admin's own login form, CSRF enforced, signs staff in."""
        client = Client(enforce_csrf_checks=True, HTTP_HOST="admin.example.test")
        page = client.get("/login/")
        token = _csrf_token(page.content.decode())

        response = client.post(
            "/login/",
            {
                "username": staff.email,
                "password": "pass",
                "csrfmiddlewaretoken": token,
                "next": "/",
            },
        )

        assert response.status_code == 302
        assert response["Location"] == "/"
        assert client.get("/").status_code == 200

    @_HOSTS
    def test_a_change_form_saves_on_the_admin_host(self, staff: User) -> None:
        """GET then POST a change form, CSRF enforced: the row changes."""
        feedback = FeedbackMessageFactory.create(status=FeedbackMessage.STATUS.NEW)
        client = Client(enforce_csrf_checks=True, HTTP_HOST="admin.example.test")
        client.force_login(staff)
        url = f"/feedback/feedbackmessage/{feedback.pk}/change/"
        page = client.get(url)
        assert page.status_code == 200

        response = client.post(
            url,
            {
                "status": FeedbackMessage.STATUS.DONE,
                "csrfmiddlewaretoken": _csrf_token(page.content.decode()),
            },
        )

        assert response.status_code == 302
        assert response["Location"] == "/feedback/feedbackmessage/"
        feedback.refresh_from_db()
        assert feedback.status == FeedbackMessage.STATUS.DONE

    @_HOSTS
    def test_the_admin_pages_load_no_service_worker(
        self, client: Client, staff: User
    ) -> None:
        """No sw_register.js or i18n_strings.js on the admin host."""
        client.force_login(staff)

        html = client.get("/", HTTP_HOST="admin.example.test").content.decode()

        assert "sw_register.js" not in html
        assert "i18n_strings.js" not in html

    @_HOSTS
    def test_view_site_points_at_the_main_site(
        self, client: Client, staff: User
    ) -> None:
        """The admin's "View site" link is SITE_BASE_URL, not its own root."""
        client.force_login(staff)

        html = client.get("/", HTTP_HOST="admin.example.test").content.decode()

        assert f'href="{settings.SITE_BASE_URL}"' in html

    def test_the_admin_on_the_main_site_still_loads_the_worker(
        self, client: Client, staff: User
    ) -> None:
        """With no ADMIN_HOST, /admin/ keeps its service-worker scripts."""
        client.force_login(staff)

        html = client.get("/admin/").content.decode()

        assert "sw_register.js" in html
        assert "i18n_strings.js" in html
