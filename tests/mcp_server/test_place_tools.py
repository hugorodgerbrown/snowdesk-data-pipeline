"""
tests/mcp_server/test_place_tools.py — Tests for apps.mcp_server.place_tools.

The ops MCP server's place tools (SNOW-1608): ``create_place`` lists a
village at a coordinate, ``remove_place`` takes one off the list, and
``create_resort`` with ``place`` curates one into a resort. Each previews
first and writes nothing until committed. Every tool is called through the
JSON-RPC dispatcher, the way the staff-only endpoint reaches it.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry

from apps.locations.models import Location
from apps.mcp_server import ops_tools, place_tools, protocol, tools
from apps.regions.models import Resort
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    UserFactory,
    non_swiss_micro_region,
)

OPS = protocol.ToolServer(name="snowdesk-ops", tools=ops_tools.OPS_TOOLS, resources={})

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}

pytestmark = pytest.mark.django_db


def _call(name: str, arguments: dict[str, Any], actor: Any = None) -> dict[str, Any]:
    """Call an ops tool through the dispatcher, with ``actor`` bound.

    Args:
        name: The tool name.
        arguments: The tool's arguments.
        actor: The user bound to the server, as the view binds it.

    Returns:
        The ``CallToolResult``.

    """
    response = protocol.dispatch(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        OPS._replace(actor=actor),
    )
    assert response is not None
    result: dict[str, Any] = response["result"]
    return result


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    """Return a successful result's structured content."""
    assert result["isError"] is False, result["content"][0]["text"]
    content: dict[str, Any] = result["structuredContent"]
    return content


def _error(result: dict[str, Any]) -> str:
    """Return a failed result's message."""
    assert result["isError"] is True
    text: str = result["content"][0]["text"]
    return text


@pytest.fixture
def staff() -> Any:
    """Return a staff user, as the ops endpoint requires."""
    return UserFactory.create(is_staff=True)


@pytest.fixture
def region() -> Any:
    """Return a Swiss region whose polygon covers (46.0–46.5 N, 7.0–7.5 E)."""
    return MicroRegionFactory.create(region_id="CH-4115", boundary=_SQUARE)


def _create(**overrides: Any) -> dict[str, Any]:
    """Return create_place's arguments for a point inside the square."""
    return {
        "name": "Bruson",
        "latitude": 46.2,
        "longitude": 7.2,
        "country": "CH",
        "source": "Ski Atlas p.4",
        "commit": False,
        **overrides,
    }


def test_registered_in_the_ops_catalogue_only() -> None:
    """The place tools are staff ops tools, never public ones."""
    assert set(place_tools.PLACE_TOOLS) == {"create_place", "remove_place"}
    assert set(place_tools.PLACE_TOOLS) <= set(ops_tools.OPS_TOOLS)
    assert not set(place_tools.PLACE_TOOLS) & set(tools.TOOLS)


@pytest.mark.parametrize("name", ["create_place", "remove_place"])
def test_writes_are_refused_without_an_actor(name: str) -> None:
    """Nothing unattributed is ever changed."""
    text = _error(_call(name, {"short_id": "x", "commit": False}))
    assert "signed-in account" in text


class TestCreatePlace:
    """create_place: a listed village, region from the point."""

    def test_preview_writes_nothing(self, staff: Any, region: Any) -> None:
        """A preview names the region and creates no row and no log entry."""
        result = _ok(_call("create_place", _create(), staff))
        assert result["committed"] is False
        assert result["region_id"] == region.region_id
        assert not Location.objects.exists()
        assert not LogEntry.objects.exists()

    def test_commit_lists_a_village_and_audits(self, staff: Any, region: Any) -> None:
        """A commit creates a listed village row and logs the source."""
        result = _ok(_call("create_place", _create(commit=True), staff))
        place = Location.objects.get()
        assert result["short_id"] == place.short_id
        assert (place.name, place.kind, place.listed) == ("Bruson", "VILLAGE", True)
        assert (place.latitude, place.longitude) == (46.2, 7.2)
        assert list(Location.objects.places()) == [place]
        assert place not in Location.objects.fetched()
        assert place.place_region() == region
        entry = LogEntry.objects.get()
        assert entry.action_flag == ADDITION
        assert "Ski Atlas p.4" in entry.get_change_message()

    def test_a_point_in_no_region_is_refused(self, staff: Any) -> None:
        """Outside every region there is no bulletin to show."""
        text = _error(_call("create_place", _create(commit=True), staff))
        assert "No avalanche region" in text
        assert not Location.objects.exists()

    def test_a_country_mismatch_is_refused(self, staff: Any) -> None:
        """A point in France named as Swiss is a wrong coordinate or country."""
        non_swiss_micro_region(country="FR", major_prefix="FR-1", boundary=_SQUARE)
        text = _error(_call("create_place", _create(commit=True), staff))
        assert "in FR, not CH" in text
        assert not Location.objects.exists()

    def test_a_bad_country_code_is_refused(self, staff: Any, region: Any) -> None:
        """The country is an ISO alpha-2 code."""
        text = _error(_call("create_place", _create(country="Swiss"), staff))
        assert "ISO alpha-2" in text

    def test_a_nearby_resort_is_listed_not_refused(
        self, staff: Any, region: Any
    ) -> None:
        """The operator sees a resort beside the point, and decides."""
        ResortFactory.create(
            name="Verbier", region=region, latitude=46.2, longitude=7.2
        )
        result = _ok(_call("create_place", _create(), staff))
        assert [s["name"] for s in result["similar"]] == ["Verbier"]


