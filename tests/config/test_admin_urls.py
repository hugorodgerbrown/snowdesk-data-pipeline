"""
tests/config/test_admin_urls.py — the admin host's URL conf (SNOW-1612).

``config/admin_urls.py`` mounts the admin at the root, repeats django-csp-plus's
report endpoint at the main site's path, and serves a robots.txt that
disallows everything.
"""

from __future__ import annotations

from django.test import Client, override_settings
from django.urls import reverse

from apps.core.admin_host import ADMIN_URLCONF

_HOSTS = override_settings(
    ADMIN_HOST="admin.example.test",
    ALLOWED_HOSTS=["admin.example.test", "testserver"],
)


class TestAdminUrlconf:
    """What the admin host's URL conf holds."""

    def test_the_admin_is_at_the_root(self) -> None:
        """The admin index is /, its login /login/."""
        assert reverse("admin:index", urlconf=ADMIN_URLCONF) == "/"
        assert reverse("admin:login", urlconf=ADMIN_URLCONF) == "/login/"

    def test_the_csp_report_endpoint_is_where_the_main_site_has_it(self) -> None:
        """csp:report_uri reverses to the same path under both URL confs."""
        assert reverse("csp:report_uri", urlconf=ADMIN_URLCONF) == reverse(
            "csp:report_uri"
        )

    @_HOSTS
    def test_robots_disallows_everything(self, client: Client) -> None:
        """The admin host's robots.txt keeps every crawler out."""
        response = client.get("/robots.txt", HTTP_HOST="admin.example.test")

        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/plain")
        assert response.content.decode() == "User-agent: *\nDisallow: /\n"
