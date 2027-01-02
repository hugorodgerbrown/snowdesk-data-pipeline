"""
tests/public/test_forecast_accuracy.py — Tests for /forecast-accuracy/ (SNOW-1797).

Covers:

  * The page renders for an anonymous user with its title.
  * The intro names the December 2026 snapshot and its sources.
  * Both sections render, each with its chart as an SVG with an accessible
    label, and each with its one-line takeaway.
  * The "How sure" note says the page will update from measured snow.
  * It loads no htmx: it renders no ``hx-*`` attribute.
"""

from __future__ import annotations

import re

import pytest
from django.test import Client
from django.urls import reverse

pytestmark = pytest.mark.django_db


def _page() -> str:
    """Return the rendered page."""
    response = Client().get(reverse("public:forecast_accuracy"))
    assert response.status_code == 200
    return response.content.decode()


def _section(html: str, testid: str) -> str:
    """Return the element marked with ``testid``, up to its closing section."""
    start = html.index(f'data-testid="{testid}"')
    return html[start : html.index("</section>", start)]


def _text(html: str) -> str:
    """Return ``html`` with tags stripped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_page_renders_its_title() -> None:
    """The h1 asks the question the link asks."""
    html = _page()
    assert "How accurate are snow forecasts?" in html
    assert 'data-testid="accuracy-heading"' in html


def test_intro_names_the_december_snapshot() -> None:
    """The intro dates the snapshot and names its sources."""
    intro = _text(
        _page().split('data-testid="accuracy-intro"', 1)[1].split("</p>", 1)[0]
    )
    assert "December 2026" in intro
    assert "740 high-Alps points" in intro
    assert "132 SLF measuring stations" in intro


@pytest.mark.parametrize(
    ("section", "chart"),
    [
        ("accuracy-forecast", "accuracy-chart-forecast"),
        ("accuracy-measured", "accuracy-chart-measured"),
    ],
)
def test_each_section_has_its_chart(section: str, chart: str) -> None:
    """Each section draws an SVG chart with a spoken label."""
    body = _section(_page(), section)
    svg = body.split(f'data-testid="{chart}"', 1)
    assert len(svg) == 2
    tag = body[body.rindex("<svg", 0, body.index(f'data-testid="{chart}"')) :]
    assert 'role="img"' in tag.split(">", 1)[0]
    assert 'aria-label="' in tag.split(">", 1)[0]


def test_forecast_takeaway() -> None:
    """The first chart's takeaway: half to two-thirds falls 3-6 days out."""
    body = _text(_section(_page(), "accuracy-forecast"))
    assert "About half to two-thirds of what's shown 3–6 days out falls" in body
    assert "three-quarters the day before" in body


def test_measured_takeaway() -> None:
    """The second chart's takeaway: Christmas came late and half the size."""
    body = _text(_section(_page(), "accuracy-measured"))
    assert "Christmas came a day late and half the size." in body
    assert "one day out said 27 cm; 18 cm fell" in body


def test_how_sure_note() -> None:
    """The note hedges the sample and promises measured updates."""
    body = _text(_section(_page(), "accuracy-how-sure"))
    assert "How sure" in body
    assert "about four storms" in body
    assert "will update this page from it" in body


def test_page_loads_no_htmx() -> None:
    """A static page: no hx-* attributes."""
    assert "hx-" not in _page()
