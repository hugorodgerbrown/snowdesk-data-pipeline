"""
tests/mcp_server/test_place_tools.py — Tests for apps.mcp_server.place_tools.

The ops MCP server's place tools (SNOW-1608): ``create_place`` lists a
village at a coordinate, ``remove_place`` takes one off the list, and
``create_resort`` with ``place`` curates one into a resort. SNOW-1609 adds
the review of the place-candidate queue: ``next_place_candidates``,
``list_excluded_place_candidates`` and ``review_place_candidates``. SNOW-1610
adds the review of readers' suggestions: ``list_place_suggestions``,
``check_place_suggestion`` and ``reject_place_suggestion``. Each previews
first and writes nothing until committed. Every tool is called through the
JSON-RPC dispatcher, the way the staff-only endpoint reaches it.
"""

from __future__ import annotations

import json
from typing import Any
from unittest import mock

import pytest
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import connection
from django.test import Client

from apps.locations.models import Location, PlaceCandidate, PlaceSuggestion
from apps.mcp_server import ops_tools, place_tools, protocol, tools
from apps.regions.models import Resort
from apps.weather.models import Weather
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    OAuthAccessTokenFactory,
    PlaceCandidateFactory,
    PlaceSuggestionFactory,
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
    assert set(place_tools.PLACE_TOOLS) == {
        "create_place",
        "remove_place",
        "next_place_candidates",
        "list_excluded_place_candidates",
        "review_place_candidates",
        "list_place_suggestions",
        "check_place_suggestion",
        "reject_place_suggestion",
    }
    assert set(place_tools.PLACE_TOOLS) <= set(ops_tools.OPS_TOOLS)
    assert not set(place_tools.PLACE_TOOLS) & set(tools.TOOLS)


@pytest.mark.parametrize(
    "name",
    [
        "create_place",
        "remove_place",
        "review_place_candidates",
        "check_place_suggestion",
        "reject_place_suggestion",
    ],
)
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

    def test_removing_an_imported_place_drops_its_candidate(
        self, staff: Any, region: Any
    ) -> None:
        """SNOW-1609: a refresh never lists a removed place again."""
        place = LocationFactory.create(place=True, osm_id="node/7")
        candidate = PlaceCandidateFactory.create(
            osm_id="node/7",
            micro_region=region,
            status=PlaceCandidate.STATUS.APPROVED,
            location=place,
        )
        _ok(_call("remove_place", self._remove(place, commit=True), staff))
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.DROPPED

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


# ---------------------------------------------------------------------------
# The place-candidate review (SNOW-1609)
# ---------------------------------------------------------------------------


def _candidate(region: Any, **overrides: Any) -> PlaceCandidate:
    """Return a pending candidate in ``region``, inside the square."""
    return PlaceCandidateFactory.create(micro_region=region, **overrides)


def _review(decisions: list[dict[str, Any]], commit: bool = False) -> dict[str, Any]:
    """Return review_place_candidates' arguments."""
    return {"decisions": decisions, "source": "Batch CH-41 #1", "commit": commit}


