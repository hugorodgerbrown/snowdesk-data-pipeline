"""
tests/public/test_route_rail.py — the route panel as the map page ships it
(SNOW-1018; one rail since SNOW-1065, pinned top-left since SNOW-1068).

What the page carries before any route is open: the rail itself, hidden and
inside ``#map``, one column — the name, the meta line, the profile — its
eyebrow, its strings template (the meta line's strings byte for byte the
routes panel's, so one route reads the same in both), its actions as ONE
``[data-overflow-menu]`` rather than loose icons (design-system rule 5) —
Terrain first, then the routes row's four in its order — its own × close,
a pending share's claim slot, no trace of rail two or its staff debug rail,
and the scripts that fill it, in order. What the rail does once open is
tests/js/test_route_rail.js's.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from waffle.testutils import override_flag

from apps.routes.models import Route
from apps.suunto.models import SuuntoConnection
from tests.factories import RouteFactory, UserFactory
from tests.suunto.factories import SuuntoConnectionFactory

# The rail's own markup: from its opening tag to the end of the section.
_RAIL_RE = re.compile(r'<section\s+id="route-rail".*?</section>', re.S)
# The overflow menu's item list inside it.
_MENU_RE = re.compile(r'<ul\s+id="route-rail-menu".*?</ul>', re.S)


def _home(client: Client) -> str:
    """Render the homepage and return its decoded body.

    Args:
        client: The Django test client.

    Returns:
        The page's HTML.

    """
    response = client.get(reverse("public:map"))
    assert response.status_code == 200
    return response.content.decode()


def _rail(body: str) -> str:
    """Return the rail section's markup, failing if it is absent.

    Args:
        body: A rendered page or partial.

    Returns:
        The ``#route-rail`` section's HTML.

    """
    match = _RAIL_RE.search(body)
    assert match is not None
    return match.group(0)


def _opening_tag(rail: str) -> str:
    """Return the rail's own opening tag.

    Args:
        rail: The section's HTML.

    Returns:
        Everything up to the first ``>``.

    """
    return rail[: rail.index(">") + 1]


@pytest.mark.django_db
class TestTheRailShipsWithTheMap:
    """The rail is on the map page, hidden, for every visitor."""

    def test_the_rail_is_inside_the_map_and_hidden(self, client: Client) -> None:
        """Inside #map, so a press on it is not a click outside the sheet.

        The first toast after the map's closing tag is the marker for
        "after #map": the rail has to sit before it.
        """
        page = _home(client)
        rail_at = page.index('id="route-rail"')

        assert re.search(r"\shidden\s", _opening_tag(_rail(page)))
        assert (
            page.index('id="map"')
            < rail_at
            < page.index('id="map-offline-toast-layer"')
        )

    def test_it_carries_the_eyebrow(self, client: Client) -> None:
        """The identity block opens with the ``Route`` eyebrow (SNOW-1045)."""
        rail = _rail(_home(client))

        eyebrow = re.search(r'<p\b[^>]*id="route-rail-eyebrow"[^>]*>\s*Route\s*<', rail)
        assert eyebrow is not None
        assert 'data-testid="sheet-kind"' in eyebrow.group(0)

    def test_the_header_is_every_object_sheets(self, client: Client) -> None:
        """SNOW-1524: tile, kind label, the menu and × on one row; then name and detail.

        2026-11-26: the name and its detail line moved under the row, at the
        panel's full width, so a long SAC name no longer wraps to three lines
        between the tile and the controls.
        """
        rail = _rail(_home(client))

        assert 'data-testid="route-tile"' in rail
        assert (
            rail.index('data-testid="route-tile"')
            < rail.index('id="route-rail-eyebrow"')
            < rail.index("data-overflow-menu")
            < rail.index("data-route-rail-close")
            < rail.index("data-route-rail-name")
            < rail.index("data-route-rail-meta")
        )
        title = re.search(r"<h2\b[^>]*data-route-rail-title[^>]*>", rail)
        assert title is not None
        assert "text-lg" in title.group(0)

    def test_it_opens_at_half(self, client: Client) -> None:
        """SNOW-1524: every object sheet opens at half; the route's did."""
        assert 'data-detent-initial="half"' in _opening_tag(_rail(_home(client)))

    def test_the_meta_line_is_not_its_own_peek(self, client: Client) -> None:
        """SNOW-1524: the rail peeks at the shared height, like every sheet."""
        meta = re.search(r"<p\b[^>]*data-route-rail-meta[^>]*>", _rail(_home(client)))
        assert meta is not None
        assert "data-sheet-peek" not in meta.group(0)

    def test_it_is_one_column_name_meta_then_profile(self, client: Client) -> None:
        """SNOW-1065: one layout at every width — title, subtitle, lane."""
        rail = _rail(_home(client))

        assert "sm:grid-cols-" not in _opening_tag(rail)
        assert (
            rail.index("data-route-rail-name")
            < rail.index("data-route-rail-meta")
            < rail.index("data-route-rail-lane")
        )
        # Leg selection, and the title's " • Leg 3", went on 2026-10-02.
        assert "data-route-rail-leg" not in rail
        # The two figure lines SNOW-1045 gave it, and their steep figure.
        assert "data-route-rail-vertical" not in rail
        assert "data-route-rail-horizontal" not in rail

    def test_it_carries_its_strings_template(self, client: Client) -> None:
        """Every user-facing string route_rail.js writes comes from here."""
        rail = _rail(_home(client))
        block = re.search(
            r'<template id="route-rail-strings-template">(.*?)</template>',
            rail,
            re.S,
        )
        assert block is not None
        keys = set(re.findall(r'data-string="([^"]+)"', block.group(1)))

        assert {
            "unit-m",
            "unit-km",
            "meta-km",
            "meta-both",
            "meta-ascent",
            "meta-descent",
            "meta-hm",
            "meta-duration",
        } <= keys
        assert keys.isdisjoint(
            {"leg-climb", "leg-descent", "leg-suffix", "point-eyebrow"}
        )
        assert keys.isdisjoint(
            {"route-ascend", "route-descend", "route-length", "route-steep"}
        )

    def test_its_meta_strings_are_the_routes_panels(self, client: Client) -> None:
        """The rail's subtitle matches the routes list's line for a route.

        The rail formats in JavaScript from the strings rendered here; the
        panel renders server-side with the same msgids. Each rail string,
        with its placeholders filled from a route's own figures, must read
        exactly as the panel's row does for that route.
        """
        rail = _rail(_home(client))
        strings = {
            key: " ".join(value.split())
            for key, value in re.findall(
                r'data-string="(meta-[^"]+)"\s*>(.*?)</span>', rail, re.S
            )
        }
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user,
            distance_m=12900,
            ascent_m=337,
            descent_m=1906,
            started_at=datetime(2026, 2, 1, 8, 0, tzinfo=UTC),
            finished_at=datetime(2026, 2, 1, 10, 51, tzinfo=UTC),
        )
        ascent, descent = route.climb
        figures = strings["meta-both"] % {
            "km": "12.9",
            "ascent": f"{ascent:.0f}",
            "descent": f"{descent:.0f}",
        }
        row = render_to_string("routes/partials/_route.html", {"route": route})

        assert figures == f"12.9km · {ascent:.0f}m ↑ · {descent:.0f}m ↓"
        assert figures in " ".join(row.split())
        # SNOW-1568: a route's row carries no time; a trip's sheet keeps it.
        assert "2h51m" not in row
        assert (
            strings["meta-duration"]
            % {
                "figures": figures,
                "duration": strings["meta-hm"] % {"hours": "2", "minutes": "51"},
            }
            == f"{figures} · 2h51m"
        )

    def test_the_endpoints_are_templated_on_the_uuid(self, client: Client) -> None:
        """The script addresses whichever route is open by substitution."""
        tag = _opening_tag(_rail(_home(client)))

        for attribute in (
            "data-route-rename-url-template",
            "data-route-share-url-template",
            # SNOW-1733: Share line's Stop sharing.
            "data-route-stop-url-template",
            "data-route-delete-url-template",
        ):
            value = re.search(rf'{attribute}="([^"]*)"', tag)
            assert value is not None
            assert "__UUID__" in value.group(1)
        assert f'data-route-plan-trip-url="{reverse("trips:new")}"' in tag

    def test_the_scripts_load_cursor_then_cores_then_rail(self, client: Client) -> None:
        """The rail reads its cores and the point card's, which load first."""
        page = _home(client)
        order = [
            page.index(f"js/{name}")
            for name in (
                "route_cursor_core.js",
                "route_rail_core.js",
                "route_profile.js",
                "route_point_card.js",
                "route_rail.js",
                "route_leader_core.js",
                "route_leader.js",
            )
        ]

        assert order == sorted(order)
        for gone in (
            "bank_ribbon_core.js",
            "route_rail_two_core.js",
            "route_rail_two.js",
        ):
            assert f"js/{gone}" not in page


