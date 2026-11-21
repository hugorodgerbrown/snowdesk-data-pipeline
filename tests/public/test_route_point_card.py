"""
tests/public/test_route_point_card.py — the point header's partial, its
place in the route panel and its registry entry (SNOW-1064, SNOW-1068).

The partial renders hidden with every hook route_point_card.js reads and a
strings template carrying every word the header says; the map page renders
it inside the route panel's identity block, between the title and the
meta line it replaces, and loads its scripts before the rail's, which
attaches it; the registry at /_components/ shows every headline family.
What the header says for a point is tests/js/test_route_point_card_core.js's.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse

from apps.design_system._component_fixtures import (
    LIFT_POINT_CARD_VARIANTS,
    POINT_CARD_VARIANTS,
    STOP_POINT_CARD_VARIANTS,
)
from tests.factories import UserFactory


@pytest.fixture()
def staff_client(db: Any) -> Client:
    """Return a logged-in staff client carrying the HX-Request header."""
    user: User = UserFactory.create(is_staff=True)
    client = Client()
    client.force_login(user)
    client.defaults["HTTP_HX_REQUEST"] = "true"
    return client


def test_the_partial_renders_shown_with_every_hook() -> None:
    """With no context the header is the map's: every hook, not hidden.

    2026-10-18: it shows unlit with no point (route_point_card.js), so the
    phone sheet's HALF state has something to show before a tap.
    """
    body = render_to_string("includes/_route_point_card.html", {})
    assert 'id="route-point-card"' in body
    assert not re.search(
        r"<div[^>]*\sdata-route-point-card(?=[\s>])[^>]*\shidden[\s>]", body
    )
    for hook in (
        "data-route-point-card-wheel",
        "data-route-point-card-headline",
        "data-route-point-card-ground",
    ):
        assert hook in body
    # SNOW-1068: no card chrome and no × of its own — the panel has both.
    assert "rounded-card" not in body.split("<template")[0]
    # The one glyph is the terrain slope line's chevron (SNOW-1146).
    markup = body.split("<template")[0]
    assert "_icon_close" not in body and markup.count("<svg") == 1
    assert "route-terrain-chevron" in markup


def test_the_terrain_slope_line_reveals_the_terrain_data() -> None:
    """SNOW-1146: the line is a button controlling the panel's terrain data."""
    body = render_to_string("includes/_route_point_card.html", {})
    button = re.search(
        r"<button[^>]*data-route-terrain-toggle[^>]*>(.*?)</button>", body, re.S
    )
    assert button is not None
    assert 'aria-expanded="false"' in button.group(0)
    assert 'aria-controls="route-rail-terrain"' in button.group(0)
    assert "data-route-point-card-ground" in button.group(1)


def test_the_component_library_header_has_no_toggle() -> None:
    """The static header runs no JS, so it gets the plain line."""
    body = render_to_string("includes/_route_point_card.html", {"static": True})
    assert "data-route-terrain-toggle" not in body
    assert "data-route-point-card-ground" in body


def test_the_wheel_is_the_button_that_clears_the_point() -> None:
    """2026-10-02: pressing the wheel clears the point and keeps the route."""
    body = render_to_string("includes/_route_point_card.html", {})
    button = re.search(
        r"<button[^>]*data-route-point-card-clear[^>]*>(.*?)</button>", body, re.S
    )
    assert button is not None
    assert 'type="button"' in button.group(0)
    assert 'aria-label="Clear the point"' in button.group(0)
    assert "data-route-point-card-wheel" in button.group(1)


def test_the_partial_carries_every_word_in_its_strings_template() -> None:
    """Every key route_point_card.js reads renders under the template id."""
    body = render_to_string("includes/_route_point_card.html", {})
    assert '<template id="route-point-card-strings-template">' in body
    keys = (
        [
            "label",
            "join",
            "label-join",
            "heading-pair",
            "label-heading-pair",
        ]
        + [f"compass-{n}" for n in range(8)]
        + [f"kind-{k}" for k in ("ascent", "descent", "traverse", "fall-line")]
        + ["headline-level", "headline-no-height", "with-band", "label-with-band"]
        + [f"band-{b}" for b in ("under", "range", "over")]
        + [f"label-band-{b}" for b in ("under", "range", "over")]
        + [
            f"ground-{g}"
            for g in (
                "flat",
                "moderate",
                "steep",
                "very-steep",
                "extremely-steep",
                "unknown",
                "falling-left",
                "falling-right",
                "falling-left-then-right",
                "falling-right-then-left",
            )
        ]
    )
    for key in keys:
        assert f'data-string="{key}"' in body, key
    # SNOW-1094: the kinds that restated the card are gone.
    assert 'data-string="kind-turn"' not in body
    assert 'data-string="kind-switchback"' not in body


