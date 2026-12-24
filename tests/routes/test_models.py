"""
tests/routes/test_models.py — Tests for apps.routes.models.

Covers:
  Route to_string / __str__ format (named, unnamed-with-filename, and
    neither).
  Route.distance_km — the metres-to-kilometres display helper.
  RouteQuerySet.for_user — isolates routes by owner.
  Meta.ordering — newest-first (inherited from BaseModel).
  Route.Source — four sources, the newest SNOW-1743's part of a recording.
  ascent_m is nullable — a route from a file with no <ele> stores null,
    not zero.
  user FK is CASCADE — deleting the owner removes their routes.
  skied_on_trip (SNOW-1568) — the reverse ``saved_route``, and SET_NULL so
    deleting either side leaves the other.

  RouteShare (SNOW-764) to_string / __str__, including the deleted-route
    form; Meta.ordering; RouteShareQuerySet.active() against the two ways
    a link dies (expiry, and the owner deleting the route), a null expiry
    and a stopped line (SNOW-1733); is_live
    agreeing with active() row for row; the FK rules — SET_NULL on the
    route, CASCADE on the sharer.
"""

from __future__ import annotations

import datetime
import math
from datetime import UTC, timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.routes.models import RestZone, Route, RouteShare, SkiSegment, SkiTour
from tests.factories import (
    DRIFTING_TRACK,
    RestZoneFactory,
    RouteFactory,
    RouteShareFactory,
    SkiSegmentFactory,
    SkiTourFactory,
    UserFactory,
    drifting_track_record,
)
from tests.routes.terrain import terrain_of
from track.geo import EARTH_RADIUS_M


class TestRouteToString:
    """to_string, __str__ and distance_km coverage."""

    def test_to_string_uses_name_when_set(self) -> None:
        """to_string includes the route name when it has one."""
        route = RouteFactory.build(name="Col de Balme", distance_m=8200.0)
        assert "Col de Balme" in route.to_string()

    def test_to_string_falls_back_to_source_filename(self) -> None:
        """A nameless route is identified by the file it came from."""
        route = RouteFactory.build(name="", source_filename="morning-lap.gpx")
        assert "morning-lap.gpx" in route.to_string()

    def test_to_string_falls_back_again_when_nothing_names_it(self) -> None:
        """With neither a name nor a filename, to_string still reads sensibly."""
        route = RouteFactory.build(name="", source_filename="")
        assert "Untitled route" in route.to_string()

    def test_to_string_includes_distance_in_kilometres(self) -> None:
        """Distance is rendered in km, not the stored metres."""
        route = RouteFactory.build(name="Traverse", distance_m=8200.0)
        assert "8.2 km" in route.to_string()

    def test_distance_km_converts_from_metres(self) -> None:
        """distance_km is distance_m / 1000."""
        route = RouteFactory.build(distance_m=8200.0)
        assert route.distance_km == pytest.approx(8.2)

    def test_str_delegates_to_to_string(self) -> None:
        """__str__ returns the same value as to_string()."""
        route = RouteFactory.build()
        assert str(route) == route.to_string()


@pytest.mark.django_db
class TestRouteQuerySetForUser:
    """RouteQuerySet.for_user — isolates rows by owner."""

    def test_for_user_returns_only_that_users_routes(self) -> None:
        """for_user excludes rows belonging to a different user."""
        user_a = UserFactory.create()
        user_b = UserFactory.create()
        mine = RouteFactory.create(user=user_a)
        RouteFactory.create(user=user_b)

        assert list(Route.objects.for_user(user_a)) == [mine]

    def test_for_user_returns_empty_for_user_with_no_routes(self) -> None:
        """for_user returns an empty queryset when the user has no rows."""
        user = UserFactory.create()
        assert list(Route.objects.for_user(user)) == []


@pytest.mark.django_db
class TestRouteOrdering:
    """Meta.ordering — newest-first (inherited from BaseModel)."""

    def test_ordering_is_newest_first(self) -> None:
        """Queryset is ordered -created_at (newest first)."""
        user = UserFactory.create()
        early = RouteFactory.create(user=user)
        early.created_at = timezone.now() - datetime.timedelta(hours=1)
        early.save(update_fields=["created_at"])
        late = RouteFactory.create(user=user)

        assert list(Route.objects.for_user(user)) == [late, early]


