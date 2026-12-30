"""
tests/map/test_map_page.py — Tests for the canonical map page (/).

SNOW-344: /map/ is now a 301 redirect to /; all tests that previously
targeted /map/ now target / (via reverse("public:map")).

Narrow scope: the page resolves, the three API endpoint URLs are baked
into the markup via data-* attributes, and the static JS/CSS links are
present. The JavaScript itself is not exercised here (there is no JS
test runner in the project); the API endpoints it consumes have their
own integration tests in ``test_map_api.py``.
"""

from __future__ import annotations

import datetime
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.urls import reverse
from freezegun import freeze_time
from waffle.testutils import override_flag

from apps.bulletins.models import RegionDayRating
from apps.map.views import LATEST_RUN_CACHE_KEY, cached_latest_run
from apps.public.templatetags.components import saved_choices
from apps.regions.models import MicroRegion
from tests.factories import (
    AccountFactory,
    BulletinFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    RouteShareFactory,
    SkiTourFactory,
    UserFactory,
)

# SNOW-978: a configured class-tile template, for the tests that need the
# terrain filter — and since SNOW-1073 the slope layer — on the page.
TERRAIN_CLASS_URL = "https://tiles.example.test/terrain-class/v1/{z}/{x}/{y}.png"

# SNOW-1728: a configured steepest-ground-within-40-m template.
TERRAIN_MSA_URL = "https://tiles.example.test/terrain-msa/v1/{z}/{x}/{y}.png"


def _rated(region: MicroRegion, day: datetime.date) -> RegionDayRating:
    """Create a rated row (SNOW-1431): a bulletin behind it and a rating."""
    return RegionDayRatingFactory.create(
        region=region, date=day, source_bulletin=BulletinFactory.create()
    )


@pytest.mark.django_db
def test_map_page_renders() -> None:
    """GET / returns 200 and contains the map container."""
    client = Client()
    response = client.get(reverse("public:map"))
    assert response.status_code == 200
    content = response.content.decode()
    assert 'id="map"' in content
    # SNOW-1098: data-region-sheet-url must be present on #map so
    # map_region_sheet.js can build the per-region sheet URL. The 'XX-0000'
    # placeholder is the literal string Django renders for the region_id
    # kwarg; the module string-replaces it with the real region id. (SNOW-1173
    # dropped data-region-summary-url: the chip's dropdown that read it is
    # gone.)
    assert "data-region-sheet-url" in content
    assert "data-region-summary-url" not in content
    assert "XX-0000" in content
    # SNOW-236: data-season-end must be present on #map so map.js can clamp
    # the cold-open fetch to the last populated date after season end.
    assert 'data-season-end="' in content


@pytest.mark.django_db
def test_map_page_injects_api_urls() -> None:
    """
    The API URLs resolve via ``{% url %}`` and are exposed to JS through
    data-* attributes on the #map element. SNOW-239 replaced the legacy
    data-summaries-url + data-season-ratings-url with a single
    data-ratings-url pointing at the unified /api/ratings/ endpoint.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert f'data-regions-url="{reverse("api:regions_geojson")}"' in content
    assert f'data-ratings-url="{reverse("api:ratings")}"' in content
    assert f'data-resorts-url="{reverse("api:resorts_by_region")}"' in content
    assert f'data-resorts-geojson-url="{reverse("api:resorts_geojson")}"' in content


@pytest.mark.django_db
@freeze_time("2026-02-15")
def test_map_element_carries_no_season_end_attribute() -> None:
    """
    ``#map`` must NOT carry ``data-season-end`` — nothing reads it.

    SNOW-236 put it there for a cold-open boot path in map.js that read it
    at module scope, before the scrubber IIFE ran. SNOW-660 deleted that
    path along with ``bootDateKey``, leaving the attribute rendered on every
    page load with no reader anywhere — and a test asserting its presence
    "so that map.js can read it", which is behaviour that had stopped
    existing. SNOW-794 dropped both.

    Asserted rather than simply deleted because the attribute is the sort of
    thing a later ticket re-adds by reflex when it wants season bounds in
    JS. They are on ``#season-scrubber``, ``#season-ribbon`` and
    ``#map-calendar``, each read by the module that owns that element.
    """
    region = MicroRegionFactory.create(region_id="CH-5500")
    _rated(region, datetime.date(2026, 3, 5))

    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    map_div_start = content.index('id="map"')
    map_div_attrs = content[map_div_start : content.index(">", map_div_start)]
    assert "data-season-end" not in map_div_attrs
    # The elements that DO need the bounds still carry them.
    assert 'data-season-end="2026-03-05"' in content


@pytest.mark.django_db
@pytest.mark.parametrize("flag", [False, True])
def test_map_page_has_no_resorts_switch(flag: bool) -> None:
    """
    SNOW-1504: resorts are not a map layer, so the Layers menu has no
    Resorts switch, in either menu. The map still reads the resorts feed's
    address, for the saved resorts and the one asked for.
    """
    content = _menu_as(flag=flag)
    assert 'data-overlay-key="resorts"' not in content
    assert 'data-resorts-geojson-url="' in content


@pytest.mark.django_db
def test_map_page_renders_micro_regions_overlay_toggle() -> None:
    """
    SNOW-390: the Micro regions checkbox is a normal overlay toggle, matching
    L1 / L2 / L3 / Resorts. Default is ``aria-checked="true"`` — the
    micro-region boundary is visible on first paint — but the button is no
    longer locked with ``disabled`` / ``aria-disabled`` / a "required" tooltip.

    SNOW-656 narrowed what this row carries: the danger-rating choropleth it
    used to drive alongside the boundary is the separate Bulletins row below.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'data-overlay-key="l4"' in content
    l4_btn_idx = content.index('data-overlay-key="l4"')
    next_li_idx = content.find("<li ", l4_btn_idx)
    button_scope = (
        content[l4_btn_idx:next_li_idx] if next_li_idx > 0 else content[l4_btn_idx:]
    )
    assert 'aria-checked="true"' in button_scope
    assert 'aria-disabled="true"' not in button_scope
    assert "disabled" not in button_scope
    assert "required" not in button_scope


@pytest.mark.django_db
def test_bulletin_opacity_is_a_row_in_the_layers_menu() -> None:
    """
    The five bulletin-opacity steps are a row in the layers menu.

    SNOW-656 governed the danger choropleth and the dissolved bulletin
    boundary with a five-step control on a roundel of its own, whose flyout
    opened to the left. The two-capsule column moved those steps into the
    menu, so every display choice is in one place. The roundel and its
    flyout are gone. SNOW-1266 put them on the Avalanche bulletins page and
    took the 0 step out: off is that row's switch on level one now.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    assert 'id="map-fill-toggle"' not in content
    assert 'id="map-fill-pill"' not in content
    assert 'id="map-fill-flyout"' not in content

    ancestors = _ancestor_ids(content, "map-bulletin-opacity")
    assert "basemap-menu" in ancestors, ancestors
    assert "basemap-menu-page-bulletins" in ancestors, ancestors

    group = _one(
        r'(<div[^>]*id="map-bulletin-opacity"[^>]*>)', content, "the opacity group"
    )
    assert 'role="radiogroup"' in group
    assert 'aria-label="Bulletin opacity"' in group

    # After the three providers it shades.
    albina_idx = content.index('data-overlay-key="country.albina"')
    assert albina_idx < content.index('id="map-bulletin-opacity"')

    # SNOW-1266: "off" is the level-one switch, not a step.
    for step in ("0.25", "0.5", "0.75", "1"):
        assert f'data-bulletins-step="{step}"' in content, step
    assert 'data-bulletins-step="0"' not in content

    # Exactly one step is pre-checked, and it is the default one. Each step is
    # a <button …>, so scoping to the tag that carries the step attribute is
    # what tells the checked one from its three siblings.
    buttons = re.findall(r"<button[^>]*data-bulletins-step=\"[\d.]+\"[^>]*>", content)
    assert len(buttons) == 4, buttons
    checked = [b for b in buttons if 'aria-checked="true"' in b]
    assert len(checked) == 1, checked
    assert 'data-bulletins-step="0.5"' in checked[0]
    # Not menu rows: the picker's row loop would read a step as a basemap
    # radio and swap the style.
    for button in buttons:
        assert "basemap-menu-item" not in button, button


# The map capsule, and the Saved rail's members in render order. Ids only:
# every one of these is what the JS binds, so they are also what must not move.
_MAP_GROUP = ("locate-toggle", "basemap-toggle")
# SNOW-1521: one icon per content type. A path from each glyph that no other
# house glyph draws, so its presence names the partial.
_PIN_PATH = "M12 21.5c4.4-5 6.5-8.5 6.5-11.5a6.5 6.5 0 1 0-13 0c0 3 2.1 6.5 6.5 11.5Z"
_TRIP_PATH = "M2.5 20a6.5 6.5 0 0 1 13 0"
_FRAME_PATH = "M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"
_SLOPE_PATH = "M3 20 21 5v15z"
_STAR_POINTS = "12 2 15.09 8.26 22 9.27"
# The retired download arrow's baseline and the retired mountain's peaks.
_ARROW_PATH = "M5 21h14"
_MOUNTAIN_PATH = "m8 3 4 8 5-5 5 14H2z"
_BINOCULARS_PATH = "M10 11h4"

_SAVED_RAIL = (
    ("places", "favourite-add-btn"),
    ("routes", "route-add-btn"),
    ("trips", "trips-btn"),
    ("observations", "report-btn"),
    ("downloads", "map-custom-download-control"),
)


@pytest.mark.django_db
def test_the_control_column_is_the_map_capsule() -> None:
    """
    The bottom-right column is one capsule: "the map" (SNOW-1520).

    Locate and layers are its members. The "yours" capsule, its collapsible
    wrapper and the chevron that folded it are gone: what the reader keeps
    is the Saved rail on the left.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    for control in _MAP_GROUP:
        ancestors = _ancestor_ids(content, control)
        assert "map-control-group-map" in ancestors, (control, ancestors)
        assert "map-controls-br" in ancestors, (control, ancestors)

    for gone in (
        "map-control-group-yours",
        "map-controls-collapsible",
        "map-controls-toggle",
        "map-controls-strings-template",
    ):
        assert f'id="{gone}"' not in content, gone
    assert "map_controls_collapse" not in content
    assert "data-expanded" not in _one(
        r'(<div[^>]*id="map-controls-br"[^>]*>)', content, "the column"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_saved_rail_is_five_roundels_in_the_tabs_order(signed_in: bool) -> None:
    """SNOW-1520: one roundel per Saved tab, top to bottom in the tabs' order.

    Each carries its choice, starts unexpanded and controls its sheet; the
    star that stands for them on a short viewport comes first. All five show
    signed out (SNOW-1518), as all five tabs do.
    """
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()

    rail = _one(r'(<div[^>]*id="map-saved-rail"[^>]*>)', content, "the rail")
    assert 'data-saved-mode="rail"' in rail
    assert 'role="group"' in rail
    assert re.search(r"aria-label=['\"]Saved['\"]", rail)

    choices = re.findall(r'data-saved-choice="(\w+)"', content)
    assert choices == [choice for choice, _ in _SAVED_RAIL]
    for _choice, control in _SAVED_RAIL:
        ancestors = _ancestor_ids(content, control)
        assert "map-saved-row" in ancestors, (control, ancestors)
        assert "map-saved-rail" in ancestors, (control, ancestors)
    order = [content.index(f'id="{control}"') for _, control in _SAVED_RAIL]
    assert order == sorted(order), "the rail's members are out of order"
    assert content.index('id="map-saved-star"') < order[0]

    # The tabs run in the same order, from the same list.
    tabs = re.findall(r'name="saved-tab"\s+value="(\w+)"', content)
    assert tabs[:5] == [choice for choice, _ in _SAVED_RAIL]

    row = _one(r'(<div[^>]*id="map-saved-row"[^>]*>)', content, "the row")
    assert "map-control-group" in row


def _roundel(content: str, control: str) -> str:
    """Return one rail roundel's button, open tag to close tag."""
    match = re.search(
        rf'<button\s+(?:type="button"\s+)?id="{control}".*?</button>', content, re.S
    )
    assert match, f"no {control} roundel"
    return match.group(0)


@pytest.mark.django_db
def test_each_rail_roundel_wears_its_tab_glyph_and_name() -> None:
    """SNOW-1520: the glyph and the name are the tab's.

    SNOW-1521: Places is the pin and Trips the two people.
    """
    client = Client()
    client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()
    names = {
        "favourite-add-btn": ("Places", _PIN_PATH, "favourite-sheet"),
        "route-add-btn": ("Routes", None, "route-sheet"),
        "trips-btn": ("Trips", _TRIP_PATH, "trips-sheet"),
        "report-btn": ("Observations", None, "report-sheet"),
        "map-custom-download-control": (
            "Downloads",
            "M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2",
            "map-downloads-sheet",
        ),
    }
    for control, (label, path, sheet) in names.items():
        roundel = _roundel(content, control)
        assert f'aria-label="{label}"' in roundel, control
        assert 'aria-expanded="false"' in roundel, control
        assert f'aria-controls="{sheet}"' in roundel, control
        # All five behave alike, so they announce alike: none claims a popup.
        opening = roundel[: roundel.index(">")]
        assert "aria-haspopup" not in opening, control
        assert roundel.count("<svg") == 1, control
        if path:
            assert path in roundel, control


@pytest.mark.django_db
def test_the_binoculars_carry_what_a_new_observation_needs() -> None:
    """SNOW-1578: the binoculars start a new observation in one tap.

    saved_panel.js still finds them by ``data-saved-choice``, they still
    control the report sheet (which lights them while the form is open),
    and they carry the form's URL and the reader's eligibility, which
    report.js reads for the form and its gate. They name no trip: nothing
    on the roundel ties an observation to one.
    """
    user = UserFactory.create()
    AccountFactory.create(user=user, is_verified=True)
    client = Client()
    client.force_login(user)
    content = client.get(reverse("public:map")).content.decode()
    roundel = _roundel(content, "report-btn")
    opening = roundel[: roundel.index(">")]

    assert 'data-saved-choice="observations"' in opening
    assert 'aria-controls="report-sheet"' in opening
    assert 'aria-expanded="false"' in opening
    assert f'data-report-form-url="{reverse("observations:report_form")}"' in opening
    assert 'data-report-eligible="true"' in opening
    assert 'data-report-unverified="false"' in opening
    assert "trip" not in opening


@pytest.mark.django_db
def test_the_star_is_labelled_saved_with_one_outline_glyph() -> None:
    """SNOW-1520: the star stands for the rail; one outline, never filled."""
    client = Client()
    client.force_login(UserFactory.create())
    star = _roundel(
        client.get(reverse("public:map")).content.decode(), "map-saved-star"
    )

    assert re.search(r"aria-label=['\"]Saved['\"]", star)
    assert 'aria-expanded="false"' in star
    assert 'aria-controls="map-saved-row"' in star
    assert star.count("<svg") == 1
    assert 'class="map-saved-star"' in star
    assert 'fill="currentColor"' not in star
    assert "data-saved-choice" not in star


@pytest.mark.django_db
def test_the_places_roundel_carries_the_favourites_configuration() -> None:
    """favourites.js reads its URLs off #favourite-add-btn, which is Places."""
    client = Client()
    client.force_login(UserFactory.create())
    places = _roundel(
        client.get(reverse("public:map")).content.decode(), "favourite-add-btn"
    )
    # Five lists, no one layer: no overlay state, and no pins-list URL.
    assert "data-overlay-shown" not in places
    assert "data-favourite-list-url" not in places
    assert f'data-favourite-places-url="{reverse("favourites:places")}"' in places


@pytest.mark.django_db
def test_help_mode_names_the_star_saved() -> None:
    """SNOW-1481: the help card says what Saved holds, in few words."""
    content = Client().get(reverse("public:map")).content.decode()
    card = re.search(r'<li\s+data-control="#map-saved-star".*?</li>', content, re.S)
    assert card
    assert re.search(r"data-label=['\"]Saved['\"]", card.group(0))
    assert "Open Saved" in card.group(0)
    # SNOW-1518: Downloads is Saved's fifth tab.
    assert "places, routes, trips, observations and downloads" in card.group(0)
    # SNOW-1520: each rail roundel has its own card, and the fold is gone.
    for _choice, control in _SAVED_RAIL:
        assert f'data-control="#{control}"' in content, control
    assert 'data-control="#map-controls-toggle"' not in content


# SNOW-1518: the five Saved sheets, Downloads the fifth.
_SAVED_SHEET_IDS = (
    "favourite-sheet",
    "route-sheet",
    "trips-sheet",
    "report-sheet",
    "map-downloads-sheet",
)


def _sheet_tag(content: str, sheet_id: str) -> str:
    """Return one overlay sheet's opening tag."""
    match = re.search(rf'<div\s+id="{sheet_id}"[^>]*>', content, re.S)
    assert match, f"no #{sheet_id}"
    return match.group(0)


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [False, True])
def test_the_five_saved_sheets_are_left_docked_cards(signed_in: bool) -> None:
    """SNOW-1518: every Saved sheet, Downloads and Trips included, for everyone.

    Each is docked left under search on a desktop and is the phone card at
    half or full, so a tab switch only changes what the box holds. Each
    opens at half but Downloads, which opens at full, fitted to its content
    (Hugo, 19 Nov 2026).
    """
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()

    for sheet_id in _SAVED_SHEET_IDS:
        tag = _sheet_tag(content, sheet_id)
        assert 'data-sheet-side="left"' in tag, sheet_id
        assert 'data-detents="peek,half,full"' in tag, sheet_id
        initial = "full" if sheet_id == "map-downloads-sheet" else "half"
        assert f'data-detent-initial="{initial}"' in tag, sheet_id
        assert "data-sheet-card" in tag, sheet_id


@pytest.mark.django_db
def test_layers_menu_is_outside_both_groups() -> None:
    """
    ``#basemap-menu`` is a child of the stack, not of the capsule its pill sits in.

    SNOW-664 moved it out of the collapsible group, which is ``overflow:
    hidden`` and clips both axes. The "map" capsule clips its children to its
    rounded outline just the same, so a menu opening leftward from inside it
    would be cut off with no other symptom.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    ancestors = _ancestor_ids(content, "basemap-menu")
    assert "map-controls-br" in ancestors, ancestors
    assert "map-control-group-map" not in ancestors, ancestors
    assert "map-controls-collapsible" not in ancestors, ancestors


def test_no_css_rule_draws_the_overlay_shown_marker() -> None:
    """
    The on-map ring keyed on ``data-overlay-shown`` is gone, by design.

    SNOW-658 drew a blue inset ring on every roundel whose overlay was on the
    map. Readers took it for "this button is selected", and it repeated what
    the map itself shows, so the two-capsule column dropped it. The attribute
    stays (map_roundel_overlay_state.js composes it into the aria-label), so
    the guard is on the stylesheet: no selector may key on it.
    """
    css = (settings.BASE_DIR / "static" / "css" / "map.css").read_text()
    without_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    assert "data-overlay-shown" not in without_comments


def _uncommented_css(*parts: str) -> str:
    """Read a stylesheet under BASE_DIR with its comments stripped."""
    css = Path(settings.BASE_DIR, *parts).read_text()
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


# SNOW-1516: the panel roundels, each of which inverts while its panel is open.
# SNOW-1520: Trips has its own in the Saved rail, and the rail's star inverts
# while the row it opens is out. The zoom roundel inverts while its flyout is
# out (Hugo, 17 Nov 2026).
PANEL_ROUNDEL_IDS = (
    "favourite-add-btn",
    "route-add-btn",
    "trips-btn",
    "report-btn",
    "map-saved-star",
    "map-custom-download-control",
    "basemap-toggle",
    "map-help-toggle",
    "map-legend-toggle",
    "map-zoom-toggle",
    "map-today-panel-toggle",
)


def _button_open_tag(content: str, element_id: str) -> str:
    """Return the open tag of the button with ``element_id``, comments and all."""
    match = re.search(rf'<button\s+(?:[^>]*?\s)?id="{element_id}".*?>', content, re.S)
    assert match, f"no #{element_id}"
    return match.group(0)


@pytest.mark.django_db
def test_the_panel_roundels_render_shut() -> None:
    """
    SNOW-1516: every panel roundel the page renders shut says so.

    ``aria-expanded`` is the one open-state signal map.css inverts on, so a
    roundel the server renders must start ``false``; the "?" is the
    exception, its menu's module adds the attribute with ``aria-controls``.
    """
    client = Client()
    client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()

    for element_id in PANEL_ROUNDEL_IDS:
        if element_id == "map-help-toggle":
            continue
        assert 'aria-expanded="false"' in _button_open_tag(content, element_id), (
            element_id
        )


def _open_state_rules(css: str) -> list[str]:
    """Return every rule in ``css`` whose selector keys on an open roundel."""
    return [
        m.group(0)
        for m in re.finditer(r"[^{}]*\{[^}]*\}", css)
        if '[aria-expanded="true"]' in m.group(0).split("{")[0]
        and "#favourite-add-btn" in m.group(0).split("{")[0]
    ]


def test_an_open_panel_inverts_its_roundel_in_tokens() -> None:
    """
    SNOW-1516: one block inverts an open roundel, in tokens, on aria-expanded.

    The ink becomes the ground and the card colour the glyph, named through
    the theme's variables so a theme that moves them moves this; no hex. Every
    panel roundel is in it, and nothing keys it on ``aria-pressed`` (help mode
    holds that on while guided sheets are open) or on the star's old filled
    glyph.
    """
    css = _uncommented_css("static", "css", "map.css")
    rules = _open_state_rules(css)
    assert rules, "the open-state block has gone from map.css"
    inversions = [
        r for r in rules if re.search(r"background:\s*var\(--color-text-1\)", r)
    ]
    assert len(inversions) == 1, "expected exactly one inversion block"
    selector, body = inversions[0].split("{", 1)
    for element_id in PANEL_ROUNDEL_IDS:
        assert f"#{element_id}" in selector, element_id
    assert re.search(r"background:\s*var\(--color-text-1\)", body)
    assert re.search(r"color:\s*var\(--color-card\)", body)
    for rule in rules:
        assert "#" not in rule.split("{", 1)[1], "a raw colour in the open-state block"
        assert "aria-pressed" not in rule
    assert "map-saved-star--filled" not in css
    assert ".map-today-panel-toggle[aria-expanded" not in css


def _rule_body(css: str, selector: str) -> str:
    """Return the body of the first rule whose selector is exactly ``selector``."""
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        if match.group(1).strip() == selector:
            return match.group(2)
    raise AssertionError(f"no rule for {selector}")


def test_the_saved_rail_is_a_left_column_under_the_top_row() -> None:
    """
    SNOW-1520: the rail hangs down the map's left side, on search's shelf.

    The same top as a route panel and a selection sheet (the row's inset, its
    lg height and the gap), at the left edge inset, over the canvas and level
    with the right-hand column; its five are the right-hand column's own
    capsule, so they match it. In flyout mode the star shows and the row is
    folded until it is opened, as a row; in rail mode the star is hidden.
    Beside it, a route's panel stands one roundel and a gap in from 640px,
    and so do the phone's top banners.
    """
    css = _uncommented_css("static", "css", "map.css")
    rail = _rule_body(css, ".map-saved-rail")
    assert "top: calc(12px + var(--map-control-lg) + 8px)" in rail
    assert "left: var(--map-edge-inset-left)" in rail
    assert "position: absolute" in rail
    assert "z-index: 4" in rail

    star_hidden = _rule_body(
        css, ".map-saved-rail[data-saved-mode='rail'] > .map-utility-pill--saved-star"
    )
    assert "display: none" in star_hidden
    folded = _rule_body(
        css, ".map-saved-rail[data-saved-mode='flyout'] > .map-saved-row"
    )
    assert "display: none" in folded
    row = _rule_body(
        css,
        ".map-saved-rail[data-saved-mode='flyout'][data-saved-open] > .map-saved-row",
    )
    assert "flex-direction: row" in row
    # From 640px a folded rail's star stands in the top row, beside search.
    beside = _rule_body(css, ".map-saved-rail[data-saved-mode='flyout']")
    assert "top: 12px;" in beside
    assert "left: var(--map-saved-star-left," in beside

    clear = "calc(var(--map-edge-inset-left) + var(--map-control-lg) + 8px)"
    assert f"left: {clear}" in css.split(".route-rail {", 2)[2].split("}")[0]
    banners = _rule_body(
        css,
        "#map-3d-notice,\n#offline-basemap-banner,\n#offmap-banner,\n#locate-failed-banner",
    )
    assert f"left: {clear}" in banners


def test_framing_a_custom_area_hides_the_saved_rail() -> None:
    """
    SNOW-1520: the custom-area frame hides the Saved rail with the other controls.

    The Downloads roundel that opens the frame now sits in the rail, so the
    rail joins the list ``body.map-framing`` hides; left lit, its roundels
    would sit inside the cutout looking like part of the area being chosen.
    """
    css = _uncommented_css("static", "css", "map.css")
    hidden = _rule_body(
        css,
        "body.map-framing #season-ribbon,\n"
        "body.map-framing #map-date-ribbon,\n"
        "body.map-framing #map-utility-cluster,\n"
        "body.map-framing #map-controls-br,\n"
        "body.map-framing #map-saved-rail,\n"
        "body.map-framing #map-legend",
    )
    assert "display: none" in hidden


def test_hover_affordance_hovers_only_where_a_pointer_can() -> None:
    """
    SNOW-1131: the chip fill on ``:hover`` sits inside ``(hover: hover)``.

    A touch screen leaves ``:hover`` on the last element tapped, so an
    unguarded rule left a grey wash on the download roundel after every
    press. Every ``.hover-affordance:hover`` selector must therefore appear
    after the media query opens and nowhere outside it.
    """
    css = _uncommented_css("src", "css", "main.css")
    media = css.index("@media (hover: hover)")
    hovers = [m.start() for m in re.finditer(r"\.hover-affordance:hover\b", css)]
    assert hovers, "the .hover-affordance:hover rule has gone from main.css"
    for at in hovers:
        assert at > media, "a .hover-affordance:hover rule sits outside (hover: hover)"
        assert css.rfind("@media", 0, at) == media


def test_the_done_roundel_whitens_the_glyph_it_shows() -> None:
    """
    SNOW-1131: on the solid ``done`` disc the white rule targets the refresh glyph.

    SNOW-924 made ``done`` show the refresh glyph; the colour rule still
    named the idle arrow, which ``done`` hides, so the refresh arrow was
    drawn in ink on the green fill.
    """
    css = _uncommented_css("static", "css", "map.css")
    rule = re.search(
        r'\[data-download-state="done"\]\s+\.map-download-control-icon--(\w+)\s*\{[^}]*color:\s*#fff',
        css,
    )
    assert rule is not None
    assert rule.group(1) == "refresh"


@pytest.mark.django_db
def test_help_tour_reads_the_map_in_four_chapters() -> None:
    """
    SNOW-1118: steps in four chapters, about the map before its buttons.

    The tour it replaced walked every control in the column in DOM order —
    thirteen steps that never said what the colours mean or that a region
    opens. Now it reads the map (the colours, a region, the day), then how
    to move about it, then what is saved, then where help lives. The three
    ways of moving share one step. The bulletin-fill roundel's step went
    with the roundel — the layers step names the opacity row instead.

    SNOW-1525: nine steps with the 3D switch drawn (map_3d, the kill switch
    on for everyone). North and 3D keep a step each; the chapter "Yours"
    is "Saved"; Saved and Help each fall through to their tab-bar tab in
    the installed app.

    18 Nov 2026: ten steps in the order the screen reads. Search and Saved
    are "Find"; zoom shares north's step, the two stacked together; locate,
    Layers and 3D follow the right-hand stack down.
    """
    client = Client()
    with override_flag("map_3d", active=True):
        content = client.get(reverse("public:map")).content.decode()

    steps = re.findall(
        r'<li\s+data-help-target="([^"]*)"\s+data-help-chapter="([a-z]+)"', content
    )
    # 18 Nov 2026: the order the screen reads, "Find your way" split.
    assert steps == [
        ("", "read"),
        ("#region-sheet | #search-pill", "read"),
        ("#map-calendar-toggle", "read"),
        ("#search-toggle", "find"),
        # The column, the row the star opens on a short screen, the app's tab.
        ("#map-saved-row | #map-saved-star | [data-app-tab='saved']", "find"),
        # SNOW-1449: the compass, always shown, beside the zoom number.
        ("#map-zoom-toggle, #map-compass", "move"),
        ("#locate-toggle", "move"),
        ("#basemap-toggle", "move"),
        ("#map-view-toggle", "move"),
        # SNOW-1597: full map, the header roundel, after the right-hand stack.
        ("#map-full-toggle", "move"),
        ("#map-help-toggle | [data-app-tab='help']", "help"),
    ]
    chapters = re.findall(r'<li data-chapter="([a-z]+)">', content)
    assert chapters == ["read", "find", "move", "help"]
    assert "#map-fill-toggle" not in content


@pytest.mark.django_db
@override_settings(SEASON_START_DATE=datetime.date(2025, 11, 1))
@freeze_time("2026-02-17")
def test_help_mode_names_only_controls_the_page_draws() -> None:
    """
    SNOW-1119: every control help mode names, and every sheet it keys, is
    on the page.

    Help mode finds each control by its selector and draws its name beside
    it; a control renamed in the template would simply lose its name and
    its card, with nothing failing. This holds the list to the page. The
    region chip and its download control live in the season ribbon, which
    renders only once the region has a rated day.

    SNOW-1471: some named controls render only signed in or behind a flag
    (the Terrain switch, the 3D switch, the header menus), so the controls
    are checked across both renders in tests/map/test_map_help_mode.py;
    this test holds the sheets.
    """
    region = MicroRegionFactory.create(region_id="CH-4115", name="Martigny Verbier")
    _rated(region, datetime.date(2026, 2, 17))
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    assert 'id="map-help-mode"' in content
    assert "js/map_help_mode.js" in content
    selectors = re.findall(r'data-sheet="#([\w-]+)"', content)
    assert len(selectors) == 4
    missing = [s for s in selectors if f'id="{s}"' not in content]
    assert missing == []


@pytest.mark.django_db
@pytest.mark.parametrize("phone_tabs", [False, True])
def test_help_mode_links_each_card_to_a_help_topic(phone_tabs: bool) -> None:
    """
    SNOW-1119: each card's "More in Help" lands on a topic that exists.

    The cards and sheet guides link to ``/help/#<topic>``; the topic ids
    are the ``anchor_id`` each collapsible panel on /help/ renders. The
    Terrain card's topic (SNOW-1471) shows, as the switch does, only to a
    signed-in reader with map_modes on.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_modes", active=True),
        override_flag("phone_tabs", active=phone_tabs),
    ):
        content = client.get(reverse("public:map")).content.decode()
        help_page = client.get(reverse("public:help")).content.decode()

    topics = set(re.findall(r'data-topic="([\w-]+)"', content))
    assert topics
    missing = [t for t in sorted(topics) if f'id="{t}"' not in help_page]
    assert missing == []


