"""
tests/trips/test_slope.py — the ground under a trip's snapshot (SNOW-962).

Covers the trip half of the terrain record:

  - ``_snapshot_fields`` / ``create_trip``: the source route's record is
    copied at creation, a null is copied as a null, and the copy is never
    re-read from the route afterwards;
  - ``enqueue_trip_slope_sampling``: a no-op when the snapshot already
    carries a record, and a real enqueue when it does not — the race a
    trip made from a just-uploaded route sees;
  - ``_worker_sample_trip_slopes``: the write, the one-column save, and a
    trip deleted between the enqueue and the run being an expected race;
  - ``_walk_and_store`` (SNOW-1562): a walk of a line the tour no longer
    holds — edited, or the row gone — is dropped, and one of the line as
    it stands is stored;
  - ``_trip_map_payload``: the two keys the page draws from, each omitted
    entirely rather than nulled for a trip nothing has sampled.

``sample_slope`` is patched rather than the transport, exactly as
``tests/routes/test_slope_segments.py`` does — the walk itself is
established there and this module is about what a trip does with it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.trips.models import Trip
from apps.trips.services.shares import mint_trip_share
from apps.trips.services.slope import (
    _walk_and_store,
    _worker_sample_trip_slopes,
    backfill_trip_slopes_task,
    enqueue_trip_slope_sampling,
    inherited_record,
)
from apps.trips.views import _picker_payload, _trip_map_payload
from tests.factories import RouteFactory, TripFactory, UserFactory
from track.render import build_track_render
from track.terrain import TerrainSlope
from track.terrain_grid import TerrainGrid, grid_from_payload

_GRID_FIXTURE = (
    Path(__file__).parent.parent / "track" / "fixtures" / "terrain" / "grid.json"
)

# A short meridian track: two coordinates about 1.1 km apart, which is
# enough to hold several 25 m strides.
MERIDIAN_TRACK = [[7.0, 46.0, 1000.0], [7.0, 46.01, 1200.0]]


def _grid() -> TerrainGrid:
    """Return the committed grid definition, as the sampler loads it."""
    return grid_from_payload(json.loads(_GRID_FIXTURE.read_text(encoding="utf-8")))


def _known(angle_deg: float) -> TerrainSlope:
    """Return a sampler answer carrying an angle and an aspect."""
    return TerrainSlope(
        angle_deg=angle_deg,
        aspect_deg=180.0,
        window_m=10.0,
        unknown=None,
        source=None,
    )


def _record(angle_deg: float = 34.2) -> dict[str, Any]:
    """Return a stored record of one segment at ``angle_deg``."""
    return {
        "window_m": 10.0,
        "stride_m": 25.0,
        "grid": "snowdesk-terrain-5m-3035",
        "points": [[7.0, 46.0], [7.0, 46.01]],
        "segments": [{"angle_deg": angle_deg, "aspect_deg": 180.0}],
        "summary": {
            "sampled_m": 1112.0,
            "surveyed_m": 1112.0,
            "steep_m": 1112.0,
            "bands": {"slope-30": 1112.0},
            "steepest_deg": angle_deg,
        },
    }


@pytest.mark.django_db
class TestTheSnapshotCarriesTheRecord:
    """What ``create_trip`` copies, and what it leaves null."""

    def test_a_sampled_route_hands_its_record_to_the_trip(self) -> None:
        """The terrain is snapshotted beside the geometry it describes."""
        import datetime

        from apps.trips.services.trips import create_trip

        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=_record(41.0)
        )

        trip = create_trip(
            user=organiser,
            route_uuid=route.uuid,
            date=datetime.date(2026, 3, 1),
            start_time=datetime.time(8, 0),
            name="Dawn start",
            description="",
            latitude=None,
            longitude=None,
        )

        assert trip.slope_samples is not None
        assert trip.slope_samples["segments"][0]["angle_deg"] == 41.0

    def test_a_later_change_to_the_route_does_not_reach_the_trip(self) -> None:
        """The snapshot rule, applied to the terrain as to the geometry."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record(41.0))
        route = trip.route
        assert route is not None

        route.slope_samples = _record(12.0)
        route.save(update_fields=["slope_samples"])
        trip.refresh_from_db()

        assert trip.slope_samples is not None
        assert trip.slope_samples["segments"][0]["angle_deg"] == 41.0


