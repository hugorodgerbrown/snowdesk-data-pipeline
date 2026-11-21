"""
tests/design_system/test_route_time_fixtures.py — the component library's
SNOW-1537 states.

The new Route time line entry (recorded, planned, untimed), the route
rail's five eyebrows, the route profile's pause marks and the point
header's stop card: each registered, and each rendering what its caption
says, on its own panel.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse

from apps.design_system._component_fixtures import (
    ROUTE_PROFILE_VARIANTS,
    ROUTE_RAIL_VARIANTS,
    ROUTE_TIME_LINE_VARIANTS,
    STOP_POINT_CARD_VARIANTS,
)
from apps.design_system.design_tokens import LIBRARY_GROUPS, FoundationCategory
from tests.factories import UserFactory


@pytest.fixture()
def staff_client(db: Any) -> Client:
    """Return a logged-in staff client carrying the HX-Request header."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=True))
    client.defaults["HTTP_HX_REQUEST"] = "true"
    return client


def _category(slug: str) -> FoundationCategory:
    """Return the registry entry with ``slug``, failing when absent."""
    for group in LIBRARY_GROUPS:
        for category in group.categories:
            if category.slug == slug:
                return category
    raise AssertionError(f"no {slug} entry")


def _text(html: str) -> str:
    """Return an HTML fragment's text, whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class TestTheRegistry:
    """Each new state sits on the entry the scope names."""

    def test_the_time_line_has_its_own_entry(self) -> None:
        """Recorded, planned and untimed, on includes/_route_time_line.html."""
        entry = _category("route-time-line")
        assert entry.partial == "includes/_route_time_line.html"
        assert entry.variants == ROUTE_TIME_LINE_VARIANTS
        assert len(ROUTE_TIME_LINE_VARIANTS) == 3

    def test_the_rail_carries_the_five_eyebrows(self) -> None:
        """Every label kind, after the empty shell."""
        eyebrows = [v["context"].get("eyebrow") for v in ROUTE_RAIL_VARIANTS]
        assert eyebrows == [
            None,
            "Recorded · Suunto",
            "Recorded",
            "Uploaded · Planned",
            "SAC route · Planned",
            "Drawn · Planned",
        ]
        assert _category("route-rail").variants == ROUTE_RAIL_VARIANTS

    def test_the_profile_carries_a_pause_mark_state(self) -> None:
        """One state draws pause marks."""
        assert any("pause_marks" in v["context"] for v in ROUTE_PROFILE_VARIANTS)

    def test_the_point_card_carries_the_stop_card(self) -> None:
        """The stop state follows the terrain and lift states."""
        variants = _category("point-card").variants
        assert variants[-len(STOP_POINT_CARD_VARIANTS) :] == STOP_POINT_CARD_VARIANTS


class TestEachStateRenders:
    """What each fixture renders."""

    def test_the_time_line_states(self) -> None:
        """Recorded and planned read in full; untimed is hidden and empty."""
        recorded, planned, untimed = (
            render_to_string("includes/_route_time_line.html", v["context"])
            for v in ROUTE_TIME_LINE_VARIANTS
        )
        assert _text(recorded) == "Time 4h25m total · 2h11m moving"
        assert _text(planned) == "Time ≈5h30m estimated"
        assert _text(untimed) == "Time"
        assert re.search(r"<p\b[^>]*\shidden\s", untimed)

    @pytest.mark.parametrize(
        "variant", ROUTE_RAIL_VARIANTS[1:], ids=lambda v: v["context"]["eyebrow"]
    )
    def test_each_eyebrow(self, variant: dict[str, Any]) -> None:
        """The rail's kind line reads the fixture's label."""
        html = render_to_string("includes/_route_rail.html", variant["context"])
        eyebrow = re.search(r'id="route-rail-eyebrow"[^>]*>([^<]*)<', html)
        assert eyebrow is not None
        assert eyebrow.group(1).strip() == variant["context"]["eyebrow"]

    def test_the_pause_marks(self) -> None:
        """Each mark is placed where the fixture says, the template kept."""
        (variant,) = [
            v for v in ROUTE_PROFILE_VARIANTS if "pause_marks" in v["context"]
        ]
        html = render_to_string("includes/_route_profile.html", variant["context"])
        holder = html.split("<template", 1)[0]
        assert holder.count("data-route-profile-stop") == 2
        assert "left: 28%; top: 40%" in holder
        assert "data-route-profile-stop-template" in html

    def test_the_clone_template_and_the_library_share_one_mark(self) -> None:
        """One partial: the same markup, the library's placed, the clone not."""
        (variant,) = [
            v for v in ROUTE_PROFILE_VARIANTS if "pause_marks" in v["context"]
        ]
        html = render_to_string("includes/_route_profile.html", variant["context"])
        placed = re.search(r"<span\s+data-route-profile-stop\b[^>]*>", html)
        clone = re.search(
            r"<template data-route-profile-stop-template>\s*(<span[^>]*>)", html
        )
        assert placed is not None
        assert clone is not None
        unplaced = re.sub(r'\s*style="[^"]*"', "", placed.group(0))
        assert unplaced.split() == clone.group(1).split()
        assert "style=" not in clone.group(1)

    def test_no_pause_marks_by_default(self) -> None:
        """The profile draws none until a route with stops is drawn."""
        html = render_to_string("includes/_route_profile.html", {})
        assert html.split("<template", 1)[0].count("data-route-profile-stop") == 0

    def test_the_stop_card(self) -> None:
        """The stop state reads "Stop" and its duration."""
        (variant,) = STOP_POINT_CARD_VARIANTS
        html = render_to_string("includes/_route_point_card.html", variant["context"])
        assert 'data-route-point-card-state="stop"' in html
        stop = re.search(r"<div\s+data-route-point-card-stop\b.*?</div>", html, re.S)
        assert stop is not None
        assert _text(stop.group(0)) == "Stop 0h20m"


@pytest.mark.django_db
@pytest.mark.parametrize("slug", ["route-time-line", "route-rail", "route-profile"])
def test_the_panels_render(staff_client: Client, slug: str) -> None:
    """Each panel the new states sit on renders for staff."""
    response = staff_client.get(
        reverse("public:components_panel", kwargs={"slug": slug})
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_the_point_card_panel_shows_the_stop(staff_client: Client) -> None:
    """The stop card's state is on the point header's panel."""
    response = staff_client.get(
        reverse("public:components_panel", kwargs={"slug": "point-card"})
    )
    assert response.status_code == 200
    assert 'data-route-point-card-state="stop"' in response.content.decode()