@pytest.mark.django_db
def test_map_legend_has_no_resort_row_and_keeps_pinned() -> None:
    """SNOW-1504: the legend's "Resort" row goes with the layer.

    The "Pinned" row for a saved resort's blue dot stays.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'data-testid="map-legend-resorts"' not in content
    assert 'data-legend-item="pin-resort"' not in content
    assert 'data-testid="map-legend-pinned-resorts"' in content
    assert "map-legend-pin--pinned" in content


@pytest.mark.django_db
def test_map_page_renders_the_resort_glyph_template() -> None:
    """SNOW-1177: the search's resort rows clone the gondola cabin.

    map.js builds each resort row's tile from #search-resort-icon-template,
    so the template must carry the _icon_resort.html partial — the cabin's
    cable and body — rather than the placemark it replaced.
    """
    content = Client().get(reverse("public:map")).content.decode()
    match = re.search(
        r'<template id="search-resort-icon-template">(.*?)</template>',
        content,
        re.DOTALL,
    )
    assert match is not None
    glyph = match.group(1)
    assert 'class="search-result-pin"' in glyph
    assert 'd="M3 6.5 21 3"' in glyph
    assert '<rect x="6.5" y="9"' in glyph
    assert "a7 7 0 1 0-14 0" not in glyph


@pytest.mark.django_db
def test_map_data_attribution_section_ships_hidden() -> None:
    """SNOW-640: the "Map data" section starts collapsed, not empty.

    ``map.js``'s ``updateMapAttribution`` reveals it only once the active
    style yields at least one source attribution. Server-rendering it
    visible would paint a heading over a blank line for the whole window
    between first paint and the style resolving — and permanently, for a
    style that carries no attribution at all, which is the staging defect
    this ticket was raised for.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    section_idx = content.index('id="map-attribution-section"')
    # The `hidden` attribute has to be on the section element itself, not
    # merely somewhere nearby — scope the assertion to the opening tag.
    opening_tag = content[section_idx : content.index(">", section_idx)]
    assert "hidden" in opening_tag
    # The paragraph the JS fills stays inside it, so both hooks it looks
    # up by id are served together or not at all.
    assert 'id="map-attribution-text"' in content
    assert content.index('id="map-attribution-text"') > section_idx


@pytest.mark.django_db
def test_map_page_omits_zoom_indicator() -> None:
    """
    SNOW-445: the always-visible zoom-level readout pill (SNOW-442) was a
    developer/debug artefact and has been removed from the user-facing map.
    The live zoom is exposed on the console instead (window.snowdeskMap).
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'id="map-zoom-indicator"' not in content
    assert 'id="map-zoom-indicator-value"' not in content


@pytest.mark.django_db
def test_map_page_loads_assets() -> None:
    """The page references the MapLibre library, the map CSS, and map JS."""
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert "maplibre-gl" in content
    assert "/static/css/map.css" in content
    assert "/static/js/map.js" in content


@pytest.mark.django_db
def test_map_page_loads_the_shared_controls_css_before_map_css() -> None:
    """SNOW-1543: the switch's and compass's rules load before map.css.

    They were moved verbatim out of map.css to be shared with the GPX
    Explorer; loading them first keeps every later map.css rule winning
    where it won before.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert "/static/css/map_view_controls.css" in content
    assert content.index("/static/css/map_view_controls.css") < content.index(
        "/static/css/map.css"
    )


@pytest.mark.django_db
def test_the_date_control_has_a_today_half() -> None:
    """SNOW-1165: "Today" follows the date control, rendered disabled.

    A bare /map/ is today, so the server renders it disabled and
    map_today.js enables it on any other day. Its core loads before it.
    """
    content = Client().get(reverse("public:map")).content.decode()
    toggle = content.index('id="map-calendar-toggle"')
    start = content.index('id="map-today-control"')
    assert toggle < start
    tag = content[content.rindex("<button", 0, start) : content.index(">", start)]
    assert 'type="button"' in tag
    assert "disabled" in tag
    assert "aria-label='Back to today'" in tag
    core = content.index("/static/js/today_core.js")
    assert core < content.index("/static/js/map_today.js")


@pytest.mark.django_db
def test_the_date_control_has_day_steps_either_side() -> None:
    """SNOW-1195: ‹ before the date control and › after it, before "Today".

    map_day_nav.js binds both; its core loads before it.
    """
    content = Client().get(reverse("public:map")).content.decode()
    prev = content.index('id="map-day-prev"')
    toggle = content.index('id="map-calendar-toggle"')
    nxt = content.index('id="map-day-next"')
    today = content.index('id="map-today-control"')
    assert prev < toggle < nxt < today
    assert "aria-label='Previous day'" in content
    assert "aria-label='Next day'" in content
    core = content.index("/static/js/day_nav_core.js")
    assert core < content.index("/static/js/map_day_nav.js")
    assert content.index("/static/js/map_scrubber.js") < content.index(
        "/static/js/map_day_nav.js"
    )


@pytest.mark.django_db
def test_the_today_sun_follows_today_and_carries_the_alert_dot() -> None:
    """SNOW-1366: the sun opens Today; it took the bell's place and its dot.

    It follows "Today" in the date row, controls the Today sheet, and for
    an account with alerts on names where the dot reads the alerts from.
    The bell (SNOW-1333) and its card are gone.
    """
    account = AccountFactory.create(notify_when="NEW_BULLETIN")
    client = Client()
    client.force_login(account.user)
    with override_flag("bulletin_alerts", active=True):
        content = client.get(reverse("public:map")).content.decode()
    start = content.index('id="map-today-panel-toggle"')
    tag = content[content.rindex("<button", 0, start) : content.index(">", start)]
    assert content.index('id="map-today-control"') < start
    assert 'aria-controls="today-sheet"' in tag
    assert "aria-label='Your places today'" in tag
    assert 'data-alerts-url="/account/alerts/recent/"' in tag
    assert "data-today-dot" in content
    assert 'id="today-sheet"' in content
    # SNOW-1507: the sun opens the Today card, the Today page's cards.
    assert reverse("public:today_sheet_partial") in content
    assert "/favourites/partials/today/" not in content
    assert "/static/js/today_panel.js" in content
    assert 'id="map-alerts"' not in content
    assert "/static/js/map_alerts.js" not in content


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["flag_off", "alerts_off"])
def test_the_sun_has_no_alerts_to_read_without_alerts(case: str) -> None:
    """SNOW-1366: signed in with alerts off (or the flag off), no dot to read."""
    client = Client()
    notify = "OFF" if case == "alerts_off" else "NEW_BULLETIN"
    client.force_login(AccountFactory.create(notify_when=notify).user)
    with override_flag("bulletin_alerts", active=case != "flag_off"):
        content = client.get(reverse("public:map")).content.decode()
    assert 'id="map-today-panel-toggle"' in content
    assert "data-alerts-url" not in content


@pytest.mark.django_db
def test_no_today_sun_for_a_visitor() -> None:
    """SNOW-1366: a visitor has followed nothing, so has no sun.

    SNOW-1507: the Today card is there all the same, for the app's Today tab,
    which shows a visitor the sign-in prompt.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="map-today-panel-toggle"' not in content
    assert 'id="today-sheet"' in content
    assert "map-day-notes" not in content


@pytest.mark.django_db
def test_the_date_row_has_no_standing_pills() -> None:
    """SNOW-1206: no empty-day, weather or problem-terrain pill in the row.

    Each said one thing about the day, read as standing chrome, and on a
    tablet pushed the row under the bottom-right roundel.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="map-day-empty"' not in content
    assert 'id="map-weather-window"' not in content
    assert "map-date-notice" not in content
    assert '<template id="map-day-nav-strings-template">' not in content


@pytest.mark.django_db
def test_the_weather_row_ships_hidden_with_its_strings() -> None:
    """SNOW-1196: "Forecast only" waits for map_weather_window.js to judge the day.

    The row's detail line sits inside the weather row. The module loads after map.js, which
    publishes the window it reads.
    """
    content = Client().get(reverse("public:map")).content.decode()
    summary = content.index("data-weather-window-summary")
    tag = content[content.rindex("<span", 0, summary) : content.index(">", summary)]
    assert "hidden" in tag
    assert '<template id="map-weather-window-strings-template">' in content
    assert 'data-string="forecast-only"' in content
    assert content.index("/static/js/map.js") < content.index(
        "/static/js/map_weather_window.js"
    )


@pytest.mark.django_db
def test_the_sheets_pause_band_loads_before_the_three_sheets() -> None:
    """SNOW-1239: the paused-sheet band and its core precede every reader.

    The weather, place and region sheets read ``window.pwaSheetPlayback``
    and clone ``#sheet-playback-band-template`` at playback; the deferred
    scripts run in document order, so the core must come first.
    """
    content = Client().get(reverse("public:map")).content.decode()
    band = content.index('<template id="sheet-playback-band-template">')
    assert "Playback in progress" in content[band : content.index("</template>", band)]
    core = content.index("/static/js/sheet_playback_core.js")
    for script in (
        "map_weather_detail.js",
        "map_place_sheet.js",
        "map_region_sheet.js",
    ):
        assert core < content.index(f"/static/js/{script}")


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_the_problem_terrain_layer_has_no_date_row_chip() -> None:
    """SNOW-1206: the layer is named by the layers menu and the legend, not the date row.

    The module that keeps the legend in step loads after map.js, which
    publishes the bridge it reads. It needs no strings since SNOW-1410
    removed the menu row's second line.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="map-terrain-chip"' not in content
    assert "data-terrain-chip" not in content
    assert "map-problem-terrain-strings-template" not in content
    assert content.index("/static/js/map.js") < content.index(
        "/static/js/map_problem_terrain_key.js"
    )


@pytest.mark.django_db
def test_the_season_scrubber_takes_keyboard_focus() -> None:
    """SNOW-1195: role="slider" needs a tab stop for its keys to reach it."""
    content = Client().get(reverse("public:map")).content.decode()
    start = content.index('id="season-scrubber"')
    tag = content[content.rindex("<div", 0, start) : content.index(">", start)]
    assert 'role="slider"' in tag
    assert 'tabindex="0"' in tag


@pytest.mark.django_db
def test_the_danger_legend_lists_all_five_levels() -> None:
    """SNOW-1195: Very high (5) was painted on the map but missing here."""
    content = Client().get(reverse("public:map")).content.decode()
    for level in ("low", "moderate", "considerable", "high", "very-high"):
        assert f"map-legend-swatch--{level}" in content
    assert "Very high (5)" in content
    css = (Path(__file__).resolve().parents[2] / "static/css/map.css").read_text()
    assert ".map-legend-swatch--very-high" in css


@pytest.mark.django_db
@override_settings(BASEMAP="swisstopo_winter")
def test_map_page_injects_default_basemap_key() -> None:
    """
    SNOW-58: ``settings.BASEMAP`` is rendered onto the #map element as
    ``data-default-basemap-key`` so the JS can fall back to the
    env-resolved default when localStorage is empty or names a basemap
    that has since been removed from the catalogue.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'data-default-basemap-key="swisstopo_winter"' in content


@pytest.mark.django_db
def test_map_page_renders_basemap_picker() -> None:
    """
    SNOW-58: the picker renders one ``menuitemradio`` button per entry
    in the ``basemaps`` context, each carrying ``data-basemap-key`` and
    ``data-basemap-url``. Order is curated server-side via
    ``_BASEMAP_LABELS``; verifying both keys are present is enough to
    pin the contract — JS resolves the active option at runtime.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'id="basemap-pill"' in content
    assert 'id="basemap-menu"' in content
    for key in ("swisstopo_winter", "ign_plan", "basemap_at"):
        assert f'data-basemap-key="{key}"' in content
        assert f'data-basemap-url="{settings.BASEMAP_STYLES[key]}"' in content
    # ``swisstopo_light`` stays in BASEMAP_STYLES as a BASEMAP= env override
    # but is intentionally excluded from the picker (SNOW-367).
    assert 'data-basemap-key="swisstopo_light"' not in content
    # SNOW-1615: OpenFreeMap is no longer a choice.
    assert 'data-basemap-key="openfreemap_liberty"' not in content


@pytest.mark.django_db
def test_a_stored_openfreemap_choice_has_no_row_so_the_default_opens() -> None:
    """
    SNOW-1615: a device that stored ``openfreemap_liberty`` finds no row for
    it. Every client reader resolves the stored key by catalogue membership
    and falls back to ``data-default-basemap-key``, so what the server must
    hold is: no OpenFreeMap row, and a default that is a row. The client
    half is pinned in tests/js/test_basemap_style_core.js.
    """
    assert "openfreemap_liberty" not in settings.BASEMAP_STYLES
    assert "openfreemap_liberty" not in settings.BASEMAP_COUNTRIES
    content = Client().get(reverse("public:map")).content.decode()
    keys = re.findall(r'data-basemap-key="([^"]+)"', content)
    assert "openfreemap_liberty" not in keys
    assert settings.BASEMAP in keys
    assert f'data-default-basemap-key="{settings.BASEMAP}"' in content


@pytest.mark.django_db
def test_map_view_passes_basemap_catalogue() -> None:
    """
    The view exposes ``basemaps`` and ``default_basemap_key`` in template
    context so the template can render the picker without re-deriving
    the catalogue from settings inline.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    ctx = response.context
    assert "basemaps" in ctx
    assert "default_basemap_key" in ctx
    keys = [bm["key"] for bm in ctx["basemaps"]]
    assert keys == ["swisstopo_winter", "ign_plan", "basemap_at"]
    labels = [str(bm["label"]) for bm in ctx["basemaps"]]
    assert labels == ["Winter map", "IGN (FR)", "basemap.at (AT)"]
    assert all({"key", "label", "url"} <= set(bm) for bm in ctx["basemaps"])
    assert ctx["default_basemap_key"] == settings.BASEMAP


def test_every_basemap_style_declares_its_countries() -> None:
    """
    SNOW-891: every ``BASEMAP_STYLES`` key declares its coverage.

    The EAWS boundary outlines are scoped to the active basemap's countries,
    so a style with no entry would draw no outlines at all — the bug this
    ticket fixed, reintroduced through the back door. ``config.settings.base``
    raises at import on a missing key; this pins the same contract from the
    test suite so the omission is named rather than surfacing as a boot
    failure on deploy.
    """
    assert set(settings.BASEMAP_COUNTRIES) == set(settings.BASEMAP_STYLES)


def test_basemap_countries_are_countries_the_map_carries() -> None:
    """
    SNOW-891: every declared code is one of the four the map holds geometry
    for. A code outside ``MAP_COUNTRY_CODES`` has no ``?country=`` feed
    behind it, so the boundary load would fetch a 400 and draw nothing.
    """
    declared = {code for codes in settings.BASEMAP_COUNTRIES.values() for code in codes}
    assert declared <= set(settings.MAP_COUNTRY_CODES)


@pytest.mark.django_db
def test_map_page_renders_basemap_countries_on_every_picker_row() -> None:
    """
    SNOW-891: each picker row carries ``data-basemap-countries``.

    ``map.js`` reads it off the checked row to scope the boundary outlines,
    and ``map_layer_sync_status.js`` reads it to probe the boundary tiers'
    dots. It travels through the DOM rather than a JS constant because the
    sync-status module loads before the map bundle.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    for key in ("swisstopo_winter", "ign_plan", "basemap_at"):
        codes = " ".join(settings.BASEMAP_COUNTRIES[key])
        assert f'data-basemap-countries="{codes}"' in content


@pytest.mark.django_db
def test_map_view_passes_basemap_countries_in_context() -> None:
    """
    SNOW-891: ``_basemaps_for_picker`` carries the coverage as a
    space-separated string, matching the ``data-country-codes`` shape the
    provider rows already use.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    by_key = {bm["key"]: bm for bm in response.context["basemaps"]}
    assert by_key["swisstopo_winter"]["countries"] == "ch"
    # The winter map's outlines follow the ground it draws: every country.
    assert by_key["swisstopo_winter"]["boundary_countries"] == "ch fr at it"
    assert by_key["ign_plan"]["countries"] == "fr"
    assert by_key["basemap_at"]["countries"] == "at"


@pytest.mark.django_db
def test_map_page_accepts_date_query_param() -> None:
    """
    SNOW-47: ``/?d=YYYY-MM-DD`` still 200s. The selected date is
    consumed entirely by JS (which reads ``location.search`` after the
    page loads), so the only server-side guarantee is that the page
    doesn't reject or strip the query string. The scrubber data
    attributes that the JS needs to interpret ``?d=`` must still be
    present in the rendered markup.
    """
    client = Client()
    response = client.get(reverse("public:map") + "?d=2026-02-15")
    assert response.status_code == 200
    content = response.content.decode()
    assert "data-season-start=" in content
    assert "data-season-end=" in content
    assert "data-today=" in content


@pytest.mark.django_db
def test_map_page_renders_the_area_content_endpoint_and_no_day_reach() -> None:
    """
    SNOW-953: the download's content plan comes from one server request.

    ``data-area-content-url`` is the endpoint that answers what a boundary
    contains. SNOW-1312: a download looks forward only, so the page no
    longer carries ``data-content-past-days`` — the reach backwards it
    configured is gone.
    """
    content = Client().get(reverse("public:map")).content.decode()

    assert f'data-area-content-url="{reverse("api:area_content")}"' in content
    assert "data-content-past-days" not in content


@pytest.mark.django_db
def test_map_page_renders_what_an_area_items_plan_is_composed_from() -> None:
    """
    SNOW-965: a download carries the reader's own trips and the forecasts
    their pins borrow — the endpoint that names them and the two trip
    templates their urls are composed from.
    """
    content = Client().get(reverse("public:map")).content.decode()

    assert f'data-area-items-url="{reverse("api:area_items")}"' in content
    assert 'data-trip-page-url-template="/trips/__UUID__/"' in content
    assert 'data-trip-route-url-template="/trips/__UUID__/route.geojson"' in content


@pytest.mark.django_db
def test_map_page_renders_a_lines_own_link_template() -> None:
    """SNOW-1733: ``?line=<token>`` is drawn from lines:geojson, for anyone."""
    content = Client().get(reverse("public:map")).content.decode()

    assert 'data-line-route-url-template="/l/__TOKEN__/line.geojson"' in content
    assert 'data-string="line-save"' in content


@pytest.mark.django_db
def test_map_page_renders_unified_time_controls() -> None:
    """
    The play button (#scrubber-play) must be rendered server-side so the JS
    only has to wire behaviour onto pre-existing DOM.

    SNOW-314: the floating date pill (#map-date-pill) was removed from the
    scrubber controls; the date is now shown in the persistent region readout
    (#region-readout) which is part of the season ribbon.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'id="scrubber-play"' in content
    assert 'id="map-date-pill"' not in content


@pytest.mark.django_db
def test_map_page_renders_timelapse_transport_buttons() -> None:
    """
    The five transport buttons (skip-start, play-reverse, play-forward,
    skip-end) must all be present in the rendered markup so that map.js
    can wire behaviour onto pre-existing DOM nodes.  SNOW-230 replaced the
    old single-button speed cycler with a four-button layout; SNOW-315
    replaced the fast-forward button with a reverse button, making five
    controls total — assert the new IDs are present and the removed ones
    are absent.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'id="scrubber-skip-start"' in content
    assert 'id="scrubber-reverse"' in content
    assert 'id="scrubber-play"' in content
    assert 'id="scrubber-skip-end"' in content
    # Removed elements must no longer appear.
    assert 'id="scrubber-fast"' not in content
    assert 'id="scrubber-speed"' not in content
    assert "data-speed=" not in content


@pytest.mark.django_db
def test_map_page_no_offline_toggle_or_precache_url() -> None:
    """SNOW-79: the SNOW-9 "Save offline" button and its data-attribute are gone.

    The PWA shell SW now caches assets at runtime via stale-while-
    revalidate, so an explicit opt-in download UI is no longer needed.
    The previous ``#offline-toggle`` button + its
    ``data-offline-manifest-url`` attribute must not be in the rendered
    map page — keeping them around would re-introduce the "stuck on
    stale data" reports that motivated this rewrite.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'id="offline-toggle"' not in content
    assert "data-offline-manifest-url" not in content
    # The SNOW-9 opt-in was ``static/js/offline.js`` — a bare filename with
    # no prefix. The assertion is anchored on that closing quote so the
    # newer PWA scripts (``pwa_offline.js``, SNOW-377) whose names happen
    # to end with ``offline.js`` do not falsely trip it.
    assert '/offline.js"' not in content
    assert "'offline.js'" not in content


@pytest.mark.django_db
def test_map_page_inherits_pwa_manifest_link() -> None:
    """SNOW-79: every public page (incl. /) links the manifest from base.html."""
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'rel="manifest"' in content
    assert "manifest.webmanifest" in content
    assert "sw_register.js" in content


@pytest.mark.django_db
def test_map_page_loads_vendored_maplibre_assets() -> None:
    """map.html must reference the vendored maplibre-gl assets from /static/, not unpkg.

    SNOW-169 vendored maplibre-gl 4.7.1 JS and CSS into static/ so the page
    no longer depends on an external CDN at runtime or in the CSP allow-list.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert "maplibre-gl.min" in content
    assert "maplibre-gl.css" in content
    assert "unpkg.com" not in content


@pytest.mark.django_db
def test_map_page_renders_scrubber_loading_state() -> None:
    """
    SNOW-234: the scrubber is rendered with data-state="loading" and a
    loading placeholder element so the user sees feedback immediately
    while the season_ratings fetch is in flight. The transport controls
    stay in the DOM (hidden by CSS) so map.js can wire behaviour onto
    pre-existing nodes regardless of fetch timing.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert 'data-state="loading"' in content
    assert "season-scrubber-loading" in content
    assert "Loading…" in content
    assert "Season data loading" not in content
    # Transport controls must remain in the DOM (hidden by CSS only).
    assert 'id="scrubber-play"' in content
    assert 'id="scrubber-reverse"' in content
    assert 'id="scrubber-skip-start"' in content
    assert 'id="scrubber-skip-end"' in content
    assert 'id="scrubber-fast"' not in content


def _layers_page(content: str, slug: str) -> str:
    """One page of the layers menu's markup: level one or a layer's options."""
    start = content.index(f'data-layers-page="{slug}"')
    # From the page's opening tag to the next page, or the menu's end.
    ends = [
        i
        for i in (
            content.find("data-layers-page=", start + 1),
            content.find('id="map-saved-rail"', start),
        )
        if i != -1
    ]
    return content[start : min(ends)]


@pytest.mark.django_db
def test_map_layer_menu_level_one_order() -> None:
    """SNOW-1266: one row per layer, in two groups, in one fixed order.

    Hugo's design F (28 Oct 2026): "Reference data" — the layers Snowdesk draws
    from the providers and its own reference data — then "Your data", what the
    reader made. Within "Reference data" the dated layers come first and
    together, since Terrain mode switches them off together (Hugo, 3 Nov
    2026): bulletins, weather, boundaries; then resorts and the basemap. Each row is a switch; bulletins, boundaries and basemap
    also open a page of options. SNOW-904's four collapsible sections
    (Places, Conditions, Boundaries, Basemap) are asserted gone, because a
    stale heading beside a new one is exactly the drift this pins.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    main = _layers_page(content, "main")
    markers = [
        ">Reference data<",
        'data-layers-open="bulletins"',
        'data-overlay-key="weather"',
        'data-layers-open="boundaries"',
        'data-overlay-key="community_reports"',
        'data-layers-open="basemap"',
        ">Your data<",
        'data-overlay-key="favourites"',
        'data-overlay-key="routes"',
        'data-overlay-key="downloads"',
    ]
    positions = [main.index(marker) for marker in markers]
    assert positions == sorted(positions), markers
    # Field reports are dated reference data with a level-one row of their
    # own, after Boundaries (Hugo, 3 Nov 2026: "field observations are not
    # part of bulletins"), so they left SNOW-1290's place on that page.
    assert 'data-overlay-key="community_reports"' not in _layers_page(
        content, "bulletins"
    )
    reports = main[main.index('data-overlay-key="community_reports"') :]
    reports = reports[: reports.index("</button>")]
    assert ">Observations<" in reports
    assert "data-layer-switch" in reports
    assert "data-section-toggle" not in content
    assert "Map display options" not in content
    assert "Display downloaded areas" not in content
    assert 'data-layer-master="ski_touring"' not in content


