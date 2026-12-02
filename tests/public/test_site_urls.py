"""
tests/public/test_site_urls.py — apps/public/templatetags/site_urls.py (SNOW-1541).

``{% site_url %}`` reverses a main-site URL name against ``ROOT_URLCONF``,
so it resolves under the GPX Explorer's URL conf too, and makes it absolute
on ``SITE_BASE_URL`` when asked.
"""

from __future__ import annotations

from django.template import Context, Template
from django.urls import reverse, set_urlconf
from pytest_django.fixtures import Settings

from apps.explorer.middleware import EXPLORER_URLCONF
from apps.public.templatetags.site_urls import (
    admin_has_own_host,
    explorer_url,
    site_url,
)


class TestSiteUrl:
    """The tag's path and absolute forms."""

    def test_is_the_path_url_gives(self) -> None:
        """Without ``absolute`` it is what ``{% url %}`` gives on the main site."""
        assert site_url("accounts:settings") == reverse("accounts:settings")

    def test_absolute_is_on_site_base_url(self, settings: Settings) -> None:
        """With ``absolute`` it is on SITE_BASE_URL, with no double slash."""
        settings.SITE_BASE_URL = "https://snowdesk.example/"

        assert site_url("accounts:settings", absolute=True) == (
            f"https://snowdesk.example{reverse('accounts:settings')}"
        )

    def test_resolves_under_the_explorers_url_conf(self, settings: Settings) -> None:
        """A main-site name resolves while the explorer's URL conf is active."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        set_urlconf(EXPLORER_URLCONF)
        try:
            html = Template(
                "{% load site_urls %}{% site_url 'accounts:sign_out' absolute=True %}"
            ).render(Context({}))
        finally:
            set_urlconf(None)

        assert html == "https://snowdesk.example/account/sign-out/"

    def test_an_undefined_flag_is_a_path(self) -> None:
        """``absolute=explorer`` with no ``explorer`` in the context is a path."""
        html = Template(
            "{% load site_urls %}{% site_url 'public:today' absolute=explorer %}"
        ).render(Context({}))

        assert html == reverse("public:today")


class TestExplorerUrl:
    """Where the main site's links to the GPX Explorer point."""

    def test_is_the_explorer_host_on_the_site_scheme(self, settings: Settings) -> None:
        """With EXPLORER_HOST set it is that host's root, on SITE_BASE_URL's scheme."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        settings.EXPLORER_HOST = " GPX.Snowdesk.Example "
        settings.EXPLORER_AT_PATH = True

        assert explorer_url() == "https://gpx.snowdesk.example/"

    def test_is_the_gpx_path_where_the_site_serves_it(self, settings: Settings) -> None:
        """With no host and EXPLORER_AT_PATH on, it is /gpx/ on SITE_BASE_URL."""
        settings.SITE_BASE_URL = "https://staging.snowdesk.example/"
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = True

        assert explorer_url() == "https://staging.snowdesk.example/gpx/"

    def test_is_empty_where_nothing_serves_it(self, settings: Settings) -> None:
        """With neither setting there is no explorer to link to."""
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = False

        assert explorer_url() == ""


class TestAdminUrl:
    """SNOW-1612: ``{% admin_url %}`` and ``{% admin_has_own_host %}``."""

    def test_is_the_admin_path_on_the_main_site(self, settings: Settings) -> None:
        """No ADMIN_HOST: the tag gives the /admin/ path, with its argument."""
        settings.ADMIN_HOST = ""
        html = Template(
            "{% load site_urls %}{% admin_url 'admin:bulletins_bulletin_change' 42 %}"
        ).render(Context({}))

        assert html == "/admin/bulletins/bulletin/42/change/"
        assert admin_has_own_host() is False

    def test_is_absolute_on_the_admin_host(self, settings: Settings) -> None:
        """ADMIN_HOST set: the tag gives the admin host's absolute URL."""
        settings.ADMIN_HOST = "admin.snowdesk.example"
        settings.SITE_BASE_URL = "https://snowdesk.example"
        html = Template("{% load site_urls %}{% admin_url 'admin:index' %}").render(
            Context({})
        )

        assert html == "https://admin.snowdesk.example/"
        assert admin_has_own_host() is True