class TestNextPlaceCandidates:
    """next_place_candidates: a region's next pending batch, read-only."""

    @pytest.mark.parametrize("region_id", ["CH-4115", "CH-41", "ch-4"])
    def test_filters_by_micro_sub_and_major_region(
        self, region: Any, region_id: str
    ) -> None:
        """Any level of the region tree selects the candidates under it."""
        inside = _candidate(region, name="Bruson")
        _candidate(MicroRegionFactory.create(region_id="CH-1111"))
        result = _ok(_call("next_place_candidates", {"region_id": region_id}))
        assert [c["osm_id"] for c in result["candidates"]] == [inside.osm_id]
        assert result["remaining"] == 1

    def test_returns_pending_only_and_counts_the_left_out(self, region: Any) -> None:
        """Matched, dropped and approved candidates are not in the batch."""
        pending = _candidate(region)
        _candidate(region, status=PlaceCandidate.STATUS.MATCHED, match_score=95)
        _candidate(region, status=PlaceCandidate.STATUS.DROPPED)
        _candidate(region, status=PlaceCandidate.STATUS.APPROVED)
        result = _ok(_call("next_place_candidates", {"region_id": "CH-4115"}))
        assert [c["osm_id"] for c in result["candidates"]] == [pending.osm_id]
        assert (result["remaining"], result["excluded"]) == (1, 1)
        assert "1 left out" in result["summary"]

    def test_a_row_says_its_lift_band_and_default(self, region: Any) -> None:
        """Each row carries what the operator decides on."""
        resort = ResortFactory.create(name="Saas-Fee", region=region)
        _candidate(
            region,
            name="Saas-Almagell",
            nearest_lift_name="Furggstalden",
            nearest_lift_m=1250,
            match_score=40,
            matched_resort=resort,
            match_reason="Shares 'Saas', 2.9 km from the Saas-Fee pin",
        )
        _candidate(region, name="Zz", nearest_lift_name="", nearest_lift_m=None)
        rows = _ok(_call("next_place_candidates", {"region_id": "CH-4115"}))[
            "candidates"
        ]
        assert rows[0]["nearest_lift"] == "Furggstalden, 1,250 m"
        assert rows[0]["band"] == "POSSIBLE"
        assert rows[0]["band_label"] == "Possibly Saas-Fee"
        assert rows[0]["default_action"] == "approve"
        assert rows[0]["matched_resort"]["name"] == "Saas-Fee"
        assert rows[0]["region_id"] == "CH-4115"
        assert rows[0]["country"] == "CH"
        assert rows[1]["nearest_lift"] == "No lift mapped within 10 km"
        assert rows[1]["band_label"] == "New"

    def test_a_likely_match_defaults_to_drop(self, region: Any) -> None:
        """60–89 reads "Likely already <resort>"."""
        resort = ResortFactory.create(name="Thyon", region=region)
        _candidate(region, match_score=70, matched_resort=resort)
        (row,) = _ok(_call("next_place_candidates", {"region_id": "CH-4115"}))[
            "candidates"
        ]
        assert (row["band_label"], row["default_action"]) == (
            "Likely already Thyon",
            "drop",
        )

    def test_limit_caps_the_batch(self, region: Any) -> None:
        """A batch holds at most ``limit`` rows; ``remaining`` counts them all."""
        for _ in range(3):
            _candidate(region)
        result = _ok(_call("next_place_candidates", {"region_id": "CH-41", "limit": 2}))
        assert (len(result["candidates"]), result["remaining"]) == (2, 3)

    def test_an_unknown_region_is_refused(self) -> None:
        """A typo is named, not answered with an empty batch."""
        text = _error(_call("next_place_candidates", {"region_id": "XX-9"}))
        assert "No avalanche region" in text

    def test_a_bad_limit_is_refused(self, region: Any) -> None:
        """The limit is a positive whole number."""
        text = _error(
            _call("next_place_candidates", {"region_id": "CH-41", "limit": 0})
        )
        assert "'limit'" in text


class TestListExcludedPlaceCandidates:
    """list_excluded_place_candidates: the 90+ matches, read-only."""

    def test_lists_the_left_out_with_resort_score_and_reason(self, region: Any) -> None:
        """Staff can see what was left out, and why."""
        resort = ResortFactory.create(name="Nendaz", region=region)
        _candidate(
            region,
            name="Haute-Nendaz",
            status=PlaceCandidate.STATUS.MATCHED,
            match_score=98,
            matched_resort=resort,
            match_reason="'Haute-Nendaz' contains 'Nendaz', 0.3 km from the Nendaz pin",
        )
        _candidate(region)
        result = _ok(_call("list_excluded_place_candidates", {"region_id": "CH-4"}))
        (row,) = result["candidates"]
        assert row["name"] == "Haute-Nendaz"
        assert (row["match_score"], row["band"]) == (98, "MATCHED")
        assert row["band_label"] == "Matches Nendaz"
        assert row["match_reason"].startswith("'Haute-Nendaz' contains")
        assert result["excluded"] == 1