def test_each_line_carries_its_label() -> None:
    """Skier's track labels the headline and Terrain slope the ground.

    SNOW-1094 added the labels; 2026-10-19 named whose track and which
    slope, so the two lines cannot be read as one scale.
    """
    body = html.unescape(render_to_string("includes/_route_point_card.html", {}))
    card = body.split("<template", 1)[0]
    terms = re.findall(r"<dt[^>]*>\s*([^<]+?)\s*</dt>", card)
    assert terms == ["Skier's track", "Terrain slope"]
    # The lines are the live region, read whole with their labels.
    dl = re.search(r"<dl[^>]*>", card)
    assert dl is not None
    assert 'aria-live="polite"' in dl.group(0)
    assert 'aria-atomic="true"' in dl.group(0)
    # One live region per state: the terrain lines, the lift card that
    # stands in for them on a lift ride (SNOW-994), and the stop card for a
    # stop selected on the profile (SNOW-1537).
    assert card.count("aria-live") == 3
    assert card.index("Skier's track") < card.index("data-route-point-card-headline")
    assert card.index("data-route-point-card-headline") < card.index("Terrain slope")
    assert card.index("Terrain slope") < card.index("data-route-point-card-ground")
    template = body.split("<template", 1)[1]
    assert "Skier's track: %(headline)s; Terrain slope: %(ground)s" in template


def test_a_filled_card_shows_its_two_lines() -> None:
    """The library's filled state renders the lines and a wheel host."""
    body = render_to_string(
        "includes/_route_point_card.html",
        {
            "static": True,
            "state_json": json.dumps({"track": [2], "gradeDeg": -37}),
            "headline": "E · Very stiff fall line",
            "ground": "Extremely steep",
        },
    )
    assert 'id="route-point-card"' not in body
    assert "E · Very stiff fall line" in body
    assert "Extremely steep" in body
    assert "data-aspect-wheel" in body


@pytest.mark.django_db
def test_the_map_page_renders_the_header_under_the_profile() -> None:
    """2026-10-18: the header follows the profile and its hint, at HALF.

    It used to take the title and meta line's place; now the route's
    header stays and the point is read under the profile, which is the
    phone sheet's second state.
    """
    body = Client().get(reverse("public:map")).content.decode()
    assert body.count('id="route-point-card"') == 1
    panel = body.split('id="route-rail"', 1)[1].split("</section>", 1)[0]
    assert (
        panel.index("data-route-rail-meta")
        < panel.index("data-route-rail-lane")
        < panel.index("data-route-rail-hint")
        < panel.index("data-sheet-half")
        < panel.index('id="route-point-card"')
    )
    # SNOW-1351: the hint is HALF's marker while it shows, ahead of the
    # header's, so a phone sheet with no point stops under the hint.
    hint = panel.split("data-route-rail-hint", 1)[1].split(">", 1)[0]
    assert 'data-sheet-half="fit"' in hint
    positions = [
        body.index("js/aspect_wheel_core"),
        body.index("js/route_point_card_core"),
        body.index("js/route_point_card."),
        body.index("js/route_rail."),
    ]
    assert positions == sorted(positions)


def test_the_fixtures_cover_every_family() -> None:
    """Each kind, a turning heading, a side, both sides, flat and no terrain."""
    headlines = [v["context"]["headline"] for v in POINT_CARD_VARIANTS]
    assert all(headlines)
    joined = " | ".join(headlines)
    for phrase in (
        "· Fall line · ",
        "· Traverse · ",
        "· Ascent · ",
        "· Descent · ",
        "· Traverse · under 5°",
        "· Level |",
        " → ",
    ):
        assert phrase in joined + " |", phrase
    for gone in ("turn", "switchback", "•"):
        assert gone not in joined, gone
    grounds = {v["context"]["ground"] for v in POINT_CARD_VARIANTS}
    assert {"Flat · under 5°", "No terrain data"} <= grounds
    assert not any("slope" in g for g in grounds)
    assert any(g.endswith("falling skier's left") for g in grounds)
    assert any(", then " in g for g in grounds)
    # A turning segment whose two ends agree names one side (SNOW-1094).
    turning = [
        v["context"]["ground"]
        for v in POINT_CARD_VARIANTS
        if " → " in v["context"]["headline"]
    ]
    assert any(g.startswith("Steep · 30–35°, falling skier's left") for g in turning)