@pytest.mark.django_db
class TestRailTwoIsGone:
    """SNOW-1065 retired rail two and the staff debug rail drawn in it."""

    @pytest.mark.parametrize("staff", [False, True])
    def test_no_rail_two_markup_for_anyone(self, client: Client, staff: bool) -> None:
        """No row, no strings template, no window — staff included."""
        client.force_login(UserFactory.create(is_staff=staff))
        rail = _rail(_home(client))

        assert "data-route-rail-two" not in rail
        assert "route-rail-two-strings-template" not in rail
        assert "data-route-rail-window" not in rail

    @pytest.mark.parametrize("staff", [False, True])
    def test_the_terrain_data_is_everyones(self, client: Client, staff: bool) -> None:
        """SNOW-1146 opens SNOW-1099's staff debug readout to every user.

        FULL is among everyone's detents, the data and its toggle render,
        and the rows come from the owner-scoped routes:terrain, not the
        staff terrain page.
        """
        client.force_login(UserFactory.create(is_staff=staff))
        rail = _rail(_home(client))

        assert 'data-detents="peek,half,full"' in rail
        assert 'id="route-rail-terrain"' in rail
        assert "data-route-terrain-toggle" in rail
        assert 'aria-controls="route-rail-terrain"' in rail
        nil = "00000000-0000-0000-0000-000000000000"
        terrain_url = reverse("routes:terrain", kwargs={"uuid": nil})
        assert f'data-route-terrain-url-template="{terrain_url}"' in rail
        assert "/_route-terrain/" not in rail

    def test_banking_is_left_out(self, client: Client) -> None:
        """Banking went with the staff readout; the segment index replaced it."""
        client.force_login(UserFactory.create())
        rail = _rail(_home(client))

        assert 'data-route-terrain-field="bank"' not in rail
        assert 'data-route-terrain-field="sample"' in rail

    def test_the_staff_terrain_json_stays(self, client: Client) -> None:
        """The staff terrain page keeps its JSON, for scripts."""
        client.force_login(UserFactory.create(is_staff=True))
        route = RouteFactory.create()

        response = client.get(
            reverse("public:route_terrain", kwargs={"route_uuid": route.uuid})
            + "?format=json"
        )

        assert response.status_code == 200
        assert "rows" in response.json()