@pytest.mark.django_db
def test_map_layer_menu_ski_routes_row_follows_steep_terrain() -> None:
    """SNOW-1267: with ``route_drawing`` on, the ski-touring row sits in
    "Reference data" among the static layers: after Steep terrain, before
    the Basemap (the order of 3 Nov 2026; SNOW-1504 took Resorts out).

    The row rides on the drawing flag, which needs a signed-in user, so the
    level-one order test above (anonymous) never sees it.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("route_drawing", active=True):
        content = client.get(reverse("public:map")).content.decode()

    main = _layers_page(content, "main")
    markers = [
        ">Reference data<",
        'data-layers-open="boundaries"',
        'data-layer-master="ski_touring"',
        'data-layers-open="basemap"',
        ">Your data<",
    ]
    positions = [main.index(marker) for marker in markers]
    assert positions == sorted(positions), markers


# SNOW-1384: what the wildlife rest zones layer puts on the page — the
# switch row, the config, the sheet, its body and strings, and both scripts.
REST_ZONE_MARKERS = (
    'data-overlay-key="rest_zones"',
    'id="rest-zones-config"',
    'id="rest-zone-sheet"',
    'id="rest-zone-body-template"',
    'id="rest-zone-strings-template"',
    # Not the two scripts: since SNOW-1412 they load for everyone, from
    # static/js/bundles/map_surfaces.txt, and rest_zones.js returns early
    # without #rest-zones-config.
)


@pytest.mark.django_db
def test_rest_zones_layer_renders_signed_out() -> None:
    """SNOW-1384: the layer rides on route_drawing, which reaches signed-out
    visitors too since the launch opened every feature to every reader.
    """
    with override_flag("route_drawing", active=True):
        content = Client().get(reverse("public:map")).content.decode()
    for marker in REST_ZONE_MARKERS:
        assert marker in content, marker


@pytest.mark.django_db
def test_rest_zones_layer_is_absent_without_the_flag() -> None:
    """SNOW-1384: signed in, but outside the flag, nothing of the layer."""
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("route_drawing", active=False):
        content = client.get(reverse("public:map")).content.decode()
    for marker in REST_ZONE_MARKERS:
        assert marker not in content, marker


@pytest.mark.django_db
def test_rest_zones_layer_renders_once_behind_the_flag() -> None:
    """SNOW-1384: signed in with the flag, each piece once; the row after the
    ski-touring row and before the Basemap; the core before the module; the
    config naming the endpoint.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("route_drawing", active=True):
        content = client.get(reverse("public:map")).content.decode()
    for marker in REST_ZONE_MARKERS:
        assert content.count(marker) == 1, marker
    main = _layers_page(content, "main")
    markers = [
        'data-layer-master="ski_touring"',
        'data-overlay-key="rest_zones"',
        'data-layers-open="basemap"',
    ]
    positions = [main.index(marker) for marker in markers]
    assert positions == sorted(positions), markers
    assert content.index("/static/js/rest_zones_core.js") < content.index(
        "/static/js/rest_zones.js"
    )
    assert f'data-geojson-url="{reverse("api:rest_zones_geojson")}"' in content
    assert 'data-string="gate-rest_zones"' in content


@pytest.mark.django_db
@pytest.mark.parametrize("sheet_id", ["weather-sheet", "rest-zone-sheet"])
def test_object_sheets_open_at_half(sheet_id: str) -> None:
    """SNOW-1524: a weather point and a rest zone open at half on a phone."""
    with override_flag("route_drawing", active=True):
        content = Client().get(reverse("public:map")).content.decode()
    sheet = re.search(rf'<[^>]*id="{sheet_id}"[^>]*>', content)
    assert sheet is not None
    assert 'data-detents="peek,half,full"' in sheet.group(0)
    assert 'data-detent-initial="half"' in sheet.group(0)


@pytest.mark.django_db
def test_rest_zone_sheet_has_the_object_sheet_header() -> None:
    """SNOW-1524: a tile, the "Wildlife rest zone" kind line and the × on
    one row, then the name and one detail line under it (2026-11-26), as
    every object sheet draws them.
    """
    with override_flag("route_drawing", active=True):
        content = Client().get(reverse("public:map")).content.decode()
    match = re.search(
        r'<template id="rest-zone-body-template">(.*?)</template>', content, re.S
    )
    assert match is not None
    body = match.group(1)
    assert 'data-testid="rest-zone-tile"' in body
    kind = body[body.index('data-testid="sheet-kind"') :]
    assert "Wildlife rest zone" in kind[: kind.index("</p>")]
    assert (
        body.index('data-testid="rest-zone-tile"')
        < body.index('data-testid="sheet-kind"')
        < body.index('data-action="dismiss"')
        < body.index("data-rest-zone-name")
        < body.index('data-testid="rest-zone-detail"')
    )


@pytest.mark.django_db
def test_rest_zone_mid_ends_under_the_period_and_restriction() -> None:
    """SNOW-1524: mid is set per kind; a rest zone's stops above its rules
    link and credit, which full adds.
    """
    with override_flag("route_drawing", active=True):
        content = Client().get(reverse("public:map")).content.decode()
    match = re.search(
        r'<template id="rest-zone-body-template">(.*?)</template>', content, re.S
    )
    assert match is not None
    body = match.group(1)
    marker = re.search(r"<dl\b[^>]*data-sheet-half[^>]*>", body)
    assert marker is not None
    assert body.count("data-sheet-half") == 1
    assert body.index("data-rest-zone-period") < body.index("data-rest-zone-rules")
    assert marker.start() < body.index("data-rest-zone-period")


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_layers_menu_marks_its_zoom_limited_rows() -> None:
    """SNOW-1280: each zoom-limited row carries its gate key and an empty,
    hidden hint on its name line, and the script that fills it loads after
    the zoom control's core.

    3 Nov 2026: no level is named — no "· ≥z10" suffix and no note heading
    the menu — since the zoom control's scale shows the levels, and no
    second "Zoom in to view" line, which changed the row's height. The
    row's ``data-row-label`` stays the bare name, which
    map_basemap_picker.js reads.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("route_drawing", active=True):
        content = client.get(reverse("public:map")).content.decode()

    main = _layers_page(content, "main")
    # SNOW-1384: and Wildlife rest zones, on the drawing flag's pages.
    assert main.count("data-zoom-gate=") == 3
    for key, label in (
        ("terrain_filter", "Steep terrain"),
        ("ski_routes", "SAC ski touring"),
        ("rest_zones", "Wildlife rest zones"),
    ):
        start = main.index(f'data-zoom-gate="{key}"')
        row = main[start : main.index("</li>", start)]
        assert re.search(rf"data-row-label>{label}</span>", row)
        assert re.search(r"data-zoom-hint\s+hidden></span>", row)
        assert "Zoom in to view" not in row
    assert "data-zoom-suffix" not in main
    assert "data-zoom-note" not in main
    assert 'id="map-layers-zoom-strings-template"' in content
    assert 'data-string="zoom-in">· zoom in<' in content
    assert content.index("/static/js/zoom_control_core.js") < content.index(
        "/static/js/map_layers_zoom_gates.js"
    )


@pytest.mark.django_db
def test_layers_menu_without_zoom_limited_layers_has_no_gate_rows() -> None:
    """SNOW-1280: an anonymous visitor on an environment without terrain
    tiles sees neither zoom-limited row, so nothing carries a gate key.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert "data-zoom-gate=" not in _layers_page(content, "main")


@pytest.mark.django_db
def test_map_layer_menu_options_pages() -> None:
    """SNOW-1266: what each options page holds, and that none shows at first.

    Providers and opacity under bulletins, the EAWS tiers and unsupported
    regions under boundaries. The menu renders the same rows for everyone —
    favourites and routes included; tapping one of those two signed out
    hands off to the sign-in sheet, a JS behaviour covered in tests/js.
    Only the FIRST provider row says "bulletins" (SNOW-904).
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    for slug in ("bulletins", "boundaries", "basemap"):
        tag = _one(
            rf'(<ul[^>]*data-layers-page="{slug}"[^>]*>)', content, f"the {slug} page"
        )
        assert re.search(r"\shidden[\s>]", tag), tag
        assert "data-layers-back" in _layers_page(content, slug)

    bulletins = _layers_page(content, "bulletins")
    for key in ("country.ch", "country.fr", "country.albina"):
        assert f'data-overlay-key="{key}"' in bulletins, key
    boundaries = _layers_page(content, "boundaries")
    for key in ("l1", "l2", "l4", "unsupported"):
        assert f'data-overlay-key="{key}"' in boundaries, key

    for label in (
        "SLF bulletins (CH)",
        "MétéoFrance (FR)",
        "ALBINA (AT, IT)",
        "Observations",
        "Major regions (EAWS L1)",
        "Downloads",
    ):
        assert label in content, label
    assert 'data-overlay-key="slope"' not in content
    assert "MétéoFrance bulletins" not in content
    assert "ALBINA bulletins" not in content


@pytest.mark.django_db
def test_map_layer_menu_master_switches_render_their_state() -> None:
    """SNOW-1266: bulletins and boundaries carry a switch of their own.

    Each is derived from the rows on its page, and renders the configured
    defaults (an opacity step above 0; one EAWS tier) as on, so the first
    paint agrees with the map before map_basemap_picker.js runs.
    """
    content = Client().get(reverse("public:map")).content.decode()
    for slug in ("bulletins", "boundaries"):
        tag = _one(rf'(<button[^>]*data-layer-master="{slug}"[^>]*>)', content, slug)
        assert 'role="menuitemcheckbox"' in tag
        assert 'aria-checked="true"' in tag
        assert "data-layer-switch" in tag


@pytest.mark.django_db
def test_map_layer_menu_renders_sync_status_dots() -> None:
    """
    SNOW-505: each always-rendered overlay row (l1/l2/l4/resorts) carries
    a server-rendered ``.sync-dot`` starting at ``data-sync-state="unknown"``
    — ``map_layer_sync_status.js`` resolves it to cached/uncached the first
    time the popover opens.

    SNOW-521 dropped the L3 (bulletin groupings) overlay row entirely.
    SNOW-656 briefly added a Bulletins row and then removed it again: the
    bulletin-fill control is a roundel on the map, not a row in this menu, so
    it has no dot here. Its feed (``/api/ratings/``) is one of the four a
    country load fetches, so a country missing it already shows red on its
    own row.

    SNOW-904 added the three user-data rows to this list. All three are
    IndexedDB-backed and probed like any other resource, so all three carry
    a dot — and the two rows that carry NONE are asserted separately, in
    ``test_the_two_dotless_rows_carry_no_dot``.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    for key in (
        "l1",
        "l2",
        "l4",
        "weather",
        "favourites",
        "routes",
        "community_reports",
    ):
        key_idx = content.index(f'data-overlay-key="{key}"')
        button_close_idx = content.index("</button>", key_idx)
        button_scope = content[key_idx:button_close_idx]
        assert 'class="sync-dot" data-sync-state="unknown"' in button_scope, key
    assert 'data-overlay-key="l3"' not in content
    assert 'data-overlay-key="bulletins"' not in content
    # SNOW-1504: resorts are not a map layer, so they have no row or dot.
    assert 'data-overlay-key="resorts"' not in content


@pytest.mark.django_db
def test_the_dotless_row_carries_no_dot() -> None:
    """SNOW-904: the downloads row renders without a ``.sync-dot``.

    Downloads draws a list that is local by definition, so its answer is
    always yes and the dot carries no information. (SNOW-1073 removed the
    other dotless row, swisstopo's slope raster.)

    A green dot on this menu means one thing since SNOW-904 — the payload
    this row draws is in a cache right now — and a row that cannot answer
    that question gets no dot rather than a permanently blank one.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    for key in ("downloads",):
        key_idx = content.index(f'data-overlay-key="{key}"')
        button_scope = content[key_idx : content.index("</button>", key_idx)]
        assert "sync-dot" not in button_scope, key


@pytest.mark.django_db
def test_map_layer_menu_holds_every_user_data_row() -> None:
    """
    SNOW-904 inverts what SNOW-658 asserted here. That ticket took the
    favourites and community_reports rows OUT of this menu and into the
    footer of the panel each subject's roundel opens, on a "one subject,
    one way in" rule; SNOW-687 gave routes the same treatment, and
    SNOW-645 had already done it for downloads.

    The cost was that a reader asking what can go on their map had to open
    five surfaces to find out, and no single surface answered it. All four
    are rows here now, driving the same ``window.pwa*Overlay`` bridges.

    The two-capsule control column put a "Show on the map" switch back in
    each panel, bound to its row here rather than replacing it — so the
    menu still holds every row, and each switch renders inside its own
    panel's <template>, never in the menu.

    Asserted for a signed-in user, mirroring the test this replaces.
    """
    account = AccountFactory.create()
    client = Client()
    client.force_login(account.user)
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    for key in ("favourites", "community_reports", "routes", "downloads"):
        assert f'data-overlay-key="{key}"' in content, key
    # The menu runs from its own opening tag to the chevron that follows it
    # in the stack; no panel switch may render inside that span.
    menu_start = content.index('id="basemap-menu"')
    menu_end = content.index('id="map-saved-rail"')
    for toggle_id in (
        "map-favourites-overlay-toggle",
        "map-community-reports-overlay-toggle",
        "map-routes-overlay-toggle",
        "map-downloads-overlay-toggle",
    ):
        toggle_idx = content.index(f'id="{toggle_id}"')
        assert not menu_start < toggle_idx < menu_end, toggle_id


@pytest.mark.django_db
def test_basemap_menu_omits_sync_status_caption() -> None:
    """
    SNOW-521 removed the "Browsed areas only" ``#basemap-sync-status``
    caption row from the "Base map" section — its coverage story is now
    carried entirely by the per-region download icon in
    ``#region-readout``, not a basemap-wide caption.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    assert 'id="basemap-sync-status"' not in content


@pytest.mark.django_db
class TestMapPageWindowFollowsTheData:
    """
    SNOW-1431: the scrubber's track is the latest bulletin run through today.

    ``data-season-start`` is the run's first rated day and
    ``data-season-end`` the later of its last rated day and today, whatever
    the calendar month (docs/decisions/date-windows-follow-the-data.md).
    """

    @staticmethod
    def _scrubber(url: str = "") -> str:
        """Return the scrubber's opening tag on the map page at ``url``."""
        content = Client().get(url or reverse("public:map")).content.decode()
        return _one(
            r'(<div[^>]*id="season-scrubber"[^>]*>)', content, "the season scrubber"
        )

    @freeze_time("2025-10-25")
    def test_an_october_bulletin_is_on_the_track(self) -> None:
        """A run that opens before 1 November starts the track there."""
        region = MicroRegionFactory.create(region_id="CH-5500")
        _rated(region, datetime.date(2025, 10, 20))

        scrubber = self._scrubber()

        assert 'data-season-start="2025-10-20"' in scrubber
        assert 'data-season-end="2025-10-25"' in scrubber
        assert 'data-on-track="true"' in scrubber

    @freeze_time("2026-08-15")
    def test_in_august_the_track_runs_from_the_run_to_today(self) -> None:
        """After a run ending in May the track still ends on today."""
        region = MicroRegionFactory.create(region_id="CH-5500")
        for day in (datetime.date(2025, 12, 10), datetime.date(2026, 5, 3)):
            _rated(region, day)
        for day in (datetime.date(2026, 1, 20), datetime.date(2026, 3, 5)):
            _rated(region, day)

        scrubber = self._scrubber()

        assert 'data-season-start="2025-12-10"' in scrubber
        assert 'data-season-end="2026-08-15"' in scrubber
        assert 'data-on-track="true"' in scrubber

    @freeze_time("2026-11-05")
    def test_a_run_that_starts_tomorrow_keeps_today_on_the_track(self) -> None:
        """The first bulletin after a gap can target tomorrow; today stays on."""
        region = MicroRegionFactory.create(region_id="CH-5500")
        _rated(region, datetime.date(2026, 4, 30))
        _rated(region, datetime.date(2026, 11, 6))

        scrubber = self._scrubber()

        assert 'data-season-start="2026-11-05"' in scrubber
        assert 'data-season-end="2026-11-06"' in scrubber
        assert 'data-on-track="true"' in scrubber

    @freeze_time("2026-02-15")
    def test_an_empty_db_gives_today_to_today(self) -> None:
        """With no rated row the track is today alone, and shown."""
        RegionDayRatingFactory.create(date=datetime.date(2026, 2, 1))

        scrubber = self._scrubber()

        assert 'data-season-start="2026-02-15"' in scrubber
        assert 'data-season-end="2026-02-15"' in scrubber
        assert 'data-on-track="true"' in scrubber

    @freeze_time("2026-08-15")
    def test_a_day_before_the_run_is_off_the_track(self) -> None:
        """A ``?d=`` before the run started hides the scrubber."""
        region = MicroRegionFactory.create(region_id="CH-5500")
        _rated(region, datetime.date(2025, 12, 10))

        url = f"{reverse('public:map')}?d=2025-11-30"

        assert 'data-on-track="false"' in self._scrubber(url)

    @freeze_time("2026-02-15")
    def test_the_run_is_cached_between_requests(self) -> None:
        """A second /map/ hit reuses the cached run rather than re-reading it."""
        region = MicroRegionFactory.create(region_id="CH-5500")
        _rated(region, datetime.date(2026, 2, 1))
        assert 'data-season-start="2026-02-01"' in self._scrubber()

        # An earlier rated day would move the start, if it were read.
        _rated(region, datetime.date(2026, 1, 10))
        assert 'data-season-start="2026-02-01"' in self._scrubber()

        cache.delete(LATEST_RUN_CACHE_KEY)
        assert 'data-season-start="2026-01-10"' in self._scrubber()

    @freeze_time("2026-02-15")
    def test_no_run_is_cached_as_a_value(self) -> None:
        """With no rated row, the cached ``[]`` still answers without a query."""
        assert cached_latest_run() is None
        assert cache.get(LATEST_RUN_CACHE_KEY) == []

    @freeze_time("2026-08-15")
    def test_the_ribbon_header_renders_with_no_rated_row(self) -> None:
        """An empty DB with CH-4115 present still renders the ribbon header.

        ``#season-ribbon`` carries ``#region-surface`` and ``#region-readout``
        (the region chip and pin roundel), so it must not depend on CH-4115
        having a rated day.
        """
        MicroRegionFactory.create(region_id="CH-4115")

        content = Client().get(reverse("public:map")).content.decode()

        for element_id in ("season-ribbon", "region-surface", "region-readout"):
            assert f'id="{element_id}"' in content, element_id


# ---------------------------------------------------------------------------
# SNOW-324: report_mode — floating Report button on the map
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_report_button_shown_for_anonymous_with_signin_cta() -> None:
    """Report button is shown for anonymous users (SNOW-333).

    Anonymous users see the button but are directed to sign in — report_eligible
    is False and data-signin-url is populated so report.js renders a CTA instead
    of the geolocation flow.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    # Button must be present so anonymous users can tap and see the sign-in CTA.
    assert "report-btn" in content
    # report_eligible must be false so JS branches to the CTA path.
    assert 'data-report-eligible="false"' in content
    # report_unverified must be false — anonymous users get the sign-in CTA, not
    # the "verify your email" prompt (SNOW-477).
    assert 'data-report-unverified="false"' in content
    # sign-in URL must be present so JS can build the CTA link.
    assert "data-signin-url" in content


@pytest.mark.django_db
def test_report_button_shown_for_account() -> None:
    """Report button and sheet are shown for a logged-in account."""
    account = AccountFactory.create()
    client = Client()
    client.force_login(account.user)
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert "report-btn" in content
    assert "report-sheet" in content
    assert "report.js" in content


@pytest.mark.django_db
def test_report_eligible_true_for_verified_user() -> None:
    """A verified user has report_eligible=True in the rendered button.

    Eligibility requires both authentication and a verified ``Account`` — the
    same gate the server enforces (SNOW-477) — so a bare authenticated user is
    not enough.
    """
    user = UserFactory.create()
    AccountFactory.create(user=user, is_verified=True)
    client = Client()
    client.force_login(user)
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert "report-btn" in content
    assert 'data-report-eligible="true"' in content
    assert 'data-report-unverified="false"' in content


@pytest.mark.django_db
def test_report_list_url_is_the_bare_list_endpoint() -> None:
    """The panel's list URL is ``observations:list`` with nothing appended.

    It carried ``?variant=map`` from SNOW-752 to SNOW-803, while
    ``/account/observations/`` read the same endpoint and must not get
    map-focus rows. That page is gone and the sheet is the endpoint's only
    surface, so the rows are map-focused unconditionally
    (tests/observations/test_views.py) and the URL has no variant to name.
    """
    user = UserFactory.create()
    AccountFactory.create(user=user, is_verified=True)
    client = Client()
    client.force_login(user)
    content = client.get(reverse("public:map")).content.decode()

    assert f'data-report-list-url="{reverse("observations:list")}"' in content
    assert "?variant=" not in content


@pytest.mark.django_db
def test_report_unverified_for_authenticated_unverified_user() -> None:
    """An authenticated-but-unverified user is not eligible but is flagged unverified.

    This is the SNOW-477 case: the client used to mark them eligible (auth
    only), so ``report.js`` fired the form-load GET which the server 403'd.
    ``report_eligible`` is now False and ``report_unverified`` is True so the
    sheet shows a "verify your email" prompt instead.
    """
    user = UserFactory.create()
    AccountFactory.create(user=user, is_verified=False)
    client = Client()
    client.force_login(user)
    response = client.get(reverse("public:map"))
    content = response.content.decode()
    assert "report-btn" in content
    assert 'data-report-eligible="false"' in content
    assert 'data-report-unverified="true"' in content


# ---------------------------------------------------------------------------
# Hover affordance (SNOW-658)
# ---------------------------------------------------------------------------

# Every clickable control on the map, by the class that identifies it. Each
# one had its own hover treatment before this ticket — four of them across
# these seven names — and each now carries the shared ``hover-affordance``
# class instead (src/css/main.css: pointer cursor plus a translucent
# infill).
MAP_CONTROL_CLASSES = (
    "map-utility-button",
    "basemap-menu-item",
    "map-fill-step",
    "map-download-control",
    "map-legend-toggle",
)

_CLASS_ATTR_RE = re.compile(r'class="([^"]*)"')


@pytest.mark.django_db
@pytest.mark.parametrize("control", MAP_CONTROL_CLASSES)
def test_every_map_control_carries_the_shared_hover_affordance(
    control: str,
) -> None:
    """A control a user can click says so under the pointer, the same way.

    Hugo: "The affordances are inconsistent - for all interactive elements
    (roundels, 'x' closure, 'add' buttons) it should be consistent on hover
    - change the mouse pointer, and add infill." The treatment lives in one
    class rather than in a hover pair per call site, which is what let four
    of them drift apart; this test is what stops a new control — or a new
    copy of an existing one — shipping without it.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    occurrences = [
        classes
        for classes in _CLASS_ATTR_RE.findall(content)
        if control in classes.split()
    ]
    assert occurrences, f"no {control} rendered — has it been renamed?"
    for classes in occurrences:
        assert "hover-affordance" in classes.split(), classes


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_the_layers_menu_has_no_slope_row() -> None:
    """SNOW-1073: swisstopo's slope raster, its row and its template are gone.

    The slope layer is the terrain filter's "colour by slope" mode, opened
    from the filter's own row, so Layers keeps no separate slope row — and
    nothing of the raster reaches ``#map`` for map.js to install.
    """
    content = Client().get(reverse("public:map")).content.decode()

    assert 'data-overlay-key="slope"' not in content
    assert "Display slope angles" not in content
    assert "data-slope-layer-eligible" not in content
    assert "data-slope-tile-url" not in content
    assert "hangneigung" not in content
    assert "js/slope_overlay_core" not in content
    assert 'data-testid="map-legend-slope"' not in content
    # The slope layer's way in is the terrain filter's row (SNOW-1109: a
    # checkbox) and the adjust button beside it.
    assert 'data-overlay-key="terrain"' in content
    assert "data-terrain-filter-open" in content


@pytest.mark.django_db
def test_the_basemap_page_holds_the_radios_alone() -> None:
    """SNOW-1266: one basemap is always drawn, so the page is a radio list.

    The downloaded-areas row that sat under the hairline moved to Yours,
    and the terrain filter that sat beside it is Steep terrain on level
    one. Level one's Basemap row has no switch — there is no "off".
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    page = _layers_page(content, "basemap")
    assert page.count('role="menuitemradio"') >= 1
    assert "data-overlay-key=" not in page
    assert "basemap-menu-separator" not in page
    assert 'data-layer-master="basemap"' not in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_slope_key_is_in_the_terrain_filter_legend_with_its_caveat() -> None:
    """SNOW-691, SNOW-1073: the five classes and a route to the caveats.

    The slope layer's key now sits in the terrain filter's legend section,
    shown in the slope mode. The link is the reason this test exists rather
    than a bare "the swatches are present". The caveats live on /help/
    because they run to several paragraphs in a panel that has room for
    none — but a shading a reader might mistake for permission cannot ship
    with no path to the warnings, so the heading being a link is the
    load-bearing part.
    """
    content = Client().get(reverse("public:map")).content.decode()
    legend = content[content.index('data-testid="map-legend-terrain-filter"') :]
    legend = legend[: legend.index("</section>")]

    for band in ("30–35°", "35–40°", "40–45°", "45–50°", "Over 50°"):
        assert band in legend, band
    assert "#help-topic-slope" in legend


# ---------------------------------------------------------------------------
# SNOW-792 — the map's date picker
# ---------------------------------------------------------------------------


class _AncestorIdFinder(HTMLParser):
    """Collect the ``id`` of every open element enclosing a target id.

    Stdlib rather than a parser dependency, matching ``_CollapsibleChildCounter``
    above. ``_VOID`` keeps self-closing tags from opening a level, which would
    otherwise leave the stack permanently too deep and report ancestors that
    closed long ago.
    """

    _VOID = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
            "path",
            "polygon",
            "polyline",
            "circle",
            "rect",
            "line",
            "use",
            "stop",
        }
    )

    def __init__(self, target_id: str) -> None:
        super().__init__(convert_charrefs=True)
        self._target = target_id
        self._stack: list[str | None] = []
        #: ``None`` until the target is seen — distinguishes "not found"
        #: from "found at top level", which are different failures.
        self.ancestors: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Push a level, recording the enclosing ids if this is the target."""
        if tag in self._VOID:
            return
        element_id = dict(attrs).get("id")
        if element_id == self._target and self.ancestors is None:
            self.ancestors = [i for i in self._stack if i is not None]
        self._stack.append(element_id)

    def handle_endtag(self, tag: str) -> None:
        """Pop a level."""
        if tag in self._VOID:
            return
        if self._stack:
            self._stack.pop()