@pytest.mark.django_db
class TestInheritedRecord:
    """A timed route's record still answers its time-free snapshot (SNOW-751)."""

    def test_a_timed_route_hands_its_record_to_its_snapshot(self) -> None:
        """The geometry match ignores ``t``."""
        record = {**_record(), "heights": [1000.0, 1200.0]}
        trip = TripFactory.create(points=MERIDIAN_TRACK)
        route = trip.route
        assert route is not None
        route.points = [
            [*point, index * 60] for index, point in enumerate(MERIDIAN_TRACK)
        ]
        route.slope_samples = record
        route.save(update_fields=["points", "slope_samples"])

        assert inherited_record(trip) == record

    def test_a_moved_track_still_has_to_be_walked(self) -> None:
        """A different line is still refused."""
        trip = TripFactory.create(points=MERIDIAN_TRACK)
        route = trip.route
        assert route is not None
        route.points = [[7.1, 46.0, 1000.0, 0], [7.1, 46.01, 1200.0, 60]]
        route.slope_samples = {**_record(), "heights": [1000.0, 1200.0]}
        route.save(update_fields=["points", "slope_samples"])

        assert inherited_record(trip) is None


@pytest.mark.django_db
class TestEnqueueTripSlopeSampling:
    """Whose walk a trip pays for, and when."""

    def test_a_trip_that_already_has_a_record_is_not_sampled(self) -> None:
        """The common case, and the whole saving the column buys."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record())

        with patch("apps.trips.services.slope._worker_sample_trip_slopes") as worker:
            enqueue_trip_slope_sampling(trip)

        worker.enqueue.assert_not_called()

    def test_a_trip_with_no_record_is_sampled(self) -> None:
        """The race: a trip made before its route's own sampler landed."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        with patch("apps.trips.services.slope._worker_sample_trip_slopes") as worker:
            enqueue_trip_slope_sampling(trip)

        worker.enqueue.assert_called_once_with(trip.pk)

    def test_a_failed_enqueue_is_logged_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """SNOW-1228: the trip is committed; the reconcile job samples it."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        with patch("apps.trips.services.slope._worker_sample_trip_slopes") as worker:
            worker.enqueue.side_effect = RuntimeError("queue unavailable")
            enqueue_trip_slope_sampling(trip)

        assert "trip slope sampling enqueue failed" in caplog.text
        trip.refresh_from_db()
        assert trip.slope_samples is None

    def test_create_trip_enqueues_outside_the_transaction(self) -> None:
        """Under ImmediateBackend the worker runs INLINE, so placement is
        the difference between a queued walk and one holding the cap's row
        lock through a tile-origin round trip per terrain tile.
        """
        import datetime

        from apps.trips.services.trips import create_trip

        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=None
        )
        depths: list[int] = []

        def _record_depth(trip: Trip) -> None:
            depths.append(len(connection.savepoint_ids))

        with patch(
            "apps.trips.services.trips.enqueue_trip_slope_sampling",
            side_effect=_record_depth,
        ):
            create_trip(
                user=organiser,
                route_uuid=route.uuid,
                date=datetime.date(2026, 3, 1),
                start_time=datetime.time(8, 0),
                name="Dawn start",
                description="",
                latitude=None,
                longitude=None,
            )

        assert depths == [0]


@pytest.mark.django_db
class TestWorkerSampleTripSlopes:
    """The write."""

    def test_it_stores_a_record_on_the_trip(self) -> None:
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        with (
            patch(
                "apps.routes.services.slope_segments.load_grid", return_value=_grid()
            ),
            patch(
                "track.slope_samples.sample_slope",
                return_value=_known(34.25),
            ),
        ):
            _worker_sample_trip_slopes.func(trip.pk)

        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert (
            len(trip.slope_samples["points"]) == len(trip.slope_samples["segments"]) + 1
        )
        assert trip.slope_samples["summary"]["steepest_deg"] == 34.2

    def test_a_walk_that_learned_nothing_leaves_the_field_null(self) -> None:
        """Null is "never sampled", and the backfill selects on it."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        with patch("apps.routes.services.slope_segments.load_grid", return_value=None):
            _worker_sample_trip_slopes.func(trip.pk)

        trip.refresh_from_db()
        assert trip.slope_samples is None

    def test_a_deleted_trip_is_an_expected_race(self) -> None:
        """Deleted between the enqueue and the run — not a failure."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)
        pk = trip.pk
        trip.delete()

        # No exception is the assertion.
        _worker_sample_trip_slopes.func(pk)

    def test_a_walk_of_a_tour_since_edited_is_dropped(self) -> None:
        """SNOW-1562: an edit during the walk wins; the walk is not stored."""
        tour = TripFactory.create(tour=True, points=MERIDIAN_TRACK, slope_samples=None)
        render = tour.track_render
        edited = [[7.0, 46.005, 1100.0], [7.0, 46.01, 1200.0]]
        Trip.objects.filter(pk=tour.pk).update(points=edited)
        with (
            patch(
                "apps.routes.services.slope_segments.load_grid", return_value=_grid()
            ),
            patch("track.slope_samples.sample_slope", return_value=_known(34.0)),
        ):
            # ``tour`` still holds the line as it was when the walk began.
            outcome = _walk_and_store(tour)

        tour.refresh_from_db()
        assert outcome == "stale"
        assert tour.points == edited
        assert tour.slope_samples is None
        assert tour.track_render == render

    def test_a_walk_of_the_tour_as_it_stands_is_stored(self) -> None:
        """SNOW-1562: the line unchanged under the lock, the walk lands."""
        tour = TripFactory.create(tour=True, points=MERIDIAN_TRACK, slope_samples=None)
        with (
            patch(
                "apps.routes.services.slope_segments.load_grid", return_value=_grid()
            ),
            patch("track.slope_samples.sample_slope", return_value=_known(34.0)),
        ):
            outcome = _walk_and_store(tour)

        tour.refresh_from_db()
        assert outcome == "sampled"
        assert tour.slope_samples is not None

    def test_a_walk_of_a_trip_since_deleted_is_dropped(self) -> None:
        """No row to compare with is a stale walk, not an error."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)
        Trip.objects.filter(pk=trip.pk).delete()
        with (
            patch(
                "apps.routes.services.slope_segments.load_grid", return_value=_grid()
            ),
            patch("track.slope_samples.sample_slope", return_value=_known(34.0)),
        ):
            assert _walk_and_store(trip) == "stale"