class TestReviewPlaceCandidates:
    """review_place_candidates: approve, rename or drop a batch."""

    def test_preview_writes_nothing(self, staff: Any, region: Any) -> None:
        """A preview names what would happen and changes no row."""
        candidate = _candidate(region)
        result = _ok(
            _call(
                "review_place_candidates",
                _review([{"osm_id": candidate.osm_id, "action": "approve"}]),
                staff,
            )
        )
        assert (result["committed"], result["approved"]) == (False, 1)
        assert not Location.objects.exists()
        assert not LogEntry.objects.exists()
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.PENDING

    def test_approve_lists_the_place_with_its_osm_id_and_alternates(
        self, staff: Any, region: Any
    ) -> None:
        """An approval is a listed village, audited, and never fetched."""
        candidate = _candidate(
            region, name="St. Anton", alt_names=["Sankt Anton am Arlberg"]
        )
        result = _ok(
            _call(
                "review_place_candidates",
                _review(
                    [{"osm_id": candidate.osm_id, "action": "approve"}], commit=True
                ),
                staff,
            )
        )
        place = Location.objects.get()
        assert (place.name, place.kind, place.listed) == ("St. Anton", "VILLAGE", True)
        assert place.osm_id == candidate.osm_id
        assert place.alt_names == ["Sankt Anton am Arlberg"]
        assert (place.latitude, place.longitude) == (46.2, 7.2)
        assert result["results"][0]["short_id"] == place.short_id
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.APPROVED
        assert candidate.location == place
        entry = LogEntry.objects.get()
        assert entry.action_flag == ADDITION
        assert entry.object_id == str(place.pk)
        assert "Batch CH-41 #1" in entry.get_change_message()
        assert candidate.osm_id in entry.get_change_message()
        assert list(Location.objects.places()) == [place]
        assert not Location.objects.fetched().exists()
        assert not Weather.objects.exists()

    def test_rename_lists_it_under_the_new_name(self, staff: Any, region: Any) -> None:
        """A rename is an approval under the operator's name."""
        candidate = _candidate(region, name="Bruson-Dessus")
        _ok(
            _call(
                "review_place_candidates",
                _review(
                    [
                        {
                            "osm_id": candidate.osm_id,
                            "action": "rename",
                            "name": "Bruson",
                        }
                    ],
                    commit=True,
                ),
                staff,
            )
        )
        assert Location.objects.get().name == "Bruson"

    def test_drop_marks_it_dropped_and_audits(self, staff: Any, region: Any) -> None:
        """A drop lists nothing; the candidate's change is in its History."""
        candidate = _candidate(region)
        result = _ok(
            _call(
                "review_place_candidates",
                _review([{"osm_id": candidate.osm_id, "action": "drop"}], commit=True),
                staff,
            )
        )
        assert result["dropped"] == 1
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.DROPPED
        assert not Location.objects.exists()
        entry = LogEntry.objects.get()
        assert (entry.action_flag, entry.object_id) == (CHANGE, str(candidate.pk))

    def test_a_refused_row_is_reported_and_the_rest_go_ahead(
        self, staff: Any, region: Any
    ) -> None:
        """An already-approved candidate and an unknown id are refused."""
        approved = _candidate(
            region,
            status=PlaceCandidate.STATUS.APPROVED,
            location=LocationFactory.create(place=True),
        )
        fresh = _candidate(region)
        result = _ok(
            _call(
                "review_place_candidates",
                _review(
                    [
                        {"osm_id": approved.osm_id, "action": "approve"},
                        {"osm_id": "node/404", "action": "drop"},
                        {"osm_id": fresh.osm_id, "action": "approve"},
                    ],
                    commit=True,
                ),
                staff,
            )
        )
        refused = [row["refused"] for row in result["results"]]
        assert refused[0].startswith("already approved")
        assert "no candidate" in refused[1]
        assert refused[2] is None
        assert (result["approved"], result["refused"]) == (1, 2)
        assert Location.objects.filter(osm_id=fresh.osm_id).exists()

    def test_a_matched_candidate_needs_override(self, staff: Any, region: Any) -> None:
        """A 90+ match is refused, unless the decision overrides it."""
        resort = ResortFactory.create(name="Nendaz", region=region)
        matched = _candidate(
            region,
            status=PlaceCandidate.STATUS.MATCHED,
            match_score=98,
            matched_resort=resort,
        )
        decision = {"osm_id": matched.osm_id, "action": "approve"}
        result = _ok(
            _call("review_place_candidates", _review([decision], commit=True), staff)
        )
        assert "matches Nendaz (98)" in result["results"][0]["refused"]
        assert not Location.objects.exists()

        _ok(
            _call(
                "review_place_candidates",
                _review([{**decision, "override": True}], commit=True),
                staff,
            )
        )
        matched.refresh_from_db()
        assert matched.status == PlaceCandidate.STATUS.APPROVED

    @pytest.mark.parametrize("override", [False, True])
    def test_a_dropped_candidate_is_never_listed(
        self, staff: Any, region: Any, override: bool
    ) -> None:
        """Staff said no; ``override`` is for a resort match, not a drop."""
        dropped = _candidate(region, status=PlaceCandidate.STATUS.DROPPED)
        decision = {"osm_id": dropped.osm_id, "action": "approve", "override": override}
        result = _ok(
            _call("review_place_candidates", _review([decision], commit=True), staff)
        )
        assert "was dropped" in result["results"][0]["refused"]
        assert not Location.objects.exists()
        dropped.refresh_from_db()
        assert dropped.status == PlaceCandidate.STATUS.DROPPED

    def test_a_commit_rechecks_the_batch_under_a_lock(
        self, staff: Any, region: Any
    ) -> None:
        """The commit re-plans inside its transaction, locked; a preview does not."""
        candidate = _candidate(region)
        real = place_tools._plan_review
        locks: list[tuple[bool, bool]] = []

        def spy(decisions: list[dict[str, Any]], *, lock: bool = False) -> Any:
            """Record whether the plan was locked, and inside a transaction."""
            locks.append((lock, connection.in_atomic_block))
            return real(decisions, lock=lock)

        decision = [{"osm_id": candidate.osm_id, "action": "approve"}]
        with mock.patch.object(place_tools, "_plan_review", spy):
            _ok(_call("review_place_candidates", _review(decision), staff))
            _ok(_call("review_place_candidates", _review(decision, True), staff))
        assert [lock for lock, _ in locks] == [False, True]
        assert locks[1][1] is True

    def test_an_osm_id_taken_since_the_preview_refuses_one_row(
        self, staff: Any, region: Any
    ) -> None:
        """A place listed meanwhile is refused, not an IntegrityError."""
        taken = _candidate(region)
        fresh = _candidate(region)
        decisions = [
            {"osm_id": taken.osm_id, "action": "approve"},
            {"osm_id": fresh.osm_id, "action": "approve"},
        ]
        preview = _ok(_call("review_place_candidates", _review(decisions), staff))
        assert preview["refused"] == 0
        LocationFactory.create(place=True, osm_id=taken.osm_id)

        result = _ok(_call("review_place_candidates", _review(decisions, True), staff))
        assert "already listed" in result["results"][0]["refused"]
        assert (result["approved"], result["refused"]) == (1, 1)
        assert Location.objects.filter(osm_id=fresh.osm_id).exists()

    def test_a_retried_commit_refuses_what_the_first_approved(
        self, staff: Any, region: Any
    ) -> None:
        """The same batch twice lists the place once."""
        candidate = _candidate(region)
        decisions = [{"osm_id": candidate.osm_id, "action": "approve"}]
        _ok(_call("review_place_candidates", _review(decisions, True), staff))
        again = _ok(_call("review_place_candidates", _review(decisions, True), staff))
        assert again["results"][0]["refused"].startswith("already approved")
        assert Location.objects.count() == 1

    def test_a_point_in_no_region_is_refused(self, staff: Any, region: Any) -> None:
        """The region check of create_place holds for an approval too."""
        stray = _candidate(region, latitude=47.9, longitude=9.9)
        result = _ok(
            _call(
                "review_place_candidates",
                _review([{"osm_id": stray.osm_id, "action": "approve"}]),
                staff,
            )
        )
        assert "No avalanche region" in result["results"][0]["refused"]

    @pytest.mark.parametrize(
        ("decisions", "message"),
        [
            ([], "non-empty list"),
            ([{"osm_id": "node/1", "action": "list"}], "must be one of"),
            ([{"osm_id": "node/1", "action": "rename"}], "'name'"),
            (
                [
                    {"osm_id": "node/1", "action": "drop"},
                    {"osm_id": "node/1", "action": "approve"},
                ],
                "more than once",
            ),
            ([{"osm_id": "node/1", "action": "drop", "override": "yes"}], "override"),
            (["node/1"], "must be an object"),
        ],
    )
    def test_malformed_decisions_are_refused(
        self, staff: Any, decisions: list[Any], message: str
    ) -> None:
        """Nothing is decided from a malformed batch."""
        text = _error(_call("review_place_candidates", _review(decisions), staff))
        assert message in text

    def test_a_non_staff_account_is_refused(self, client: Client, region: Any) -> None:
        """The ops server is staff-only: a member's token gets a 403."""
        candidate = _candidate(region)
        account = AccountFactory.create(user__is_staff=False)
        token = OAuthAccessTokenFactory.create(
            user=account.user, resource=["http://testserver/api/ops/mcp/"]
        ).raw_token
        response = client.post(
            "/api/ops/mcp/",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "review_place_candidates",
                        "arguments": _review(
                            [{"osm_id": candidate.osm_id, "action": "approve"}],
                            commit=True,
                        ),
                    },
                }
            ),
            content_type="application/json",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403
        assert not Location.objects.exists()