@pytest.mark.django_db
class TestTheActionsAreAMenu:
    """Four actions in a restricted area collapse into one "…" menu."""

    def test_the_actions_are_one_overflow_menu(self, client: Client) -> None:
        """One menu, and every action inside it — none loose beside it."""
        client.force_login(UserFactory.create())
        rail = _rail(_home(client))
        menu = _MENU_RE.search(rail)

        assert rail.count("data-overflow-menu") == 1
        assert menu is not None
        outside = rail.replace(menu.group(0), "")
        for hook in (
            "data-route-rail-plan-trip",
            "data-route-rail-share",
            "data-route-rename",
            "data-route-rail-delete",
        ):
            # Followed by `=`, space or `>`, so the section's own
            # ``data-route-rename-url-template`` is not read as the item.
            exact = re.compile(rf"{hook}(?=[\s=>])")
            assert exact.search(menu.group(0))
            assert not exact.search(outside)

    def test_no_bullseye_beside_the_menu(self, client: Client) -> None:
        """SNOW-1524: the header holds one action; Zoom to route is in the menu."""
        rail = _rail(_home(client))
        menu = _MENU_RE.search(rail)
        assert menu is not None

        outside = rail.replace(menu.group(0), "")
        assert "data-route-rail-centre" not in outside
        assert "data-route-rail-centre" in menu.group(0)

    def test_zoom_items_lead_the_menu_for_everyone(self, client: Client) -> None:
        """The zoom items are anyone's: no owner hook, and they come first."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None

        items = re.findall(r"<li\b[^>]*>", menu.group(0))
        assert "data-route-rail-owner" not in items[0]
        # Zoom to point follows Zoom to route, for everyone (2026-11-27).
        assert "data-route-rail-zoom-point-item" in items[1]
        assert "data-route-rail-owner" not in items[1]
        # A trip's Open the trip follows them, for everyone on the trip.
        assert "data-route-rail-trip-page-item" in items[2]
        assert "data-route-rail-owner" not in items[2]
        assert all("data-route-rail-owner" in item for item in items[3:])
        assert (
            menu.group(0).index("Zoom to route")
            < menu.group(0).index("Zoom to point")
            < menu.group(0).index("Open the trip")
            < menu.group(0).index("Plan a trip")
        )

    def test_zoom_to_point_is_hidden_until_a_point_is_placed(
        self, client: Client
    ) -> None:
        """Hugo, 2026-11-27: route_rail.js shows it while a point is placed."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None

        item = re.search(
            r"<li\b[^>]*data-route-rail-zoom-point-item[^>]*>", menu.group(0)
        )
        assert item is not None
        assert "hidden" in item.group(0)
        assert "Centre on route" not in menu.group(0)

    def test_open_the_trip_is_hidden_until_a_trip_opens(self, client: Client) -> None:
        """Hugo, 2026-11-25: route_rail.js shows it for a trip's page_url."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None

        item = re.search(
            r"<li\b[^>]*data-route-rail-trip-page-item[^>]*>", menu.group(0)
        )
        assert item is not None
        assert "hidden" in item.group(0)
        assert "data-route-rail-trip-page" in menu.group(0)

    def test_the_order_is_the_routes_rows(self, client: Client) -> None:
        """Plan a trip → Share line → Share trip → Stop sharing → Rename →
        Delete (SNOW-1095; SNOW-1733).
        """
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None

        positions = [
            menu.group(0).index(label)
            for label in (
                "Plan a trip",
                "Share line",
                "Share trip",
                "Stop sharing",
                "Rename",
                "Delete",
            )
        ]
        assert positions == sorted(positions)
        assert "_icon_share_line" not in menu.group(0)
        assert "data-route-rail-share-trip" in menu.group(0)
        assert "data-route-rail-stop" in menu.group(0)

    def test_the_terrain_item_is_gone(self, client: Client) -> None:
        """SNOW-1095 removed Terrain and the route detail sheet it opened."""
        client.force_login(UserFactory.create())
        body = _home(client)
        menu = _MENU_RE.search(_rail(body))
        assert menu is not None

        assert "data-route-rail-details" not in menu.group(0)
        assert "Terrain" not in menu.group(0)
        assert "route-detail-sheet" not in body
        assert "map_route_detail.js" not in body

    def test_the_rail_has_its_own_close_outside_the_menu(self, client: Client) -> None:
        """A bare × with a translated name, not an item inside the menu."""
        rail = _rail(_home(client))
        menu = _MENU_RE.search(rail)
        assert menu is not None

        close = re.search(r"<button[^>]*data-route-rail-close[^>]*>", rail)
        assert close is not None
        assert 'aria-label="Close the route profile"' in close.group(0)
        # 2026-10-02: it always closes; the wheel clears a point.
        assert "data-label-point" not in close.group(0)
        assert "data-route-rail-close" not in menu.group(0)

    def test_the_point_readout_sits_over_the_lane(self, client: Client) -> None:
        """The dot and the two figures, hidden until a point is placed."""
        rail = _rail(_home(client))
        readout = re.search(
            r"<div[^>]*data-route-rail-readout[^>]*>(.*?)</div>", rail, re.S
        )
        assert readout is not None

        assert re.search(r"\shidden[\s>]", readout.group(0).split(">")[0] + ">")
        assert "pointer-events-none" in readout.group(0)
        for hook in (
            "data-route-rail-dot",
            "data-route-rail-elevation",
            "data-route-rail-distance",
        ):
            assert hook in readout.group(1)
        assert rail.index("data-route-rail-lane") < rail.index(
            "data-route-rail-readout"
        )

    def test_the_claim_slot_ships_hidden(self, client: Client) -> None:
        """Filled and shown by route_rail.js for a pending share only."""
        rail = _rail(_home(client))

        assert re.search(r"<div\s+data-route-rail-claim\s+hidden", rail)

    def test_the_trip_notes_slot_ships_hidden(self, client: Client) -> None:
        """SNOW-1563: Add / Edit trip notes and a tour's list, filled by JS."""
        body = _home(client)
        rail = _rail(body)

        assert re.search(r"<div\s+data-route-rail-trip-notes\s+hidden", rail)
        for hook in (
            "data-route-rail-tour-notes-text",
            "data-route-rail-tour-observations",
            "data-route-rail-trip-notes-add",
            "data-route-rail-trip-notes-edit",
        ):
            assert hook in rail
        assert "Add trip notes" in rail
        assert "Edit trip notes" in rail
        assert 'data-action="route-rail-trip-notes"' in rail
        assert 'id="route-rail-observation-template"' in body

    def test_the_rename_input_is_capped_at_the_name_column(
        self, client: Client
    ) -> None:
        """routes:rename answers 400 past Route.name's max_length."""
        rail = _rail(_home(client))
        field = Route._meta.get_field("name")

        tag = re.search(r"<input[^>]*data-row-rename-input[^>]*>", rail)
        assert tag is not None
        assert f'maxlength="{field.max_length}"' in tag.group(0)
        assert field.max_length == 100

    def test_no_htmx_attribute_ships_in_the_rail(self, client: Client) -> None:
        """Delete is a fetch, so the page's htmx pairing is unchanged."""
        assert " hx-" not in _rail(_home(client))