@pytest.mark.django_db
class TestRouteOriginal:
    """SNOW-1536: ``original`` is null until the owner's first edit."""

    def test_a_new_route_has_no_original(self) -> None:
        """Never edited: null, which is the map's ``edited`` false."""
        route = RouteFactory.create()
        route.refresh_from_db()
        assert route.original is None

    def test_the_edited_trait_stores_the_pre_edit_route(self) -> None:
        """The original holds more than the route, and where it is in it."""
        route = RouteFactory.create(edited=True)
        route.refresh_from_db()
        assert route.original is not None
        assert route.original["points"][1:] == route.points
        assert route.original["kept"][0][0] > 0


@pytest.mark.django_db
class TestRouteAscentNullability:
    """ascent_m distinguishes "no elevation data" from "flat"."""

    def test_ascent_can_be_null(self) -> None:
        """A route imported from a file with no <ele> stores null ascent."""
        route = RouteFactory.create(ascent_m=None)
        route.refresh_from_db()
        assert route.ascent_m is None

    def test_null_ascent_is_distinct_from_zero(self) -> None:
        """Null and 0.0 are stored as different values, not collapsed."""
        unknown = RouteFactory.create(ascent_m=None)
        flat = RouteFactory.create(ascent_m=0.0)

        unknown.refresh_from_db()
        flat.refresh_from_db()

        assert unknown.ascent_m is None
        assert flat.ascent_m == 0.0


@pytest.mark.django_db
class TestRouteProvenance:
    """``gpx_element`` and ``gpx_creator`` (SNOW-1537)."""

    def test_the_columns_default_to_blank(self) -> None:
        """A row written without them — a drawn route, an old upload — is blank."""
        route = RouteFactory.create(source=Route.Source.DRAWN)
        route.refresh_from_db()
        assert route.gpx_element == ""
        assert route.gpx_creator == ""
        assert Route._meta.get_field("gpx_element").default == ""
        assert Route._meta.get_field("gpx_creator").default == ""

    def test_the_factory_gives_an_upload_a_recorded_track(self) -> None:
        """A GPX row reads as a Suunto <trk>; an SAC row stays blank."""
        assert RouteFactory.create().gpx_element == Route.GpxElement.TRK
        assert RouteFactory.create().gpx_creator == "Suunto"
        sac = RouteFactory.create(source=Route.Source.SKI_TOUR)
        assert (sac.gpx_element, sac.gpx_creator) == ("", "")

    def test_the_source_choices(self) -> None:
        """SNOW-1743: a part of a recording is a fourth source, in 8 characters."""
        assert Route.Source.values == ["GPX", "DRAWN", "SKI_TOUR", "REC_PART"]
        assert Route.Source.RECORDING_PART.label == "Part of a recording"
        width = Route._meta.get_field("source").max_length
        assert width is not None
        assert all(len(value) <= width for value in Route.Source.values)

    def test_the_element_choices_are_trk_and_rte(self) -> None:
        """The two GPX elements a route can come from."""
        assert Route.GpxElement.values == ["TRK", "RTE"]


@pytest.mark.django_db
class TestRouteTiming:
    """``timing`` is null unless a timed upload wrote one (SNOW-751)."""

    def test_timing_defaults_to_null(self) -> None:
        """A route nothing timed holds no record."""
        route = RouteFactory.create()
        route.refresh_from_db()
        assert route.timing is None

    def test_a_timed_route_keeps_its_record_and_offsets(self) -> None:
        """The record and the fourth ordinate survive the write."""
        route = RouteFactory.create(timed=True)
        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["pauses"] == [[3000, 4200, 7.41, 46.11]]
        assert [point[3] for point in route.points] == [0, 3600, 7200]


