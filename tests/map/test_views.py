"""
tests/map/test_views.py — Tests for apps.map.views (SNOW-1616: ``?edit=places``).

The place review is the third in-map editor: for a superuser, ``?edit=places``
renders the editors' bar with the queue's counter, the three endpoints on
its panel, the candidate's sheet and its strings, the review's scripts (the
core first) and the "Places to review" row of the overlay tuning panel. For
everyone else, the same URL is the normal map.

SNOW-1624: the header's reload roundel, hidden unless the
``map_reload_roundel`` switch keeps it on show without the pulse, first in
the header's map controls; and the boot watchdog's two scripts, loaded in
<head> without defer so its deadline counts from the parse.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse
from waffle.testutils import override_switch

from apps.map.views import RELOAD_ROUNDEL_SWITCH
from tests.factories import UserFactory

pytestmark = pytest.mark.django_db

_MARKS = (
    'id="edit-places-panel"',
    'id="edit-places-count"',
    'id="edit-place-sheet"',
    'id="edit-place-sheet-template"',
    'id="edit-place-strings-template"',
    "js/map_edit_places_core.js",
    "js/map_edit_places.js",
    'id="map-layer-tuning-editPlacesFrom"',
)


def _places_page(*, superuser: bool, staff: bool = True) -> str:
    """Return /map/?edit=places as a signed-in reader sees it."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=staff, is_superuser=superuser))
    return client.get(reverse("public:map") + "?edit=places").content.decode()


def test_a_superuser_gets_the_place_review() -> None:
    """The panel, its URLs, the sheet, the scripts and the tuning row."""
    content = _places_page(superuser=True)
    for mark in _MARKS:
        assert content.count(mark) == 1, mark
    assert f'data-queue-url="{reverse("api:edit_places_queue")}"' in content
    assert 'data-decide-url-template="/api/edit/places/__UUID__/decide/"' in content
    assert 'data-undo-url-template="/api/edit/places/__UUID__/undo/"' in content
    assert content.index("js/map_edit_places_core.js") < content.index(
        "js/map_edit_places.js"
    )
    # The bar marks the place review as the editor in use.
    assert re.search(r'href="/map/\?edit=places"\s+aria-current="page"', content)
    # The sheet is an object sheet, docked left, with the three decisions.
    sheet = content[content.index('id="edit-place-sheet"') :]
    assert 'data-sheet-side="left"' in sheet[: sheet.index(">")]
    actions = re.findall(r'data-action="(place-(?:approve|rename|drop))"', content)
    assert actions == ["place-approve", "place-rename", "place-drop"]
    assert "No pin on the map" in content
    # The dots' slider starts at z9 and reaches the map's own minimum.
    start = content.index('id="map-layer-tuning-editPlacesFrom"')
    tag = content[start : content.index(">", start)]
    assert 'min="4"' in tag
    assert 'value="9"' in tag


@pytest.mark.parametrize("staff", [True, False])
def test_anyone_else_gets_the_normal_map(staff: bool) -> None:
    """A staff member who is not a superuser, or a reader, sees none of it."""
    content = _places_page(superuser=False, staff=staff)
    for mark in _MARKS:
        assert mark not in content, mark


def test_an_anonymous_visitor_gets_the_normal_map() -> None:
    """The URL pasted into a chat renders the ordinary map."""
    content = Client().get(reverse("public:map") + "?edit=places").content.decode()
    for mark in _MARKS:
        assert mark not in content, mark


def test_the_other_editors_have_no_tuning_row_for_the_dots() -> None:
    """The slider is the place review's alone."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=True, is_superuser=True))
    content = client.get(reverse("public:map") + "?edit=locations").content.decode()
    assert 'id="map-layer-tuning-editPlacesFrom"' not in content
    assert 'href="/map/?edit=places"' in content


# ── The reload roundel and the boot watchdog (SNOW-1624) ─────────────────────


def _reload_roundel(content: str) -> str:
    """Return the reload roundel's open tag on the rendered page."""
    match = re.search(r'<button\s+id="map-reload-roundel".*?>', content, re.S)
    assert match, "no #map-reload-roundel"
    return match.group(0)


def test_the_reload_roundel_is_hidden_with_the_switch_off() -> None:
    """Off, it is rendered hidden, unpulsed, for the watchdog to show."""
    with override_switch(RELOAD_ROUNDEL_SWITCH, active=False):
        content = Client().get(reverse("public:map")).content.decode()
    tag = _reload_roundel(content)
    assert re.search(r"\shidden[\s>]", tag)
    assert "data-reload-always" not in tag
    assert "map-reload-roundel--pulse" not in tag
    assert re.search(r"aria-label=['\"]Reload['\"]", tag)
    assert "nav-roundel" in tag


def test_the_reload_roundel_shows_without_the_pulse_with_the_switch_on() -> None:
    """On, it is on show for good as a manual refresh, and does not pulse."""
    with override_switch(RELOAD_ROUNDEL_SWITCH, active=True):
        content = Client().get(reverse("public:map")).content.decode()
    tag = _reload_roundel(content)
    assert not re.search(r"\shidden[\s>]", tag)
    assert "data-reload-always" in tag
    assert "map-reload-roundel--pulse" not in tag


def test_the_reload_roundel_comes_first_in_the_header_controls() -> None:
    """Left of Full map, inside #nav-controls."""
    content = Client().get(reverse("public:map")).content.decode()
    controls = content.index('id="nav-controls"')
    assert controls < content.index('id="map-reload-roundel"')
    assert content.index('id="map-reload-roundel"') < content.index(
        'id="map-full-toggle"'
    )


def test_other_pages_have_no_reload_roundel() -> None:
    """The header elsewhere is unchanged."""
    content = Client().get(reverse("public:home")).content.decode()
    assert 'id="map-reload-roundel"' not in content
    assert "map_boot_watchdog" not in content


def test_the_watchdog_loads_in_the_head_without_defer() -> None:
    """Both scripts parse-blocking in <head>, the core first."""
    content = Client().get(reverse("public:map")).content.decode()
    head = content[: content.index("<body")]
    tags = re.findall(r"<script[^>]*map_boot_watchdog[^>]*>", head)
    assert len(tags) == 2, tags
    assert "map_boot_watchdog_core.js" in tags[0]
    assert "map_boot_watchdog.js" in tags[1]
    for tag in tags:
        assert "defer" not in tag
        assert "async" not in tag


def test_the_switch_is_seeded_off() -> None:
    """The manifest keeps the switch (sync deletes any it does not name), off."""
    manifest = Path(settings.BASE_DIR) / "apps/core/fixtures/waffle_switches.json"
    switches = {s["name"]: s for s in json.loads(manifest.read_text())["switches"]}
    assert switches[RELOAD_ROUNDEL_SWITCH]["active"] is False
