"""
tests/locations/services/test_place_review.py — Tests for place_review (SNOW-1616).

The review of the place-candidate queue, shared by the ops chat tools and
the map's place review: approve, rename and drop write what the chat tools
always wrote, the map's queue and counts leave out the candidates that match
a resort (90+), and an undo puts a decided candidate back in the queue.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

import pytest
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.locations.models import Location, PlaceCandidate
from apps.locations.services import place_review
from apps.locations.services.place_review import (
    MAP_EDITOR,
    PlaceReviewError,
    candidate_row,
    queue,
    queue_counts,
    review,
    undo,
)
from apps.locations.services.places import PlaceIsCurated
from apps.weather.models import Weather
from tests.factories import (
    MicroRegionFactory,
    PlaceCandidateFactory,
    ResortFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


@pytest.fixture
def staff() -> Any:
    """Return the superuser deciding."""
    return UserFactory.create(is_staff=True, is_superuser=True)


@pytest.fixture
def region() -> Any:
    """Return a Swiss region whose polygon covers the factory's point."""
    return MicroRegionFactory.create(region_id="CH-4115", boundary=_SQUARE)


def _candidate(region: Any, **overrides: Any) -> PlaceCandidate:
    """Return a pending candidate in ``region``."""
    return PlaceCandidateFactory.create(micro_region=region, **overrides)


def _decide(
    candidate: PlaceCandidate, action: str, name: str | None = None
) -> dict[str, Any]:
    """Return one decision as the map makes it."""
    return {
        "osm_id": candidate.osm_id,
        "action": action,
        "name": name,
        "override": False,
    }


def _commit(staff: Any, *decisions: dict[str, Any]) -> dict[str, Any]:
    """Commit decisions through the map's channel."""
    return review(list(decisions), "map editor", True, staff, channel=MAP_EDITOR)


def _approved(staff: Any, region: Any, **overrides: Any) -> PlaceCandidate:
    """Return a candidate approved through the review."""
    candidate = _candidate(region, **overrides)
    _commit(staff, _decide(candidate, "approve"))
    candidate.refresh_from_db()
    return candidate


