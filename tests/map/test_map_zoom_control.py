"""
tests/map/test_map_zoom_control.py — the map's zoom control partial
(SNOW-1077).

``public/partials/_map_zoom_control.html`` renders empty on /map/, where
static/js/map_zoom_control.js fills it, and with values on the component
library at /_components/?slug=map-zoom-control. These cover both: the
empty state the script starts from, a filled variant, the tick's position
surviving a comma-decimal locale, and the library panel rendering.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils import translation

from apps.design_system._component_fixtures import (
    MAP_ZOOM_CONTROL_VARIANTS,
    _zoom_label_rows,
)
from tests.factories import UserFactory

PARTIAL = "public/partials/_map_zoom_control.html"


@pytest.fixture()
def staff_client(db: Any) -> Client:
    """Return a logged-in staff client carrying the HX-Request header."""
    user: User = UserFactory.create()
    client = Client()
    client.force_login(user)
    client.defaults["HTTP_HX_REQUEST"] = "true"
    return client


def _variant(caption_start: str) -> dict[str, Any]:
    """Return the library variant whose caption starts with ``caption_start``."""
    return next(
        v for v in MAP_ZOOM_CONTROL_VARIANTS if v["caption"].startswith(caption_start)
    )


def test_empty_render_is_a_closed_roundel_named_zoom_level() -> None:
    """With no context the roundel is unnamed by number and the flyout shut."""
    html = render_to_string(PARTIAL, {})
    assert "aria-label='Zoom level'" in html
    assert 'aria-expanded="false"' in html
    flyout = html[html.index('id="map-zoom-flyout"') :]
    assert "hidden" in flyout[: flyout.index(">")]
    # The script draws the ticks, and no DEBUG line without DEBUG.
    ticks = html[html.index("data-zoom-ticks") :]
    assert "<li" not in ticks[: ticks.index("</ol>")]
    assert "data-zoom-camera" not in html


def test_strings_template_carries_one_label_per_gate() -> None:
    """Each key window.pwaZoomGates publishes has a translatable label."""
    html = render_to_string(PARTIAL, {})
    for key in ("region_select", "ski_routes", "terrain_filter", "route_slopes"):
        assert f'data-string="gate-{key}"' in html
    assert 'data-string="toggle-label"' in html
    assert 'data-string="toggle-label-enlarged"' in html


def test_the_enlarged_variant_dashes_the_roundel_and_dots_the_track() -> None:
    """Past the basemap's z14 tiles the roundel says so and the track dots."""
    context = _variant("At z15")["context"]
    html = render_to_string(PARTIAL, context)
    toggle = html[html.index('id="map-zoom-toggle"') :]
    toggle = toggle[: toggle.index(">")]
    assert 'aria-label="Zoom level 15, enlarged"' in toggle
    assert "data-enlarged" in toggle
    track = html[html.index("data-zoom-enlarged-track") :]
    # z15 is 3/14 of the way down z18..z4.
    assert f"height: {round(3 / 14 * 100, 2)}%" in track[: track.index(">")]
    marker = html[html.index("data-zoom-marker") :]
    assert "data-enlarged" in marker[: marker.index(">")]


def test_below_the_tiles_maximum_nothing_reads_enlarged() -> None:
    """At z14.6 the map still draws its own tiles: solid ring, dotted track only above."""
    html = render_to_string(PARTIAL, _variant("At z14")["context"])
    toggle = html[html.index('id="map-zoom-toggle"') :]
    assert "data-enlarged" not in toggle[: toggle.index(">")]
    assert 'aria-label="Zoom level 14"' in toggle[: toggle.index(">")]


def test_an_empty_render_hides_the_dotted_track() -> None:
    """With no tile maximum known there is no dotted stretch."""
    html = render_to_string(PARTIAL, {})
    track = html[html.index("data-zoom-enlarged-track") :]
    assert "hidden" in track[: track.index(">")]