def test_the_registry_panel_renders_every_state(staff_client: Client) -> None:
    """The panel renders each variant's card in each theme."""
    response = staff_client.get(
        reverse("public:components_panel", kwargs={"slug": "point-card"})
    )
    assert response.status_code == 200
    body = response.content.decode()
    states = (
        len(POINT_CARD_VARIANTS)
        + len(LIFT_POINT_CARD_VARIANTS)
        + len(STOP_POINT_CARD_VARIANTS)
    )
    assert body.count("data-route-point-card-headline") == 2 * states
    assert "S → NE · Ascent · 10–15°" in body
    # SNOW-994: the lift states, after the terrain ones.
    assert "Lift · Gondola" in body


def test_the_lift_card_is_hidden_until_a_ride_and_shown_for_one() -> None:
    """SNOW-994: the lift hooks are hidden until a ride, shown for one.

    The library's lift state shows its two lines with the terrain parts
    invisible, so the slot keeps their height.
    """
    body = render_to_string("includes/_route_point_card.html", {})
    card = body.split("<template", 1)[0]
    lift = re.search(r"<div[^>]*data-route-point-card-lift[^>]*>", card)
    assert lift is not None
    assert re.search(r"\shidden[\s>]", lift.group(0))
    for hook in (
        "data-route-point-card-terrain",
        "data-route-point-card-lift-title",
        "data-route-point-card-lift-detail",
    ):
        assert hook in card
    template = body.split("<template", 1)[1]
    for key in ("lift", "lift-with-kind", "lift-gondola", "lift-rise", "lift-duration"):
        assert f'data-string="{key}"' in template

    shown = html.unescape(
        render_to_string(
            "includes/_route_point_card.html",
            {
                "static": True,
                "lift_title": "Lift · Gondola",
                "lift_detail": "1,520 m → 2,210 m · 0h06m",
            },
        )
    ).split("<template", 1)[0]
    lift = re.search(r"<div[^>]*data-route-point-card-lift[^>]*>", shown)
    assert lift is not None
    assert not re.search(r"\shidden[\s>]", lift.group(0))
    assert "Lift · Gondola" in shown
    assert "1,520 m → 2,210 m · 0h06m" in shown
    terrain = re.search(r"<dl[^>]*>", shown)
    assert terrain is not None
    assert "invisible" in terrain.group(0)


def test_the_card_ships_unlit_with_the_stop_card_hidden() -> None:
    """SNOW-1537: the slot's state is on the card; the stop card waits."""
    body = render_to_string("includes/_route_point_card.html", {})

    assert 'data-route-point-card-state="unlit"' in body
    stop = re.search(r"<div\s+data-route-point-card-stop\b[^>]*>", body)
    assert stop is not None
    assert re.search(r"\shidden\s", stop.group(0))


def test_the_stop_card_stands_over_the_terrain() -> None:
    """SNOW-1537: "Stop" and its duration, the terrain parts invisible."""
    body = html.unescape(
        render_to_string(
            "includes/_route_point_card.html",
            {"static": True, "stop_detail": "0h20m"},
        )
    )
    card = body.split("<template", 1)[0]

    assert 'data-route-point-card-state="stop"' in card
    stop = re.search(r"<div\s+data-route-point-card-stop\b.*", card, re.S)
    assert stop is not None
    assert " ".join(re.sub(r"<[^>]+>", " ", stop.group(0)).split()) == "Stop 0h20m"
    terrain = re.search(r"<dl[^>]*data-route-point-card-terrain[^>]*>", card)
    assert terrain is not None
    assert "invisible" in terrain.group(0)


def test_the_stop_card_strings_are_rendered() -> None:
    """SNOW-1537: the words route_point_card.js writes on a stop."""
    body = html.unescape(render_to_string("includes/_route_point_card.html", {}))

    assert '<span data-string="stop">Stop</span>' in body
    assert '<span data-string="stop-duration">%(hours)sh%(minutes)sm</span>' in body