class TestReview:
    """review: approve, rename and drop, as the chat tools always did."""

    def test_a_preview_writes_nothing(self, staff: Any, region: Any) -> None:
        """Commit false names what would happen and changes no row."""
        candidate = _candidate(region)
        result = review([_decide(candidate, "approve")], "x", False, staff)
        assert (result["committed"], result["approved"]) == (False, 1)
        assert not Location.objects.exists()
        assert not LogEntry.objects.exists()

    def test_approve_lists_the_place_with_its_osm_id_and_alternates(
        self, staff: Any, region: Any
    ) -> None:
        """An approval is a listed village of its own, audited, never fetched."""
        resort = ResortFactory.create(name="Verbier")
        candidate = _candidate(
            region,
            name="St. Anton",
            alt_names=["Sankt Anton"],
            match_score=70,
            matched_resort=resort,
        )
        result = _commit(staff, _decide(candidate, "approve"))
        place = Location.objects.get()
        assert (place.name, place.kind, place.listed) == ("St. Anton", "VILLAGE", True)
        assert (place.osm_id, place.alt_names) == (candidate.osm_id, ["Sankt Anton"])
        assert result["results"][0]["short_id"] == place.short_id
        # Its own place, never merged into the matched resort.
        assert not place.pinned_resorts.exists()
        candidate.refresh_from_db()
        assert (candidate.status, candidate.location) == ("APPROVED", place)
        entry = LogEntry.objects.get()
        assert entry.action_flag == ADDITION
        assert "via the map editor in CH-4115" in entry.get_change_message()
        assert "Source: map editor" in entry.get_change_message()
        assert list(Location.objects.places()) == [place]
        assert not Location.objects.fetched().exists()
        assert not Weather.objects.exists()

    def test_the_chat_channel_keeps_its_wording(self, staff: Any, region: Any) -> None:
        """The default channel audits as the ops MCP server always did."""
        candidate = _candidate(region)
        review([_decide(candidate, "drop")], "Batch 1", True, staff)
        assert LogEntry.objects.get().get_change_message() == (
            "Dropped as a place candidate via the ops MCP server. Source: Batch 1"
        )

    def test_rename_lists_it_under_the_new_name(self, staff: Any, region: Any) -> None:
        """A rename is an approval under the operator's name."""
        candidate = _candidate(region, name="Bruson-Dessus")
        _commit(staff, _decide(candidate, "rename", "Bruson"))
        assert Location.objects.get().name == "Bruson"

    def test_drop_marks_it_dropped_and_audits(self, staff: Any, region: Any) -> None:
        """A drop lists nothing; the candidate's change is in its History."""
        candidate = _candidate(region)
        result = _commit(staff, _decide(candidate, "drop"))
        assert result["dropped"] == 1
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.DROPPED
        assert not Location.objects.exists()
        entry = LogEntry.objects.get()
        assert (entry.action_flag, entry.object_id) == (CHANGE, str(candidate.pk))
        assert "via the map editor" in entry.get_change_message()

    def test_a_decided_candidate_is_refused(self, staff: Any, region: Any) -> None:
        """An approval twice lists the place once."""
        candidate = _approved(staff, region)
        again = _commit(staff, _decide(candidate, "approve"))
        assert again["results"][0]["refused"].startswith("already approved")
        assert Location.objects.count() == 1

    def test_a_point_in_no_region_is_refused(self, staff: Any, region: Any) -> None:
        """The region check holds for an approval."""
        stray = _candidate(region, latitude=47.9, longitude=9.9)
        result = _commit(staff, _decide(stray, "approve"))
        assert "No avalanche region" in result["results"][0]["refused"]

    def test_the_planner_can_be_watched(self, staff: Any, region: Any) -> None:
        """The commit plans under a lock, inside its transaction."""
        candidate = _candidate(region)
        seen: list[tuple[bool, bool]] = []

        def spy(decisions: list[dict[str, Any]], *, lock: bool = False) -> Any:
            """Record the lock and the transaction, then plan."""
            seen.append((lock, connection.in_atomic_block))
            return place_review._plan_review(decisions, lock=lock)

        review([_decide(candidate, "drop")], "x", True, staff, plan=spy)
        assert seen == [(True, True)]

    def test_an_approval_with_no_checked_region_is_an_error(
        self, staff: Any, region: Any
    ) -> None:
        """A planner that hands back no region for an approval is refused."""
        candidate = _candidate(region)

        def regionless(decisions: list[dict[str, Any]], *, lock: bool = False) -> Any:
            """Plan the approval with no region."""
            return [(decisions[0], candidate, None, "")]

        with pytest.raises(PlaceReviewError, match="no checked region"):
            review([_decide(candidate, "approve")], "x", True, staff, plan=regionless)


class TestQueue:
    """queue and queue_counts: what the map shows and counts."""

    def test_the_queue_holds_pending_candidates_under_90(self, region: Any) -> None:
        """Matched (90+) and decided candidates are left out."""
        pending = _candidate(region, match_score=89)
        _candidate(region, match_score=95)
        _candidate(region, status=PlaceCandidate.STATUS.MATCHED, match_score=92)
        _candidate(region, status=PlaceCandidate.STATUS.DROPPED)
        _candidate(region, status=PlaceCandidate.STATUS.APPROVED)
        assert list(queue()) == [pending]

    def test_the_queue_leaves_the_region_polygons_unloaded(self, region: Any) -> None:
        """No boundary is read, and a row still needs no query of its own.

        Loading three polygons per candidate ran production out of memory.
        """
        resort = ResortFactory.create(name="Verbier", slug="verbier")
        _candidate(region, match_score=40, matched_resort=resort)
        (loaded,) = queue()
        chain = loaded.micro_region
        assert "boundary" in chain.get_deferred_fields()
        assert "boundary" in chain.subregion.get_deferred_fields()
        assert "boundary" in chain.subregion.major.get_deferred_fields()
        with CaptureQueriesContext(connection) as captured:
            row = candidate_row(loaded)
            assert loaded.matched_resort is not None
            loaded.matched_resort.pin_coordinates  # noqa: B018 - reads the joined pin
        assert len(captured) == 0
        assert row["region_id"] == "CH-4115"

    def test_the_counts_leave_out_the_matched(self, region: Any) -> None:
        """Approved and dropped count only under 90, as the queue does."""
        _candidate(region)
        _candidate(region)
        _candidate(region, status=PlaceCandidate.STATUS.MATCHED, match_score=92)
        _candidate(region, status=PlaceCandidate.STATUS.APPROVED)
        _candidate(region, status=PlaceCandidate.STATUS.APPROVED, match_score=95)
        _candidate(region, status=PlaceCandidate.STATUS.DROPPED)
        _candidate(region, status=PlaceCandidate.STATUS.DROPPED, match_score=91)
        assert queue_counts() == {"to_review": 2, "approved": 1, "dropped": 1}

    def test_a_row_names_its_band_and_resort(self, region: Any) -> None:
        """The row the sheet reads: its band, lift and matched resort."""
        resort = ResortFactory.create(name="Verbier", slug="verbier")
        row = candidate_row(_candidate(region, match_score=40, matched_resort=resort))
        assert (row["band"], row["band_label"]) == ("POSSIBLE", "Possibly Verbier")
        assert row["matched_resort"] == {"name": "Verbier", "slug": "verbier"}
        assert row["nearest_lift"] == "Télécabine, 300 m"
        assert candidate_row(_candidate(region, nearest_lift_m=None))[
            "nearest_lift"
        ] == ("No lift mapped within 10 km")