def _ancestor_ids(content: str, target_id: str) -> list[str]:
    """The ids of every element enclosing ``target_id``, outermost first.

    Args:
        content: The rendered page.
        target_id: The ``id`` to locate.

    Returns:
        The enclosing ids that carry one.

    """
    finder = _AncestorIdFinder(target_id)
    finder.feed(content)
    assert finder.ancestors is not None, f"#{target_id} is not on the page"
    return finder.ancestors


def _one(pattern: str, content: str, what: str) -> str:
    """The first capture group of ``pattern`` in ``content``, or fail saying what.

    A bare ``re.search(...).group(1)`` in a test reports an ``AttributeError``
    on ``None`` when the markup it is looking for has gone, which names the
    test's own line rather than the thing that disappeared.

    Args:
        pattern: A regex with at least one capture group.
        content: The rendered page.
        what: What is being looked for, for the failure message.

    Returns:
        The first capture group.

    """
    match = re.search(pattern, content, re.S)
    assert match is not None, f"{what} is missing from the map page"
    return match.group(1)


@pytest.mark.django_db
def test_map_calendar_toggle_is_the_date_control() -> None:
    """
    The calendar toggle IS the date readout — one control, not two.

    SNOW-794 merged them. ``#map-date-ribbon`` said the day and
    ``#map-calendar-toggle``, a transport button over in the scrubber's row,
    changed it: two halves of one job, a screen apart. They are now one pill
    in the bottom-left stack, with the readout nested inside the button.

    Both ids survive, and that is the point of this test: ``map.js`` writes
    the date into ``#map-date-ribbon`` on every date-changed / preview /
    playback frame, and ``map_calendar.js`` binds ``#map-calendar-toggle``
    for open/close and aria-expanded. Nesting is what let the merge happen
    without either module knowing.

    It deliberately no longer carries ``.scrubber-transport-button``. That
    class is hidden by the scrubber's ``loading`` and ``error`` states, and
    since SNOW-794 the calendar is the map's ONLY date control below 640px
    and whenever the day shown is out of season — gating it on the
    scrubber's data would leave those visitors with no way to change the
    date at all.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    toggle = _one(
        r'(<button[^>]*id="map-calendar-toggle"[^>]*>)',
        content,
        "the calendar toggle",
    )
    assert "map-date-control" in toggle
    assert "scrubber-transport-button" not in toggle
    # The readout lives INSIDE the button — that nesting is the merge.
    assert "map-calendar-toggle" in _ancestor_ids(content, "map-date-ribbon")


@pytest.mark.django_db
def test_map_calendar_toggle_points_at_the_popup() -> None:
    """The toggle is wired to the popup for assistive technology.

    ``aria-controls`` has to name an element that exists, and
    ``aria-expanded`` has to ship in its closed state — map_calendar.js
    only ever flips it.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    toggle = _one(
        r'(<button[^>]*id="map-calendar-toggle"[^>]*>)',
        content,
        "the calendar toggle",
    )
    assert 'aria-controls="map-calendar"' in toggle
    assert 'aria-expanded="false"' in toggle
    assert 'id="map-calendar"' in content


@pytest.mark.django_db
def test_map_calendar_ships_hidden() -> None:
    """The popup is closed at first paint.

    Server-rendered rather than hidden by JS on boot: a grid that flashes
    over the map before the module runs is a visible defect, and the module
    is deferred.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    popup = _one(r'(<div[^>]*id="map-calendar"[^>]*>)', content, "the calendar popup")
    assert "hidden" in popup
    assert 'data-state="closed"' in popup


@pytest.mark.django_db
def test_map_calendar_carries_the_paging_floor() -> None:
    """
    The popup's paging floor and today match the scrubber's.

    The calendar pages from ``data-season-start`` until the ratings payload
    resolves, so it must agree with the scrubber's. It no longer reads a
    season end: the grid fills the days that have a bulletin instead.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    popup = _one(r'(<div[^>]*id="map-calendar"[^>]*>)', content, "the calendar popup")
    scrubber = _one(r'(<div[^>]*id="season-scrubber"[^>]*>)', content, "the scrubber")
    for attribute in ("data-season-start", "data-today"):
        value = _one(rf'{attribute}="([^"]*)"', popup, attribute)
        assert value, f"{attribute} is empty on the calendar popup"
        assert f'{attribute}="{value}"' in scrubber
    assert "data-season-end" not in popup


@pytest.mark.django_db
def test_map_calendar_carries_translated_labels() -> None:
    """
    Every word in the grid comes from the server.

    ``makemessages`` never scans JavaScript, so a month name written as a JS
    literal ships as English to every locale (docs/i18n.md). The popup
    builds its grid client-side, which makes this attribute and the weekday
    row the only route those words have onto the page.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    popup = _one(r'(<div[^>]*id="map-calendar"[^>]*>)', content, "the calendar popup")
    months = _one(r'data-months="([^"]*)"', popup, "data-months").split("|")
    assert len(months) == 12
    assert months[0] == "January"
    assert months[11] == "December"

    weekdays = _one(
        r'<div class="map-calendar-weekdays"[^>]*>(.*?)</div>',
        content,
        "the weekday header",
    )
    # Monday first, matching buildMonthGrid's cell order — a Sunday-first
    # header over a Monday-first grid mislabels every column.
    assert re.findall(r"<span>([^<]*)</span>", weekdays)[0] == "Mon"


@pytest.mark.django_db
@freeze_time("2026-02-15")
def test_scrubber_track_spans_the_season_not_a_rolling_window() -> None:
    """
    ``#season-scrubber``'s bounds are the latest run, and nothing wider.

    SNOW-794's first pass gave it a twelve-month rolling window with the
    season drawn on it as a band, so it could place any day the calendar
    offers. That made one control try to be two. The calendar is "pick a
    date, any date"; the scrubber spans the latest bulletin run through
    today (SNOW-1431), and is not shown for a day before it.
    """
    region = MicroRegionFactory.create(region_id="CH-5500")
    for day in (datetime.date(2026, 2, 10), datetime.date(2026, 2, 20)):
        _rated(region, day)

    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    scrubber = _one(
        r'(<div[^>]*id="season-scrubber"[^>]*>)', content, "the season scrubber"
    )
    # The latest run (SNOW-1431), not today-minus-a-year.
    assert 'data-season-start="2026-02-10"' in scrubber
    assert 'data-season-end="2026-02-20"' in scrubber
    assert "data-window-start" not in scrubber
    assert "data-window-end" not in scrubber


@pytest.mark.django_db
@freeze_time("2026-02-15")
def test_scrubber_is_revealed_only_for_a_day_on_its_track() -> None:
    """
    ``data-on-track`` follows the day the map is showing.

    The calendar is the scrubber's reveal. A day off the track (before the
    latest bulletin run, SNOW-1431) has no position on it, and a thumb
    clamped to whichever end it is past was the defect SNOW-794 opened with.

    Server-rendered from ``?d=`` so first paint is already right rather than
    correcting itself a frame later; static/js/map_scrubber_reveal.js keeps
    it current afterwards. The element is always rendered — one that is not
    in the DOM could not come back when the visitor picks a day on the track.
    """
    region = MicroRegionFactory.create(region_id="CH-5500")
    for day in (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)):
        _rated(region, day)

    client = Client()

    def on_track(url: str) -> str:
        scrubber = _one(
            r'(<div[^>]*id="season-scrubber"[^>]*>)',
            client.get(url).content.decode(),
            "the season scrubber",
        )
        return _one(r'data-on-track="(\w+)"', scrubber, "the on-track flag")

    home = reverse("public:map")
    # No ?d= — today stands in, and today is always on the track.
    assert on_track(home) == "true"
    assert on_track(f"{home}?d=2026-02-14") == "true"
    # Both edges are inclusive.
    assert on_track(f"{home}?d=2026-02-01") == "true"
    assert on_track(f"{home}?d=2026-02-28") == "true"
    # Off it, either side.
    assert on_track(f"{home}?d=2026-01-31") == "false"
    assert on_track(f"{home}?d=2025-07-15") == "false"
    # A malformed ?d= is no choice at all, so today decides — the same
    # reading the map itself takes, so the two cannot disagree.
    assert on_track(f"{home}?d=not-a-date") == "true"


@pytest.mark.django_db
def test_help_roundel_moved_out_of_the_overlay_column() -> None:
    """
    ``#map-help-toggle`` sits in the bottom-left stack, not the right column.

    Everything in ``.map-controls-br`` changes what the map SHOWS — layers,
    basemap, downloads, the UGC pins. Help changes nothing;
    it explains, which is what the bottom-left stack is for.

    The move also drops the collapsible group's child count by one, and
    map.css computes that group's open height from a hardcoded fallback —
    see ``test_collapsible_group_css_fallback_matches_the_rendered_child_count``,
    which is what catches the two going out of step.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    ancestors = _ancestor_ids(content, "map-help-toggle")
    assert "map-legend" in ancestors, (
        f"help should be in the bottom-left stack. Ancestors: {ancestors}"
    )
    assert "map-controls-collapsible" not in ancestors
    assert "map-controls-br" not in ancestors


@pytest.mark.django_db
def test_map_calendar_panel_lives_in_the_bottom_left_stack() -> None:
    """
    The panel renders inside ``#map-legend``, beside the legend card.

    SNOW-794 moved it. It was a ``position: fixed`` sheet at top level, in
    the bottom-RIGHT slot with the UGC panels — but its trigger moved to the
    bottom-left stack, and a panel that opens on the far side of the map
    from the button that opened it is a worse rule than the one it obeyed.

    It is now ``position: absolute``, anchored to that stack's own box, so
    the nesting is load-bearing rather than incidental: outside
    ``#map-legend`` it has no containing block to open from, and it would
    land in the viewport's corner instead of the map's.

    Still out of ``.map-controls-br`` — that column is z-index 4 and would
    trap it — which is the half of the old contract that survives.
    """
    client = Client()
    response = client.get(reverse("public:map"))

    ancestors = _ancestor_ids(response.content.decode(), "map-calendar")
    assert "map-legend" in ancestors, (
        "#map-calendar must be inside #map-legend — it is position:absolute "
        f"and that stack is its containing block. Ancestors: {ancestors}"
    )
    assert "map-controls-br" not in ancestors, (
        "#map-calendar is nested inside the bottom-right control stack "
        f"(z-index 4), which would trap it. Ancestors: {ancestors}"
    )


@pytest.mark.django_db
def test_map_calendar_toggle_sits_on_the_bottom_row_beside_the_scrubber() -> None:
    """
    The tap target is on the bottom-left stack's last line, ahead of the
    season scrubber that shares it.

    SNOW-794 took it out of the scrubber's transport row. The transport
    moves you ALONG the season; this jumps to a named day, and on the
    viewports where the scrubber is not drawn at all it is the only date
    control there is — so it cannot live inside the thing that disappears.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    assert "map-date-row" in _ancestor_ids(content, "map-calendar-toggle")
    # Ahead of the scrubber on that line, and out of the transport row.
    assert content.index('id="map-calendar-toggle"') < content.index(
        'id="season-scrubber"'
    )
    assert content.index('id="map-calendar-toggle"') < content.index(
        'id="scrubber-skip-end"'
    )


@pytest.mark.django_db
def test_map_calendar_is_in_the_help_tour() -> None:
    """The date control has its own step, in the "Read the map" chapter.

    SNOW-1118: the map shows one day at a time, which is part of reading it,
    so the step sits with the colours and the region rather than at the end
    of a walk down the bottom-left stack (SNOW-794's order).
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()

    step = re.search(
        r'<li\s+data-help-target="#map-calendar-toggle"\s+data-help-chapter="([a-z]+)"',
        content,
    )
    assert step is not None
    assert step.group(1) == "read"


@pytest.mark.django_db
def test_downloads_row_template_renders_a_pressable_name() -> None:
    """SNOW-811: the downloads row's name is a button that frames its area.

    The other three map panels reach the shared row's focus slot by passing
    ``focus_target`` with a coordinate they already have. This panel's rows
    are cloned from a ``<template>`` and filled by JS, so it reaches the
    same slot through ``js_filled`` and gets the button with an EMPTY
    ``data-row-focus`` for ``buildRow`` to stamp — the same value-less-here
    shape ``data-downloads-rename`` and ``data-downloads-delete`` use.

    Asserted on the rendered template rather than trusted to the Vitest
    fixture, which is a hand-copy of this markup: the two drifting apart is
    exactly what a server-side assertion catches.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    row_template = content.split('id="map-downloads-row-template"', 1)[1].split(
        "</template>", 1
    )[0]
    assert "data-row-label" in row_template
    assert 'data-row-focus=""' in row_template
    # The inert span branch is what this ticket replaced; a row template
    # carrying it again would be the regression.
    assert "<span data-row-label" not in row_template


@pytest.mark.django_db
def test_downloads_strings_template_carries_the_focus_label() -> None:
    """The focus button's accessible name is server-translated (SNOW-811).

    ``buildRow`` fills the label, so "Zoom to <name>" cannot be a literal in
    ``map_downloads_manager.js`` — ``makemessages`` never scans JavaScript,
    and ``tox -e i18n-lint`` fails the build for one. It is rendered here
    and read back through ``window.pwaStrings``.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    strings = content.split('id="map-downloads-strings-template"', 1)[1].split(
        "</template>", 1
    )[0]
    assert 'data-string="focus-row-label"' in strings
    assert "Zoom to" in strings


@pytest.mark.django_db
def test_downloads_row_menu_offers_download_here_first_and_forget_last() -> None:
    """SNOW-1135: an account-only row's pair, in the menu, in rule-4 order.

    The menu carries every item ``buildRow`` may keep, and it strips the
    ones a row does not earn — so the ORDER is fixed here, in the rendered
    template: the constructive action first, the destructive one last.
    Forget also renders as a bare icon, for an account-only row that has
    it as its only action.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    row_template = content.split('id="map-downloads-row-template"', 1)[1].split(
        "</template>", 1
    )[0]
    menu = row_template.split('role="menu"', 1)[1]
    inline = row_template.split('role="menu"', 1)[0]
    positions = [
        menu.index(hook)
        for hook in (
            "data-downloads-here",
            "data-downloads-sync",
            "data-downloads-rename",
            "data-downloads-delete",
            "data-downloads-forget",
        )
    ]
    assert positions == sorted(positions)
    assert "data-downloads-forget" in inline


@pytest.mark.django_db
def test_downloads_strings_template_carries_the_forget_copy() -> None:
    """SNOW-1135: Forget's confirm, its accessible name and its failure line.

    Plus the Remove confirm for a synced row, which points at "Not on this
    device" — where the area stays after a removal.
    """
    client = Client()
    response = client.get(reverse("public:map"))
    content = response.content.decode()

    strings = content.split('id="map-downloads-strings-template"', 1)[1].split(
        "</template>", 1
    )[0]
    for key in (
        "confirm-forget",
        "forget-row-label",
        "forget-failed",
        "confirm-remove-kept",
    ):
        assert f'data-string="{key}"' in strings
    assert "removed from your account" in strings
    assert "Not on this device" in strings


@pytest.mark.django_db
def test_downloads_group_template_carries_download_all() -> None:
    """SNOW-1140: "Download all" is rendered on the group heading.

    ``buildGroup`` keeps it only on the "Not on this device" group with two
    or more restorable rows, so the template renders it on every group and
    the label is server-translated here rather than written in JavaScript.
    """
    content = Client().get(reverse("public:map")).content.decode()
    group = content.split('id="map-downloads-group-template"', 1)[1].split(
        "</template>", 1
    )[0]
    assert 'data-hook="group-action"' in group
    assert "Download all" in group


@pytest.mark.django_db
def test_downloads_strings_template_carries_the_restore_copy() -> None:
    """SNOW-1140: the Download all confirms and the restore notice's title."""
    content = Client().get(reverse("public:map")).content.decode()
    strings = content.split('id="map-downloads-strings-template"', 1)[1].split(
        "</template>", 1
    )[0]
    for key in (
        "confirm-download-all",
        "confirm-download-all-other",
        "restore-notice",
        "restore-notice-one",
    ):
        assert f'data-string="{key}"' in strings
    assert "of your downloads" in strings


@pytest.mark.django_db
def test_map_renders_the_restore_notice_hidden_with_its_cta() -> None:
    """SNOW-1140: the one-time notice ships hidden, with the hooks JS uses.

    It is revealed only by ``map_downloads_manager.js``, and only for a
    signed-in visitor online — so the server never renders it visible.
    """
    content = Client().get(reverse("public:map")).content.decode()
    notice = content.split('id="map-downloads-restore-notice"', 1)[1].split(
        'id="map-downloads-restore-notice-open"', 1
    )[0]
    assert "hidden" in notice.split(">", 1)[0]
    assert 'id="map-downloads-restore-notice-title"' in notice
    assert 'id="map-downloads-restore-notice-open"' in content
    assert "Show downloads" in content
    assert "js/downloads_restore_queue_core.js" in content


_MAP_STATE_JS = Path(__file__).parent.parent.parent / "static" / "js" / "map_state.js"


@pytest.mark.django_db
def test_the_route_terrain_strings_are_gone() -> None:
    """No ``route-terrain-*`` key is rendered or mirrored (SNOW-1095).

    They were the route detail sheet's terrain line — steepest angle,
    length over 30°, unsurveyed length, no-fall passages — and went with
    the sheet. Checked in BOTH hand-maintained places: the strings
    template and the ``MAP_STRINGS`` fallbacks in ``map_state.js``.
    """
    content = Client().get(reverse("public:map")).content.decode()
    template = content.split('id="map-strings-template"', 1)[1]
    strings = template.split("</template>", 1)[0]
    fallbacks = _MAP_STATE_JS.read_text(encoding="utf-8")

    assert 'data-string="route-terrain-' not in strings
    assert "'route-terrain-" not in fallbacks


@pytest.mark.django_db
def test_the_route_key_names_the_two_kinds_of_leg() -> None:
    """A climb and a descent each have a row, and nothing is left of the bands.

    SNOW-1017 redrew a saved route as its legs, so the key that explained
    six slope colours would now explain a line nobody can see.
    """
    content = Client().get(reverse("public:map")).content.decode()
    section = content.split('id="map-route-legs-section"', 1)[1]
    key = section.split("</section>", 1)[0]

    assert "map-legend-swatch--leg-climb" in key
    assert "Climbing" in key
    assert "map-legend-swatch--leg-descent" in key
    assert "Descending" in key
    # From ROUTE_SLOPE_MINZOOM the line is coloured by slope, which has
    # its own one row (the legend's every-overlay pass, 3 Nov 2026), not
    # SNOW-910's six bands.
    assert "map-legend-line--route-slope" in key
    assert "map-legend-swatch--slope-" not in key
    assert "Not surveyed" not in key


@pytest.mark.django_db
def test_the_route_key_has_no_row_for_marks_the_map_no_longer_draws() -> None:
    """No fall-line, crux or passage row: SNOW-1019 took all three marks off.

    A key row for a mark that is not on the map sends the reader looking
    for something that is not there.
    """
    content = Client().get(reverse("public:map")).content.decode()
    section = content.split('id="map-route-legs-section"', 1)[1]
    key = section.split("</section>", 1)[0]

    assert "map-legend-swatch--fall-line" not in key
    assert "map-legend-swatch--crux" not in key
    assert "map-legend-swatch--passage" not in key
    assert "Key passage" not in key
    assert "No-fall passage" not in key
    assert "point the way the ground falls" not in key
    # The profile's leg highlight (SNOW-1065) is described in the help
    # page's Map key topic since the legend's keys became marks only.
    assert "below the map" not in key


@pytest.mark.django_db
class TestFakeLocationGate:
    """``data-fake-location-allowed`` opens ``?loc=`` for testing only.

    A spoofed fix reaches the field-report flow as readily as it reaches the
    drop zone, and a made-up position on a community observation is bad data
    other people act on. So the client only honours ``?loc=`` when the
    server says it may.
    """

    def _flag(self, client: Client) -> str:
        content = client.get(reverse("public:map")).content.decode()
        marker = 'data-fake-location-allowed="'
        return content.split(marker, 1)[1].split('"', 1)[0]

    def test_anonymous_visitor_may_not_spoof(self, client: Client) -> None:
        """The gate is shut for the public, DEBUG off."""
        with override_settings(DEBUG=False):
            assert self._flag(client) == "false"

    def test_superuser_may_spoof(self, client: Client) -> None:
        """A superuser can test the position-dependent surfaces."""
        superuser = AccountFactory.create(
            user__email="loc-super@example.com",
            user__is_superuser=True,
            user__is_staff=True,
        )
        client.force_login(superuser.user)
        with override_settings(DEBUG=False):
            assert self._flag(client) == "true"

    def test_local_development_may_spoof(self, client: Client) -> None:
        """DEBUG is the other half — a dev server has no superuser to hand."""
        with override_settings(DEBUG=True):
            assert self._flag(client) == "true"


class TestTheMapPageFitsTheScreen:
    """The map page is exactly as tall as the area it is laid out in.

    ``min-height: 100dvh`` came out one status bar too tall in the iOS
    home-screen app, where the page starts below a black-translucent status
    bar but 100dvh still measures the whole screen; the page then scrolled,
    the nav off the top and the footer under the home indicator. The body
    is now a fixed ``height: 100%`` of html, which resolves against the
    area the page is actually laid out in.
    """

    CSS = (Path(settings.BASE_DIR) / "static" / "css" / "map.css").read_text()

    def _body(self, selector: str) -> str:
        """Return the body of the rule whose selector is exactly ``selector``.

        Args:
            selector: The rule's selector list, as written.

        Returns:
            The declarations between its braces.

        """
        rules: list[tuple[str, str]] = re.findall(r"([^{}]+)\{([^{}]*)\}", self.CSS)
        for found, body in rules:
            if " ".join(found.split("*/")[-1].split()) == selector:
                return body
        raise AssertionError(f"no rule for {selector!r} in map.css")

    @pytest.mark.django_db
    def test_the_map_page_body_carries_the_class(self) -> None:
        """/map/'s body is the one the rules below size."""
        content = Client().get(reverse("public:map")).content.decode()
        body_tag = re.search(r"<body[^>]*>", content)
        assert body_tag is not None
        assert "map-fullscreen" in body_tag.group(0)
        assert "min-h-screen" not in body_tag.group(0)

    def test_html_and_body_take_the_laid_out_height(self) -> None:
        """html and the map page's body are height: 100%, a fixed height."""
        body = self._body(
            "html:has(> body.map-fullscreen), html:has(> body.map-fullscreen) > body"
        )
        assert re.search(r"(^|;|\s)height:\s*100%", body)

    def test_the_installed_app_takes_the_whole_screen(self) -> None:
        """In standalone the page is 100vh, so the footer meets the bottom edge.

        With viewport-fit=cover, iPadOS 26 lays the installed app out short of
        the screen, so 100% left a dark band under the footer.
        """
        opener = "@media (display-mode: standalone) {"
        blocks = [
            self.CSS[at + len(opener) :].split("\n}", 1)[0]
            for at in (m.start() for m in re.finditer(re.escape(opener), self.CSS))
        ]
        sized = [
            block
            for block in blocks
            if "html:has(> body.map-fullscreen) > body" in block
        ]
        assert len(sized) == 1
        assert re.search(r"(^|;|\s)height:\s*100vh", sized[0])

    def test_the_bottom_row_sits_on_the_map_edge_gap(self) -> None:
        """The footer clears the home indicator, so the bottom row does not.

        Adding env(safe-area-inset-bottom) inside #map as well left a band
        between the bottom controls and the footer in the installed iPad app.
        Full map hides the footer, so there the row takes the inset back.
        """
        assert re.search(
            r"--map-bottom-row-offset:\s*var\(--map-edge-gap\);", self._body("#map")
        )
        assert re.search(
            r"--map-bottom-row-offset:\s*var\(--map-edge-inset-bottom\);",
            self._body("html[data-full-map] #map"),
        )

    def test_no_viewport_unit_minimum_can_push_the_page_taller(self) -> None:
        """The fallback is a height, not a 100dvh minimum."""
        body = self._body(".map-fullscreen")
        assert "min-height" not in body
        assert re.search(r"(^|;|\s)height:\s*100dvh", body)

    def test_the_nav_is_an_opaque_sticky_top_edge(self) -> None:
        """iOS 26 blurs the top edge unless a sticky, opaque box sits there.

        The nav is sticky at the top with the page's background, so WebKit
        extends its colour into the status bar instead of blurring it, and
        its z-index clears the map's 0-8 overlay band.
        """
        body = self._body("body.map-fullscreen > nav")
        assert re.search(r"(^|;|\s)position:\s*sticky", body)
        assert re.search(r"(^|;|\s)top:\s*0", body)
        assert re.search(r"(^|;|\s)z-index:\s*9", body)
        assert re.search(r"(^|;|\s)background-color:\s*var\(--color-bg\)", body)

    @pytest.mark.django_db
    def test_the_nav_is_a_direct_child_of_the_body(self) -> None:
        """The sticky rule's child combinator reaches the rendered nav."""
        content = Client().get(reverse("public:map")).content.decode()
        assert re.search(r"<body[^>]*>\s*<nav[\s>]", content)


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_terrain_filter_renders_when_tile_url_configured() -> None:
    """SNOW-978: an eligible page carries the filter's every surface.

    The tile template reaches ``#map`` for map.js; the layers menu gets the
    terrain filter's row; the legend section (with its summary line), the
    sheet and its two templates render; and both scripts load. The chip
    that used to sit along the map's top edge is gone — the menu row is the
    one way in.
    """
    content = Client().get(reverse("public:map")).content.decode()

    assert 'data-terrain-filter-eligible="true"' in content
    assert f'data-terrain-class-tile-url="{TERRAIN_CLASS_URL}"' in content
    assert "Terrain filter…" not in content
    assert 'id="map-terrain-filter-chip"' not in content
    assert "data-terrain-filter-legend-summary" in content
    assert 'data-testid="map-legend-terrain-filter"' in content
    assert 'id="map-terrain-filter-sheet"' in content
    assert 'id="map-terrain-filter-template"' in content
    assert 'id="map-terrain-filter-strings-template"' in content
    assert "js/terrain_filter_core" in content
    assert "js/terrain_filter_sheet" in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_terrain_filter_sheet_no_longer_says_switzerland_only() -> None:
    """SNOW-1459: the class tiles reach the Alps, and the sheet says so.

    Outside the outline (the Pyrenees, Corsica) the sheet still says there
    is no terrain data, in words that no longer claim Switzerland only.
    """
    content = Client().get(reverse("public:map")).content.decode()

    start = content.index('id="map-terrain-filter-strings-template"')
    strings = content[start : content.index("</template>", start)]
    assert "No terrain data here — the filter covers the Alps only." in strings
    assert "the filter covers Switzerland only" not in content
    assert "runout zones. Switzerland only." not in content
    assert "runout zones. It covers the Alps." in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_steep_terrain_row_is_a_switch_and_an_options_opener() -> None:
    """SNOW-1109, SNOW-1266: the switch toggles the filter; the left half adjusts it.

    The switch is a ``menuitemcheckbox`` overlay row keyed ``terrain``,
    which map_basemap_picker.js drives through window.pwaTerrainFilter. The
    opener is its own ``menuitem`` in the same ``<li>``, carrying the row's
    name and the filter's summary line, and it is the one that opens the
    sheet.
    """
    content = Client().get(reverse("public:map")).content.decode()
    start = content.index('data-overlay-key="terrain"')
    li = content[
        content.rindex('<li role="none" class="basemap-menu-layer"', 0, start) :
    ]
    li = li[: li.index("</li>")]

    switch = _one(r'(<button[^>]*data-overlay-key="terrain"[^>]*>)', li, "the switch")
    assert 'role="menuitemcheckbox"' in switch
    assert "basemap-menu-item--overlay" in switch
    assert 'aria-checked="false"' in switch
    assert 'aria-label="Steep terrain"' in switch
    opener = _one(r"(<button[^>]*data-terrain-filter-open[^>]*>)", li, "the opener")
    assert 'role="menuitem"' in opener
    assert 'aria-label="Steep terrain options"' in opener
    assert 'aria-controls="map-terrain-filter-sheet"' in opener
    assert "data-terrain-filter-summary" in li
    assert ">Steep terrain<" in li


def _problem_terrain_map() -> str:
    """The map page as an anonymous reader, with the terrain tiles configured.

    SNOW-1377 took SNOW-1374's flag off: every reader gets the controls.
    """
    return Client().get(reverse("public:map")).content.decode()


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_terrain_filter_sheet_has_no_problem_terrain_switch() -> None:
    """SNOW-1377: the bulletin's layer left the Steep terrain sheet.

    SNOW-1297 had put its switch at the sheet's top; it is switched from
    the layers menu and the region sheet now.
    """
    content = _problem_terrain_map()
    sheet = content[content.index('id="map-terrain-filter-template"') :]
    sheet = sheet[: sheet.index("</template>")]

    assert 'id="terrain-filter-problem-terrain-toggle"' not in sheet
    assert "data-panel-overlay-toggle" not in sheet
    assert "Sync with map terrain" not in sheet
    assert "Highlight problem terrain" not in sheet
    assert sheet.count('name="terrain-filter-mode"') == 2


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_terrain_filter_sheet_renders_the_compact_controls() -> None:
    """SNOW-1073, SNOW-1109: two mode tiles, the ramp, the rose, the lists.

    "One tint" is the server-rendered default; "By slope" is the slope
    layer. The sheet has no switch of its own (the menu row is the switch)
    and no segmented control; the ramp, the rose and the mountain carry
    their own key, so the colour key partial is the legend's alone. The
    legend keeps a heading per mode leading to its help topic.
    """
    content = Client().get(reverse("public:map")).content.decode()
    sheet = content[content.index('id="map-terrain-filter-template"') :]
    sheet = sheet[: sheet.index("</template>")]

    assert sheet.count('name="terrain-filter-mode"') == 2
    match = sheet[sheet.index('value="match"') :][:120]
    slope = sheet[sheet.index('value="slope"') :][:120]
    assert "checked" in match
    assert "checked" not in slope
    assert "One tint" in sheet
    assert "By slope" in sheet
    # 2026-10-23: "By bulletin" left for its own layers-menu row.
    assert "By bulletin" not in sheet
    assert 'value="bulletin"' not in sheet
    assert "segmented" not in sheet
    assert 'id="map-terrain-filter-enabled"' not in sheet
    assert "data-terrain-filter-availability" not in sheet
    assert "data-terrain-filter-key=" not in sheet
    assert "data-terrain-filter-bulletin" not in sheet
    assert "map-legend-swatch--terrain-very_high" not in sheet
    # The ramp: five toggle tiles, one per slope class.
    assert "data-terrain-filter-ramp" in sheet
    for index in range(5):
        assert f'data-slope-class="{index}"' in sheet
    assert "map-legend-swatch--terrain-nodata" in sheet
    # The rose: eight keyboard-operable wedges and the "All" centre.
    assert sheet.count('role="button"') == 9
    for octant in range(8):
        assert f'data-octant="{octant}"' in sheet
    assert "data-terrain-filter-all-aspects" in sheet
    # The mountain and the two lists, each opening on "Any".
    assert "data-terrain-filter-mountain" in sheet
    assert "data-terrain-filter-min-elevation" in sheet
    assert "data-terrain-filter-max-elevation" in sheet
    assert sheet.count('<option value="">Any</option>') == 2

    legend = content[content.index('data-testid="map-legend-terrain-filter"') :]
    legend = legend[: legend.index("</section>")]
    assert 'data-terrain-filter-key="slope" hidden' in legend
    assert "#help-topic-slope" in legend
    assert "#help-topic-terrain-filter" in legend
    assert 'data-terrain-filter-key="bulletin"' not in legend


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_highlight_problem_terrain_is_on_the_bulletins_page() -> None:
    """SNOW-1769: "Highlight problem terrain", a switch row under the bulletin.

    Hugo, 23 Oct: its own row, next to the bulletins it comes from; SNOW-1266
    moved it onto the Avalanche bulletins options page; since 3 Nov 2026 it
    sits under the providers and the opacity steps come last. SNOW-1377 drew it
    as a switch track ("Sync with map terrain" until SNOW-1769); it renders
    unchecked (map.js seeds it, on by default) for an anonymous reader, with
    no second line (SNOW-1410: redundant on this page). It is not a level-one layer,
    so it carries no data-layer-switch for the menu's count. Its key is its
    own legend section, hidden until the layer is on.
    """
    content = _problem_terrain_map()
    bulletins = _layers_page(content, "bulletins")
    row = bulletins[bulletins.index('data-overlay-key="problem_terrain"') - 250 :]
    row = row[: row.index("</button>")]
    assert 'role="menuitemcheckbox"' in row
    assert 'aria-checked="false"' in row
    assert "basemap-menu-layer-row" in row
    assert "group-aria-checked:bg-accent" in row
    assert "data-layer-switch" not in row
    assert ">Highlight problem terrain<" in row
    # SNOW-1769: said in place by the picker while the bulletin is off.
    assert re.search(r"data-row-reason\s+hidden\s*>\s*Needs the bulletin\s*<", row)
    # The hidden reason is its only second line.
    assert row.count("basemap-menu-item-detail") == 1
    assert "Sync with map terrain" not in content
    assert (
        bulletins.index('data-overlay-key="country.albina"')
        < bulletins.index('data-overlay-key="problem_terrain"')
        < bulletins.index('id="map-bulletin-opacity"')
    )
    assert 'data-overlay-key="problem_terrain"' not in _layers_page(content, "main")

    legend = content[content.index('data-testid="map-legend-problem-terrain"') :]
    legend = legend[: legend.index("</section>")]
    assert re.search(r"data-problem-terrain-legend\s+hidden", legend)
    assert "#help-topic-bulletin-terrain" in legend
    # SNOW-1769: two purples and no danger colour; described ground is the
    # dark one, said in words.
    assert "map-legend-swatch--terrain-slabs-high" in legend
    assert "map-legend-swatch--terrain-very_high" not in legend
    assert "All dark where the model is not used" in legend
    # Steep ground no problem describes is left clear (14 Nov 2026).
    assert "map-legend-swatch--terrain-undescribed" not in legend
    assert "map-legend-swatch--terrain-nodata" in legend
    assert 'id="map-problem-terrain-strings-template"' not in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
@pytest.mark.parametrize("signed_in", [False, True])
def test_problem_terrain_is_enabled_for_every_reader(signed_in: bool) -> None:
    """SNOW-1377: no flag — the map's script is told the layer may be drawn."""
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()
    assert 'data-problem-terrain-enabled="true"' in content
    assert 'data-overlay-key="problem_terrain"' in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL="")
