"""
tests/templates/includes/test_aspect_elevation.py — the shared aspect and
elevation component, ``includes/_aspect_elevation.html``.

One component for every surface that says where a problem is: the rose
and one line in the problem card, the rose beside a title and the line in
the Today card. Both cards draw it, so a surface cannot drift back to its
own format; its registry entry shows every branch.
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

PARTIAL = "includes/_aspect_elevation.html"


def render(**context: Any) -> str:
    """Render the component with ``context``."""
    return render_to_string(PARTIAL, context)


class TestComponent:
    """What the component draws."""

    def test_rose_and_line(self) -> None:
        """A problem with aspects draws the rose, then the one line."""
        html = render(
            aspects=["N", "NE", "E", "SE", "W", "NW"], elevation="above 2,600 m"
        )
        assert "<svg" in html
        assert "All but S, SW · above 2,600 m" in html
        assert 'data-testid="aspect-elevation-line"' in html

    def test_no_aspects_draws_no_rose(self) -> None:
        """An empty rose would read as "none", so none is drawn."""
        html = render(aspects=[], elevation="below the treeline")
        assert "<svg" not in html
        assert "below the treeline" in html

    def test_title_and_period(self) -> None:
        """The Today layout puts the title and period over the line."""
        html = render(aspects=["S"], elevation="", title="Wet snow", period="afternoon")
        assert "Wet snow · afternoon" in html
        line = re.search(r'data-testid="aspect-elevation-line"\s*>\s*(.*?)\s*<', html)
        assert line is not None and line.group(1) == "S"

    def test_titled_row_without_aspects_keeps_its_indent(self) -> None:
        """A titled row with no rose keeps a rose-wide spacer."""
        html = render(aspects=[], elevation="above 2,200 m", title="Wind slab")
        assert 'class="w-8 shrink-0"' in html

    @pytest.mark.parametrize(
        "variant", ASPECT_ELEVATION_VARIANTS, ids=lambda v: v["caption"]
    )
    def test_every_registry_variant_renders(self, variant: dict[str, Any]) -> None:
        """Each /_components/ state renders a line."""
        assert 'data-testid="aspect-elevation-line"' in render(**variant["context"])


class TestBothCardsUseIt:
    """The Today card and the problem card both write the one format."""

    def test_today_card(self) -> None:
        """The Today card's problem row reads through the component."""
        html = render_to_string(
            "includes/_today_card.html", TODAY_CARD_VARIANTS[0]["context"]
        )
        assert "N, NE, E · above 2,200 m" in html
        assert 'data-testid="aspect-elevation-line"' in html

    def test_problem_card(self) -> None:
        """The problem card's band row reads through the component."""
        html = render_to_string(
            "public/_rating_block.html", RATING_BLOCK_VARIANTS[0]["context"]
        )
        assert "All aspects · above 1,600 m" in html
        assert 'data-testid="aspect-elevation-line"' in html
