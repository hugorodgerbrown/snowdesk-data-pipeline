"""
tests/config/test_urls.py — the root URL conf's admin mount (SNOW-1612).

``config/urls.py`` mounts ``admin/`` only while ``ADMIN_HOST`` is empty. The
choice is made when the module is imported, so the ``admin_on_own_host``
fixture reloads it under the override and reloads it again afterwards, which
leaves the rest of the suite on the default (empty) URL conf.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator

import pytest
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import NoReverseMatch, clear_url_caches, reverse

import config.urls
from tests.factories import UserFactory


def _reload_root_urlconf() -> None:
    """Re-import ``config.urls`` and drop every cached resolver."""
    clear_url_caches()
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.fixture
def admin_on_own_host() -> Iterator[None]:
    """Set ``ADMIN_HOST`` and rebuild the root URL conf, then restore both."""
    with override_settings(
        ADMIN_HOST="admin.example.test",
        ALLOWED_HOSTS=["admin.example.test", "testserver"],
        SITE_BASE_URL="https://snowdesk.example",
    ):
        _reload_root_urlconf()
        try:
            yield
        finally:
            # Still inside the override, so the reload below is the one
            # that matters: after it, with the default restored.
            clear_url_caches()
    _reload_root_urlconf()


@pytest.fixture
def staff(db: None) -> User:
    """Return a superuser."""
    return UserFactory.create(
        email="staff@example.com", is_staff=True, is_superuser=True
    )


class TestAdminMount:
    """Where the admin is mounted on the main site."""

    def test_the_admin_is_at_admin_by_default(self) -> None:
        """With no ADMIN_HOST the admin is /admin/ on the main site."""
        assert reverse("admin:index") == "/admin/"

    @pytest.mark.usefixtures("admin_on_own_host")
    def test_the_main_site_has_no_admin_with_a_host(self) -> None:
        """With ADMIN_HOST set, the root URL conf has no admin namespace."""
        with pytest.raises(NoReverseMatch):
            reverse("admin:index")

    @pytest.mark.usefixtures("admin_on_own_host")
    def test_admin_on_the_main_site_is_a_plain_404(
        self, client: Client, staff: User
    ) -> None:
        """snowdesk.info/admin/ is a 404, not a redirect to the admin host."""
        client.force_login(staff)

        response = client.get("/admin/")

        assert response.status_code == 404
        assert "Location" not in response

    @pytest.mark.usefixtures("admin_on_own_host")
    def test_the_admin_host_still_serves_the_admin(
        self, client: Client, staff: User
    ) -> None:
        """The admin is reached on its own host with the main mount gone."""
        client.force_login(staff)

        response = client.get("/", HTTP_HOST="admin.example.test")

        assert response.status_code == 200

    @pytest.mark.usefixtures("admin_on_own_host")
    def test_the_main_site_nav_links_to_the_admin_host(
        self, client: Client, staff: User
    ) -> None:
        """A staff page on the main site renders, its admin link absolute."""
        client.force_login(staff)

        response = client.get(reverse("accounts:settings"))

        assert response.status_code == 200
        assert 'href="https://admin.example.test/"' in response.content.decode()