def test_no_problem_terrain_row_without_the_terrain_tiles() -> None:
    """It paints from the terrain filter's tiles, so it shares their gate."""
    content = Client().get(reverse("public:map")).content.decode()
    assert 'data-problem-terrain-enabled="false"' in content
    assert 'data-overlay-key="problem_terrain"' not in content
    assert "data-problem-terrain-legend" not in content


@pytest.mark.django_db
@override_settings(
    TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL, TERRAIN_MSA_TILE_URL=TERRAIN_MSA_URL
)
def test_risk_slope_controls_render_with_the_40_m_tiles() -> None:
    """SNOW-1728: the template reaches ``#map``, and the menu gets both controls."""
    content = Client().get(reverse("public:map")).content.decode()

    assert f'data-terrain-msa-tile-url="{TERRAIN_MSA_URL}"' in content
    assert "Rate Swiss slopes by the steepest ground" in content
    assert 'data-risk-slope="radius"' in content
    assert 'data-risk-slope="point"' in content
    assert "Include ground under 30°" in content
    # Off the map_modes flag problem terrain has no page of its own, so they
    # follow its switch on the bulletins' page.
    bulletins = _layers_page(content, "bulletins")
    assert bulletins.index('data-overlay-key="problem_terrain"') < bulletins.index(
        'data-risk-slope="radius"'
    )


@pytest.mark.django_db
@override_settings(TERRAIN_MSA_TILE_URL=TERRAIN_MSA_URL)
def test_risk_slope_controls_are_problem_terrains_own_page_behind_the_flag() -> None:
    """Its level-one row gains an opener, and the bulletins' page loses them."""
    content = _menu_as(flag=True)
    main = _layers_page(content, "main")
    row = main[main.index('data-zoom-gate="problem_terrain"') :]
    row = row[: row.index("</li>")]
    tick = _one(r'(<button[^>]*data-overlay-key="problem_terrain"[^>]*>)', row, "tick")
    assert 'role="menuitemcheckbox"' in tick
    assert "basemap-menu-item--overlay" in tick
    assert "data-layer-switch" in tick
    assert 'aria-label="Highlight problem terrain"' in tick
    assert "data-layer-master" not in row
    assert 'data-layers-open="problem_terrain"' in row
    assert 'data-page-summary="problem_terrain"' in row

    page = _layers_page(content, "problem_terrain")
    assert 'class="basemap-menu-page-title">Highlight problem terrain<' in page
    assert 'id="basemap-menu-group-problem_terrain"' in page
    assert 'data-risk-slope="radius"' in page
    assert 'data-risk-slope="point"' in page
    assert ">Include ground under 30°<" in page
    assert "data-risk-gentle" in page
    assert content.count("data-risk-gentle") == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("class_url", "msa_url"), [(TERRAIN_CLASS_URL, ""), ("", TERRAIN_MSA_URL)]
)
def test_no_risk_slope_controls_without_the_40_m_tiles(
    settings: Any, class_url: str, msa_url: str
) -> None:
    """SNOW-1728: either setting empty leaves the page as it was."""
    settings.TERRAIN_CLASS_TILE_URL = class_url
    settings.TERRAIN_MSA_TILE_URL = msa_url
    content = Client().get(reverse("public:map")).content.decode()

    assert not re.search(r'data-terrain-msa-tile-url="[^"]', content)
    assert "data-risk-slope" not in content
    assert "data-risk-gentle" not in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL="")
def test_terrain_filter_absent_without_tile_url() -> None:
    """SNOW-978: the setting defaults to empty, which turns the filter off.

    Nothing of it renders — no row, no chip, no sheet, no script, and above
    all no tile template, which would be an invitation to install a layer
    the environment has not configured.
    """
    content = Client().get(reverse("public:map")).content.decode()

    assert 'data-terrain-filter-eligible="false"' in content
    # SNOW-1488: the Downloads sheet's hidden report host renders the
    # attribute EMPTY, as /offline/'s panel does; what must never render
    # is a template.
    assert not re.search(r'data-terrain-class-tile-url="[^"]', content)
    assert "data-terrain-filter-open" not in content
    assert 'data-overlay-key="terrain"' not in content
    assert 'id="map-terrain-filter-sheet"' not in content
    # SNOW-1412: the sheet's script loads for everyone (a member of
    # static/js/bundles/map.txt) and returns early without the sheet above.
    # The core is a plain library and loads either way.
    assert "js/terrain_filter_core" in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_steep_terrain_is_a_level_one_row_whose_options_are_the_filter_sheet() -> None:
    """SNOW-1266: "Steep terrain" sits in "Reference data" with the static
    layers, below the dated ones (the order of 3 Nov 2026).

    It is the terrain filter (SNOW-978/1109) named for what it draws. Its
    switch is the ``terrain`` overlay row; its options half opens the
    filter's own sheet, which IS that layer's options, rather than a page
    of the menu.
    """
    content = Client().get(reverse("public:map")).content.decode()
    main = _layers_page(content, "main")
    opener = main.index("data-terrain-filter-open")
    switch = main.index('data-overlay-key="terrain"')
    assert main.index('data-overlay-key="community_reports"') < opener < switch
    assert switch < main.index('data-layers-open="basemap"')
    assert ">Steep terrain<" in main
    assert 'aria-controls="map-terrain-filter-sheet"' in main


# ---------------------------------------------------------------------------
# The zoom control (SNOW-1077)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestZoomControl:
    """The zoom roundel is public; only its camera-zoom line is DEBUG.

    Before SNOW-1077 the slot held a DEBUG-only ``<output>`` that read the
    zoom and did nothing when pressed. The control is now a ``<button>``
    every reader gets, opening a flyout with − and +, so the page has to
    render it — and its script — with DEBUG off.
    """

    def _content(self, client: Client) -> str:
        return client.get(reverse("public:map")).content.decode()

    def test_renders_the_roundel_and_flyout_without_debug(self, client: Client) -> None:
        """The roundel controls its flyout, and the script loads."""
        with override_settings(DEBUG=False):
            content = self._content(client)
        assert 'id="map-zoom-toggle"' in content
        assert 'aria-controls="map-zoom-flyout"' in content
        assert 'id="map-zoom-flyout"' in content
        assert 'data-zoom-step="out"' in content
        assert 'data-zoom-step="in"' in content
        assert 'id="map-zoom-strings-template"' in content
        assert "js/map_zoom_control.js" in content
        assert "js/zoom_control_core.js" in content
        # The old DEBUG readout is gone, element and script alike.
        assert 'id="map-zoom-readout"' not in content
        assert "map_zoom_readout" not in content

    def test_roundel_is_a_button_with_a_zoom_level_name(self, client: Client) -> None:
        """A button, named "Zoom level" until the script adds the number."""
        with override_settings(DEBUG=False):
            content = self._content(client)
        start = content.rindex("<button", 0, content.index('id="map-zoom-toggle"'))
        tag = content[start : content.index(">", start)]
        assert "aria-label='Zoom level'" in tag or 'aria-label="Zoom level"' in tag
        assert 'aria-haspopup="dialog"' in tag
        assert 'aria-expanded="false"' in tag

    def test_flyout_is_a_named_dialog(self, client: Client) -> None:
        """What the roundel's aria-haspopup promises: a dialog with a name."""
        content = self._content(client)
        start = content.rindex("<div", 0, content.index('id="map-zoom-flyout"'))
        tag = content[start : content.index(">", start)]
        assert 'role="dialog"' in tag
        assert "aria-label='Zoom'" in tag or 'aria-label="Zoom"' in tag

    def test_camera_line_is_absent_without_debug(self, client: Client) -> None:
        """The two-decimal camera zoom is a developer's instrument."""
        with override_settings(DEBUG=False):
            assert "data-zoom-camera" not in self._content(client)

    def test_camera_line_renders_under_debug(self, client: Client) -> None:
        """DEBUG keeps what the hack-mode readout gave developers."""
        with override_settings(DEBUG=True):
            assert "data-zoom-camera" in self._content(client)

    def test_roundel_tops_the_bottom_left_stack(self, client: Client) -> None:
        """It sits above the help and (i) roundels, as the readout did."""
        content = self._content(client)
        zoom = content.index('id="map-zoom-toggle"')
        assert zoom < content.index('id="map-help-toggle"')
        assert zoom < content.index('id="map-legend-toggle"')


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_downloads_sheet_has_no_terrain_switch_when_the_filter_is_configured() -> None:
    """Every download includes terrain data, so the sheet offers no switch.

    The framing readout still carries the line that states what it adds.
    """
    content = Client().get(reverse("public:map")).content.decode()
    body = content[content.index('id="map-downloads-body-template"') :]
    body = body[: body.index("</template>")]

    assert "data-downloads-terrain" not in body
    assert 'id="map-downloads-terrain"' not in body
    assert 'id="map-frame-terrain-readout"' in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL="")
def test_downloads_sheet_has_no_terrain_data_without_the_filter() -> None:
    """SNOW-1072: no class tileset, no switch — there is nothing to include."""
    content = Client().get(reverse("public:map")).content.decode()

    assert "data-downloads-terrain" not in content
    assert 'id="map-downloads-terrain"' not in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_terrain_filter_sheet_has_the_standard_panel_header() -> None:
    """The filter opens as the standard map panel, headed like the UGC panels.

    The layers roundel's glyph (includes/_icon_layers.html) heads the panel,
    as the favourites, observations and routes roundels' glyphs head theirs,
    with the one-line context strip under the title.
    """
    content = Client().get(reverse("public:map")).content.decode()

    sheet = content[content.index('id="map-terrain-filter-template"') :]
    sheet = sheet[: sheet.index("</template>")]
    layers_glyph = '<path d="M12 2 2 7l10 5 10-5-10-5Z" />'
    assert layers_glyph in sheet
    assert "The map changes as you change these." in sheet
    roundel = content[content.index('id="basemap-toggle"') :][:1200]
    assert layers_glyph in roundel


# What a phone detent sheet covers at each detent, measured at 390×844
# (SNOW-1098): peek cuts the bottom row on both sides, half and full cover
# both stacks whole.
_SHEET_HIDES = {
    "peek": ("#map-legend-toggle",),
    "half": ("#map-controls-br", "#map-legend", "#map-saved-rail"),
    "full": ("#map-controls-br", "#map-legend", "#map-saved-rail"),
}


@pytest.mark.parametrize(("detent", "targets"), list(_SHEET_HIDES.items()))
def test_a_detent_sheet_hides_what_it_covers(
    detent: str, targets: tuple[str, ...]
) -> None:
    """Covered controls are hidden, not left cut or reachable by keyboard.

    The sheet slides over the furniture without moving it, so its top edge
    can land part-way up a roundel, and a covered button stays in the tab
    order. ``visibility: hidden`` on the covered ones removes both.
    """
    css = (settings.BASE_DIR / "static" / "css" / "map.css").read_text()
    hidden = {
        selector.strip()
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if "visibility: hidden" in body
        for selector in selectors.split("*/")[-1].split(",")
    }

    for target in targets:
        assert f":root[data-map-sheet='{detent}'] {target}" in hidden


@pytest.mark.django_db
def test_the_controls_a_detent_sheet_hides_are_on_the_page() -> None:
    """Every element the hide rules name renders, so no rule goes stale."""
    content = Client().get(reverse("public:map")).content.decode()

    for target in {t for targets in _SHEET_HIDES.values() for t in targets}:
        if target.startswith("#"):
            assert f'id="{target[1:]}"' in content
        else:
            assert target[1:] in content


class _SurfaceAncestry(HTMLParser):
    """Record, per element of interest, whether it sits inside the map surface.

    SNOW-1334. The key is an element's ``id``, or its tag name for ``nav``
    and ``footer``. The value is True when an open ancestor carries
    ``map-surface-light``. Tolerant of HTML's implicit closes: an end tag
    pops back to the nearest open element of the same name, so a ``<p>``
    or ``<li>`` the page never closes cannot leave the stack too deep.
    """

    _VOID = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "source",
            "track",
            "wbr",
        }
    )

    def __init__(self) -> None:
        """Start with an empty stack and nothing recorded."""
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self.inside: dict[str, bool] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Note where this element sits, then open it."""
        values = dict(attrs)
        within = bool(self._stack) and self._stack[-1][1]
        if values.get("id"):
            self.inside.setdefault(str(values["id"]), within)
        if tag in ("nav", "footer"):
            self.inside.setdefault(tag, within)
        if tag in self._VOID:
            return
        marks = "map-surface-light" in (values.get("class") or "").split()
        self._stack.append((tag, within or marks))

    def handle_endtag(self, tag: str) -> None:
        """Close back to the nearest open element of this name."""
        for depth in range(len(self._stack) - 1, -1, -1):
            if self._stack[depth][0] == tag:
                del self._stack[depth:]
                return


@pytest.mark.django_db
def test_the_map_surface_stays_light_and_the_chrome_does_not() -> None:
    """Everything the map page draws sits inside the light map surface.

    SNOW-1334: in dark mode the map's search, sheets, menus, toasts, date
    row and scrubber stay light, because every basemap is light. They
    inherit that from one ``map-surface-light`` wrapper around the whole
    content block. The site nav and footer, which base.html renders outside
    that block, stay in the page's theme.
    """
    content = Client().get(reverse("public:map")).content.decode()
    parser = _SurfaceAncestry()
    parser.feed(content)

    for element_id in (
        "map",
        "search-input",
        "search-results",
        "basemap-menu",
        "region-sheet",
        "favourite-sheet",
        "map-sheet-toast",
        "map-calendar-toggle",
    ):
        assert parser.inside.get(element_id) is True, element_id
    assert parser.inside.get("nav") is False
    assert parser.inside.get("footer") is False


def test_the_wrapper_adds_no_box() -> None:
    """The map surface wrapper is ``display: contents``.

    #map and every overlay are flex children of the full-screen body
    (static/css/map.css ``.map-fullscreen``); a wrapper with a box of its
    own would take that layout away from them.
    """
    template = (
        Path(settings.BASE_DIR) / "apps/map/templates/public/map.html"
    ).read_text()

    assert '<div class="map-surface-light contents">' in template


def test_map_css_has_no_dark_mode_rules_left() -> None:
    """No ``.dark`` rule in map.css repaints the map surface.

    SNOW-1334 removed the two blocks (fifteen selectors) that moved the
    scrubber, region readout and roundels onto light ink in dark mode.
    The surface no longer goes dark, so a new ``.dark`` rule here would
    paint dark-mode ink on light glass.
    """
    css = (Path(settings.BASE_DIR) / "static/css/map.css").read_text()
    rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    assert not re.search(r"(^|[\s,}])\.dark[\s.:\[]", rules)


def test_the_search_dropdown_draws_only_with_tokens() -> None:
    """Every colour in the search dropdown is a ``--color-*`` token.

    SNOW-1334: the rows named map.css's --ink / --muted / --border and
    beige and white literals, none of which has a dark value, so in dark
    mode the names sat at 1.2:1 on the dark card.
    """
    css = (Path(settings.BASE_DIR) / "static/css/map.css").read_text()
    start = css.index(".search-results {")
    end = css.index(".map-fullscreen {")
    block = re.sub(r"/\*.*?\*/", "", css[start:end], flags=re.S)

    assert not re.search(r"var\(--(ink|muted|border|paper)\)", block)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block)


@pytest.mark.django_db
def test_region_chip_is_gone() -> None:
    """SNOW-1422: the region chip (SNOW-1376) is removed, in both modes.

    A region past z10 is reached by zooming out or by search; nothing on
    the map page draws, strings or loads the chip.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert "map-region-chip" not in content
    assert "map_region_chip" not in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL)
def test_slopes_notice_renders_hidden_with_its_strings() -> None:
    """SNOW-1378: the card, its copy and its fallback key render, hidden.

    map_slopes_notice.js shows it once per device, the first time the map
    settles at z11 or closer over the bulletin's slopes.
    """
    content = Client().get(reverse("public:map")).content.decode()
    start = content.index('id="map-slopes-notice"')
    opening = content[content.rindex("<div", 0, start) : content.index(">", start)]
    assert re.search(r"\shidden\b", opening)
    assert 'role="region"' in opening
    key_url = reverse(
        "public:slopes_notice_key_partial", kwargs={"region_id": "XX-0000"}
    )
    assert f'data-key-url="{key_url}"' in opening
    card = content[start : content.index('id="map-slopes-notice-more"', start) + 300]
    text = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", card).split()))
    assert "Now showing the bulletin's slopes" in text
    assert (
        "Close in, the slopes the day's bulletin points to are drawn in purple "
        "over the region's colour. Zoom out to see the regions alone."
    ) in text
    assert "Got it" in text
    assert "What's shown?" in text
    assert f"{reverse('public:help')}#help-topic-bulletin-terrain" in card
    # The fallback is the legend's whole-scale key.
    assert "data-slopes-notice-key" in card
    assert "Described in the bulletin" in text
    assert "map-legend-swatch--terrain-slabs-high" in card
    assert "Additional steep terrain (>30°)" not in text
    assert "js/map_slopes_notice_core.js" in content
    assert "js/map_slopes_notice.js" in content


@pytest.mark.django_db
@override_settings(TERRAIN_CLASS_TILE_URL="")
def test_no_slopes_notice_without_the_terrain_tiles() -> None:
    """No tiles, no slopes painted, nothing to announce."""
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="map-slopes-notice"' not in content


# ---------------------------------------------------------------------------
# SNOW-1394: the Conditions switch (SNOW-1586; the Dated / Terrain toggle
# until then), behind the map_modes flag
# ---------------------------------------------------------------------------

MAP_MODE_MARKERS = (
    # A leading space, so data-testid="map-conditions-switch" is not counted.
    ' id="map-conditions-switch"',
    # The date row names every day with its weekday (15 Nov 2026).
    'data-date-style="weekday"',
    # The way back to today with the date row's "Today" gone (5 Nov 2026).
    ' id="map-calendar-today"',
    # Not map_mode.js: since SNOW-1412 it loads for everyone and returns
    # early without #map-conditions-switch (test_map_script_order.py).
)


def _map_as(*, signed_in: bool, flag: bool) -> str:
    """Render /map/ for a visitor or a signed-in user, with the flag set."""
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    with override_flag("map_modes", active=flag):
        return client.get(reverse("public:map")).content.decode()


