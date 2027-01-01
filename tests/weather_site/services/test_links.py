"""
tests/weather_site/services/test_links.py — the weather page's absolute URL (SNOW-1794).

``weather_page_url`` is the one rule for where the page lives: at
``/weather/`` on ``SITE_BASE_URL`` (or with no weather host), else the
weather host's root in the scheme given.
"""

from __future__ import annotations

import pytest
from pytest_django.fixtures import Settings

from apps.weather_site.services.links import weather_page_url

HOST = "weather.example.test"


@pytest.fixture(autouse=True)
def _site(settings: Settings) -> None:
    """Give the main site a known base URL."""
    settings.SITE_BASE_URL = "https://snowdesk.example.test"


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_at_the_path_it_is_on_the_main_site(settings: Settings, scheme: str) -> None:
    """At /weather/ the scheme is SITE_BASE_URL's, whatever is passed."""
    settings.WEATHER_SITE_AT_PATH = True
    settings.WEATHER_HOST = HOST
    assert weather_page_url(scheme) == "https://snowdesk.example.test/weather/"


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_on_the_weather_host_it_is_the_host_root(
    settings: Settings, scheme: str
) -> None:
    """On its own host the page is the root, in the scheme passed."""
    settings.WEATHER_SITE_AT_PATH = False
    settings.WEATHER_HOST = HOST
    assert weather_page_url(scheme) == f"{scheme}://{HOST}/"


def test_with_no_weather_host_it_falls_back_to_the_main_site(
    settings: Settings,
) -> None:
    """No host and no path form: still a defined URL, on SITE_BASE_URL."""
    settings.WEATHER_SITE_AT_PATH = False
    settings.WEATHER_HOST = ""
    assert weather_page_url("http") == "https://snowdesk.example.test/weather/"