@pytest.mark.django_db
class TestRouteDuration:
    """duration is the elapsed span, and null when the file was untimed."""

    def test_duration_is_the_span_between_the_two_ends(self) -> None:
        """Finish minus start — the figure the popup renders."""
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 41, 38, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 14, 41, 35, tzinfo=UTC),
        )
        assert route.duration == timedelta(hours=4, minutes=59, seconds=57)

    def test_duration_is_none_when_the_route_is_untimed(self) -> None:
        """A planned <rte> has no duration; it does not take no time."""
        route = RouteFactory.create(started_at=None, finished_at=None)
        assert route.duration is None

    def test_duration_is_none_when_only_one_end_is_known(self) -> None:
        """Half a fact is no duration.

        The parser will not produce this pairing (``_track_span`` returns
        both ends or none), but the columns are independently nullable and a
        row can be written by hand, so the property does not assume it.
        """
        started_only = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=None,
        )
        finished_only = RouteFactory.create(
            started_at=None,
            finished_at=datetime.datetime(2026, 3, 13, 11, 0, tzinfo=UTC),
        )

        assert started_only.duration is None
        assert finished_only.duration is None

    def test_the_span_includes_the_stops(self) -> None:
        """Elapsed, not moving: a pause counts; moving time is not stored."""
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 14, 16, 0, tzinfo=UTC),
        )
        assert route.duration == timedelta(days=1, hours=7)

    def test_duration_hm_rounds_to_whole_minutes_and_pads_them(self) -> None:
        """Whole minutes, padded: "4h05m" must not be misread as "4h5m".

        Rounding rather than truncating, so 59.6 minutes does not read as
        59 — the same rule static/js/route_rail_core.js's formatDuration follows, and
        the reason the two must match is that the popup and the panel row
        show the same figure for the same route.
        """
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 13, 5, 40, tzinfo=UTC),
        )
        assert route.duration_hm == {"hours": "4", "minutes": "06"}

    def test_duration_hm_breaks_a_half_minute_tie_upwards(self) -> None:
        """An exact half-minute rounds UP, as JavaScript's Math.round does.

        This is the one input class where the builtin ``round`` would not
        agree with static/js/route_rail_core.js's formatDuration: it is banker's
        rounding, so it breaks a .5 tie to the EVEN number and
        ``round(270.5)`` is 270 where ``Math.round(270.5)`` is 271. The
        popup and the panel row would then disagree by a minute about the
        same route.

        4h30m30s is 270.5 minutes and is not a contrived span — a GPX
        carries whole-second stamps, so an exact half-minute remainder
        turns up on ordinary recordings.
        """
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 13, 30, 30, tzinfo=UTC),
        )
        assert route.duration_hm == {"hours": "4", "minutes": "31"}

    def test_duration_hm_states_an_hours_figure_under_an_hour(self) -> None:
        """Under an hour the span still has an hours figure: "0h41m".

        A bare "41m" beside "337m ↑" reads as metres, so every span carries
        hours and padded minutes.
        """
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 9, 41, tzinfo=UTC),
        )
        assert route.duration_hm == {"hours": "0", "minutes": "41"}

    def test_duration_hm_is_none_when_the_route_is_untimed(self) -> None:
        """The caller omits the figure; it never renders a zero."""
        route = RouteFactory.create(started_at=None, finished_at=None)
        assert route.duration_hm is None

    def test_duration_hm_is_none_for_a_non_positive_span(self) -> None:
        """Two identical stamps are a recording artefact, not a tour.

        Matches formatDuration's own ``seconds <= 0`` guard, so a row the
        popup shows nothing for does not grow a "0m" in the panel.
        """
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
        )
        assert route.duration_hm is None

    def test_both_ends_survive_a_round_trip(self) -> None:
        """Stored tz-aware, read back tz-aware."""
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 11, 0, tzinfo=UTC),
        )
        route.refresh_from_db()
        assert route.started_at == datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC)
        assert route.finished_at is not None
        assert route.finished_at.tzinfo is not None