class TestPlaceSuggestionTools:
    """The review of readers' suggestions for places (SNOW-1610)."""

    def test_list_names_the_sender_and_defaults_to_open(self) -> None:
        """Staff see who sent each; decided ones are left out by default."""
        open_one = PlaceSuggestionFactory.create(
            value="12",
            user=UserFactory.create(is_staff=False, email="sender@example.com"),
        )
        PlaceSuggestionFactory.create(status=PlaceSuggestion.STATUS.REJECTED)

        result = _ok(_call("list_place_suggestions", {}))

        assert result["total"] == 1
        (row,) = result["suggestions"]
        assert row["suggestion_id"] == open_one.pk
        assert row["sender"] == "sender@example.com"
        assert row["value"] == "12"
        rejected = _ok(_call("list_place_suggestions", {"status": "rejected"}))
        assert rejected["total"] == 1

    def test_list_refuses_an_unknown_status(self) -> None:
        """Open, checked or rejected."""
        assert "status" in _error(_call("list_place_suggestions", {"status": "x"}))

    def _args(self, suggestion: Any, **overrides: Any) -> dict[str, Any]:
        """Return a decision's arguments."""
        return {
            "suggestion_id": suggestion.pk,
            "source": "Checked the resort site",
            "commit": False,
            **overrides,
        }

    def test_check_preview_writes_nothing(self, staff: Any) -> None:
        """The preview says what the sheet will show."""
        suggestion = PlaceSuggestionFactory.create(
            field=PlaceSuggestion.FIELD.BASE_HEIGHT, value="1050"
        )

        result = _ok(_call("check_place_suggestion", self._args(suggestion), staff))

        assert result["committed"] is False
        assert "1,050 m" in result["summary"]
        suggestion.refresh_from_db()
        assert suggestion.status == PlaceSuggestion.STATUS.OPEN
        assert not LogEntry.objects.exists()

    def test_check_commit_checks_and_audits(self, staff: Any) -> None:
        """One LogEntry, against the staff account, with the source."""
        suggestion = PlaceSuggestionFactory.create()

        result = _ok(
            _call("check_place_suggestion", self._args(suggestion, commit=True), staff)
        )

        assert result["committed"] is True
        assert result["status"] == PlaceSuggestion.STATUS.CHECKED
        entry = LogEntry.objects.get(pk=result["log_entry_id"])
        assert entry.user_id == staff.pk
        assert entry.action_flag == CHANGE
        assert "Checked the resort site" in entry.change_message

    def test_a_refused_check_is_an_error(self, staff: Any) -> None:
        """A fact already checked cannot take a second value."""
        checked = PlaceSuggestionFactory.create(status=PlaceSuggestion.STATUS.CHECKED)
        second = PlaceSuggestionFactory.create(location=checked.location, value="3")

        text = _error(
            _call("check_place_suggestion", self._args(second, commit=True), staff)
        )

        assert "already checked" in text

    def test_a_check_lost_under_the_lock_is_an_error(
        self, staff: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The service's own refusal, made under its lock, is reported."""
        suggestion = PlaceSuggestionFactory.create()
        monkeypatch.setattr(
            place_tools.place_suggestions,
            "check_refusal",
            mock.Mock(side_effect=[None, "It changed."]),
        )

        text = _error(
            _call("check_place_suggestion", self._args(suggestion, commit=True), staff)
        )

        assert "It changed." in text

    def test_checking_a_removal_takes_the_place_off_the_list(self, staff: Any) -> None:
        """As remove_place does: the row stays."""
        removal = PlaceSuggestionFactory.create(
            field=PlaceSuggestion.FIELD.REMOVAL, value=""
        )

        _ok(_call("check_place_suggestion", self._args(removal, commit=True), staff))

        removal.location.refresh_from_db()
        assert removal.location.listed is False

    def test_reject_commit_rejects(
        self, staff: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """Rejected and audited; the email is the service's (tested there)."""
        suggestion = PlaceSuggestionFactory.create()

        with django_capture_on_commit_callbacks(execute=True):
            result = _ok(
                _call(
                    "reject_place_suggestion",
                    self._args(suggestion, commit=True),
                    staff,
                )
            )

        assert result["status"] == PlaceSuggestion.STATUS.REJECTED
        assert LogEntry.objects.filter(pk=result["log_entry_id"]).exists()

    def test_reject_preview_and_a_decided_one(self, staff: Any) -> None:
        """A preview writes nothing; a decided suggestion is refused."""
        suggestion = PlaceSuggestionFactory.create()
        preview = _ok(_call("reject_place_suggestion", self._args(suggestion), staff))
        assert "emailed" in preview["summary"]

        decided = PlaceSuggestionFactory.create(status=PlaceSuggestion.STATUS.CHECKED)
        assert "already checked" in _error(
            _call("reject_place_suggestion", self._args(decided), staff)
        )

    @pytest.mark.parametrize("value", [None, 0, "3", True])
    def test_a_bad_suggestion_id_is_refused(self, staff: Any, value: Any) -> None:
        """A positive whole number."""
        text = _error(
            _call(
                "check_place_suggestion",
                {"suggestion_id": value, "source": "x", "commit": False},
                staff,
            )
        )
        assert "suggestion_id" in text

    def test_an_unknown_suggestion_is_refused(self, staff: Any) -> None:
        """No such id."""
        text = _error(
            _call(
                "check_place_suggestion",
                {"suggestion_id": 999, "source": "x", "commit": False},
                staff,
            )
        )
        assert "No place suggestion" in text