@pytest.mark.django_db
class TestTripMapPayload:
    """What the page is handed to draw."""

    def test_a_sampled_trip_carries_both_keys(self) -> None:
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record(41.0))

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert properties["slope"]["angles"] == [41.0]
        assert properties["terrain"]["steepest_deg"] == 41.0

    def test_a_sampled_trip_carries_its_no_fall_passages(self) -> None:
        """SNOW-964 reaches the trip page, on the same record (SNOW-962).

        A trip is what the GROUP sees — the people who did not plan the
        route — so the mark that says "you are on it" belongs here at
        least as much as on the owner's own map. ``_record``'s one
        segment runs due north over south-facing ground, which is a
        climb of the fall line.
        """
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record(52.0))

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert properties["slope"]["passages"] == [
            {
                "from": 0,
                "to": 0,
                "m": pytest.approx(1112.0, abs=2.0),
                "fall_line": "climbing",
            }
        ]

    def test_a_gentle_trip_carries_an_empty_passage_list(self) -> None:
        """Nothing qualified, said out loud — never a missing key."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record(34.2))

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert properties["slope"]["passages"] == []

    def test_an_unsampled_trip_carries_neither(self) -> None:
        """Omitted, not nulled — the layers read the key's PRESENCE."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert "slope" not in properties
        assert "terrain" not in properties

    def test_a_trip_carries_its_legs_for_the_shared_drawing(self) -> None:
        """SNOW-1212: the trip map draws the route's legs, as the map does.

        The legs index the geometry sent beside them, so each one slices a
        real stretch of the track the page draws.
        """
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=_record(41.0))

        route = _trip_map_payload(trip)["route"]
        legs = route["properties"]["legs"]

        assert [leg["climbing"] for leg in legs] == [True]
        assert legs[0]["point_from"] == 0
        assert legs[-1]["point_to"] == len(route["geometry"]["coordinates"]) - 1

    def test_an_unsampled_trip_still_has_legs(self) -> None:
        """A leg is a fact about the geometry, not about the sampler."""
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert [leg["climbing"] for leg in properties["legs"]] == [True]

    def test_a_track_with_no_heights_has_no_legs_key(self) -> None:
        """Omitted, so the drawing draws the route flat."""
        trip = TripFactory.create(
            points=[[7.0, 46.0, None], [7.0, 46.01, None]], slope_samples=None
        )

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert "legs" not in properties

    def test_a_malformed_record_draws_nothing_rather_than_the_wrong_ground(
        self,
    ) -> None:
        malformed = _record()
        malformed["points"] = [[7.0, 46.0]]
        del malformed["summary"]
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=malformed)

        properties = _trip_map_payload(trip)["route"]["properties"]

        assert "slope" not in properties
        assert "terrain" not in properties