class TestUndo:
    """undo: a decided candidate goes back in the queue."""

    def test_undoing_an_approval_unlists_the_place(
        self, staff: Any, region: Any
    ) -> None:
        """The place leaves the list, its row kept; the candidate is pending."""
        candidate = _approved(staff, region)
        place = candidate.location
        assert place is not None
        undone = undo(candidate, staff, "map editor")
        assert undone.status == PlaceCandidate.STATUS.PENDING
        candidate.refresh_from_db()
        assert (candidate.status, candidate.location) == ("PENDING", None)
        place.refresh_from_db()
        assert place.listed is False
        assert not Location.objects.places().exists()
        assert list(queue()) == [candidate]
        message = LogEntry.objects.order_by("-pk").first()
        assert message is not None
        assert "Undid the approval" in message.get_change_message()
        assert "via the map editor" in message.get_change_message()

    def test_an_undone_approval_can_be_approved_again(
        self, staff: Any, region: Any
    ) -> None:
        """The unlisted row lets go of the OSM id, so a second approval lists."""
        candidate = _approved(staff, region)
        undo(candidate, staff, "map editor")
        result = _commit(staff, _decide(candidate, "approve"))
        assert result["approved"] == 1
        assert Location.objects.places().get().osm_id == candidate.osm_id

    def test_undoing_an_approval_is_atomic(self, staff: Any, region: Any) -> None:
        """A failure after unlisting leaves the place listed and approved."""
        candidate = _approved(staff, region)
        with (
            mock.patch.object(
                place_review, "_log_candidate", side_effect=RuntimeError("boom")
            ),
            pytest.raises(RuntimeError),
        ):
            undo(candidate, staff, "map editor")
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.APPROVED
        assert Location.objects.places().get() == candidate.location

    def test_undoing_a_drop_makes_it_pending(self, staff: Any, region: Any) -> None:
        """A dropped candidate goes back in the queue."""
        candidate = _candidate(region)
        _commit(staff, _decide(candidate, "drop"))
        undo(candidate, staff, "map editor")
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.PENDING
        assert "Undid the drop" in str(
            LogEntry.objects.order_by("-pk").values_list("change_message", flat=True)[0]
        )

    def test_undoing_a_curated_place_changes_nothing(
        self, staff: Any, region: Any
    ) -> None:
        """A place a resort now pins is the resort's; the undo is refused."""
        candidate = _approved(staff, region)
        place = candidate.location
        ResortFactory.create(name="Bruson", slug="bruson", location=place)
        entries = LogEntry.objects.count()
        with pytest.raises(PlaceIsCurated):
            undo(candidate, staff, "map editor")
        candidate.refresh_from_db()
        assert (candidate.status, candidate.location) == ("APPROVED", place)
        assert place is not None
        place.refresh_from_db()
        assert (place.listed, place.osm_id) == (True, candidate.osm_id)
        assert LogEntry.objects.count() == entries

    def test_undoing_a_pending_candidate_is_refused(
        self, staff: Any, region: Any
    ) -> None:
        """Nothing was decided, so there is nothing to undo."""
        candidate = _candidate(region)
        with pytest.raises(PlaceReviewError, match="nothing to undo"):
            undo(candidate, staff, "map editor")
        assert not LogEntry.objects.exists()

    def test_an_approval_whose_place_is_gone_goes_back_too(
        self, staff: Any, region: Any
    ) -> None:
        """An approved candidate with no place left is simply pending again."""
        candidate = _candidate(region, status=PlaceCandidate.STATUS.APPROVED)
        undo(candidate, staff, "map editor")
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.PENDING