@pytest.mark.django_db
class TestRouteUserCascade:
    """The user FK is CASCADE — a deleted account takes its routes with it."""

    def test_deleting_user_deletes_their_routes(self) -> None:
        """Deleting the owner removes the route row."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user)

        user.delete()

        assert not Route.objects.filter(pk=route.pk).exists()


@pytest.mark.django_db
class TestRouteSkiedOnTrip:
    """SNOW-1568: the link from a saved route to the trip it was skied on."""

    def test_the_default_route_has_no_link(self) -> None:
        """An ordinary route was never saved from a trip."""
        assert RouteFactory.create().skied_on_trip is None

    def test_the_trip_reads_its_saved_route(self) -> None:
        """The reverse side is ``saved_route``."""
        route = RouteFactory.create(skied=True)
        trip = route.skied_on_trip
        assert trip is not None
        assert trip.saved_route == route
        assert trip.created_by == route.user

    def test_deleting_the_trip_leaves_the_route(self) -> None:
        """SET_NULL: the route keeps its own copy of the line."""
        route = RouteFactory.create(skied=True)
        assert route.skied_on_trip is not None
        route.skied_on_trip.delete()
        route.refresh_from_db()
        assert route.skied_on_trip is None

    def test_deleting_the_route_leaves_the_trip(self) -> None:
        """The trip keeps its recording when its saved route goes."""
        route = RouteFactory.create(skied=True)
        trip = route.skied_on_trip
        assert trip is not None
        route.delete()
        trip.refresh_from_db()
        assert trip.started_at is not None


# ---------------------------------------------------------------------------
# RouteShare (SNOW-764)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRouteLineIsLive:
    """Route.line_is_live — the line's own link (SNOW-1733)."""

    def test_a_token_is_live_until_stopped(self) -> None:
        """No token is not live; a token is; line_off_at turns it off."""
        unshared = RouteFactory.create()
        shared = RouteFactory.create(line_token="tok")
        stopped = RouteFactory.create(line_token="tok2", line_off_at=timezone.now())

        assert unshared.line_is_live is False
        assert shared.line_is_live is True
        assert stopped.line_is_live is False


@pytest.mark.django_db
class TestRouteShareToString:
    """to_string and __str__ coverage, including the routeless form."""

    def test_to_string_names_the_token_and_the_route(self) -> None:
        """A live share identifies itself by token and by what it hands out."""
        share = RouteShareFactory.create(
            token="abc123", route=RouteFactory.create(name="Col de Balme")
        )
        assert "abc123" in share.to_string()
        assert "Col de Balme" in share.to_string()

    def test_to_string_says_deleted_when_the_route_is_gone(self) -> None:
        """The row outlives its route, so to_string must not dereference a null."""
        route = RouteFactory.create()
        share = RouteShareFactory.create(token="gone123", route=route)
        route.delete()
        share.refresh_from_db()

        assert share.to_string() == "RouteShare(gone123, deleted)"

    def test_str_delegates_to_to_string(self) -> None:
        """__str__ is to_string, as on every model here."""
        share = RouteShareFactory.create()
        assert str(share) == share.to_string()


@pytest.mark.django_db
class TestRouteShareOrdering:
    """Meta.ordering is newest-first."""

    def test_shares_are_ordered_newest_first(self) -> None:
        """The default queryset order is -created_at."""
        first = RouteShareFactory.create()
        second = RouteShareFactory.create()

        assert list(RouteShare.objects.all()) == [second, first]


