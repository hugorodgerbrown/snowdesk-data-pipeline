"""
tests/map/test_views.py — Tests for apps.map.views (SNOW-1616: ``?edit=places``).

The place review is the third in-map editor: for a superuser, ``?edit=places``
renders the editors' bar with the queue's counter, the three endpoints on
its panel, the candidate's sheet and its strings, the review's scripts (the
core first) and the "Places to review" row of the overlay tuning panel. For
everyone else, the same URL is the normal map.
"""

from __future__ import annotations

import re

import pytest
from django.test import Client
from django.urls import reverse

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