@pytest.mark.django_db
def test_map_modes_toggle_renders_only_behind_the_flag() -> None:
    """Signed in with the flag: the switch and the core, each once, with
    the flag's data attribute on #map; the separate "Today" button goes,
    and the date names every day with its weekday.
    """
    content = _map_as(signed_in=True, flag=True)
    for marker in MAP_MODE_MARKERS:
        assert content.count(marker) == 1, marker
    assert 'data-map-modes-enabled="true"' in content
    # The pure core loads for everyone; the flag decides whether it is read.
    assert content.count("/static/js/map_mode_core.js") == 1
    assert 'id="map-today-control"' not in content
    # The Today panel's sun is a panel, not a map surface: it stays.
    assert 'id="map-today-panel-toggle"' in content
    # SNOW-1586: the Conditions switch sits right of the day steps.
    assert content.index('id="map-day-next"') < content.index(
        'id="map-conditions-switch"'
    )
    # The Terrain button and its strings went with the two-segment toggle.
    assert 'id="map-mode-terrain"' not in content
    assert 'id="map-mode-strings-template"' not in content


@pytest.mark.django_db
def test_the_conditions_switch_is_a_named_switch_drawn_with_the_track() -> None:
    """SNOW-1586: a role="switch" button named "Conditions", rendered on (a
    first visit's setting), drawn with the shared switch track, and with no
    visible label: the aria-label names it (Hugo, 29 Nov 2026).
    """
    content = _map_as(signed_in=True, flag=True)
    button = _one(
        r'(<button[^>]*id="map-conditions-switch".*?</button>)', content, "switch"
    )
    tag = button[: button.index(">")]
    assert 'role="switch"' in tag
    assert 'aria-checked="true"' in tag
    assert 'aria-label="Conditions"' in tag
    assert "group" in tag
    assert "group-aria-checked:bg-accent" in button
    assert ">Conditions<" not in button


@pytest.mark.parametrize("signed_in", [True, False])
@pytest.mark.django_db
def test_map_modes_toggle_is_absent_otherwise(signed_in: bool) -> None:
    """Outside the flag, signed in or not, the date row is as it was before
    the toggle.
    """
    flag = False
    content = _map_as(signed_in=signed_in, flag=flag)
    for marker in MAP_MODE_MARKERS:
        assert marker not in content, marker
    assert 'data-map-modes-enabled="false"' in content
    assert 'id="map-today-control"' in content


@pytest.mark.django_db
def test_the_calendar_carries_today_in_its_footer_behind_the_flag() -> None:
    """Behind map_modes the calendar card ends with a primary "Today",
    rendered disabled (a bare /map/ is today) for map_calendar.js to enable
    on another day; the undo glyph is the date row's old one.
    """
    content = _map_as(signed_in=True, flag=True)
    card = content[content.index('id="map-calendar"') :]
    card = card[: card.index('id="map-calendar-grid"') + 2000]
    start = card.index('id="map-calendar-today"')
    tag = card[card.rindex("<button", 0, start) : card.index(">", start)]
    assert "disabled" in tag
    assert "bg-text-1" in tag  # button_classes' primary
    assert "aria-label='Back to today'" in tag
    button = card[start : card.index("</button>", start)]
    assert 'd="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"' in button
    assert "Today" in button


@pytest.mark.django_db
def test_the_today_panel_has_no_map_elsewhere_notice() -> None:
    """No "Map shows … / Show today" in the Today panel (Hugo, 8 Nov 2026):
    a "Show today" on a panel, and a tab, named Today makes no sense.

    SNOW-1507: nor a day switch of its own; the date row is the card's.
    """
    content = _map_as(signed_in=True, flag=True)
    template = content[content.index('id="today-sheet-template"') :]
    template = template[: template.index("</template>")]
    assert "data-today-elsewhere" not in template
    assert "data-today-show" not in template
    assert "Show today" not in template
    assert "today-switch" not in template
    strings = content[content.index('id="today-strings-template"') :]
    strings = strings[: strings.index("</template>")]
    assert "showing-day" not in strings
    assert "showing-terrain" not in strings


@pytest.mark.django_db
def test_the_today_loading_line_marks_itself_as_on_its_way() -> None:
    """Today's loading line carries ``data-sheet-loading`` (16 Nov 2026).

    Today fills its card by a plain fetch, which static/js/map_sheet.js
    cannot see, so the line is how a card switch knows the cards are still
    on their way: it holds the height it was handed until the line is
    replaced. Without the mark it would let go to the loading line and grow
    again when the cards landed.
    """
    content = _map_as(signed_in=True, flag=True)
    template = content[content.index('id="today-sheet-template"') :]
    template = template[: template.index("</template>")]
    line = template[template.index("data-today-loading") :]
    assert "data-sheet-loading" in line[: line.index(">")]


# ---------------------------------------------------------------------------
# SNOW-1586: the layers menu opens on the Conditions group, behind the
# map_modes flag (SNOW-1421's tabs and per-mode blocks are gone)
# ---------------------------------------------------------------------------


def _menu_as(*, flag: bool) -> str:
    """Render /map/ signed in, with the layers that need flags or tiles."""
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_modes", active=flag),
        override_flag("route_drawing", active=True),
        override_settings(TERRAIN_CLASS_TILE_URL=TERRAIN_CLASS_URL),
    ):
        return client.get(reverse("public:map")).content.decode()


def _menu_header(content: str) -> str:
    """The layers menu's pinned header, up to level one."""
    start = content.index('class="basemap-menu-header"')
    return content[start : content.index('data-layers-page="main"', start)]


def _assert_layers_shared_header(header: str) -> None:
    """SNOW-1523: the layers glyph, "Layers" and ×, and no count.

    Args:
        header: The layers menu's pinned header.

    """
    row = header[: header.index('data-action="layers-close"')]
    icon = render_to_string("includes/_icon_layers.html", {"size": 22})
    assert icon in row
    title = re.search(r'text-lg font-semibold text-text-1"\s*>\s*Layers\s*<', row)
    assert title
    assert row.index(icon) < title.start()
    assert re.search(
        r'<button\s+type="button"\s+data-action="layers-close"\s+aria-label="Close map layers"',
        header,
    )
    assert ">Map layers<" not in header
    assert "data-layers-count" not in header
    assert "layers on" not in header


def _conditions_group(main: str) -> str:
    """The Conditions group on level one, from its marker to its list's end."""
    start = main.index("data-map-conditions-group")
    return main[start : main.index("</ul>", start)]


@pytest.mark.django_db
def test_layers_menu_header_has_no_mode_tabs_behind_the_flag() -> None:
    """The shared "Layers" header alone (SNOW-1523): no Conditions | Terrain
    tabs under it, and no per-mode blocks below.
    """
    content = _menu_as(flag=True)
    header = _menu_header(content)
    _assert_layers_shared_header(header)
    assert "data-map-mode-tab" not in content
    assert "map-mode-tabs" not in content
    assert "data-mode-only" not in content


@pytest.mark.django_db
def test_layers_menu_opens_on_the_conditions_group() -> None:
    """Level one, flag on (SNOW-1586): the Conditions group (its switch,
    then Avalanche danger, Problem terrain, Weather and Observations),
    then Steep terrain, SAC ski touring, Wildlife rest zones, Regions and
    Basemap, then "User data": Places, Routes, Downloads.
    """
    main = _layers_page(_menu_as(flag=True), "main")
    markers = [
        "data-map-conditions-group",
        "data-map-conditions-switch",
        'data-layer-master="bulletins"',
        'data-overlay-key="problem_terrain"',
        'data-overlay-key="weather"',
        'data-overlay-key="community_reports"',
        'data-overlay-key="terrain"',
        'data-layer-master="ski_touring"',
        'data-overlay-key="rest_zones"',
        'data-layers-open="boundaries"',
        'data-layers-open="basemap"',
        ">User data<",
        'data-overlay-key="favourites"',
        'data-overlay-key="routes"',
        'data-overlay-key="downloads"',
    ]
    positions = [main.index(marker) for marker in markers]
    assert positions == sorted(positions), markers
    assert ">Reference data<" not in main
    assert ">Your data<" not in main
    group = _conditions_group(main)
    for own in (
        'data-layer-master="bulletins"',
        'data-overlay-key="problem_terrain"',
        'data-overlay-key="weather"',
        'data-overlay-key="community_reports"',
    ):
        assert own in group, own
    for outside in (
        'data-overlay-key="terrain"',
        'data-overlay-key="rest_zones"',
        'data-layers-open="boundaries"',
        'data-overlay-key="favourites"',
    ):
        assert outside not in group, outside
    # Observations moved out of User data: one row, in the group.
    assert main.count('data-overlay-key="community_reports"') == 1


@pytest.mark.django_db
def test_conditions_group_header_is_its_switch_and_names_the_day() -> None:
    """The group's header row: the calendar glyph, "Conditions", a slot for
    the day map_mode.js fills, and the switch, a menuitemcheckbox on.
    """
    group = _conditions_group(_layers_page(_menu_as(flag=True), "main"))
    button = _one(
        r"(<button[^>]*data-map-conditions-switch.*?</button>)", group, "switch"
    )
    tag = button[: button.index(">")]
    assert 'role="menuitemcheckbox"' in tag
    assert 'aria-checked="true"' in tag
    assert 'aria-label="Conditions"' in tag
    assert "basemap-menu-item " not in tag  # the picker never binds it
    assert render_to_string("includes/_icon_calendar.html", {"size": 18}) in button
    assert ">Conditions<" in button
    assert "data-map-conditions-day" in button
    assert "group-aria-checked:bg-accent" in button


@pytest.mark.django_db
def test_conditions_group_rows_are_ticks() -> None:
    """Each row in the group draws a tick box (``_switch_track.html``'s
    ``tick``), not a track, and keeps its menuitemcheckbox and aria-checked.
    """
    group = _conditions_group(_layers_page(_menu_as(flag=True), "main"))
    for hook in (
        'data-layer-master="bulletins"',
        'data-overlay-key="problem_terrain"',
        'data-overlay-key="weather"',
        'data-overlay-key="community_reports"',
    ):
        button = _one(rf"(<button[^>]*{hook}.*?</button>)", group, hook)
        tag = button[: button.index(">")]
        assert 'role="menuitemcheckbox"' in tag, hook
        assert "aria-checked=" in tag, hook
        assert "M5 12.5 9.5 17 19 7.5" in button, hook  # the tick
        assert "group-aria-checked:translate-x-4.5" not in button, hook
    # The bulletins keep their way to their options page.
    assert 'data-layers-open="bulletins"' in group
    # Outside the group, rows keep their switches.
    main = _layers_page(_menu_as(flag=True), "main")
    rest = main[main.index('data-overlay-key="terrain"') :]
    assert "group-aria-checked:translate-x-4.5" in rest


@pytest.mark.django_db
def test_problem_terrain_is_a_first_level_row_behind_the_flag() -> None:
    """The problem-terrain switch leaves the bulletins' page for a row of
    its own, gated at z11, named "Highlight problem terrain" since SNOW-1769.
    """
    content = _menu_as(flag=True)
    main = _layers_page(content, "main")
    row = main[main.index('data-zoom-gate="problem_terrain"') :]
    row = row[: row.index("</li>")]
    assert 'data-overlay-key="problem_terrain"' in row
    assert ">Highlight problem terrain<" in row
    assert re.search(r"data-row-reason\s+hidden\s*>\s*Needs the bulletin\s*<", row)
    assert "data-layer-switch" in row
    assert 'data-overlay-key="problem_terrain"' not in _layers_page(
        content, "bulletins"
    )
    assert "Sync with map terrain" not in content


@pytest.mark.django_db
def test_regions_is_named_regions_behind_the_flag() -> None:
    """Boundaries is "Regions", on level one and on its page's header."""
    content = _menu_as(flag=True)
    main = _layers_page(content, "main")
    row = main[main.index('data-layers-open="boundaries"') :]
    assert ">Regions<" in row[: row.index("</li>")]
    page = _layers_page(content, "boundaries")
    assert 'class="basemap-menu-page-title">Regions<' in page
    assert ">Boundaries<" not in main + page


@pytest.mark.django_db
def test_layers_menu_is_unchanged_without_the_flag() -> None:
    """Off the flag: the shared "Layers" header (SNOW-1523), one list in
    the order of 3 Nov 2026, the problem-terrain switch on the bulletins'
    page, no tabs and no mode blocks.
    """
    content = _menu_as(flag=False)
    header = _menu_header(content)
    _assert_layers_shared_header(header)
    assert "data-map-mode-tab" not in content
    assert "data-mode-only" not in content
    main = _layers_page(content, "main")
    markers = [
        ">Reference data<",
        'data-layers-open="bulletins"',
        'data-overlay-key="weather"',
        'data-layers-open="boundaries"',
        'data-overlay-key="community_reports"',
        'data-overlay-key="terrain"',
        'data-layer-master="ski_touring"',
        'data-overlay-key="rest_zones"',
        'data-layers-open="basemap"',
        ">Your data<",
        'data-overlay-key="favourites"',
    ]
    positions = [main.index(marker) for marker in markers]
    assert positions == sorted(positions), markers
    assert 'data-overlay-key="problem_terrain"' not in main
    bulletins = _layers_page(content, "bulletins")
    assert 'data-overlay-key="problem_terrain"' in bulletins
    assert ">Highlight problem terrain<" in bulletins
    assert ">Boundaries<" in main


def test_map_css_draws_conditions_off_under_the_mode() -> None:
    """The stylesheet's alone (jsdom cannot compute it): with Conditions off
    (``:root[data-map-mode="terrain"]``, which only the flag's page carries)
    the date stepper stays but dims and takes no pointer, and the group
    folds to its switch, its ticks and day hidden. The tabs' and mode
    blocks' rules went with them (SNOW-1586).
    """
    css = _uncommented_css("static", "css", "map.css")
    assert re.search(
        r':root\[data-map-mode="terrain"\] \.map-day-step,\s*'
        r':root\[data-map-mode="terrain"\] \.map-date-control\s*'
        r"\{\s*pointer-events:\s*none;",
        css,
    ), "Conditions off must leave the date stepper unpressable"
    assert re.search(
        r':root\[data-map-mode="terrain"\] \.map-day-step > \*,\s*'
        r':root\[data-map-mode="terrain"\] \.map-date-control > \*\s*'
        r"\{\s*opacity:\s*0\.35;",
        css,
    ), "Conditions off must dim the date stepper"
    assert "display: none" not in "".join(
        re.findall(
            r':root\[data-map-mode="terrain"\] \.map-(?:day-step|date-control)[^{]*\{([^}]*)\}',
            css,
        )
    ), "the date stepper stays shown with Conditions off"
    assert ".map-conditions-switch-label" not in css
    assert re.search(
        r':root\[data-map-mode="terrain"\] #season-scrubber\s*\{\s*display:\s*none;',
        css,
    )
    assert re.search(
        r':root\[data-map-mode="terrain"\] \.basemap-menu-conditions-items,\s*'
        r':root\[data-map-mode="terrain"\] \[data-map-conditions-day\]\s*'
        r"\{\s*display:\s*none;",
        css,
    )
    for gone in (
        "data-mode-only",
        ".map-mode-tabs",
        ".basemap-menu-mode-block",
        ".map-mode-terrain",
        "data-map-mode-disabled",
    ):
        assert gone not in css, gone


def _flagged_map(*, map_3d: bool, map_modes: bool) -> str:
    """Return /map/'s HTML for a signed-in reader with the two flags as given."""
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_3d", active=map_3d),
        override_flag("map_modes", active=map_modes),
    ):
        return client.get(reverse("public:map")).content.decode()


@pytest.mark.django_db
def test_map_3d_alone_draws_the_3d_view() -> None:
    """SNOW-1451: map_3d without map_modes gets 3D on the map's dated view.

    The switch, the 3D scripts, ``#map``'s flag and the test panel all render,
    and the Conditions switch does not.
    """
    content = _flagged_map(map_3d=True, map_modes=False)
    assert 'id="map-view-toggle"' in content
    assert "js/map_view_3d.js" in content
    assert "js/map_3d_core.js" in content
    assert "js/map_3d_test.js" in content
    # SNOW-1466: the fly-past, after the 3D view it drives.
    assert "js/map_3d_flight_core.js" in content
    assert content.index("js/map_view_3d.js") < content.index("js/map_3d_flight.js")
    # SNOW-1549: the live flight's clock, before the driver that plays on
    # it, and the ?fly=verbier route's URL on the driver's tag.
    assert content.index("js/map_3d_flight_play_core.js") < content.index(
        "js/map_3d_flight.js"
    )
    assert 'data-fly-verbier="/static/flyby/verbier-one-run.geojson"' in content
    assert 'data-map-view-enabled="true"' in content
    assert 'id="map-3d-test-sheet"' in content
    assert 'id="map-conditions-switch"' not in content
    assert 'data-map-modes-enabled="false"' in content


@pytest.mark.django_db
def test_a_signed_out_3d_link_gets_the_flat_map() -> None:
    """SNOW-1450: /map/?view=3d signed out draws no 3D toggle or script."""
    response = Client().get(reverse("public:map"), {"view": "3d"})
    content = response.content.decode()
    assert response.status_code == 200
    assert 'id="map-view-toggle"' not in content
    assert "js/map_view_3d.js" not in content
    assert 'data-map-view-enabled="false"' in content


@pytest.mark.django_db
def test_a_route_share_visitor_outside_the_flag_gets_no_3d_link() -> None:
    """SNOW-1450: a followed share no longer brings the old 3D roundel.

    And with its sharer outside ``map_3d`` the share's 3D grant (SNOW-1469)
    opens nothing either, so the map stays flat.
    """
    share = RouteShareFactory.create()
    client = Client()
    client.get(reverse("routes:share_redirect_3d", args=[share.token]))
    content = client.get(
        reverse("public:map"), {"route_share": share.token, "view": "3d"}
    ).content.decode()
    assert 'id="map-3d-link"' not in content
    assert "js/map_3d_link.js" not in content
    assert 'id="map-view-toggle"' not in content


@pytest.mark.django_db
def test_both_flags_turn_the_roundel_into_the_3d_view() -> None:
    """SNOW-1449: in map_3d and map_modes the roundel tilts this map.

    A ``<button id="map-view-toggle" aria-pressed>`` with both faces, its
    strings, the basemap page's line and its tour step, and the view's
    scripts in place of the link's, with the terrain helper before the
    runner; ``#map`` says the view is on.
    """
    content = _flagged_map(map_3d=True, map_modes=True)
    assert 'id="map-view-toggle"' in content
    assert 'aria-pressed="false"' in content
    assert 'data-view-face="flat"' in content
    assert 'data-view-face="3d"' in content
    assert "aria-label='3D view'" in content
    assert "Back to 2D" not in content
    assert 'id="map-view-strings-template"' in content
    assert 'id="basemap-view-note"' in content
    assert 'data-help-target="#map-view-toggle"' in content
    assert 'data-map-view-enabled="true"' in content
    core = content.index("js/map_3d_core.js")
    helper = content.index("js/map_3d_terrain.js")
    assert core < helper < content.index("js/map_view_3d.js")


@pytest.mark.django_db
def test_the_3d_view_renders_its_fallback_strings() -> None:
    """SNOW-1455: the device, slow-frame and WebGL lines are in the strings template."""
    content = _flagged_map(map_3d=True, map_modes=True)
    template = content[content.index('id="map-view-strings-template"') :]
    template = template[: template.index("</template>")]
    for key, text in [
        ("why-device", "3D is not available on this device"),
        ("why-slow", "3D is too slow on this device"),
        ("why-webgl", "3D comes back once the map's graphics have reset"),
        ("left-webgl", "The map's graphics reset, so it is flat again."),
        ("left-slow", "Back in 2D: 3D is too slow on this device."),
    ]:
        assert f'data-string="{key}">{text}</span>' in template


@pytest.mark.django_db
def test_the_3d_view_renders_the_slow_prompt_strings() -> None:
    """SNOW-1463: the line and the two buttons the watchdog asks with."""
    content = _flagged_map(map_3d=True, map_modes=True)
    template = content[content.index('id="map-view-strings-template"') :]
    template = template[: template.index("</template>")]
    for key, text in [
        ("slow-prompt", "3D is running slowly here"),
        ("switch-2d", "Switch to 2D"),
        ("keep-3d", "Keep 3D"),
    ]:
        assert f'data-string="{key}">{text}</span>' in template


@pytest.mark.django_db
def test_the_3d_test_panel_renders_the_skipped_figure() -> None:
    """SNOW-1463: each pass's Details say how long was skipped for tiles."""
    content = _flagged_map(map_3d=True, map_modes=True)
    assert content.count('data-figure="skipped"') == 2
    assert "%(s)s s skipped while tiles loaded" in content


@pytest.mark.django_db
def test_the_3d_test_renders_only_with_the_3d_view() -> None:
    """SNOW-1456: the "?" menu's item, the panel, its strings and its script.

    Only behind map_3d_view_enabled() (map_3d, SNOW-1451): the panel
    carries where Send posts and the switches a result may record, and the
    why-slow line's link has its string.
    """
    content = _flagged_map(map_3d=True, map_modes=True)
    assert 'data-help-menu="test-3d"' in content
    assert "Test 3D on this device" in content
    assert 'id="map-3d-test-sheet"' in content
    assert (
        'data-sheet-side="left"' in content[content.index('id="map-3d-test-sheet"') :]
    )
    assert 'id="map-3d-test-template"' in content
    assert 'id="map-3d-test-strings-template"' in content
    assert f'data-url="{reverse("api:map_3d_test")}"' in content
    assert 'data-overlay-keys="terrain ski_tours ' in content
    assert 'data-string="test-device">Test this device</span>' in content
    assert "Send this result to Snowdesk?" in content
    assert content.index("js/map_view_3d.js") < content.index("js/map_3d_test.js")
    assert "In Terrain, tap 3D" not in content
    for flags in ({"map_3d": False, "map_modes": True},):
        other = _flagged_map(**flags)
        assert 'data-help-menu="test-3d"' not in other
        assert 'id="map-3d-test-sheet"' not in other
        assert 'id="map-3d-test-strings-template"' not in other
        assert "js/map_3d_test.js" not in other
        assert "js/map_3d_flight_core.js" not in other
        assert "js/map_3d_flight.js" not in other
        assert "js/map_3d_flight_play_core.js" not in other


@pytest.mark.django_db
def test_the_3d_notice_renders_only_with_the_3d_view() -> None:
    """SNOW-1470: "3D is experimental", hidden, dismissible, and its script.

    Rendered for a reader with the 3D view, after map_view_3d.js, and absent
    without map_3d.
    """
    content = _flagged_map(map_3d=True, map_modes=False)
    banner = _one(r'(<div\s+id="map-3d-notice"[^>]*>)', content, "the 3D notice")
    assert "hidden" in banner
    assert 'data-overlay-hide="class"' in banner
    assert "3D is experimental" in content
    assert (
        "It may be slow or draw oddly in places. Switch to 2D at any time." in content
    )
    assert content.index("js/map_view_3d.js") < content.index("js/map_3d_notice.js")
    other = _flagged_map(map_3d=False, map_modes=True)
    assert 'id="map-3d-notice"' not in other
    assert "3D is experimental" not in other
    assert "js/map_3d_notice.js" not in other


@pytest.mark.django_db
def test_map_modes_alone_has_no_3d_roundel() -> None:
    """The modes without map_3d draw neither roundel nor the view's strings."""
    content = _flagged_map(map_3d=False, map_modes=True)
    assert 'id="map-view-toggle"' not in content
    assert 'id="map-view-strings-template"' not in content
    assert 'data-map-view-enabled="false"' in content


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_compass_renders_for_every_reader(signed_in: bool) -> None:
    """SNOW-1449: the compass is not behind the 3D flag.

    It renders shown, north-up or not, under the zoom roundel, with its
    script, and the tour has a step for it.
    """
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()
    compass = content.index('id="map-compass"')
    assert (
        content.index('id="map-zoom-toggle"')
        < compass
        < content.index('id="map-help-toggle"')
    )
    assert "hidden" not in content[compass : content.index(">", compass)]
    assert "js/map_compass.js" in content
    assert 'data-help-target="#map-zoom-toggle, #map-compass"' in content


@pytest.mark.django_db
def test_the_3d_view_css_shows_the_roundel_in_both_modes() -> None:
    """SNOW-1452: hidden until map_view_3d.js sets the view, then shown in either.

    SNOW-1451: keyed on :root[data-map-view], not the mode, so a reader
    without map_modes (no map_mode.js) sees it too. SNOW-1543: the rules
    moved to map_view_controls.css, shared with the GPX Explorer.
    """
    css = (
        Path(settings.BASE_DIR) / "static" / "css" / "map_view_controls.css"
    ).read_text()
    assert re.search(r"\.map-utility-pill--view \{\s*display:\s*none;", css)
    assert re.search(
        r":root\[data-map-view\] \.map-utility-pill--view \{\s*display:\s*inline-flex;",
        css,
    )
    assert ":root[data-map-mode] .map-utility-pill--view" not in css
    assert 'data-map-mode="terrain"] .map-utility-pill--view' not in css


@pytest.mark.django_db
def test_the_3d_view_has_no_line_for_leaving_terrain() -> None:
    """SNOW-1452: 3D is drawn in both modes, so no line says it is Terrain's."""
    content = _flagged_map(map_3d=True, map_modes=True)
    assert 'data-string="left-mode"' not in content
    assert "3D is part of Terrain" not in content


@pytest.mark.django_db
def test_the_3d_roundel_prefetches_from_the_dem_setting() -> None:
    """SNOW-1444: the roundel warms the tiles the 3D view will read.

    Both read ``MAP_3D_DEM_TILE_URL``, so moving it to our own copy moves
    the prefetch too, and the warmed cache is the one the 3D view uses.
    """
    dem = "https://tiles.example.test/dem/2026-11/{z}/{x}/{y}.webp"
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_3d", active=True),
        override_flag("map_modes", active=True),
        override_settings(MAP_3D_DEM_TILE_URL=dem),
    ):
        content = client.get(reverse("public:map")).content.decode()
    assert f'data-dem-tile-url="{dem}"' in content


def _string(content: str, key: str) -> str:
    """Return the text of the first ``data-string="<key>"`` span in ``content``."""
    match = re.search(rf'data-string="{key}"\s*>([^<]*)</span>', content)
    assert match, key
    return match.group(1)


@pytest.mark.django_db
def test_the_3d_view_says_offline_3d_works_in_a_downloaded_area() -> None:
    """SNOW-1453: offline, 3D is drawn inside a downloaded area, and the lines say so."""
    content = _flagged_map(map_3d=True, map_modes=True)
    template = content[content.index('id="map-view-strings-template"') :]
    template = template[: template.index("</template>")]
    assert (
        _string(template, "why-offline") == "3D needs a connection or a downloaded area"
    )
    assert (
        _string(template, "left-offline")
        == "Back in 2D: offline, 3D works only in a downloaded area."
    )