@pytest.mark.django_db
class TestRouteShareActive:
    """RouteShareQuerySet.active() — the one definition of "claimable"."""

    def test_a_live_share_is_active(self) -> None:
        """A route that exists and a window still open."""
        share = RouteShareFactory.create()
        assert list(RouteShare.objects.active()) == [share]

    def test_an_expired_share_is_not_active(self) -> None:
        """Past expires_at, the link stops working."""
        RouteShareFactory.create(
            expires_at=timezone.now() - datetime.timedelta(seconds=1)
        )
        assert not RouteShare.objects.active().exists()

    def test_a_share_expiring_exactly_now_is_not_active(self) -> None:
        """The bound is strict — ``expires_at`` is the first moment it is dead."""
        RouteShareFactory.create(expires_at=timezone.now())
        assert not RouteShare.objects.active().exists()

    def test_a_share_whose_route_was_deleted_is_not_active(self) -> None:
        """Deleting the route revokes the link immediately, not at expiry."""
        route = RouteFactory.create()
        share = RouteShareFactory.create(route=route)
        route.delete()

        assert not RouteShare.objects.active().exists()
        # The row itself survives — SET_NULL, not CASCADE.
        assert RouteShare.objects.filter(pk=share.pk).exists()

    def test_is_live_agrees_with_active_row_for_row(self) -> None:
        """The Python predicate and the SQL one answer the same question.

        They are written twice because Django cannot share a predicate
        between the two; this is what keeps them from drifting apart.
        """
        live = RouteShareFactory.create()
        expired = RouteShareFactory.create(
            expires_at=timezone.now() - datetime.timedelta(days=1)
        )
        revoked_route = RouteFactory.create()
        revoked = RouteShareFactory.create(route=revoked_route)
        revoked_route.delete()
        revoked.refresh_from_db()

        unexpiring = RouteShareFactory.create(expires_at=None)
        stopped = RouteShareFactory.create(
            route=RouteFactory.create(line_token="stopped", line_off_at=timezone.now())
        )

        active_ids = set(RouteShare.objects.active().values_list("pk", flat=True))
        for share in (live, expired, revoked, unexpiring, stopped):
            assert share.is_live == (share.pk in active_ids)

    def test_a_share_with_no_expiry_is_active(self) -> None:
        """SNOW-1733: a link live when the line link arrived never expires."""
        share = RouteShareFactory.create(expires_at=None)
        assert list(RouteShare.objects.active()) == [share]

    def test_a_share_of_a_stopped_line_is_not_active(self) -> None:
        """SNOW-1733: the route's Stop sharing turns its old links off too."""
        route = RouteFactory.create(line_token="tok", line_off_at=timezone.now())
        RouteShareFactory.create(route=route, expires_at=None)
        assert not RouteShare.objects.active().exists()

        route.line_off_at = None
        route.save()
        assert RouteShare.objects.active().exists()


@pytest.mark.django_db
class TestRouteShareForeignKeys:
    """SET_NULL on the route, CASCADE on the sharer."""

    def test_deleting_the_route_nulls_the_fk_and_keeps_the_row(self) -> None:
        """The audit of who a route was shared with outlives the route."""
        route = RouteFactory.create()
        share = RouteShareFactory.create(route=route)

        route.delete()
        share.refresh_from_db()

        assert share.route is None

    def test_deleting_the_sharer_deletes_their_shares(self) -> None:
        """A deleted account's grants have nobody to account to."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user)
        share = RouteShareFactory.create(route=route, created_by=user)

        user.delete()

        assert not RouteShare.objects.filter(pk=share.pk).exists()


@pytest.mark.django_db
class TestRouteShareDefaults:
    """The claim counters start at "never claimed"."""

    def test_a_new_share_has_no_claims(self) -> None:
        """claim_count starts at zero and last_claimed_at at null."""
        share = RouteShareFactory.create()
        assert share.claim_count == 0
        assert share.last_claimed_at is None


def _copied_lift_day() -> tuple[list[list[float]], dict[str, Any], dict[str, Any]]:
    """Return a copy's untimed line, its rides in metres and its terrain.

    A walk 500 m and 100 m up, a chair 1,000 m and 500 m up, a walk 300 m
    and 50 m up (SNOW-1736): the climb without the chair is 150 m.
    """
    metres_per_degree = EARTH_RADIUS_M * math.pi / 180
    points = [
        [7.0, 46.0 + north / metres_per_degree, ele]
        for north, ele in (
            (0.0, 1400.0),
            (500.0, 1500.0),
            (1500.0, 2000.0),
            (1800.0, 2050.0),
        )
    ]
    timing = {
        "lift_ranges": [
            {"from_m": 500.0, "to_m": 1500.0, "kind": "chair_lift", "duration_s": None}
        ]
    }
    return points, timing, terrain_of(points)


@pytest.mark.django_db
class TestRouteClimb:
    """``Route.climb`` — the figures every surface shows (SNOW-1043)."""

    def test_model_heights_replace_the_stored_figures(self) -> None:
        """With heights, the terrain model's totals."""
        route = RouteFactory.create(
            points=DRIFTING_TRACK,
            ascent_m=200.0,
            descent_m=0.0,
            slope_samples=drifting_track_record(),
        )

        assert route.climb == (40.0, 0.0)

    def test_without_heights_the_stored_figures_stand(self) -> None:
        """An unsampled route shows what the parser measured."""
        route = RouteFactory.create(
            ascent_m=850.0, descent_m=1100.0, slope_samples=None
        )

        assert route.climb == (850.0, 1100.0)

    def test_with_no_render_a_copys_rides_are_left_out(self) -> None:
        """SNOW-1736: the in-memory path reads a copy's metre ranges."""
        points, timing, record = _copied_lift_day()
        route = RouteFactory.create(
            points=points, timing=timing, ascent_m=150.0, slope_samples=record
        )
        route.track_render = None

        assert route.climb.ascent_m == pytest.approx(150.0, abs=0.5)
        route.timing = None
        assert route.climb.ascent_m == pytest.approx(650.0, abs=0.5)