# SNOW-1067: the floating map controls while a route is open — all of them
# on desktop, locate, layers and routes on a phone (SNOW-1019 withdrew them
# all, at every width).
_MAP_CSS = Path(__file__).resolve().parents[2] / "static" / "css" / "map.css"
_MAIN_CSS = Path(__file__).resolve().parents[2] / "src" / "css" / "main.css"
_WITHDRAWN_ON_A_PHONE = (
    "season-ribbon",
    "map-utility-cluster",
    "map-legend",
    "map-slopes-notice",
)
_PHONE_QUERY = "@media (max-width: 639.98px)"


def _rules(css: str) -> list[tuple[str, str]]:
    """Every innermost rule in a stylesheet, as (selector, body) pairs.

    Args:
        css: The stylesheet's text.

    Returns:
        Each rule's selector, its leading comment dropped, and its body.

    """
    return [
        (selector.split("*/")[-1].strip(), body)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def _split_phone_blocks(css: str) -> tuple[str, str]:
    """Separate the phone-width blocks from the rest of the stylesheet.

    Args:
        css: The stylesheet's text.

    Returns:
        ``(phone, rest)``: the contents of every ``max-width: 639.98px``
        block, and the stylesheet without them.

    """
    phone: list[str] = []
    rest: list[str] = []
    cursor = 0
    while (start := css.find(_PHONE_QUERY, cursor)) != -1:
        rest.append(css[cursor:start])
        depth = 0
        index = css.index("{", start)
        open_at = index
        while True:
            if css[index] == "{":
                depth += 1
            elif css[index] == "}":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        phone.append(css[open_at + 1 : index])
        cursor = index + 1
    rest.append(css[cursor:])
    return "".join(phone), "".join(rest)


def _outside_media(css: str) -> str:
    """The stylesheet with every ``@media`` block taken out.

    Args:
        css: The stylesheet's text.

    Returns:
        The rules that apply at every width.

    """
    kept: list[str] = []
    cursor = 0
    while (start := css.find("@media", cursor)) != -1:
        kept.append(css[cursor:start])
        depth = 0
        index = css.index("{", start)
        while True:
            if css[index] == "{":
                depth += 1
            elif css[index] == "}":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        cursor = index + 1
    kept.append(css[cursor:])
    return "".join(kept)


def _withdrawn_ids(css: str) -> set[str]:
    """The ids a route-open rule hides, read off a stylesheet fragment.

    Args:
        css: The fragment.

    Returns:
        Every ``#id`` in a ``#map[data-route-rail-open] #id`` selector of a
        rule that sets ``visibility: hidden``.

    """
    ids: set[str] = set()
    for selectors, body in _rules(css):
        if "visibility: hidden" not in body:
            continue
        ids.update(re.findall(r"#map\[data-route-rail-open\]\s+#([\w-]+)", selectors))
    return ids


class TestTheRouteOpenFurniture:
    """Desktop keeps every control; a phone keeps three (SNOW-1067)."""

    def test_a_phone_withdraws_the_top_row_the_stack_and_the_notice(self) -> None:
        """Below 640 px the region row, search, the left stack and the slopes notice go.

        The slopes notice goes at every width, by a rule outside any
        ``@media`` block, so it is read from there rather than the phone's.
        """
        phone, rest = _split_phone_blocks(_MAP_CSS.read_text(encoding="utf-8"))
        everywhere = _withdrawn_ids(_outside_media(rest))
        assert "map-slopes-notice" in everywhere
        hidden = _withdrawn_ids(phone) | everywhere
        assert set(_WITHDRAWN_ON_A_PHONE) <= hidden
        # The column goes whole only under the route sheet's peek, which
        # holds the profile and covers it (2026-10-18), never for the route
        # being open as such.
        column = [
            sel
            for sel, body in _rules(phone)
            if "visibility: hidden" in body
            and re.search(r"#map\[data-route-rail-open\]\s+#map-controls-br", sel)
        ]
        assert column
        assert all(":root[data-map-sheet='peek']" in sel for sel in column)

    def test_a_phone_keeps_locate_layers_and_routes(self) -> None:
        """Every other roundel in the Saved rail, and its star, leave.

        The "map" capsule (locate and layers) is never hidden here; Routes is
        the one member of the Saved rail kept (SNOW-1520; of the "yours"
        capsule before it), shown as a column whatever the rail's mode.
        """
        phone, _rest = _split_phone_blocks(_MAP_CSS.read_text(encoding="utf-8"))
        rules = _rules(phone)
        hidden = [sel for sel, body in rules if "display: none" in body]
        joined = " ".join(hidden)
        assert "#map-saved-row > :not(.map-utility-pill--routes)" in joined
        assert ".map-utility-pill--saved-star" in joined
        for kept in ("#locate-toggle", "map-utility-pill--locate", "basemap-pill"):
            assert kept not in joined, kept
        assert "map-control-group-map" not in joined
        assert "map-controls-toggle" not in _MAP_CSS.read_text(encoding="utf-8")
        shown = dict(rules)["#map[data-route-rail-open] #map-saved-row"]
        assert "display: flex" in shown
        assert "flex-direction: column" in shown

    def test_desktop_withdraws_nothing_but_the_slopes_notice(self) -> None:
        """From 640 px every control returns; SNOW-1378's slopes notice is not a control.

        The tour offer withdrew with it until SNOW-1729 replaced it with the
        full-screen intro, which no route is ever open under.
        """
        _phone, rest = _split_phone_blocks(_MAP_CSS.read_text(encoding="utf-8"))
        assert _withdrawn_ids(rest) == {"map-slopes-notice"}

    def test_the_containers_exist_in_the_map_partials(self) -> None:
        """A renamed container would leave its controls over the panel.

        Read from the templates rather than a rendered page: the season
        ribbon and the slopes notice are conditional, and the test database
        has no season for the ribbon to render.
        """
        partials = Path(__file__).resolve().parents[2] / "apps" / "map" / "templates"
        source = "".join(
            (partials / "public" / "partials" / name).read_text(encoding="utf-8")
            for name in ("_map_embed.html", "_season_ribbon.html")
        )

        for container in (
            *_WITHDRAWN_ON_A_PHONE,
            "map-controls-br",
            "basemap-pill",
            "map-control-group-map",
        ):
            assert re.search(rf'id="{container}"', source), container
        rail = (partials / "public" / "partials" / "_map_saved_rail.html").read_text(
            encoding="utf-8"
        )
        for container in ("map-saved-rail", "map-saved-row", "map-saved-star"):
            assert re.search(rf'id="{container}"', rail), container
        # The Routes pill's class is built from its choice.
        assert "map-utility-pill--{{ choice.value }}" in rail

    def test_the_panel_and_its_leader_stay(self) -> None:
        """What the reader is using now is never among the hidden."""
        css = _MAP_CSS.read_text(encoding="utf-8")
        hidden = _withdrawn_ids(css)

        for kept in ("route-rail", "map"):
            assert kept not in hidden, kept
        assert "[data-route-rail-open] .route-leader" not in css
        assert "[data-route-rail-open] .route-rail" not in css


class TestThePanelIsPinnedTopLeft:
    """One panel, top-left, moving nothing (SNOW-1068)."""

    def test_the_panel_sits_at_the_top_under_the_chip_row_from_640px(self) -> None:
        """The top edge on a phone; under the region chip's row on desktop."""
        css = _MAP_CSS.read_text(encoding="utf-8")
        rail_rules = [body for sel, body in _rules(css) if sel == ".route-rail"]
        assert len(rail_rules) == 2
        phone_rule, desktop_rule = rail_rules
        assert "top: 12px;" in phone_rule
        assert "bottom:" not in phone_rule
        assert "width: var(--route-column-width)" in phone_rule
        assert "right:" not in phone_rule
        assert "var(--map-control-lg) + 8px" in desktop_rule

    def test_the_bottom_controls_are_not_lifted(self) -> None:
        """The panel no longer raises --map-bottom-row-offset."""
        css = _MAP_CSS.read_text(encoding="utf-8")
        for selector, body in _rules(css):
            if "data-route-rail-open" in selector:
                assert "--map-bottom-row-offset" not in body, selector
        assert "--route-rail-height" not in css

    def test_the_point_card_is_no_separate_surface(self) -> None:
        """Its words and wheel are the panel's point header now."""
        css = _MAP_CSS.read_text(encoding="utf-8")
        assert ".route-point-card" not in css

    def test_the_lane_hands_a_sideways_finger_to_the_scrub(self) -> None:
        """2026-10-19: a sideways drag scrubs; an upward one still scrolls.

        In the shared stylesheet since SNOW-1215, because the profile is
        drawn on the Plan page and the trip page too, neither of which
        loads map.css.
        """
        css = _MAIN_CSS.read_text(encoding="utf-8")
        assert "touch-action: pan-y" in dict(_rules(css))[".route-rail-lane"]
        assert ".route-rail-lane" not in _MAP_CSS.read_text(encoding="utf-8")


class TestTheComponentLibraryVariant:
    """The ``static`` variant renders visible, for /_components/."""

    def test_static_drops_hidden_and_the_docked_position(self) -> None:
        """No JS runs in the library to reveal the rail."""
        html = render_to_string(
            "includes/_route_rail.html",
            {
                "route_rename_url_template": "/r/__UUID__/",
                "route_share_url_template": "/s/__UUID__/",
                "route_delete_url_template": "/d/__UUID__/",
                "static": True,
            },
        )
        tag = _opening_tag(_rail(html))

        assert not re.search(r"\shidden\s", tag)
        assert 'class="grid' in tag


# The edit panel's own markup, inside the rail.
# Through its own strings template: its profile carries one too, the
# pause mark's (SNOW-1537).
_EDIT_RE = re.compile(
    r"<div\s+data-route-edit\b.*?id=\"route-edit-strings-template\".*?</template>",
    re.S,
)


@pytest.mark.django_db
class TestEditRecording:
    """SNOW-1741: Edit recording under Edit route, and the panel it opens."""

    def test_edit_recording_sits_directly_under_edit_route(
        self, client: Client
    ) -> None:
        """Edit route → Edit recording → Restore original, owner items all."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None
        html = menu.group(0)

        positions = [
            html.index(label)
            for label in ("Edit route", "Edit recording", "Restore original")
        ]
        assert positions == sorted(positions)
        item = re.search(r"<li\b[^>]*data-route-rail-recording-item[^>]*>", html)
        assert item is not None
        assert "data-route-rail-owner" in item.group(0)
        assert "data-route-rail-edit-item" in html
        assert "Choose runs" not in html

    def test_the_panel_ships_hidden_inside_the_rail(self, client: Client) -> None:
        """Rendered once and empty, with its endpoints on the nil uuid."""
        nil = "00000000-0000-0000-0000-000000000000"
        rail = _rail(_home(client))
        start = rail.index("<div\n    data-recording-edit\n")
        tag = rail[start : rail.index(">", start) + 1]

        assert re.search(r"\shidden\s", tag)
        assert 'data-sheet-half="fit"' in tag
        assert f'data-recording-legs-url-template="/routes/{nil}/legs.json"' in tag
        assert f'data-recording-edit-url-template="/routes/{nil}/edit/"' in tag
        assert 'id="recording-edit-row-template"' in rail
        assert 'id="recording-edit-strings-template"' in rail
        assert "data-route-runs" not in rail

    def test_the_selection_bar_offers_save_as_line(self, client: Client) -> None:
        """SNOW-1743: a full-width button under Lift · Combine · Hide, never a submit."""
        nil = "00000000-0000-0000-0000-000000000000"
        rail = _rail(_home(client))
        start = rail.index("<div\n    data-recording-edit\n")
        tag = rail[start : rail.index(">", start) + 1]
        assert (
            f'data-recording-save-line-url-template="/routes/{nil}/save-line/"' in tag
        )
        bar = rail[rail.index("data-recording-edit-selection") :]
        bar = bar[: bar.index("data-recording-edit-notice")]
        hide = bar.index('data-action="recording-edit-hide"')
        save_line = re.search(
            r"<button[^>]*data-action=\"recording-edit-save-line\"[^>]*>", bar
        )
        assert save_line is not None
        assert bar.index("recording-edit-save-line") > hide
        assert 'type="button"' in save_line.group(0)
        assert "w-full" in save_line.group(0)
        assert "Save as line" in bar
        notice = rail[rail.index("data-recording-edit-notice") :]
        assert 'data-action="recording-edit-view-line"' in notice
        for key in ("line-saved", "line-limit", "line-failed", "line-open-failed"):
            assert f'data-string="{key}"' in rail, key

    def test_a_recorded_line_has_no_share_line_hook(self, client: Client) -> None:
        """SNOW-1743: route_rail.js hides Share line's own row by its hook."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None
        item = re.search(r"<li\b[^>]*data-route-rail-share-item[^>]*>", menu.group(0))
        assert item is not None
        assert "data-route-rail-owner" in item.group(0)


@pytest.mark.django_db
class TestEditRoute:
    """SNOW-1536: Edit route in the menu, and the panel it opens."""

    def test_edit_route_sits_between_share_and_rename(self, client: Client) -> None:
        """Share → Edit route → Restore original → Rename, all owner items."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None
        html = menu.group(0)

        positions = [
            html.index(label)
            for label in ("Share", "Edit route", "Restore original", "Rename")
        ]
        assert positions == sorted(positions)
        for hook in ("data-route-rail-edit", "data-route-rail-restore"):
            item = re.search(rf"<li\b[^>]*>(?:(?!</li>).)*{hook}(?=[\s=>])", html, re.S)
            assert item is not None, hook
            assert "data-route-rail-owner" in item.group(0)

    def test_restore_is_marked_for_an_edited_route_only(self, client: Client) -> None:
        """route_rail.js shows its row only when the route is edited."""
        menu = _MENU_RE.search(_rail(_home(client)))
        assert menu is not None

        row = re.search(r"<li\b[^>]*data-route-rail-edited[^>]*>", menu.group(0))
        assert row is not None

    def test_the_panel_ships_hidden_inside_the_rail(self, client: Client) -> None:
        """Rendered once and empty; route_edit.js fills it."""
        rail = _rail(_home(client))
        panel = _EDIT_RE.search(rail)
        assert panel is not None
        tag = panel.group(0)[: panel.group(0).index(">") + 1]

        assert re.search(r"\shidden\s", tag)
        assert 'data-sheet-half="fit"' in tag

    def test_its_endpoints_are_templated_on_the_uuid(self, client: Client) -> None:
        """The nil uuid stands in for the open route's."""
        nil = "00000000-0000-0000-0000-000000000000"
        rail = _rail(_home(client))

        assert (
            f'data-route-edit-url-template="{reverse("routes:edit", args=[nil])}"'
            in rail
        )
        assert (
            f'data-route-restore-url-template="{reverse("routes:restore", args=[nil])}"'
            in rail
        )

    def test_it_offers_both_ends_and_no_time_column(self, client: Client) -> None:
        """The toggle, the table's three figures, and the two actions."""
        panel = _EDIT_RE.search(_rail(_home(client)))
        assert panel is not None
        html = panel.group(0)

        assert 'value="start"' in html
        assert 'value="end"' in html
        assert "Remove the start" in html
        assert "Remove the end" in html
        figures = re.findall(r'data-route-edit-figure="(\w+)"', html)
        assert sorted(set(figures)) == ["ascent", "descent", "distance"]
        assert 'data-action="route-edit-cancel"' in html
        assert 'data-action="route-edit-apply"' in html

    def test_its_strings_are_rendered_for_the_script(self, client: Client) -> None:
        """Every user-facing word route_edit.js writes comes from here."""
        body = _home(client)
        strings = re.search(
            r'<template\s+id="route-edit-strings-template".*?</template>', body, re.S
        )
        assert strings is not None
        for text in (
            "Start removed",
            "End removed",
            "Undo",
            "Snapped to the top of the climb",
            "Snapped to the bottom of the descent",
        ):
            assert text in strings.group(0)

    def test_the_static_variant_shows_the_panel_and_chip(self) -> None:
        """No JS runs in the component library to reveal either."""
        panel = render_to_string("includes/_route_edit_panel.html", {"static": True})
        chip = render_to_string(
            "includes/_route_edit_snap_chip.html",
            {"static": True, "text": "Snapped to the top of the climb"},
        )

        assert not re.search(r"<div\s+data-route-edit\s+hidden", panel)
        assert "hidden" not in chip[: chip.index(">")]
        assert "Snapped to the top of the climb" in chip


def _text(html: str) -> str:
    """Return an HTML fragment's text with its whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.mark.django_db
class TestTheTimeLineAndTheEyebrow:
    """SNOW-1537: the kind line, and the time moved to a Time line."""

    def test_the_time_line_ships_hidden_under_the_profile(self, client: Client) -> None:
        """Empty and hidden until route_rail.js fills it, above the hint."""
        rail = _rail(_home(client))
        line = re.search(r"<p\b[^>]*data-route-time-line\b[^>]*>", rail)

        assert line is not None
        assert re.search(r"\shidden\s", line.group(0))
        assert (
            rail.index("data-route-rail-lane")
            < rail.index("data-route-time-line")
            < rail.index("data-route-rail-hint")
        )

    def test_the_eyebrow_and_time_strings_are_rendered(self, client: Client) -> None:
        """Every label route_rail.js writes is in the strings template."""
        rail = _rail(_home(client))
        strings = {
            key: " ".join(value.split())
            for key, value in re.findall(
                r'data-string="((?:eyebrow|time)-[^"]+)"\s*>(.*?)</span>', rail, re.S
            )
        }

        assert strings == {
            "eyebrow-route": "Route",
            "eyebrow-skied": "Route · Skied %(day)s",
            "eyebrow-uploaded": "Route · Uploaded",
            "eyebrow-sac": "Route · SAC",
            "eyebrow-drawn": "Route · Drawn",
            # SNOW-1743: saved from Edit recording by Save as line.
            "eyebrow-part": "Route · Part of a recording",
            "time-recorded": "%(total)s total · %(moving)s moving",
            "time-planned": "≈%(estimate)s estimated",
            # SNOW-1651: an SAC tour's Time line.
            "time-sac": "%(time)s SAC",
            "time-sac-you": "%(sac)s · %(you)s at %(munter)s",
            "time-you": "%(you)s at %(munter)s",
        }

    def test_the_time_strings_read_as_the_time_line_does(self, client: Client) -> None:
        """The rail's msgids are _route_time_line.html's, filled the same."""
        rail = _rail(_home(client))
        strings = dict(
            re.findall(r'data-string="(time-[^"]+)"\s*>(.*?)</span>', rail, re.S)
        )
        recorded = render_to_string(
            "includes/_route_time_line.html", {"total": "4h25m", "moving": "2h11m"}
        )
        planned = render_to_string(
            "includes/_route_time_line.html", {"estimate": "5h30m"}
        )

        filled = " ".join(strings["time-recorded"].split()) % {
            "total": "4h25m",
            "moving": "2h11m",
        }
        assert filled in _text(recorded)
        estimate = " ".join(strings["time-planned"].split()) % {"estimate": "5h30m"}
        assert estimate in _text(planned)

    def test_the_list_s_row_carries_no_time(self, client: Client) -> None:
        """SNOW-1568: the routes list's row drops its duration too."""
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user,
            started_at=datetime(2026, 2, 1, 8, 0, tzinfo=UTC),
            finished_at=datetime(2026, 2, 1, 10, 51, tzinfo=UTC),
        )
        row = render_to_string("routes/partials/_route.html", {"route": route})

        assert "2h51m" not in _text(row)

    def test_the_library_can_name_the_kind(self) -> None:
        """A static rail takes its eyebrow from ``eyebrow``; "Route" without."""
        context = {
            "route_rename_url_template": "/r/__UUID__/",
            "route_share_url_template": "/s/__UUID__/",
            "route_delete_url_template": "/d/__UUID__/",
            "static": True,
        }
        named = render_to_string(
            "includes/_route_rail.html", {**context, "eyebrow": "Route · SAC"}
        )
        plain = render_to_string("includes/_route_rail.html", context)

        assert re.search(r'id="route-rail-eyebrow"[^>]*>\s*Route · SAC\s*<', named)
        assert re.search(r'id="route-rail-eyebrow"[^>]*>\s*Route\s*<', plain)