@pytest.mark.django_db
def test_the_download_label_names_3d_data_only_with_the_3d_view() -> None:
    """SNOW-1453: the "-3d" label exists only where 3D is drawn.

    Every page keeps "terrain data" alone; with the 3D view it also carries
    the "-3d" label, which map_region_download.js uses only on the 3D
    basemap, where a download pins the elevation tiles.
    """
    with_view = _flagged_map(map_3d=True, map_modes=True)
    without = _flagged_map(map_3d=False, map_modes=True)
    for content in (with_view, without):
        assert _string(content, "download-idle-terrain").endswith(
            "plus up to %(terrain)s MB of terrain data"
        )
    assert _string(with_view, "download-idle-terrain-3d").endswith(
        "plus up to %(terrain)s MB of terrain and 3D data"
    )
    assert 'data-string="download-idle-terrain-3d"' not in without


@pytest.mark.django_db
def test_the_frame_terrain_line_names_3d_data_only_with_the_3d_view() -> None:
    """SNOW-1453: the framed-area readout's terrain line follows the label.

    Gated the same way as ``download-idle-terrain-3d``.
    """
    with_view = _flagged_map(map_3d=True, map_modes=True)
    without = _flagged_map(map_3d=False, map_modes=True)
    for content in (with_view, without):
        assert (
            _string(content, "frame-terrain-up-to")
            == "Terrain data: up to %(mb)s MB more"
        )
    assert (
        _string(with_view, "frame-terrain-up-to-3d")
        == "Terrain and 3D data: up to %(mb)s MB more"
    )
    assert 'data-string="frame-terrain-up-to-3d"' not in without


# ---------------------------------------------------------------------------
# SNOW-1460 — the winter map beyond Switzerland, always on since SNOW-1615
# ---------------------------------------------------------------------------

# SNOW-1478 moved swisstopo_extent.js into the map bundle, for every reader.
_BEYOND_SCRIPTS = (
    "js/beyond_switzerland_core.js",
    "js/osm_clip_core.js",
    "js/alpine_relief_core.js",
    "js/map_beyond_switzerland.js",
)


def _beyond_map(*, map_3d: bool = False, contours: bool = True) -> str:
    """Return /map/'s HTML for a signed-in reader with the flags as given."""
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_beyond_switzerland_contours", active=contours),
        override_flag("map_3d", active=map_3d),
    ):
        return client.get(reverse("public:map")).content.decode()


def _map_div(content: str) -> str:
    """Return the opening tag of ``#map``."""
    start = content.index('id="map"')
    return content[content.rindex("<", 0, start) : content.index(">", start) + 1]


def _boundary_countries(content: str, key: str) -> str:
    """Return a picker row's ``data-boundary-countries``."""
    match = re.search(
        rf'data-basemap-key="{key}"[^>]*?data-boundary-countries="([^"]*)"',
        content,
        re.S,
    )
    assert match, key
    return match.group(1)


@pytest.mark.django_db
def test_swisstopo_outlines_cover_every_country_past_the_border() -> None:
    """With the winter map drawn past the border, its outlines go with it.

    Hugo, 23 Nov 2026: French and Italian regions painted their danger fill
    on swisstopo but drew no border, because the outlines followed the
    style's national coverage. The offline downloads' coverage stays Swiss.
    """
    content = _beyond_map()
    assert _boundary_countries(content, "swisstopo_winter") == " ".join(
        settings.MAP_COUNTRY_CODES
    )
    assert 'data-basemap-key="swisstopo_winter"' in content
    assert re.search(
        r'data-basemap-key="swisstopo_winter"[^>]*?data-basemap-countries="ch"',
        content,
        re.S,
    )
    assert _boundary_countries(content, "ign_plan") == "fr"


@pytest.mark.django_db
def test_map_beyond_switzerland_carries_its_attributes() -> None:
    """``#map`` names the three workers, the kit and cores they import, the
    TileJSON and the DEM tiles.
    """
    tag = _map_div(_beyond_map())
    assert "data-map-beyond-switzerland" not in tag
    assert re.search(r'data-osm-clip-worker-url="[^"]*/js/osm_clip_worker\.js"', tag)
    assert re.search(
        r'data-alpine-relief-worker-url="[^"]*/js/alpine_relief_worker\.js"', tag
    )
    assert re.search(r'data-contour-worker-url="[^"]*/js/contour_worker\.js"', tag)
    assert re.search(r'data-contour-core-url="[^"]*/js/contour_core\.js"', tag)
    assert re.search(
        r'data-vector-tile-kit-url="[^"]*/js/vector_tile_kit\.min\.js"', tag
    )
    assert re.search(r'data-osm-clip-core-url="[^"]*/js/osm_clip_core\.js"', tag)
    assert re.search(
        r'data-alpine-relief-core-url="[^"]*/js/alpine_relief_core\.js"', tag
    )
    assert f'data-osm-style-url="{settings.OPENFREEMAP_STYLE_URL}"' in tag
    assert f'data-dem-tile-url="{settings.MAP_3D_DEM_TILE_URL}"' in tag


@pytest.mark.django_db
def test_map_beyond_switzerland_contours_off_names_no_contour_worker() -> None:
    """SNOW-1533's kill switch: the rest of the map past the border stays,
    the contour worker and core are not named, so no contours are drawn.
    """
    tag = _map_div(_beyond_map(contours=False))
    assert "data-map-beyond-switzerland" not in tag
    assert "data-osm-clip-worker-url" in tag
    assert "data-contour-worker-url" not in tag
    assert "data-contour-core-url" not in tag


@pytest.mark.django_db
def test_map_beyond_switzerland_loads_its_four_scripts() -> None:
    """The four scripts render, once each, for every reader (SNOW-1615)."""
    content = _beyond_map()
    tags = re.findall(r'<script[^>]+src="[^"]*/static/(js/[^"]+)"', content)
    for script in _BEYOND_SCRIPTS:
        assert tags.count(script) == 1, script


@pytest.mark.django_db
def test_map_beyond_switzerland_is_not_in_any_bundle() -> None:
    """The bundle manifests list none of the four: they load outside the
    bundle, after it (``public/map.html``).
    """
    lists = Path(settings.BASE_DIR) / "static" / "js" / "bundles"
    for manifest in lists.glob("*.txt"):
        text = manifest.read_text(encoding="utf-8")
        for script in _BEYOND_SCRIPTS:
            assert script.removeprefix("js/") not in text, (manifest.name, script)
        for worker in (
            "osm_clip_worker.js",
            "alpine_relief_worker.js",
            "contour_worker.js",
            "contour_core.js",
        ):
            assert worker not in text, (manifest.name, worker)
        assert "vector_tile_kit.min.js" not in text, manifest.name


@pytest.mark.django_db
def test_map_beyond_switzerland_says_3d_covers_the_alps() -> None:
    """With map_3d, the two coverage lines name the Alps, never Switzerland."""
    content = _beyond_map(map_3d=True)
    assert "3D covers the Alps for now" in content
    assert "Back in 2D: 3D covers the Alps for now." in content
    assert "3D covers Switzerland for now" not in content


@pytest.mark.django_db
def test_map_beyond_switzerland_reaches_an_anonymous_reader() -> None:
    """An anonymous /map/ loads the beyond-Switzerland scripts and carries
    the OpenStreetMap style URL, with no flag behind them (SNOW-1615).
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert "js/map_beyond_switzerland.js" in content
    assert f'data-osm-style-url="{settings.OPENFREEMAP_STYLE_URL}"' in _map_div(content)


# ---------------------------------------------------------------------------
# The staff panel that tunes the relief past the border
# ---------------------------------------------------------------------------

_RELIEF_TUNING_MARKS = (
    'data-help-menu="relief-tuning"',
    'id="map-relief-tuning-sheet"',
    'id="map-relief-tuning-template"',
    "js/map_relief_tuning.js",
)


def _relief_tuning_map(*, staff: bool) -> str:
    """Return /map/'s HTML for a signed-in reader, staff or not."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=staff, is_superuser=staff))
    return client.get(reverse("public:map")).content.decode()


@pytest.mark.django_db
def test_relief_tuning_is_offered_to_staff() -> None:
    """A staff reader gets the menu item, the attribute, the panel and its
    script, once each.
    """
    content = _relief_tuning_map(staff=True)
    assert "data-relief-tuning" in _map_div(content)
    for mark in _RELIEF_TUNING_MARKS:
        assert content.count(mark) == 1, mark
    assert "Tune the relief" in content
    assert "Staff only: rock and shadow past the border." in content
    assert "Relief past the border" in content
    assert "Staff only. Saved on this device." in content
    assert (
        'data-sheet-side="left"'
        in content[content.index('id="map-relief-tuning-sheet"') :]
    )
    for name in ("rockSlope", "rockStrength", "shadowStrength", "highlightStrength"):
        assert f'data-relief-input="{name}"' in content, name


@pytest.mark.django_db
def test_relief_tuning_is_hidden_from_everyone_else() -> None:
    """A signed-in reader who is not staff sees none of it."""
    content = _relief_tuning_map(staff=False)
    assert "data-relief-tuning" not in _map_div(content)
    for mark in _RELIEF_TUNING_MARKS:
        assert mark not in content, mark
    assert "Tune the relief" not in content


@pytest.mark.django_db
def test_relief_tuning_is_hidden_from_an_anonymous_reader() -> None:
    """An anonymous /map/ renders none of it."""
    content = Client().get(reverse("public:map")).content.decode()
    for mark in _RELIEF_TUNING_MARKS:
        assert mark not in content, mark
    assert "data-relief-tuning" not in _map_div(content)


# ---------------------------------------------------------------------------
# The staff panel that tunes the overlays up and down
# ---------------------------------------------------------------------------

_LAYER_TUNING_MARKS = (
    'data-help-menu="layer-tuning"',
    'id="map-layer-tuning-sheet"',
    'id="map-layer-tuning-template"',
    "js/map_layer_tuning_core.js",
    "js/map_layer_tuning.js",
)

_LAYER_TUNING_FIELDS = (
    "basemapFade",
    "problemTerrain",
    "steepTerrain",
    "dangerFill",
    "regionLines",
    "smoothTerrain",
    "routeLine",
    "routeCasing",
    "routeHalo",
    "routeWidth",
    "pins",
    "labels",
    "regionSelectUpTo",
    "skiToursFrom",
    "restZonesFrom",
    "terrainFrom",
    "routeSlopesFrom",
    "dangerLevelsFrom",
    "routeNumbersFrom",
    "routeEndsFrom",
    "resortNamesFrom",
    "favouriteNamesFrom",
)


def _layer_tuning_map(*, staff: bool) -> str:
    """Return /map/'s HTML for a signed-in reader, staff or not."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=staff, is_superuser=staff))
    return client.get(reverse("public:map")).content.decode()


@pytest.mark.django_db
def test_layer_tuning_is_offered_to_staff() -> None:
    """A staff reader gets the menu item, the attribute, the panel and its
    scripts, once each, with every control the script tunes.
    """
    content = _layer_tuning_map(staff=True)
    assert "data-layer-tuning" in _map_div(content)
    for mark in _LAYER_TUNING_MARKS:
        assert content.count(mark) == 1, mark
    assert "Tune the overlays" in content
    assert "Staff only: fade or strengthen each layer for a screenshot." in content
    assert (
        'data-sheet-side="left"'
        in content[content.index('id="map-layer-tuning-sheet"') :]
    )
    for name in _LAYER_TUNING_FIELDS:
        assert f'id="map-layer-tuning-{name}"' in content, name
    # The region selector is the one upper bound; its readout says so.
    assert re.search(
        r'data-layer-readout="regionSelectUpTo"\s+data-layer-up-to', content
    )


# Each zoom row's default, and how far out it reaches: the map's own minimum,
# z4, but for the terrain, whose tiles are asked for only from z11.
_LAYER_TUNING_ZOOMS = {
    "regionSelectUpTo": (4, 10),
    "skiToursFrom": (4, 9),
    "restZonesFrom": (4, 10),
    "terrainFrom": (11, 11),
    "routeSlopesFrom": (4, 14),
    "dangerLevelsFrom": (4, 10),
    "routeNumbersFrom": (4, 11),
    "routeEndsFrom": (4, 10),
    "resortNamesFrom": (4, 10),
    "favouriteNamesFrom": (4, 8),
}


@pytest.mark.django_db
def test_layer_tuning_zooms_reach_z4_and_tick_their_default() -> None:
    """Every zoom slider but the terrain's reaches z4, so staff can judge where
    each mark stops being readable, and a tick on its track marks the default.
    """
    content = _layer_tuning_map(staff=True)
    for name, (low, default) in _LAYER_TUNING_ZOOMS.items():
        start = content.index(f'id="map-layer-tuning-{name}"')
        tag = content[start : content.index(">", start)]
        assert f'min="{low}"' in tag, name
        assert f'value="{default}"' in tag, name
        assert f'list="map-layer-tuning-{name}-default"' in tag, name
        assert re.search(
            rf'<datalist id="map-layer-tuning-{name}-default">\s*'
            rf'<option value="{default}">',
            content,
        ), name


@pytest.mark.django_db
def test_layer_tuning_is_hidden_from_a_reader_who_is_not_staff() -> None:
    """A signed-in reader who is not staff sees none of it."""
    content = _layer_tuning_map(staff=False)
    assert "data-layer-tuning" not in _map_div(content)
    for mark in _LAYER_TUNING_MARKS:
        assert mark not in content, mark
    assert "Tune the overlays" not in content


@pytest.mark.django_db
def test_layer_tuning_is_hidden_from_an_anonymous_reader() -> None:
    """An anonymous /map/ renders none of it."""
    content = Client().get(reverse("public:map")).content.decode()
    assert "data-layer-tuning" not in _map_div(content)
    for mark in _LAYER_TUNING_MARKS:
        assert mark not in content, mark


@pytest.mark.django_db
def test_map_page_renders_the_offline_basemap_banner_and_its_scripts() -> None:
    """SNOW-1478: the Swisstopo offline banner and its two scripts ship.

    The banner starts hidden; map_offline_basemap.js shows it offline inside
    a saved area. The script reads the Swiss extent, which now loads for
    every reader rather than only behind ``map_beyond_switzerland``.
    """
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="offline-basemap-banner"' in content
    scripts = re.findall(r'<script[^>]+src="[^"]*?/static/js/([^"?]+)', content)
    for name in (
        "swisstopo_extent.js",
        "map_offline_basemap_core.js",
        "map_offline_basemap.js",
    ):
        assert name in scripts, name
    assert scripts.index("swisstopo_extent.js") < scripts.index(
        "basemap_download_core.js"
    )
    assert scripts.index("map_offline_basemap_core.js") < scripts.index(
        "map_offline_basemap.js"
    )


# ---------------------------------------------------------------------------
# SNOW-1522: one name per content type across the map
# ---------------------------------------------------------------------------


def _opening_tag(content: str, element_id: str) -> str:
    """The opening tag of the element whose id is ``element_id``.

    Args:
        content: The rendered page.
        element_id: The element's DOM id.

    Returns:
        Everything from ``<`` to the first ``>`` of that element's tag.

    """
    return _one(rf'(<[a-z]+\s[^>]*?id="{element_id}"[^>]*>)', content, element_id)


def _aria_label(tag: str) -> str:
    """The ``aria-label`` an opening tag carries, whichever quotes it uses."""
    return _one(r"""aria-label=["']([^"']*)["']""", tag, "aria-label")


def _template_body(content: str, template_id: str) -> str:
    """The contents of the ``<template id=…>`` element in ``content``."""
    opener = f'<template id="{template_id}">'
    start = content.index(opener) + len(opener)
    return content[start : content.index("</template>", start)]


@pytest.mark.django_db
def test_the_map_uses_one_name_per_content_type() -> None:
    """Places, Observations and Downloads read the same on every surface."""
    content = Client().get(reverse("public:map")).content.decode()

    # The Observations roundel and its sheet.
    assert _aria_label(_opening_tag(content, "report-btn")) == "Observations"
    assert _aria_label(_opening_tag(content, "report-sheet")) == "Observations"
    report_panel = _template_body(content, "report-list-template")
    assert 'aria-label="Add observation"' in report_panel
    assert "Report an observation" not in content
    assert "Your field observations" not in content

    # The layer rows, one name each.
    main = _layers_page(content, "main")
    for label in ("Observations", "Places", "Routes", "Downloads"):
        assert f"<span data-row-label>{label}</span>" in main, label
    for old in ("Field observations", "Favourites", "Downloaded areas"):
        assert old not in main, old

    # The Downloads sheet: its name, its title and its one add action.
    assert _aria_label(_opening_tag(content, "map-downloads-sheet")) == "Downloads"
    downloads_panel = _template_body(content, "map-downloads-body-template")
    assert re.search(r">\s*Downloads\s*<", downloads_panel)
    assert 'aria-label="Download an area"' in downloads_panel
    assert _aria_label(_opening_tag(content, "map-frame-overlay")) == "Download an area"
    assert "Your downloads" not in content
    assert "Download a custom area" not in content

    # The Places sheet, and the map key's pin.
    assert _aria_label(_opening_tag(content, "favourite-sheet")) == "Places"
    places_panel = _template_body(content, "favourite-list-template")
    assert 'aria-label="Add a place"' in places_panel
    assert "Places are private and not shared." in places_panel
    assert re.search(r"</span>\s*Saved place\s*</div>", content)


# ---------------------------------------------------------------------------
# SNOW-1521: one icon per content type across the map
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_places_panel_header_shows_the_pin_under_the_saved_star() -> None:
    """Places is the pin; the star above it is Saved's, the group's."""
    client = Client()
    client.force_login(UserFactory.create())
    places_panel = _template_body(
        client.get(reverse("public:map")).content.decode(), "favourite-list-template"
    )
    checked = places_panel[places_panel.index('value="places"') :]
    assert _PIN_PATH in checked[: checked.index("</label>")]
    assert _STAR_POINTS in places_panel
    assert _MOUNTAIN_PATH not in places_panel


@pytest.mark.django_db
def test_every_download_control_wears_the_frame() -> None:
    """The frame is Downloads' one mark; the arrow is gone from the page.

    The per-region control wears it in its idle state, while its busy,
    refresh and error glyphs stay its own state marks. The region sheet's
    Download and the Manage downloads row's Download here and Sync now (on
    a region a failed download left behind; SNOW-1583 renamed its Retry)
    wear it too.
    """
    content = Client().get(reverse("public:map")).content.decode()
    # The ribbon draws the control only on a day with ratings, so the
    # partial is rendered on its own.
    control = render_to_string("public/partials/_map_download_control.html")
    idle = _one(r"(<svg[^>]*map-download-control-icon--idle.*?</svg>)", control, "idle")
    assert _FRAME_PATH in idle
    for state in ("busy", "refresh", "error"):
        assert f"map-download-control-icon--{state}" in control, state
    assert _ARROW_PATH not in control
    row = _template_body(content, "map-downloads-row-template")
    for hook in ("data-downloads-here", "data-downloads-complete"):
        items = re.findall(rf"<button[^>]*{hook}.*?</button>", row, re.S)
        assert items, hook
        for item in items:
            assert _FRAME_PATH in item, hook
    assert _ARROW_PATH not in content


def test_the_region_sheet_download_item_wears_the_frame() -> None:
    """The region sheet's "…" menu: Download is the frame, Save the star."""
    menu = render_to_string(
        "public/partials/_region_sheet_menu_items.html", {"blank": True}
    )
    download = menu[menu.index('data-region-sheet-proxy="map-download-control"') :]
    assert _FRAME_PATH in download[: download.index("</button>")]
    assert _ARROW_PATH not in menu


@pytest.mark.django_db
def test_steep_terrain_wears_the_slope() -> None:
    """The Steep terrain row draws the slope glyph, not a borrowed mountain
    (SNOW-1586 took the Terrain button and tab that also wore it).
    """
    content = _menu_as(flag=True)
    row = _one(r"(<button[^>]*data-terrain-filter-open.*?</button>)", content, "steep")
    assert _SLOPE_PATH in row
    assert _MOUNTAIN_PATH not in content


@pytest.mark.django_db
def test_help_test_3d_shows_a_3d_text_mark() -> None:
    """Help's "Test 3D" leads with the 3D switch's own face, not a glyph."""
    content = _flagged_map(map_3d=True, map_modes=False)
    option = _one(
        r'(<button[^>]*data-help-menu="test-3d".*?</button>)', content, "test-3d"
    )
    mark = _one(
        r'(<span[^>]*data-testid="help-test-3d-mark"[^>]*>[^<]*</span>)', option, "mark"
    )
    assert mark.endswith(">3D</span>")
    assert 'aria-hidden="true"' in mark
    assert "<svg" not in option


@pytest.mark.django_db
def test_help_lists_places_with_the_pin_and_trips_with_the_people() -> None:
    """Help's Saved step draws each list's own glyph."""
    content = Client().get(reverse("public:map")).content.decode()
    places = _one(
        r'(<li data-help-names="#favourite-add-btn">.*?</li>)', content, "places"
    )
    trips = _one(r'(<li data-help-names="#trips-btn">.*?</li>)', content, "trips")
    assert _PIN_PATH in places
    assert _TRIP_PATH in trips


@pytest.mark.django_db
def test_the_map_key_keeps_the_flag_marks_for_observations() -> None:
    """The key matches the map's paint: each family's mark, no binoculars."""
    content = Client().get(reverse("public:map")).content.decode()
    for family in ("WARNING", "SURFACE", "TRAIL"):
        row = _one(
            rf'(<div[^>]*data-legend-item="report-{family}"[^>]*>.*?</div>)',
            content,
            family,
        )
        mark = render_to_string(
            "includes/_icon_observation_family.html", {"family": family, "size": 12}
        )
        path = re.search(r"<(?:path|circle)[^>]*/>", mark)
        assert path and path.group(0) in row, family
        assert _BINOCULARS_PATH not in row, family


@pytest.mark.django_db
def test_a_dropped_pins_search_row_clones_the_places_pin() -> None:
    """search_result_tile_core.js clones this template into a pin row."""
    content = Client().get(reverse("public:map")).content.decode()
    template = _template_body(content, "search-pin-icon-template")
    assert _PIN_PATH in template
    assert 'fill="none"' in template
    assert _STAR_POINTS not in template
    # The region row keeps its neutral map glyph.
    assert "<svg" in _template_body(content, "search-region-icon-template")


@pytest.mark.django_db
def test_conditions_group_names_the_danger_tick() -> None:
    """The Conditions group's first tick reads "Avalanche bulletin"
    (SNOW-1769), what the highlight row under it says it needs.
    """
    main = _layers_page(_menu_as(flag=True), "main")
    assert "Avalanche bulletin" in main
    assert "Avalanche danger" not in main


def test_open_layers_menu_lifts_its_column_over_the_saved_rail() -> None:
    """SNOW-1586: the open layers menu is the top surface at every width.

    ``.map-controls-br`` and ``.map-saved-rail`` share z-index 4 and the rail
    comes later in the DOM, so on a phone the rail's roundels painted over
    the menu's header (Hugo, 29 Nov 2026). The open menu lifts its column
    above the rail, including the rail's own open level (``--z-popup`` + 1).
    """
    css = (Path(settings.BASE_DIR) / "static" / "css" / "map.css").read_text()
    rule = re.search(
        r"\.map-controls-br:has\(> #basemap-menu:not\(\[hidden\]\)\)\s*\{([^}]*)\}",
        css,
    )
    assert rule is not None, "the open-menu lift has gone from map.css"
    assert "z-index: calc(var(--z-popup) + 2)" in rule.group(1)


# ── Full map (SNOW-1597) ─────────────────────────────────────────────────────
# The header's three roundels, in the order the header reads them.
FULL_MAP_ROUNDELS = ("map-full-compass", "map-full-locate", "map-full-toggle")


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_header_carries_the_full_map_roundels(signed_in: bool) -> None:
    """SNOW-1597: compass, Locate me and the toggle, in #nav-controls.

    Signed in or out, all three are in the header's controls ahead of the
    network menu, the toggle rendered off (not pressed) and named "Full map"
    for good, with both glyphs for CSS to choose between. The map draws the
    corner credits full map shows, folded behind an (i) (SNOW-1605).
    """
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    content = client.get(reverse("public:map")).content.decode()

    for roundel in FULL_MAP_ROUNDELS:
        assert "nav-controls" in _ancestor_ids(content, roundel), roundel
    order = [content.index(f'id="{roundel}"') for roundel in FULL_MAP_ROUNDELS]
    assert order == sorted(order), "the header's roundels are out of order"
    assert order[-1] < content.index('id="network-indicator-toggle"')

    toggle = _button_open_tag(content, "map-full-toggle")
    assert 'aria-pressed="false"' in toggle
    assert re.search(r"aria-label=['\"]Full map['\"]", toggle)
    assert "map-full-glyph--enter" in content
    assert "map-full-glyph--exit" in content
    assert "Show controls" not in content
    assert "map-full-credits" in _one(
        r'(<p[^>]*id="map-full-credits"[^>]*>)', content, "the corner credits"
    )
    # SNOW-1605: folded behind a small (i), closed until map_full_map.js opens it.
    credits_toggle = _button_open_tag(content, "map-full-credits-toggle")
    assert 'aria-controls="map-full-credits"' in credits_toggle
    assert 'aria-expanded="false"' in credits_toggle
    assert re.search(r"aria-label=['\"]Map credits['\"]", credits_toggle)
    group = _one(
        r'(<div[^>]*id="map-full-credits-group".*?</div>)', content, "the credits group"
    )
    assert '<circle cx="12" cy="12" r="10"' in group, "the (i) glyph"
    assert "js/map_full_map_core.js" in content
    assert "js/map_full_map.js" in content


@pytest.mark.django_db
def test_the_head_restores_full_map_before_the_body() -> None:
    """SNOW-1597: the stored choice is read in <head>, so nothing flashes."""
    content = Client().get(reverse("public:map")).content.decode()
    head = content[: content.index("<body")]
    assert "localStorage.getItem('snowdesk.map.full_map') === '1'" in head
    assert "setAttribute('data-full-map', '')" in head


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["public:home", "public:help"])
def test_other_pages_have_no_full_map_roundels(page: str) -> None:
    """SNOW-1597: only the map's header carries them."""
    content = Client().get(reverse(page)).content.decode()
    for roundel in FULL_MAP_ROUNDELS:
        assert f'id="{roundel}"' not in content
    assert "snowdesk.map.full_map" not in content


def test_full_map_hides_every_map_control_and_keeps_the_header() -> None:
    """SNOW-1597: under html[data-full-map] the map's controls go.

    The search pill, the Saved rail, both stacks (the date row and scrubber
    are in the left one), the footer, the app's tab bar and the install
    cards; the header's Locate me shows, and its compass only while turned.
    On a phone a signed-out reader's Sign in goes so the row fits.
    """
    css = _uncommented_css("static", "css", "map.css")
    hidden = _rule_body(
        css,
        ",\n".join(
            f"html[data-full-map] {s}"
            for s in (
                "#map-utility-cluster",
                "#map-saved-rail",
                "#map-controls-br",
                "#map-legend",
                "body > footer",
                "[data-app-tabbar]",
                "#pwa-install-card",
                "#pwa-first-launch",
            )
        ),
    )
    assert "display: none !important" in hidden
    assert "html[data-full-map] #map-full-compass[data-rotated]" in css
    assert "html[data-full-map] #map-full-locate" in css
    assert re.search(
        r"@media \(max-width: 639\.98px\) \{\s*html\[data-full-map\] #nav-sign-in"
        r" \{\s*display: none;",
        css,
    )


