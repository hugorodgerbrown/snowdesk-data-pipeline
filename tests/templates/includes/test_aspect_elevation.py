"""
tests/templates/includes/test_aspect_elevation.py — the shared aspect and
elevation component, ``includes/_aspect_elevation.html``.

One component for every surface that says where a problem is: the rose
beside its words, then the elevation icon beside the band. The Today card
and the problem card both draw it, so neither can drift back to its own
format or drop an icon; its registry entry shows every branch.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.template.loader import render_to_string

from apps.design_system._component_fixtures import (
    ASPECT_ELEVATION_VARIANTS,
    RATING_BLOCK_VARIANTS,
    TODAY_CARD_VARIANTS,
)
from apps.public.bulletin_panels import ElevationBounds

PARTIAL = "includes/_aspect_elevation.html"
ABOVE_2600 = ElevationBounds(
    lower="2600", upper="", display="above 2,600 m", bound_type="LOWER"
)


def render(**context: Any) -> str:
    """Render the component with ``context``."""
    return render_to_string(PARTIAL, context)


def half(html: str, testid: str) -> str:
    """Return the markup of one half (aspects or band) of the row."""
    match = re.search(
        rf'<span[^>]*data-testid="{testid}"[^>]*>(.*?)</span>\s*</span>', html, re.S
    )
    assert match is not None, testid
    return match.group(1)


class TestComponent:
    """What the component draws."""

    def test_each_icon_sits_beside_its_words(self) -> None:
        """The rose carries the aspects; the mountain carries the band."""
        html = render(aspects=["N", "NE", "E", "SE", "W", "NW"], elevation=ABOVE_2600)
        aspects = half(html, "aspect-elevation-aspects")
        band = half(html, "aspect-elevation-band")
        assert 'aria-label="Aspects:' in aspects and "All but S, SW" in aspects
        assert "Elevation: above lower bound" in band and "above 2,600 m" in band

    def test_no_aspects_draws_no_rose(self) -> None:
        """An empty rose would read as "none", so none is drawn."""
        html = render(aspects=[], elevation=ABOVE_2600)
        assert "aspect-elevation-aspects" not in html
        assert "above 2,600 m" in html

    def test_no_band_draws_no_mountain(self) -> None:
        """A problem with no band shows only the rose and its words."""
        html = render(aspects=["N"], elevation=None)
        assert "aspect-elevation-band" not in html
        assert "Elevation:" not in html

    def test_title_and_period_sit_above_the_row(self) -> None:
        """The Today layout puts the title and period above the icons."""
        html = render(
            aspects=["S"], elevation=ABOVE_2600, title="Wet snow", period="afternoon"
        )
        assert re.search(r"Wet snow\s*· afternoon", html)
        assert html.index("Wet snow") < html.index('data-testid="aspect-elevation"')

    @pytest.mark.parametrize(
        "variant", ASPECT_ELEVATION_VARIANTS, ids=lambda v: v["caption"]
    )
    def test_every_registry_variant_renders(self, variant: dict[str, Any]) -> None:
        """Each /_components/ state renders the row."""
        assert 'data-testid="aspect-elevation"' in render(**variant["context"])


class TestBothCardsUseIt:
    """The Today card and the problem card both draw both icons."""

    def test_today_card(self) -> None:
        """The Today card's problem row has the rose and the mountain."""
        html = render_to_string(
            "includes/_today_card.html", TODAY_CARD_VARIANTS[0]["context"]
        )
        assert "N, NE, E" in half(html, "aspect-elevation-aspects")
        assert "above 2,200 m" in half(html, "aspect-elevation-band")

    def test_problem_card(self) -> None:
        """The problem card's band row has the rose and the mountain."""
        html = render_to_string(
            "public/_rating_block.html", RATING_BLOCK_VARIANTS[0]["context"]
        )
        assert "All aspects" in half(html, "aspect-elevation-aspects")
        assert "above 1,600 m" in half(html, "aspect-elevation-band")