class TestTheTimeLinePartial:
    """includes/_route_time_line.html (SNOW-1537)."""

    def test_a_recorded_route(self) -> None:
        """Total and moving, under the Time label, shown."""
        html = render_to_string(
            "includes/_route_time_line.html", {"total": "4h25m", "moving": "2h11m"}
        )

        assert _text(html) == "Time 4h25m total · 2h11m moving"
        assert not re.search(r"<p\b[^>]*\shidden\s", html)

    def test_a_planned_route_has_no_rate(self) -> None:
        """The estimate alone, marked approximate."""
        html = render_to_string("includes/_route_time_line.html", {"estimate": "5h30m"})

        assert _text(html) == "Time ≈5h30m estimated"
        assert "/h" not in html

    def test_a_route_with_no_times_is_hidden_and_empty(self) -> None:
        """No figures, no line: hidden, its value blank."""
        html = render_to_string("includes/_route_time_line.html", {})

        assert re.search(r"<p\b[^>]*\shidden\s", html)
        assert _text(html) == "Time"


# The uuid the rail's URL templates carry, for route_rail.js to replace.
_NIL_UUID = "00000000-0000-0000-0000-000000000000"


def _map_for(client: Client, *, connected: bool | None) -> str:
    """Render the map for a reader and return the rail's menu.

    Args:
        client: The Django test client.
        connected: True signs in a reader with Suunto connected, False one
            without, None leaves the visitor signed out.

    Returns:
        The ``#route-rail-menu`` list's HTML.

    """
    if connected is not None:
        user = (
            SuuntoConnectionFactory.create().user if connected else UserFactory.create()
        )
        client.force_login(user)
    menu = _MENU_RE.search(_rail(_home(client)))
    assert menu is not None
    return menu.group(0)