@pytest.mark.django_db
class TestTheTerrainHelpLink:
    """The way from a mark on this page to what the mark means (SNOW-968).

    The trip page draws two readings of the terrain — the slope colours
    on the line and the profile, and the no-fall split line — and unlike
    the map it has no legend to explain either. This is also the page the
    GROUP reads rather than the planner, so it is the one least able to
    assume the reader has met the marks before. One link to the help
    topic that holds both, and that carries the caveat the passage mark
    cannot: it is not a full list.
    """

    def _sampled(self) -> Trip:
        """Return a trip whose snapshot carries a record.

        Dated tomorrow so the share link is live: ``share_expiry_for``
        measures from the END of the trip's own day, so a factory default
        in the past would mint a token that ``TripQuerySet.shared()``
        answers 404 for.
        """
        import datetime

        return TripFactory.create(
            date=timezone.localdate() + datetime.timedelta(days=1),
            points=MERIDIAN_TRACK,
            slope_samples=_record(),
        )

    def test_the_object_page_carries_it(self, client: Client) -> None:
        """The organiser's own view of the trip."""
        trip = self._sampled()
        client.force_login(trip.created_by)

        body = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-terrain-help"' in body

    def test_the_share_page_carries_it(self, client: Client) -> None:
        """AND the surface a stranger opens, which is the whole point.

        A share link is what reaches the people who did not plan the
        tour; explaining the marks only to the organiser would explain
        them to the one reader who already knows.
        """
        trip = self._sampled()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        body = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        assert 'data-testid="trip-terrain-help"' in body

    def test_it_points_at_the_slope_topic_and_not_the_top_of_the_page(
        self, client: Client
    ) -> None:
        """The fragment is asserted, so a renamed anchor fails HERE.

        Without it, renaming ``#help-topic-slope`` would land every
        reader at the top of a long help page with no sign of which
        panel they were sent to, and nothing in the build would notice.
        """
        trip = self._sampled()
        client.force_login(trip.created_by)

        body = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "#help-topic-slope" in body

    def test_an_unsampled_trip_carries_no_link(self, client: Client) -> None:
        """A line with no marks on it must not offer to explain them.

        The gate mirrors ``isSlopeColoured`` in ``static/js/trip_map.js``
        and costs nothing — ``_trip_map_payload`` already omits ``slope``
        for a trip nothing has sampled. The separator is inside the same
        branch, so the row is not left with a dangling middot either.
        """
        trip = TripFactory.create(points=MERIDIAN_TRACK, slope_samples=None)
        client.force_login(trip.created_by)

        body = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-terrain-help"' not in body
        assert 'data-testid="trip-view-on-map"' in body
        # And the row reads as ONE link, not one and a trailing middot.
        # Asserting only the link's absence would pass a separator left
        # outside the branch, which is the whole mistake being guarded
        # against and is invisible to every other test here.
        strip = body.split('data-testid="trip-view-on-map"')[1]
        assert "·" not in strip.split("</div>")[0]


class TestPickerPayload:
    """SNOW-1212: the meeting picker draws the route as the trip page will."""

    def test_carries_the_slope_and_legs_the_drawing_reads(self) -> None:
        render = build_track_render(
            cast("list[list[float | None]]", MERIDIAN_TRACK),
            _record(41.0),
            ascent_m=None,
            descent_m=None,
        )
        payload = _picker_payload(
            MERIDIAN_TRACK, [7.0, 46.0, 7.0, 46.01], 46.0, 7.0, render
        )

        properties = payload["route"]["properties"]

        assert properties["slope"]["angles"] == [41.0]
        assert [leg["climbing"] for leg in properties["legs"]] == [True]

    def test_an_unsampled_route_carries_legs_alone(self) -> None:
        render = build_track_render(
            cast("list[list[float | None]]", MERIDIAN_TRACK),
            None,
            ascent_m=None,
            descent_m=None,
        )
        payload = _picker_payload(
            MERIDIAN_TRACK, [7.0, 46.0, 7.0, 46.01], 46.0, 7.0, render
        )

        properties = payload["route"]["properties"]

        assert "slope" not in properties
        assert "legs" in properties

    def test_an_empty_track_draws_nothing(self) -> None:
        """A route gone between the form and the submit costs the map only."""
        payload = _picker_payload([], [], 46.0, 7.0)

        assert payload["route"]["properties"] == {}