def test_a_filled_variant_names_the_zoom_and_draws_its_ticks() -> None:
    """The library's z12 variant: every feature named, and every level numbered."""
    context = _variant("At z12")["context"]
    html = render_to_string(PARTIAL, context)
    assert 'aria-label="Zoom level 12"' in html
    assert 'aria-expanded="true"' in html
    assert "Some features are only available at certain zoom levels." in html
    for name in (
        "Region selector",
        "SAC ski touring",
        "Steep terrain",
        "Route slope angle",
    ):
        assert name in html
    assert html.count('class="map-zoom-level"') == 15
    terrain = html[html.index('data-zoom-tick="terrain_filter"') :]
    assert "data-reached" in terrain[: terrain.index(">")]
    region = html[html.index('data-zoom-tick="region_select"') :]
    assert "data-reached" not in region[: region.index(">")]
    # Each row is a button aimed at its threshold, which reads its direction.
    assert 'data-zoom-target="10"' in region
    assert "≤10" in region
    assert "≥14" in html


def test_bound_variants_disable_the_matching_button() -> None:
    """+ is disabled at z18 and − at z4."""
    at_max = render_to_string(PARTIAL, _variant("At the maximum")["context"])
    plus = at_max[at_max.index('data-zoom-step="in"') :]
    assert "disabled" in plus[: plus.index(">")]
    at_min = render_to_string(PARTIAL, _variant("At the minimum")["context"])
    minus = at_min[at_min.index('data-zoom-step="out"') :]
    assert "disabled" in minus[: minus.index(">")]


def test_the_maximum_zoom_puts_the_marker_at_the_top() -> None:
    """At z18 the marker sits at ``top: 0.0%``, not the empty-render fallback."""
    html = render_to_string(PARTIAL, _variant("At the maximum")["context"])
    marker = html[html.index("data-zoom-marker") :]
    assert "top: 0.0%" in marker[: marker.index(">")]


def test_positions_are_not_localised() -> None:
    """A comma-decimal locale must not write ``top: 42,86%``."""
    context = _variant("At z12")["context"]
    with translation.override("de"):
        html = render_to_string(PARTIAL, context)
    assert "top: 42.86%" in html
    assert "42,86" not in html


def test_the_library_panel_renders(staff_client: Client) -> None:
    """Every variant renders on /_components/, in both themes."""
    response = staff_client.get(
        reverse("public:components_panel", kwargs={"slug": "map-zoom-control"})
    )
    assert response.status_code == 200
    body = response.content.decode()
    assert body.count('class="map-zoom-control-demo"') == 2 * len(
        MAP_ZOOM_CONTROL_VARIANTS
    )
    assert "Camera zoom 12.47" in body


def test_crowded_labels_are_spread_and_tied_to_their_levels() -> None:
    """z9–z11 crowd, so the labels fan out and a curve ties each back."""
    context = _variant("At z12")["context"]
    rows = [tick["row"] for tick in context["zoom_ticks"]]
    # ski_routes (z9), region_select and rest_zones (both z10), and
    # terrain_filter (z11) fan out 30px apart round the levels they want;
    # route_slopes (z14) has room, so it sits level with its gate.
    assert rows == [205.0, 145.0, 175.0, 115.0, 80.0]
    html = render_to_string(PARTIAL, context)
    assert html.count('class="map-zoom-connector"') == len(rows)
    assert 'style="top: 115.0px"' in html
    connector = html[html.index('data-zoom-connector="terrain_filter"') :]
    assert "data-reached" in connector[: connector.index(">")]
    assert 'd="M44 140 C77 140 77 115 104 115"' in connector


def test_a_label_with_room_has_a_straight_connector() -> None:
    """A lone gate's label sits level with it, so its curve is a straight line."""
    assert _zoom_label_rows([160.0, 80.0]) == [160.0, 80.0]
    assert _zoom_label_rows([160.0, 160.0]) == [145.0, 175.0]


def test_the_marker_reads_out_the_camera_to_one_decimal() -> None:
    """The marker carries the camera zoom, rounded down to one decimal (12.4 here)."""
    html = render_to_string(PARTIAL, _variant("At z12")["context"])
    value = html[html.index("data-zoom-marker-value") :]
    assert value[value.index(">") + 1 : value.index("<")] == "12.4"