@pytest.mark.django_db
class TestSkiLines:
    """SNOW-1276: the synced ski-touring segments and tours."""

    def test_to_string(self) -> None:
        """A segment by id and discipline; a tour by name and grade."""
        segment = SkiSegmentFactory.create(segment_id=42)
        assert segment.to_string() == str(segment) == "segment 42 (ski_tour)"
        tour = SkiTourFactory.create(name="Piz Buin", grade="PD")
        assert str(tour) == "Piz Buin (PD)"
        tour.grade = ""
        assert tour.to_string() == "Piz Buin"

    def test_intersecting_is_an_edge_inclusive_box_overlap(self) -> None:
        """Overlapping or touching boxes are in; disjoint ones are out."""
        inside = SkiSegmentFactory.create(west=10.0, south=46.0, east=10.1, north=46.1)
        touching = SkiSegmentFactory.create(
            west=10.2, south=46.0, east=10.3, north=46.1
        )
        SkiSegmentFactory.create(west=11.0, south=46.0, east=11.1, north=46.1)
        found = SkiSegment.objects.intersecting(10.05, 46.05, 10.2, 46.2)
        assert set(found) == {inside, touching}

    def test_skiable_leaves_out_snowshoe_lines(self) -> None:
        """The snowshoe-only segments are neither snapped to nor drawn."""
        ski = SkiSegmentFactory.create()
        SkiSegmentFactory.create(discipline="ski_snowshoe_tour")
        assert list(SkiSegment.objects.skiable()) == [ski]
        assert SkiTour.objects.intersecting(0, 0, 1, 1).count() == 0


@pytest.mark.django_db
class TestRestZone:
    """SNOW-1263: FOEN's wildlife rest zones, synced from the service."""

    def test_to_string_names_the_zone_and_its_canton(self) -> None:
        """By name and canton; the name alone without a canton."""
        zone = RestZoneFactory.create(name="Plan Mezdi", canton="GR")
        assert zone.to_string() == str(zone) == "Plan Mezdi (GR)"
        zone.canton = ""
        assert zone.to_string() == "Plan Mezdi"

    def test_newest_first(self) -> None:
        """The default ordering is -created_at."""
        older = RestZoneFactory.create()
        newer = RestZoneFactory.create()
        assert list(RestZone.objects.all()) == [newer, older]

    def test_intersecting_is_an_edge_inclusive_box_overlap(self) -> None:
        """The prefilter a drawn route's check will run before the exact test."""
        inside = RestZoneFactory.create(west=10.0, south=46.0, east=10.1, north=46.1)
        touching = RestZoneFactory.create(west=10.2, south=46.0, east=10.3, north=46.1)
        RestZoneFactory.create(west=11.0, south=46.0, east=11.1, north=46.1)
        found = RestZone.objects.intersecting(10.05, 46.05, 10.2, 46.2)
        assert set(found) == {inside, touching}

    def test_binding_leaves_out_the_recommended_zones(self) -> None:
        """A recommended zone is not legally binding."""
        binding = RestZoneFactory.create()
        RestZoneFactory.create(binding=False)
        assert list(RestZone.objects.binding()) == [binding]

    def test_the_factory_builds_a_polygon_inside_its_box(self) -> None:
        """The default square sits in the default bounding box."""
        zone = RestZoneFactory.create()
        ring = zone.geometry["coordinates"][0][0]
        assert all(zone.west <= lon <= zone.east for lon, _lat in ring)
        assert all(zone.south <= lat <= zone.north for _lon, lat in ring)