class TestRemovePlace:
    """remove_place: clears ``listed``; never deletes the row."""

    def _remove(self, place: Location, **overrides: Any) -> dict[str, Any]:
        """Return remove_place's arguments for ``place``."""
        return {
            "short_id": place.short_id,
            "source": "Duplicate",
            "commit": False,
            **overrides,
        }

    def test_preview_writes_nothing(self, staff: Any) -> None:
        """A preview counts its savers and leaves it listed."""
        place = LocationFactory.create(place=True)
        FavouriteFactory.create(location=place)
        result = _ok(_call("remove_place", self._remove(place), staff))
        assert result["committed"] is False
        assert result["saved_by"] == 1
        place.refresh_from_db()
        assert place.listed is True

    def test_commit_clears_listed_and_keeps_the_row(self, staff: Any) -> None:
        """The row stays; it leaves the public estate."""
        place = LocationFactory.create(place=True)
        result = _ok(_call("remove_place", self._remove(place, commit=True), staff))
        assert result["committed"] is True
        place.refresh_from_db()
        assert place.listed is False
        assert place not in Location.objects.public()
        assert LogEntry.objects.get().action_flag == CHANGE

    def test_a_place_a_resort_pins_is_refused(self, staff: Any) -> None:
        """A curated place is the resort's: retire_resort takes it away."""
        place = LocationFactory.create(place=True)
        ResortFactory.create(name="Bruson", slug="bruson", location=place)
        text = _error(_call("remove_place", self._remove(place, commit=True), staff))
        assert "retire_resort" in text
        place.refresh_from_db()
        assert place.listed is True

    def test_a_place_curated_after_the_check_is_refused_under_the_lock(
        self, staff: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A resort adopting the place mid-call wins; the flag is left alone."""
        place = LocationFactory.create(place=True)
        real_places = Location.objects.places
        calls = {"n": 0}

        def places_then_curated() -> Any:
            """Answer the first check as a place, then curate it."""
            calls["n"] += 1
            if calls["n"] == 2:
                ResortFactory.create(name="Bruson", slug="bruson", location=place)
            return real_places()

        monkeypatch.setattr(Location.objects, "places", places_then_curated)
        text = _error(_call("remove_place", self._remove(place, commit=True), staff))
        assert "retire_resort" in text
        place.refresh_from_db()
        assert place.listed is True
        assert not LogEntry.objects.exists()

    def test_an_unknown_short_id_is_refused(self, staff: Any) -> None:
        """Only a listed place can be removed."""
        text = _error(
            _call(
                "remove_place",
                {"short_id": "nope", "source": "x", "commit": False},
                staff,
            )
        )
        assert "No listed place" in text


class TestCreateResortFromAPlace:
    """create_resort with ``place`` curates a listed place into a resort."""

    def test_commit_curates_the_place(self, staff: Any, region: Any) -> None:
        """The place's own row becomes the pin; it stops being a place."""
        place = LocationFactory.create(place=True, latitude=46.2, longitude=7.2)
        result = _ok(
            _call(
                "create_resort",
                {
                    "name": "Bruson",
                    "place": place.short_id,
                    "canton": "VS",
                    "source": "Guide p.9",
                    "commit": True,
                },
                staff,
            )
        )
        resort = Resort.objects.get()
        assert result["place"] == place.short_id
        assert resort.location == place
        assert place not in Location.objects.places()
        assert place in Location.objects.fetched()

    def test_another_coordinate_is_refused(self, staff: Any, region: Any) -> None:
        """A place is curated at its own point."""
        place = LocationFactory.create(place=True, latitude=46.2, longitude=7.2)
        text = _error(
            _call(
                "create_resort",
                {
                    "name": "Bruson",
                    "place": place.short_id,
                    "latitude": 46.3,
                    "canton": "VS",
                    "source": "Guide p.9",
                    "commit": False,
                },
                staff,
            )
        )
        assert "must be omitted" in text

    def test_an_unknown_place_is_refused(self, staff: Any, region: Any) -> None:
        """A short id naming no listed place is an error, not a new pin."""
        text = _error(
            _call(
                "create_resort",
                {"name": "X", "place": "nope", "source": "s", "commit": False},
                staff,
            )
        )
        assert "No listed place" in text