class TestWeatherDeepLink:
    """SNOW-1603: ``?weather=<short_id>`` hands the map the point to open."""

    @staticmethod
    def _payload(content: str) -> dict[str, object] | None:
        """Return the ``#map-weather-deep-link`` payload, or None.

        Args:
            content: The rendered map page.

        Returns:
            The parsed JSON, or None when the element is absent.

        """
        match = re.search(
            r'<script id="map-weather-deep-link" type="application/json">(.*?)</script>',
            content,
            re.S,
        )
        return json.loads(match.group(1)) if match else None

    @pytest.mark.django_db
    def test_a_public_location_renders_its_point(self, client: Client) -> None:
        """A region centroid is public, so its short id and point render."""
        location = LocationFactory.create(latitude=46.08, longitude=7.31)
        MicroRegionFactory.create(region_id="CH-4115", centroid_location=location)

        response = client.get(reverse("public:map"), {"weather": location.short_id})

        assert response.status_code == 200
        assert self._payload(response.content.decode()) == {
            "short_id": location.short_id,
            "lng": 7.31,
            "lat": 46.08,
        }

    @pytest.mark.django_db
    def test_an_unknown_id_renders_nothing(self, client: Client) -> None:
        """An id no location carries opens the map as usual."""
        response = client.get(reverse("public:map"), {"weather": "AAAAAAAAAAA"})

        assert response.status_code == 200
        assert self._payload(response.content.decode()) is None

    @pytest.mark.django_db
    def test_a_private_location_renders_nothing(self, client: Client) -> None:
        """A location nothing curated (a favourite's, say) is not public."""
        location = LocationFactory.create(anonymous=True)

        response = client.get(reverse("public:map"), {"weather": location.short_id})

        assert response.status_code == 200
        assert self._payload(response.content.decode()) is None

    @pytest.mark.django_db
    def test_no_parameter_renders_nothing(self, client: Client) -> None:
        """A plain map request carries no weather deep link."""
        response = client.get(reverse("public:map"))

        assert self._payload(response.content.decode()) is None


# ---------------------------------------------------------------------------
# SNOW-1742: Your recordings, the reader's recordings on the date row's day
# ---------------------------------------------------------------------------


def _your_season_row(content: str) -> str:
    """The Your recordings row's markup, from its ``<li>`` to its end."""
    start = content.index('data-overlay-key="your_season"')
    return content[content.rindex("<li", 0, start) : content.index("</li>", start)]


@pytest.mark.django_db
@pytest.mark.parametrize("flag", [True, False])
def test_your_season_follows_observations_with_its_hint(flag: bool) -> None:
    """A row after Observations, with "GPX recordings for the selected day" under its
    name and a sync dot, rendered unticked for map.js to seed, whichever
    menu the map_modes flag draws.
    """
    content = _map_as(signed_in=True, flag=flag)
    main = _layers_page(content, "main")

    assert main.count('data-overlay-key="your_season"') == 1
    assert main.index('data-overlay-key="community_reports"') < main.index(
        'data-overlay-key="your_season"'
    )
    row = _your_season_row(main)
    assert 'role="menuitemcheckbox"' in row
    assert "basemap-menu-item--overlay" in row
    assert 'aria-checked="false"' in row
    assert "<span data-row-label>Your recordings</span>" in row
    assert (
        '<span class="basemap-menu-item-detail" data-row-hint>'
        "GPX recordings for the selected day</span>"
    ) in row
    assert 'class="sync-dot" data-sync-state="unknown"' in row


@pytest.mark.django_db
def test_your_season_is_a_tick_in_the_conditions_group() -> None:
    """With map_modes, it is one of Conditions' ticks, like Observations."""
    main = _layers_page(_map_as(signed_in=True, flag=True), "main")
    row = _your_season_row(main)

    assert "basemap-menu-layer-row--tick" in row
    assert "basemap-menu-tick-slot" in row
    group = main[main.index("data-map-conditions-group") :]
    group = group[: group.index("</ul>")]
    assert 'data-overlay-key="your_season"' in group


@pytest.mark.django_db
def test_your_season_is_a_switch_without_map_modes() -> None:
    """The older menu: a switch beside Observations, no tick."""
    row = _your_season_row(_layers_page(_map_as(signed_in=True, flag=False), "main"))

    assert "basemap-menu-layer-row--tick" not in row
    assert "basemap-menu-switch-slot" in row


@pytest.mark.django_db
@pytest.mark.parametrize("flag", [True, False])
def test_a_visitor_gets_no_your_season_row(flag: bool) -> None:
    """Signed out there are no recordings, and the feed would answer 403."""
    content = _map_as(signed_in=False, flag=flag)

    assert 'data-overlay-key="your_season"' not in content


# ── The phone's four subject panels (SNOW-1754) ─────────────────────────────

SUBJECTS = ("avalanche", "weather", "terrain", "routes")
# phone_tabs_core.js's MASTERS: the switches with no data-overlay-key.
PANEL_MASTERS = {"danger": "bulletins"}


def _subject_map(
    *, signed_in: bool = True, terrain: bool = True, drawing: bool = True
) -> str:
    """Return /map/ with the ``phone_tabs`` flag on and each row's gate set."""
    client = Client()
    if signed_in:
        client.force_login(UserFactory.create())
    url = "https://tiles.example/{z}/{x}/{y}.png" if terrain else ""
    with (
        override_flag("phone_tabs", active=True),
        override_flag("map_modes", active=True),
        override_flag("route_drawing", active=drawing),
        override_settings(TERRAIN_CLASS_TILE_URL=url, TERRAIN_MSA_TILE_URL=url),
    ):
        return client.get(reverse("public:map")).content.decode()


def _panel_rows(content: str, subject: str) -> list[str]:
    """Return a panel's switches and lead rows, in order."""
    opener = f'<template id="subject-{subject}-sheet-template">'
    start = content.index(opener)
    body = content[start : content.index("</template>", start)]
    return re.findall(r'data-panel-(?:switch|lead|open)="([\w-]+)"', body)


@pytest.mark.django_db
def test_no_subject_panel_without_the_flag() -> None:
    """The panels ship behind ``phone_tabs``."""
    content = Client().get(reverse("public:map")).content.decode()
    assert "subject-avalanche-sheet" not in content
    assert "data-panel-switch" not in content


@pytest.mark.django_db
def test_each_subject_panel_carries_its_rows() -> None:
    """A signed-in reader with every gate open."""
    content = _subject_map()
    assert {s: _panel_rows(content, s) for s in SUBJECTS} == {
        "avalanche": [
            "danger",
            "problem_terrain",
            "community_reports",
            "new-observation",
            "avalanche-settings",
        ],
        "weather": ["weather"],
        "terrain": ["terrain", "rest_zones", "terrain-settings"],
        "routes": [
            "ski_tours",
            "ski_summits",
            "routes",
            "your_season",
            "saved-routes",
            "draw-route",
            "upload-route",
        ],
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("subject", "route"),
    [
        ("weather", "public:weather_panel_partial"),
        ("avalanche", "public:avalanche_panel_partial"),
    ],
)
def test_a_panel_asks_for_its_body(subject: str, route: str) -> None:
    """The fragment the script fills it from."""
    content = _subject_map()
    start = content.index(f'<template id="subject-{subject}-sheet-template">')
    panel = content[start : content.index("</template>", start)]
    assert f'data-subject-url="{reverse(route)}"' in panel
    assert re.search(r'data-subject-error="[^"]+could not be loaded\.', panel)


@pytest.mark.django_db
def test_a_gated_row_goes_with_its_gate() -> None:
    """No terrain tiles, no route drawing, signed out."""
    content = _subject_map(signed_in=False, terrain=False, drawing=False)
    assert {s: _panel_rows(content, s) for s in SUBJECTS} == {
        "avalanche": [
            "danger",
            "community_reports",
            "new-observation",
            "avalanche-settings",
        ],
        "weather": ["weather"],
        "terrain": [],
        "routes": ["routes", "saved-routes", "upload-route"],
    }


@pytest.mark.django_db
def test_a_guest_can_draw_and_upload() -> None:
    """Both work signed out; Your recordings is an account's (SNOW-1762)."""
    content = _subject_map(signed_in=False)
    assert _panel_rows(content, "routes") == [
        "ski_tours",
        "ski_summits",
        "routes",
        "saved-routes",
        "draw-route",
        "upload-route",
    ]
    # What the two rows need: the drawing surface and the tours' feed.
    assert 'id="route-draw-config"' in content
    assert f'data-ski-tours-url="{reverse("api:ski_tours_geojson")}"' in content


@pytest.mark.django_db
def test_a_guest_opens_a_sac_tour() -> None:
    """The feed and one tour's details both answer signed out (SNOW-1753)."""
    tour = SkiTourFactory.create()
    with override_flag("route_drawing", active=True):
        feed = Client().get(
            reverse("api:ski_tours_geojson"), {"bbox": "7.0,46.0,7.1,46.1"}
        )
        opened = Client().get(
            reverse("routes:ski_tour_feature", args=[tour.source_uuid])
        )
    assert feed.status_code == 200
    assert opened.status_code == 200
    assert opened.json()["feature"]["type"] == "Feature"


@pytest.mark.django_db
def test_the_routes_panel_and_its_list_know_each_other() -> None:
    """The keys the list's way back to the Routes panel is made of."""
    content = _subject_map()
    assert 'data-panel-key="routes-panel:now"' in content
    assert 'data-panel-key="saved-routes:list"' in content


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_saved_opens_on_five_named_rows(signed_in: bool) -> None:
    """In the tabs' order, under the places' switch, each naming a list."""
    content = _subject_map(signed_in=signed_in)
    switch, *rows = _panel_rows(content, "saved")
    assert switch == "favourites"
    assert rows == [f"saved-{choice['value']}" for choice in saved_choices()]
    for row in rows:
        assert f'data-panel-key="{row}:list"' in content, row
    assert 'data-panel-key="saved-panel:now"' in content
    assert content.count("data-panel-back-slot") == len(rows)


@pytest.mark.django_db
@pytest.mark.parametrize("terrain", [True, False])
def test_the_terrain_panel_has_its_switches_in_order(terrain: bool) -> None:
    """Steep terrain, who sets it, then the rest zones."""
    content = _subject_map(terrain=terrain)
    start = content.index('<template id="subject-terrain-sheet-template">')
    panel = content[start : content.index("</template>", start)]
    rows = re.findall(r'data-panel-(?:switch|toggle)="([\w-]+)"', panel)
    assert rows == (
        ["terrain", "terrain-sync", "rest_zones"] if terrain else ["rest_zones"]
    )


@pytest.mark.django_db
@pytest.mark.parametrize("everything", [True, False])
def test_every_panel_switch_has_the_layers_row_it_presses(everything: bool) -> None:
    """A switch with no row behind it would be dead under the thumb."""
    content = _subject_map(signed_in=everything, terrain=everything, drawing=everything)
    keys = re.findall(r'data-panel-switch="([\w-]+)"', content)
    assert keys
    for key in keys:
        master = PANEL_MASTERS.get(key)
        source = (
            f'data-layer-master="{master}"' if master else f'data-overlay-key="{key}"'
        )
        assert source in content, key


@pytest.mark.django_db
def test_the_subject_sheets_are_cards_on_saveds_contract() -> None:
    """Peek, half and full, opening at half, on the left from 640px."""
    content = _subject_map()
    for subject in (*SUBJECTS, "saved"):
        opener = re.search(rf'<div\s+id="subject-{subject}-sheet"[^>]*>', content, re.S)
        assert opener, subject
        for attribute in (
            "hidden",
            "data-sheet-card",
            'data-detents="peek,half,full"',
            'data-detent-initial="half"',
            'data-sheet-side="left"',
        ):
            assert attribute in opener.group(0), (subject, attribute)


# ── The panels' help side (SNOW-1757) ───────────────────────────────────────

# The lists the server fills, which have no row of their own on the front.
HELP_LISTS = {
    "avalanche": ["your-regions"],
    "weather": ["across-the-alps", "your-places"],
}
# Rows explained in the entry of the row they add to, set up or list.
HELP_WITH = {
    "avalanche-settings": "danger",
    "new-observation": "community_reports",
    "terrain-settings": "terrain",
    "saved-routes": "routes",
}


def _panel_sides(content: str, subject: str) -> tuple[str, str]:
    """Return a panel's front and back, as markup."""
    start = content.index(f'<template id="subject-{subject}-sheet-template">')
    panel = content[start : content.index("</template>", start)]
    split = re.search(r'<div[^>]*data-panel-side="back"', panel)
    assert split, subject
    return panel[: split.start()], panel[split.start() :]


def _first_icon(markup: str) -> str:
    """Return the drawing of the first glyph in some markup."""
    drawn = re.search(r"<svg[^>]*>(.*?)</svg>", markup, re.S)
    assert drawn
    return re.sub(r"\s+", " ", drawn.group(1)).strip()


@pytest.mark.django_db
@pytest.mark.parametrize("everything", [True, False])
@pytest.mark.parametrize("subject", [*SUBJECTS, "saved"])
def test_the_help_explains_every_row_in_order(subject: str, everything: bool) -> None:
    """One entry per switch and list, with its icon, and none for a missing row."""
    content = _subject_map(signed_in=everything, terrain=everything, drawing=everything)
    front, back = _panel_sides(content, subject)
    rows = re.findall(r'data-panel-(?:switch|toggle|lead|open)="([\w-]+)"', front)
    # A row in HELP_WITH is explained elsewhere only where that row stands.
    own = [row for row in rows if subject == "saved" or row not in HELP_WITH]
    covers = [c.split() for c in re.findall(r'data-help-covers="([^"]+)"', back)]
    assert [each[0] for each in covers] == own + HELP_LISTS.get(subject, [])
    covered = [key for each in covers for key in each]
    assert len(covered) == len(set(covered))
    assert set(rows) <= set(covered)
    assert set(covered) - set(rows) == set(HELP_LISTS.get(subject, []))

    for key in own:
        row = front[front.index(f'="{key}"') :]
        entry = back[re.search(rf'data-help-covers="{key}[ "]', back).start() :]  # type: ignore[union-attr]
        assert _first_icon(row) == _first_icon(entry), key


@pytest.mark.django_db
def test_sync_with_bulletin_reads_on_at_its_own_paragraph() -> None:
    """The entry's link names a part of the Help page that is there."""
    _front, back = _panel_sides(_subject_map(), "terrain")
    link = re.search(r'href="([^"#]*)#(help-terrain-filter-sync)"', back)
    assert link and link.group(1) == reverse("public:help")
    with override_flag("phone_tabs", active=True):
        page = Client().get(link.group(1)).content.decode()
    assert f'id="{link.group(2)}"' in page


@pytest.mark.django_db
@pytest.mark.parametrize("subject", [*SUBJECTS, "saved"])
def test_a_panel_turns_over_to_its_help(subject: str) -> None:
    """A "?" in each header, a hidden back, and a title that names and holds it."""
    front, back = _panel_sides(_subject_map(), subject)
    headers = front.count('data-action="dismiss"')
    assert re.findall(r'data-panel-turn\s+aria-expanded="(\w+)"', front) == (
        ["false"] * headers
    )
    assert re.findall(r'data-panel-turn\s+aria-expanded="(\w+)"', back) == ["true"]
    assert front.count('data-panel-side="front"') == 2
    sides = re.findall(r'<div[^>]*data-panel-side="back"[^>]*>', back)
    assert len(sides) == 2
    assert all(re.search(r"\bhidden\b", side) for side in sides)
    title_id = f"subject-{subject}-help-title"
    title = re.search(rf'<span\s+id="{title_id}"[^>]*>', back)
    assert title
    assert 'role="heading"' in title.group(0)
    assert 'tabindex="-1"' in title.group(0)
    assert 'role="group"' in sides[1]
    assert f'aria-labelledby="{title_id}"' in sides[1]


@pytest.mark.django_db
def test_the_help_leads_to_topics_that_exist() -> None:
    """Each "Read more in Help" lands on a panel of the Help page."""
    content = _subject_map()
    help_page = Client().get(reverse("public:help")).content.decode()
    for subject in (*SUBJECTS, "saved"):
        _front, back = _panel_sides(content, subject)
        link = re.search(r'href="([^"#]+)#(help-topic-[\w-]+)"', back)
        assert link, subject
        assert link.group(1) == reverse("public:help")
        assert f'id="{link.group(2)}"' in help_page, subject


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_saved_help_says_where_the_reader_keeps_things(signed_in: bool) -> None:
    """Places and routes are in an account, or on the device until there is one."""
    _front, back = _panel_sides(_subject_map(signed_in=signed_in), "saved")
    kept, other = "Saved in your account.", "Saved on this device."
    if not signed_in:
        kept, other = other, kept
    assert back.count(kept) == 1
    assert other not in back


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_observations_help_says_how_to_add_one(signed_in: bool) -> None:
    """Only a visitor is told to sign in."""
    _front, back = _panel_sides(_subject_map(signed_in=signed_in), "avalanche")
    assert ("Tap Add observation to share your own." in back) is signed_in
    assert ("Sign in to share your own." in back) is not signed_in


@pytest.mark.django_db
@pytest.mark.parametrize("subject", [*SUBJECTS, "saved"])
def test_both_sides_of_a_panel_have_its_title(subject: str) -> None:
    """The lit "?" says which side is up, not a second title."""
    _front, back = _panel_sides(_subject_map(), subject)
    title = re.search(rf'id="subject-{subject}-help-title"[^>]*>\s*([^<]+?)\s*<', back)
    assert title
    assert title.group(1) == subject.capitalize()


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
def test_the_routes_warning_is_for_every_route(signed_in: bool) -> None:
    """It stands below the entries, not inside the one for saved routes."""
    _front, back = _panel_sides(_subject_map(signed_in=signed_in), "routes")
    warning = back.index("A route is no guarantee of safety.")
    assert warning > back.rindex("data-help-covers=")


@pytest.mark.django_db
def test_the_problem_terrain_warning_is_on_the_front() -> None:
    """A warning that matters to a decision is never only on the back."""
    front, back = _panel_sides(_subject_map(), "avalanche")
    assert "Experimental - use with caution" in front
    assert "Uncoloured slopes may still be dangerous." in back


# ── How to use the map with that bar (SNOW-1756) ────────────────────────────


def _guide_card(content: str, card: str) -> str:
    """Return the phone guide's content, as markup."""
    start = content.index(f'<template id="phone-guide-{card}-template">')
    return content[start : content.index("</template>", start)]


@pytest.mark.django_db
@pytest.mark.parametrize("map_3d", [True, False])
def test_the_controls_card_covers_what_no_panel_does(map_3d: bool) -> None:
    """One entry per control, 2D and 3D only for a reader who has the switch."""
    with override_flag("map_3d", active=map_3d):
        content = _subject_map(signed_in=False)
    assert ('id="map-view-toggle"' in content) is map_3d
    card = _guide_card(content, "controls")
    covers = re.findall(r'data-help-covers="([\w-]+)"', card)
    expected = ["date", "search", "layers", "locate", "zoom"]
    assert covers == expected + (["view"] if map_3d else [])
    assert f'href="{reverse("public:help")}#help-topic-map"' in card


@pytest.mark.django_db
def test_the_guide_is_a_card_and_ships_behind_the_flag() -> None:
    """A MapSheet card with nothing in it until it is opened."""
    content = _subject_map()
    opener = re.search(r'<div\s+id="phone-guide-sheet"[^>]*>', content, re.S)
    assert opener
    assert re.search(r"\bhidden\b", opener.group(0))
    assert "data-sheet-card" in opener.group(0)
    without = Client().get(reverse("public:map")).content.decode()
    assert "phone-guide-" not in without


@pytest.mark.django_db
def test_the_help_menu_offers_the_cards_in_the_tours_place() -> None:
    """With the five panels the "?" has the cards; elsewhere, the tour."""
    with override_flag("map_3d", active=True):
        content = _subject_map()
        without = Client().get(reverse("public:map")).content.decode()
    menu = content[content.index('id="map-help-menu"') :]
    items = re.findall(
        r'<li([^>]*)>\s*<(?:button|a)[^>]*data-help-menu="([\w-]+)"', menu, re.S
    )
    gates = {key: re.findall(r'data-phone-gate="([\w-]+)"', li) for li, key in items}
    assert gates["tour"] == gates["controls"] == ["in"]
    assert gates["help-mode"] == ["out"]
    assert gates["test-3d"] == ["not-phone"]
    assert gates["welcome"] == gates["key"] == gates["pages"] == []
    order = [key for _li, key in items]
    assert order.index("welcome") < order.index("tour") < order.index("controls")
    assert order.index("controls") < order.index("key") < order.index("pages")
    assert "Walkthrough" in menu
    assert "One map, five panels" not in content
    assert 'data-help-menu="tour"' not in without


# ── The phone's walkthrough of the menus (SNOW-1771) ───────────────────────


def _attr(tag: str, pattern: str) -> str:
    """Return the first group ``pattern`` finds in ``tag``, or ``""``."""
    found = re.search(pattern, tag)
    return found.group(1) if found else ""


def _phone_steps(content: str) -> list[tuple[str, str, str]]:
    """Return each phone step's target, action and title, in order."""
    start = content.index('<ul id="map-help-steps-phone"')
    steps = content[start : content.index("</ul>", start)]
    return [
        (
            _attr(li, r'data-help-target="([^"]*)"'),
            _attr(li, r'data-help-action="([\w-]*)"'),
            _attr(li, r"data-help-title='([^']*)'"),
        )
        for li in re.findall(r"<li\b(.*?)>", steps, re.S)
    ]


@pytest.mark.django_db
def test_the_phone_walkthrough_has_eight_steps_in_order() -> None:
    """The tabs, three parts of the Avalanche panel, then the map's controls."""
    content = _subject_map()
    steps = _phone_steps(content)
    assert [title for _target, _action, title in steps] == [
        "Five panels",
        "Switches",
        "How it works",
        "Display settings",
        "The day",
        "Search",
        "Layers",
        "Help",
    ]
    assert [action for _target, action, _title in steps] == (
        [""] + ["show-panel"] * 3 + [""] * 4
    )
    chapters = re.findall(r'<li data-chapter="([a-z]+)">', content)
    assert chapters == ["panels", "controls", "read", "find", "move", "help"]
    assert re.findall(
        r'data-help-chapter="([a-z]+)"', content.split("map-help-steps-phone")[1]
    ) == (["panels"] * 4 + ["controls"] * 3 + ["help"])


@pytest.mark.django_db
def test_each_phone_step_targets_something_the_page_renders() -> None:
    """Every id and hook a step names is on the page, inside its panel."""
    content = _subject_map()
    steps = _phone_steps(content)
    # The sidebar's own Help is one of three places that step can point at.
    targets = " ".join(target for target, _action, _title in steps).replace(
        "#side-nav-help | ", ""
    )
    for element_id in re.findall(r"#([\w-]+)", targets):
        assert f'id="{element_id}"' in content, element_id
    assert "data-phone-tabbar-on-map" in content
    template = content[
        content.index('<template id="subject-avalanche-sheet-template">') :
    ]
    template = template[: template.index("</template>")]
    for hook in ("switches", "panel-help", "display"):
        assert f"#subject-avalanche-sheet [data-help-hook='{hook}']" in targets
        assert template.count(f'data-help-hook="{hook}"') == 1, hook
    switches = template[template.index('data-help-hook="switches"') :]
    switches = switches[: switches.index('data-help-hook="display"')]
    assert 'data-panel-switch="danger"' in switches
    assert 'data-panel-switch="community_reports"' in switches
    display = template[template.index('data-help-hook="display"') :]
    assert re.match(
        r'data-help-hook="display">\s*<button[^>]*data-panel-lead="avalanche-settings"',
        display,
    )


@pytest.mark.django_db
def test_the_walkthrough_points_at_the_sidebar() -> None:
    """SNOW-1775: the same steps and "?" rows with the desktop flag alone."""
    with override_flag("desktop_tabs", active=True):
        content = Client().get(reverse("public:map")).content.decode()
    steps = _phone_steps(content)
    assert len(steps) == 8
    for element_id in re.findall(r"#([\w-]+)", " ".join(s[0] for s in steps)):
        assert f'id="{element_id}"' in content, element_id
    assert "data-phone-tabbar-on-map" in content
    assert steps[-1][0].split(" | ")[0] == "#side-nav-help"
    assert 'id="phone-guide-controls-template"' in content
    assert 'data-help-menu="tour"' in content


@pytest.mark.django_db
def test_the_phone_walkthrough_ships_behind_the_flag() -> None:
    """Without the bar there is today's map tour alone."""
    content = Client().get(reverse("public:map")).content.decode()
    assert 'id="map-help-steps"' in content
    assert "map-help-steps-phone" not in content
    assert "data-help-hook" not in content


@pytest.mark.django_db
def test_display_settings_names_the_card_it_opens() -> None:
    """The panels' settings rows and the Layers title they set agree."""
    html = _subject_map()

    assert 'id="layers-menu-title"' in html
    assert html.count('data-layers-panel-title="Display settings"') == 1
    assert 'data-layers-panel-back="Back to Avalanche"' in html
    template = html[html.index('id="map-terrain-filter-template"') :]
    assert 'data-panel-back="terrain-panel:now"' in template[:2000]


@pytest.mark.django_db
def test_layers_leaves_out_on_a_phone_what_a_panel_switches() -> None:
    """One home for each switch (Hugo, 28 Dec 2026), with the row still there."""
    html = _subject_map()
    menu = html[html.index('id="basemap-menu"') : html.index('id="map-saved-rail"')]
    gated = {}
    for li in re.split(r"(?=<li\b)", menu):
        found = re.search(
            r'data-(?:overlay-key|layer-master|layers-open)="([\w-]+)"', li
        )
        if found:
            gated[found.group(1)] = 'data-phone-gate="out"' in li.split(">", 1)[0]
    for key in (
        "terrain",
        "ski_touring",
        "ski_tours",
        "ski_summits",
        "rest_zones",
        "routes",
        "favourites",
    ):
        assert gated[key], key
    for key in ("boundaries", "basemap", "downloads"):
        assert not gated[key], key


@pytest.mark.django_db
def test_problem_terrain_options_are_in_avalanches_settings_on_a_phone() -> None:
    """The Conditions group that leads to them is hidden there."""
    with (
        override_flag("map_modes", active=True),
        override_settings(TERRAIN_MSA_TILE_URL=TERRAIN_MSA_URL),
    ):
        html = _subject_map()
    page = html[html.index('id="basemap-menu-page-bulletins"') :]
    page = page[: page.index('id="map-bulletin-opacity"')]
    row = re.search(
        r'<li[^>]*data-phone-gate="in"[^>]*>\s*<button[^>]*data-layers-open="(\w+)"',
        page,
    )
    assert row and row.group(1) == "problem_terrain"