def _summarised(
    sampled_m: float, surveyed_m: float, angle_deg: float = 34.2
) -> dict[str, Any]:
    """Return a current record with the given summary lengths (SNOW-1459).

    Args:
        sampled_m: The walk's own length.
        surveyed_m: Of it, the part the grid answered.
        angle_deg: The one segment's angle, to tell records apart.

    Returns:
        A record carrying ``heights``, partly unsurveyed when short.

    """
    record = _record(angle_deg)
    record["heights"] = [1000.0, 1200.0]
    record["summary"] = {"sampled_m": sampled_m, "surveyed_m": surveyed_m}
    return record


_TRIP_BUILDER = "apps.trips.services.slope.build_slope_samples"
_TRIP_SLOT = "apps.trips.services.slope.wait_for_slot"


@pytest.mark.django_db
class TestBackfillTaskUnsurveyed:
    """SNOW-1459: ``backfill_trip_slopes_task``'s ``unsurveyed`` flag."""

    def _trip(self, route_record: dict[str, Any] | None) -> Trip:
        """A partly unsurveyed trip, from a route on the same track."""
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=route_record
        )
        return TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=_summarised(1112.0, 300.0, angle_deg=10.0),
        )

    def test_with_it_a_partly_unsurveyed_row_is_walked(self) -> None:
        """A current but short record gets the walk, where the route has none."""
        trip = self._trip(None)

        with (
            patch(_TRIP_BUILDER, return_value=_summarised(1112.0, 1112.0)) as builder,
            patch(_TRIP_SLOT),
        ):
            assert backfill_trip_slopes_task.call(trip.pk, 0.0, True) == "sampled"

        builder.assert_called_once()
        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert trip.slope_samples["summary"]["surveyed_m"] == 1112.0

    def test_the_walk_never_asks_for_the_40_m_figure(self) -> None:
        """SNOW-1728: nothing marks a trip by risk."""
        trip = self._trip(None)

        with (
            patch(_TRIP_BUILDER, return_value=_summarised(1112.0, 1112.0)) as builder,
            patch(_TRIP_SLOT),
        ):
            backfill_trip_slopes_task.call(trip.pk, 0.0, True)

        assert "steepest" not in builder.call_args.kwargs

    def test_without_it_a_partly_unsurveyed_row_is_skipped(self) -> None:
        """The plain backfill reads a current record as current."""
        trip = self._trip(None)

        with patch(_TRIP_BUILDER) as builder:
            assert backfill_trip_slopes_task.call(trip.pk) is None

        builder.assert_not_called()

    @pytest.mark.parametrize("unsurveyed", [False, True])
    def test_a_fully_surveyed_row_is_a_no_op_either_way(self, unsurveyed: bool) -> None:
        """So a duplicate enqueue after the fill-in stays a no-op."""
        trip = self._trip(None)
        Trip.objects.filter(pk=trip.pk).update(
            slope_samples=_summarised(1112.0, 1112.0)
        )

        with patch(_TRIP_BUILDER) as builder:
            assert backfill_trip_slopes_task.call(trip.pk, 0.0, unsurveyed) is None

        builder.assert_not_called()

    def test_it_walks_rather_than_copy_a_partly_unsurveyed_route(self) -> None:
        """Copying the route's short record would leave the trip as short."""
        trip = self._trip(_summarised(1112.0, 300.0, angle_deg=51.0))

        with (
            patch(_TRIP_BUILDER, return_value=_summarised(1112.0, 1112.0)) as builder,
            patch(_TRIP_SLOT),
        ):
            assert backfill_trip_slopes_task.call(trip.pk, 0.0, True) == "sampled"

        builder.assert_called_once()

    def test_it_copies_a_fully_surveyed_route(self) -> None:
        """The route walked first answers the trip at no cost."""
        trip = self._trip(_summarised(1112.0, 1112.0, angle_deg=51.0))

        with patch(_TRIP_BUILDER, side_effect=AssertionError("no walk")):
            assert backfill_trip_slopes_task.call(trip.pk, 0.0, True) == "copied"

        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert trip.slope_samples["segments"][0]["angle_deg"] == 51.0