@pytest.mark.django_db
class TestDownloadGpxAndSuunto:
    """The route sheet's Download GPX and Suunto item (Hugo, 2026-12-09).

    The routes row's two items, in its order, on its flags: Download GPX
    with ``route_drawing``; with ``suunto_route_sync``, Connect Suunto or
    Send to Suunto by whether the reader is connected. Both owner items;
    static/js/route_rail.js fills and hides them
    (tests/js/test_route_rail_suunto.js).
    """

    def test_both_sit_after_share_and_before_the_rule(self, client: Client) -> None:
        """Share → Download GPX → Send to Suunto → rule → Edit route."""
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            menu = _map_for(client, connected=True)

        positions = [
            menu.index(marker)
            for marker in (
                "data-route-rail-share",
                "data-route-rail-gpx",
                "data-route-rail-suunto-send",
            )
        ]
        rule = menu.index('<li data-route-rail-owner aria-hidden="true"', positions[-1])
        assert positions == sorted(positions)
        assert rule < menu.index("data-route-rail-edit")

    def test_they_carry_the_rows_labels(self, client: Client) -> None:
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            menu = _map_for(client, connected=True)

        assert "Download GPX" in menu
        assert "Send to Suunto" in menu

    def test_both_are_owner_items(self, client: Client) -> None:
        """route_rail.js hides them for a route the reader does not own."""
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            menu = _map_for(client, connected=True)

        for hook in ("data-route-rail-gpx", "data-route-rail-suunto-send"):
            item = re.search(r"<li\b[^>]*>\s*<(?:a|button)\b[^>]*" + hook, menu)
            assert item is not None
            assert "data-route-rail-owner" in item.group(0)

    def test_download_gpx_is_a_download_link(self, client: Client) -> None:
        with override_flag("route_drawing", active=True):
            menu = _map_for(client, connected=False)

        item = re.search(r"<a\b[^>]*data-route-rail-gpx[^>]*>", menu)
        assert item is not None
        assert " download" in item.group(0)

    def test_download_gpx_hides_without_route_drawing(self, client: Client) -> None:
        with (
            override_flag("route_drawing", active=False),
            override_flag("suunto_route_sync", active=True),
        ):
            menu = _map_for(client, connected=True)

        assert "data-route-rail-gpx" not in menu
        assert "data-route-rail-suunto-send" in menu

    def test_without_a_connection_the_item_is_connect_suunto(
        self, client: Client
    ) -> None:
        with override_flag("suunto_route_sync", active=True):
            menu = _map_for(client, connected=False)

        assert "data-route-rail-suunto-connect" in menu
        assert "Connect Suunto" in menu
        assert f'href="{reverse("accounts:settings")}#devices"' in menu
        assert "data-route-rail-suunto-send" not in menu

    def test_with_a_connection_the_item_is_send_to_suunto(self, client: Client) -> None:
        with override_flag("suunto_route_sync", active=True):
            menu = _map_for(client, connected=True)

        assert "data-route-rail-suunto-send" in menu
        assert "data-route-rail-suunto-connect" not in menu

    def test_no_suunto_item_outside_its_flag(self, client: Client) -> None:
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=False),
        ):
            menu = _map_for(client, connected=True)

        assert "Suunto" not in menu

    def test_their_endpoints_are_templated_on_the_uuid(self, client: Client) -> None:
        """route_rail.js writes the open route's uuid over the nil one."""
        tag = _opening_tag(_rail(_home(client)))

        gpx = reverse("routes:gpx", args=[_NIL_UUID])
        send = reverse("suunto:send", args=[_NIL_UUID])
        assert f'data-route-gpx-url-template="{gpx}"' in tag
        assert f'data-route-suunto-send-url-template="{send}"' in tag

    def test_the_failure_string_is_rendered_for_the_script(
        self, client: Client
    ) -> None:
        """The send toast's own msgid, for a request that fails outright."""
        rail = _rail(_home(client))

        assert '<span data-string="suunto-failed">Not sent. Try again.</span>' in rail

    def test_no_htmx_attribute_ships_with_them(self, client: Client) -> None:
        """Send to Suunto is a fetch, as Delete is."""
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            _map_for(client, connected=True)
            rail = _rail(_home(client))

        assert "data-route-rail-suunto-send" in rail
        assert " hx-" not in rail

    def test_no_suunto_item_for_a_signed_out_reader(self, client: Client) -> None:
        """They own no route, so the flag is not even read for them."""
        with override_flag("suunto_route_sync", active=True):
            menu = _map_for(client, connected=None)

        assert "Suunto" not in menu

    def test_no_connection_query_outside_the_flag(self, client: Client) -> None:
        """A reader outside suunto_route_sync pays no query for it."""
        client.force_login(UserFactory.create())
        table = SuuntoConnection._meta.db_table
        with (
            override_flag("suunto_route_sync", active=False),
            CaptureQueriesContext(connection) as queries,
        ):
            _home(client)

        assert not any(table in query["sql"] for query in queries)

    def test_one_connection_query_inside_the_flag(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        table = SuuntoConnection._meta.db_table
        with (
            override_flag("suunto_route_sync", active=True),
            CaptureQueriesContext(connection) as queries,
        ):
            _home(client)

        assert sum(table in query["sql"] for query in queries) == 1
