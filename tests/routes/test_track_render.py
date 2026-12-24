"""
tests/routes/test_track_render.py — the stored track render (SNOW-1309).

apps/routes/services/track_render.py: the builder answers exactly what the
routes feed and the trip page built per request before it; the one writer
stores the record and its render together; every creation path stamps the
no-terrain render; and the readers read the stored record, building one
in memory only when it is missing or stale, and never writing it. A
recorded route's lift rides reach its render, and since SNOW-1546 a ride
with station anchors runs station to station on a thinned line, while one
without renders exactly as before.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client

from apps.routes.models import Route
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.routes import create_drawn_route, create_route
from apps.routes.services.shares import write_route_copy
from apps.routes.services.track_render import (
    cleared_terrain,
    copied_timing,
    current_render,
    fill_original_terrain,
    interim_render,
    interim_windows_render,
    kept_duration,
    lift_ranges_of,
    render_of,
    stamped_fields,
    store_terrain,
)
from apps.trips.models import Trip
from apps.trips.services.trips import create_trip
from apps.trips.views import _trip_map_payload
from tests.factories import RouteFactory, TripFactory, UserFactory
from tests.routes.terrain import terrain_of
from track.geo import EARTH_RADIUS_M
from track.leg_wire import wire_legs
from track.lifts import metres_at
from track.render import (
    TRACK_RENDER_VERSION,
    build_track_render,
    is_current,
    leg_lines,
    render_fingerprint,
)
from track.slope_samples import (
    cumulative_distances,
)
from track.slope_summary import summarise_record
from track.slope_wire import compact_slope
from track.terrain_detail import terrain_detail
from track.terrain_heights import climb_figures, climb_totals, terrain_points

pytestmark = pytest.mark.django_db

_RECORDS = Path(__file__).parent / "fixtures" / "slope_records"
_STEMS = sorted(path.stem for path in _RECORDS.glob("*.json"))
_BUILD = "apps.routes.services.track_render.build_track_render"


def _canonical(stem: str) -> tuple[Any, dict[str, Any]]:
    """Return a canonical track parsed, and its recorded slope record."""
    parsed = parse_gpx((CANONICAL_DIR / f"{stem}.gpx").read_bytes())
    return parsed, json.loads((_RECORDS / f"{stem}.json").read_text())


def _stored(row: Route | Trip) -> dict[str, Any]:
    """Return a row's stored render, which every write path sets."""
    assert row.track_render is not None
    return dict(row.track_render)


def _per_request(
    points: list[list[float | None]],
    samples: dict[str, Any] | None,
    ascent_m: float | None,
    descent_m: float | None,
) -> dict[str, Any]:
    """What ``_route_feature`` and the trip page computed per request, pre-1309."""
    geometry = terrain_points(points, samples)
    slope = compact_slope(samples, coordinates=geometry)
    legs = wire_legs(geometry, samples if slope is not None else None)
    terrain = summarise_record(samples)
    climb = climb_figures(points, samples, ascent_m, descent_m)
    return {
        "geometry": geometry,
        "ascent_m": climb.ascent_m,
        "descent_m": climb.descent_m,
        **({"slope": slope} if slope is not None else {}),
        **({"legs": legs} if legs else {}),
        **({"terrain": terrain} if terrain is not None else {}),
        "rows": terrain_detail(samples, points) or [],
    }


class TestBuilderParity:
    """The record is exactly what the surfaces built per request before."""

    @pytest.mark.parametrize("stem", _STEMS)
    @pytest.mark.parametrize("sampled", [True, False])
    def test_a_canonical_track(self, stem: str, sampled: bool) -> None:
        parsed, record = _canonical(stem)
        samples = record if sampled else None
        built = build_track_render(
            parsed.points,
            samples,
            ascent_m=parsed.ascent_m,
            descent_m=parsed.descent_m,
        )
        assert built == {
            "v": TRACK_RENDER_VERSION,
            "fp": render_fingerprint(
                parsed.points,
                samples,
                ascent_m=parsed.ascent_m,
                descent_m=parsed.descent_m,
            ),
            **_per_request(parsed.points, samples, parsed.ascent_m, parsed.descent_m),
        }

    def test_an_unsampled_track_keeps_its_stored_figures(self) -> None:
        """No model heights: the parser's full-resolution figures stand."""
        parsed, _ = _canonical(_STEMS[0])
        built = build_track_render(parsed.points, None, ascent_m=123.0, descent_m=None)
        assert (built["ascent_m"], built["descent_m"]) == (123.0, None)
        assert "slope" not in built and "terrain" not in built
        assert built["rows"] == []


class TestTheWriter:
    """``store_terrain``: the record and its render, always together."""

    def test_storing_a_record_stores_its_render(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        route = RouteFactory.create(points=parsed.points)
        before = route.updated_at
        store_terrain(route, record)
        route.refresh_from_db()
        assert route.slope_samples == record
        assert route.track_render == build_track_render(
            parsed.points, record, ascent_m=route.ascent_m, descent_m=route.descent_m
        )
        assert route.updated_at > before

    def test_clearing_writes_the_no_terrain_render(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        route = RouteFactory.create(points=parsed.points, slope_samples=record)
        store_terrain(route, None)
        route.refresh_from_db()
        assert route.slope_samples is None
        assert "slope" not in _stored(route)
        assert _stored(route)["rows"] == []

    def test_a_trip_is_written_the_same_way(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        trip = TripFactory.create(points=parsed.points)
        store_terrain(trip, record)
        trip.refresh_from_db()
        assert _stored(trip)["slope"] == compact_slope(
            record, coordinates=_stored(trip)["geometry"]
        )

    def test_storing_the_same_record_twice_writes_once(
        self, django_assert_num_queries: Any
    ) -> None:
        """SNOW-1316: the second call is a no-op — no UPDATE at all."""
        parsed, record = _canonical(_STEMS[0])
        route = RouteFactory.create(points=parsed.points)
        store_terrain(route, record)
        route.refresh_from_db()
        stamp = route.updated_at
        with django_assert_num_queries(0):
            store_terrain(route, record)
        route.refresh_from_db()
        assert route.updated_at == stamp

    def test_a_sync_clears_both_fields(self) -> None:
        assert cleared_terrain() == {"slope_samples": None, "track_render": None}


class TestCreation:
    """Every creation path stores the no-terrain render with the row."""

    def test_an_upload(self) -> None:
        raw = (CANONICAL_DIR / f"{_STEMS[0]}.gpx").read_bytes()
        with patch("apps.routes.services.routes.enqueue_route_slope_sampling"):
            route = create_route(UserFactory.create(), raw)
        route.refresh_from_db()
        assert is_current(route.track_render)
        assert route.track_render == build_track_render(
            route.points, None, ascent_m=route.ascent_m, descent_m=route.descent_m
        )

    def test_a_drawn_route(self) -> None:
        points: list[list[float | None]] = [[7.4, 46.1, None], [7.41, 46.11, None]]
        with patch("apps.routes.services.routes.enqueue_route_slope_sampling"):
            route = create_drawn_route(UserFactory.create(), points)
        route.refresh_from_db()
        assert _stored(route)["geometry"] == terrain_points(points, None)

    def test_a_copy_builds_its_own_never_the_sources(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        fields = {
            "name": "Copy",
            "points": parsed.points,
            "distance_m": parsed.distance_m,
            "ascent_m": parsed.ascent_m,
            "descent_m": parsed.descent_m,
            "point_count": parsed.point_count,
            "bounds": parsed.bounds,
            "slope_samples": record,
        }
        route = write_route_copy(UserFactory.create(), fields)
        assert route.track_render == stamped_fields(fields)["track_render"]
        assert "slope" in _stored(route)

    def test_a_trip_snapshots_the_routes_render(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user, points=parsed.points, slope_samples=record
        )
        with patch("apps.trips.services.trips.enqueue_trip_slope_sampling"):
            trip = create_trip(
                user,
                route_uuid=route.uuid,
                date=route.started_at.date(),  # type: ignore[union-attr]
                start_time=route.started_at.time(),  # type: ignore[union-attr]
            )
        trip = Trip.objects.get(pk=trip.pk)
        assert trip.track_render == route.track_render


class TestReaders:
    """Readers read the stored record; a missing one is built, never written."""

    def test_a_current_record_is_read(self) -> None:
        route = RouteFactory.create()
        with patch(_BUILD, side_effect=AssertionError("built")):
            assert current_render(route) == route.track_render

    def test_a_missing_record_is_built_in_memory_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        route = RouteFactory.create(track_render=None)
        with caplog.at_level(logging.WARNING, "apps.routes.services.track_render"):
            render = current_render(route)
        assert is_current(render)
        assert "missing or stale" in caplog.text
        route.refresh_from_db()
        assert route.track_render is None

    def test_a_stale_record_is_not_trusted(self) -> None:
        route = RouteFactory.create(track_render={"v": 0, "geometry": []})
        assert current_render(route)["v"] == TRACK_RENDER_VERSION

    def test_an_unsaved_draft_is_built_silently(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        draft = Route(points=[[7.4, 46.1, None], [7.41, 46.11, None]])
        with caplog.at_level(logging.WARNING, "apps.routes.services.track_render"):
            current_render(draft)
        assert caplog.text == ""

    def test_the_route_feed_reads_the_stored_record(self, client: Client) -> None:
        parsed, record = _canonical(_STEMS[0])
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user, points=parsed.points, slope_samples=record
        )
        client.force_login(user)
        with patch(_BUILD, side_effect=AssertionError("built per request")):
            feature = client.get("/routes/routes.geojson").json()["features"][0]
            rows = client.get(f"/routes/{route.uuid}/terrain.json").json()["rows"]
        assert feature["geometry"]["coordinates"] == _stored(route)["geometry"]
        assert feature["properties"]["legs"] == _stored(route)["legs"]
        assert feature["properties"]["slope"] == _stored(route)["slope"]
        assert rows == _stored(route)["rows"]

    def test_the_trip_page_reads_the_stored_record(self) -> None:
        parsed, record = _canonical(_STEMS[0])
        trip = TripFactory.create(points=parsed.points, slope_samples=record)
        with patch(_BUILD, side_effect=AssertionError("built per request")):
            route = _trip_map_payload(trip)["route"]
        assert route["geometry"]["coordinates"] == _stored(trip)["geometry"]
        assert route["properties"]["legs"] == _stored(trip)["legs"]
        assert route["properties"]["terrain"] == _stored(trip)["terrain"]

    def test_climb_reads_the_stored_record(self) -> None:
        route = RouteFactory.create(
            track_render={"v": TRACK_RENDER_VERSION, "ascent_m": 7.0, "descent_m": 8.0}
        )
        assert tuple(route.climb) == (7.0, 8.0)
        trip = TripFactory.create(
            track_render={"v": TRACK_RENDER_VERSION, "ascent_m": 5.0, "descent_m": 6.0}
        )
        assert tuple(trip.climb) == (5.0, 6.0)


class TestLegLines:
    """The tours layer's slice of a stored record."""

    def test_a_stale_or_missing_record_has_no_lines(self) -> None:
        assert leg_lines(None) == []
        assert leg_lines({"v": 0, "legs": [{"climbing": True}]}) == []


def _timed(points: list[list[float | None]]) -> list[list[float | None]]:
    """Return ``points`` with a ``t`` on each, ten seconds apart."""
    return [[*point, index * 10] for index, point in enumerate(points)]


class TestTimeFree:
    """A timed route draws and fingerprints as its untimed twin (SNOW-751)."""

    def _twins(self, *, sampled: bool) -> tuple[Route, Route]:
        """Return a timed canonical route and its untimed twin."""
        parsed, record = _canonical(_STEMS[0])
        samples = record if sampled else None
        untimed = RouteFactory.create(points=parsed.points, slope_samples=samples)
        timed = RouteFactory.create(points=_timed(parsed.points), slope_samples=samples)
        return timed, untimed

    @pytest.mark.parametrize("sampled", [True, False])
    def test_render_of_ignores_time(self, sampled: bool) -> None:
        """Equal records, equal fingerprints, three-ordinate geometry."""
        timed, untimed = self._twins(sampled=sampled)
        render = render_of(timed)
        assert render == render_of(untimed)
        assert render["fp"] == render_of(untimed)["fp"]
        assert all(len(point) == 3 for point in render["geometry"])

    def test_stamped_fields_ignores_time(self) -> None:
        """A copy path builds the same record from timed points."""
        parsed, record = _canonical(_STEMS[0])
        fields = {
            "points": parsed.points,
            "slope_samples": record,
            "ascent_m": parsed.ascent_m,
            "descent_m": parsed.descent_m,
        }
        timed = stamped_fields({**fields, "points": _timed(parsed.points)})
        assert timed["track_render"] == stamped_fields(fields)["track_render"]
        assert timed["points"] == _timed(parsed.points)
        assert all(len(point) == 3 for point in timed["track_render"]["geometry"])

    def test_the_stale_render_fallback_ignores_time(self) -> None:
        """A route never slope-sampled, with no stored render, builds time-free."""
        timed, untimed = self._twins(sampled=False)
        Route.objects.filter(pk__in=[timed.pk, untimed.pk]).update(track_render=None)
        timed.refresh_from_db()
        untimed.refresh_from_db()
        render = current_render(timed)
        assert render == current_render(untimed)
        assert all(len(point) == 3 for point in render["geometry"])

    def test_storing_terrain_on_a_timed_route_ignores_time(self) -> None:
        """The slope task's re-render is time-free too."""
        timed, untimed = self._twins(sampled=False)
        _, record = _canonical(_STEMS[0])
        store_terrain(timed, record)
        store_terrain(untimed, record)
        timed.refresh_from_db()
        untimed.refresh_from_db()
        assert timed.track_render == untimed.track_render

    def test_a_claimed_copy_of_a_timed_route_renders_time_free(self) -> None:
        """The share path's copy keeps ``t`` but not in its drawing."""
        timed, untimed = self._twins(sampled=True)
        copy = write_route_copy(
            UserFactory.create(),
            {
                "name": "Copy",
                "points": timed.points,
                "distance_m": timed.distance_m,
                "ascent_m": timed.ascent_m,
                "descent_m": timed.descent_m,
                "point_count": timed.point_count,
                "bounds": timed.bounds,
                "slope_samples": timed.slope_samples,
            },
        )
        assert copy.points == timed.points
        assert copy.track_render == render_of(untimed)


class TestInterimRender:
    """SNOW-1536: what an edited route draws until its new walk lands."""

    def test_cut_terrain_geometry_without_a_slope(self) -> None:
        """The kept geometry, its own climb, and no slope key."""
        parsed, record = _canonical(_STEMS[0])
        geometry = terrain_points(parsed.points, record)

        render = interim_render(geometry, 500.0, 2500.0)

        assert is_current(render)
        assert "slope" not in render
        assert render["geometry"][0] != geometry[0]
        ascent, descent = climb_totals(render["geometry"])
        assert render["ascent_m"] == ascent
        assert render["descent_m"] == descent

    def test_a_timed_geometry_draws_three_ordinate(self) -> None:
        """SNOW-751: no t reaches the interim drawing or its fingerprint."""
        parsed, record = _canonical(_STEMS[0])
        geometry = terrain_points(parsed.points, record)
        timed = _timed(geometry)

        render = interim_render(timed, 500.0, 2500.0)

        assert all(len(point) == 3 for point in render["geometry"])
        assert render == interim_render(geometry, 500.0, 2500.0)


def _ridden(points: list[list[float | None]]) -> tuple[list[list[Any]], dict[str, Any]]:
    """Return ``points`` timed ten seconds apart, and a timing with one ride.

    The ride runs from the 20th stored point to the 60th, by time.
    """
    timed = _timed(points)
    timing = {
        "v": 1,
        "pauses": [],
        "gaps": [],
        "paused_s": 0,
        "lifts": [[200, 600, "gondola"]],
        "lifts_checked": True,
    }
    return timed, timing


# Metres per degree of latitude on the sphere ``haversine_m`` measures on.
_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


def _thinned_lift_day() -> tuple[list[list[Any]], list[Any]]:
    """Return a thinned stored line over one chair, and its anchored ride.

    A walk 100 m up to the bottom station (reached at 1,000 s), a wait of
    200 s, a chair 500 m up a 1,000 m cable (1,200 s to 1,450 s), a wait of
    200 s at the top, and a walk 50 m further up. The thinning kept only
    the start of the bottom wait and the end of the top one, so the ride's
    times fall inside the cable segment, 200 s from either end of it.

    Returns:
        ``(points, ride)``, the ride
        ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]``.

    """

    def at(north_m: float, ele: float, t: int) -> list[Any]:
        """Return a stored point ``north_m`` up the meridian."""
        return [7.0, 46.0 + north_m / _M_PER_DEG, ele, t]

    points = [
        at(0.0, 1400.0, 0),
        at(500.0, 1500.0, 1000),
        at(1500.0, 2000.0, 1650),
        at(1800.0, 2050.0, 2000),
    ]
    bottom, top = points[1], points[2]
    ride = [1200, 1450, "chair_lift", bottom[0], bottom[1], top[0], top[1]]
    return points, ride


def _lift_timing(rides: list[list[Any]]) -> dict[str, Any]:
    """Return a checked timing record holding ``rides``."""
    return {
        "v": 1,
        "pauses": [],
        "gaps": [],
        "paused_s": 0,
        "lifts": rides,
        "lifts_checked": True,
    }


class TestAnchoredLiftRides:
    """SNOW-1546: a ride's band and its left-out climb run station to station."""

    def test_the_climb_left_out_is_exactly_station_to_station(self) -> None:
        """The walks' 150 m is the ascent; the chair's 500 m is not."""
        points, ride = _thinned_lift_day()
        route = RouteFactory.create(
            points=points,
            timing=_lift_timing([ride]),
            slope_samples=terrain_of(points),
        )

        render = render_of(route)

        assert render["ascent_m"] == pytest.approx(150.0, abs=0.5)
        (wired,) = render["lift_ranges"]
        geometry = render["geometry"]
        assert geometry[wired["point_from"]][:2] == pytest.approx(points[1][:2])
        assert geometry[wired["point_to"]][:2] == pytest.approx(points[2][:2])

    def test_the_ride_range_starts_at_the_station(self) -> None:
        """From the bottom station's metres to the top's, within a metre."""
        points, ride = _thinned_lift_day()

        (placed,) = lift_ranges_of(points, _lift_timing([ride]))

        assert placed["from_m"] == pytest.approx(500.0, abs=1.0)
        assert placed["to_m"] == pytest.approx(1500.0, abs=1.0)

    def test_by_time_alone_the_ride_starts_mid_wait(self) -> None:
        """The same ride with no anchors keeps today's time rule.

        Its band starts 200 s into the cable segment, and the climb either
        side of it is counted: what the anchors put right.
        """
        points, ride = _thinned_lift_day()
        route = RouteFactory.create(
            points=points,
            timing=_lift_timing([ride[:3]]),
            slope_samples=terrain_of(points),
        )

        render = render_of(route)

        times = [float(point[3]) for point in points]
        cumulative = cumulative_distances(points)
        (placed,) = lift_ranges_of(points, _lift_timing([ride[:3]]))
        assert placed["from_m"] == round(metres_at(times, cumulative, 1200), 1)
        assert placed["to_m"] == round(metres_at(times, cumulative, 1450), 1)
        assert render["ascent_m"] > 400.0

    def test_a_ride_without_anchors_renders_byte_identically(self) -> None:
        """Three items, or seven with null anchors: the same render."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        nulled = {**timing, "lifts": [[200, 600, "gondola", None, None, None, None]]}
        three = RouteFactory.create(points=timed, timing=timing, slope_samples=record)
        seven = RouteFactory.create(points=timed, timing=nulled, slope_samples=record)

        assert json.dumps(render_of(three), sort_keys=True) == json.dumps(
            render_of(seven), sort_keys=True
        )


class TestLiftRides:
    """SNOW-994: a Route's rides reach its render; nothing else's do."""

    def test_a_routes_render_carries_its_lift_ranges(self) -> None:
        """Placed on the timed points, wired, and their climb left out."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        route = RouteFactory.create(points=timed, timing=timing, slope_samples=record)

        render = render_of(route)

        ranges = render["lift_ranges"]
        assert len(ranges) == 1
        assert ranges[0]["kind"] == "gondola"
        assert ranges[0]["duration_s"] == 400
        geometry = render["geometry"]
        lifts_m = lift_ranges_of(timed, timing)
        assert render["ascent_m"] == climb_totals(geometry, lifts_m)[0]
        assert render["ascent_m"] < climb_totals(geometry)[0]

    def test_a_route_from_before_lifts_renders_as_it_did(self) -> None:
        """No ``lifts`` key: no ranges, and the climb is unchanged."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        del timing["lifts"], timing["lifts_checked"]
        route = RouteFactory.create(points=timed, timing=timing, slope_samples=record)
        untimed = RouteFactory.create(points=parsed.points, slope_samples=record)

        render = render_of(route)

        assert "lift_ranges" not in render
        assert render == render_of(untimed)

    def test_an_untimed_route_has_no_ranges(self) -> None:
        """No clock, nowhere to place a ride."""
        assert lift_ranges_of(_timed([[7.0, 46.0, 1.0]]), None) == []
        assert lift_ranges_of(None, {"lifts": [[0, 10, None]]}) == []

    def test_an_upload_renders_its_rides_at_once(self) -> None:
        """The first, flat render already carries the ranges."""
        raw = (CANONICAL_DIR / f"{_STEMS[0]}.gpx").read_bytes()
        parsed = parse_gpx(raw)
        timed, timing = _ridden(parsed.points)
        ridden = replace(parsed, points=timed, timing=timing)
        with (
            patch("apps.routes.services.routes.parse_gpx", return_value=ridden),
            patch("apps.routes.services.routes.enqueue_route_slope_sampling"),
        ):
            route = create_route(UserFactory.create(), raw)
        route.refresh_from_db()
        assert len(_stored(route)["lift_ranges"]) == 1

    def test_a_claimed_copy_keeps_its_rides(self) -> None:
        """A share copies the timing, so its drawing keeps the lifts."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        fields = {
            "name": "Copy",
            "points": timed,
            "timing": timing,
            "distance_m": parsed.distance_m,
            "ascent_m": parsed.ascent_m,
            "descent_m": parsed.descent_m,
            "point_count": parsed.point_count,
            "bounds": parsed.bounds,
            "slope_samples": record,
        }
        copy = write_route_copy(UserFactory.create(), fields)
        assert "lift_ranges" in _stored(copy)

    def test_a_trip_keeps_its_sources_rides(self) -> None:
        """SNOW-1736: a plan from a recorded route draws its rides as lifts."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user, points=timed, timing=timing, slope_samples=record
        )
        with patch("apps.trips.services.trips.enqueue_trip_slope_sampling"):
            trip = create_trip(
                user,
                route_uuid=route.uuid,
                date=route.started_at.date(),  # type: ignore[union-attr]
                start_time=route.started_at.time(),  # type: ignore[union-attr]
            )
        trip = Trip.objects.get(pk=trip.pk)
        assert len(_stored(trip)["lift_ranges"]) == 1
        assert _stored(trip)["ascent_m"] == render_of(route)["ascent_m"]

    def test_route_climb_leaves_the_ride_out_on_a_stale_render(self) -> None:
        """``Route.climb``'s in-memory path reads the rides too."""
        parsed, record = _canonical(_STEMS[0])
        timed, timing = _ridden(parsed.points)
        route = RouteFactory.create(points=timed, timing=timing, slope_samples=record)
        route.track_render = None

        assert route.climb.ascent_m == render_of(route)["ascent_m"]

    def test_stations_between_terrain_samples_leave_the_whole_ride_out(
        self,
    ) -> None:
        """SNOW-1736: the sheet's climb is the edit panel's, to the metre.

        Neither station falls on a terrain point, so the pair straddling
        each counts only its share off the ride. The figure is the sum over
        the render geometry with the stations as vertices, which is what
        Edit route adds Removing and Keeping up to; the same geometry and
        figure are pinned in tests/js/test_route_edit_core.js.
        """
        points: list[list[float | None]] = [
            [7.0, 46.0, 2000.0],
            [7.0, 46.001, 2050.0],
            [7.0, 46.002, 2150.0],
            [7.0, 46.003, 2200.0],
        ]
        ride = [{"from_m": 60.0, "to_m": 270.0, "kind": None, "duration_s": None}]

        render = build_track_render(
            points, terrain_of(points), ascent_m=None, descent_m=None, lifts=ride
        )

        geometry = render["geometry"]
        (wired,) = render["lift_ranges"]
        assert (len(geometry), wired["point_from"], wired["point_to"]) == (18, 3, 14)
        assert geometry[3][2] == 2027.0
        assert geometry[14][2] == 2171.4
        assert render["ascent_m"] == 51.6
        on_stations = climb_totals(geometry, ride)[0]
        assert render["ascent_m"] == pytest.approx(on_stations, abs=0.2)

    def test_the_interim_render_leaves_the_ride_out(self) -> None:
        """An edited route's drawing keeps its rides' climb out."""
        parsed, record = _canonical(_STEMS[0])
        geometry = terrain_points(parsed.points, record)
        ride = [{"from_m": 0.0, "to_m": 1500.0, "kind": None, "duration_s": 300}]

        render = interim_render(geometry, 500.0, 2500.0, lifts=ride)

        assert render["lift_ranges"]
        assert render["ascent_m"] == climb_totals(render["geometry"], ride)[0]


class TestCopiedTiming:
    """SNOW-1736: a time-free copy carries its source's rides in metres."""

    def test_a_recordings_rides_are_copied_in_metres_without_their_time(
        self,
    ) -> None:
        """Placed on the timed points, each kept with its kind and no time."""
        points, ride = _thinned_lift_day()
        timing = _lift_timing([ride])

        copied = copied_timing(points, timing)

        (placed,) = lift_ranges_of(points, timing)
        assert copied == {
            "lift_ranges": [
                {
                    "from_m": placed["from_m"],
                    "to_m": placed["to_m"],
                    "kind": "chair_lift",
                    "duration_s": None,
                }
            ]
        }

    def test_a_copy_answers_its_stored_ranges_for_its_untimed_points(self) -> None:
        """No clock to place a ride by: the stored metres are the rides."""
        points, ride = _thinned_lift_day()
        copied = copied_timing(points, _lift_timing([ride]))
        untimed = [point[:3] for point in points]

        assert lift_ranges_of(untimed, copied) == copied["lift_ranges"]  # type: ignore[index]
        # A copy of the copy carries the same ranges on.
        assert copied_timing(untimed, copied) == copied

    def test_a_ride_free_source_copies_no_timing(self) -> None:
        """No rides, or no timing at all: None, as an untimed route has."""
        points, _ride = _thinned_lift_day()

        assert copied_timing(points, None) is None
        assert copied_timing(points, _lift_timing([])) is None
        assert copied_timing([point[:3] for point in points], None) is None

    def test_a_malformed_stored_range_is_dropped(self) -> None:
        """Only a ride with two ascending metres is read back."""
        untimed = [point[:3] for point in _thinned_lift_day()[0]]
        timing = {
            "lift_ranges": [
                {"from_m": 10.0, "to_m": 5.0},
                {"from_m": "a", "to_m": 20.0},
                "ride",
                {"from_m": 500, "to_m": 1500, "kind": "gondola"},
            ]
        }

        assert lift_ranges_of(untimed, timing) == [
            {"from_m": 500.0, "to_m": 1500.0, "kind": "gondola", "duration_s": None}
        ]
        assert lift_ranges_of(untimed, {"lift_ranges": "none"}) == []

    def test_a_copys_terrain_climb_leaves_the_ride_out(self) -> None:
        """Once terrain heights are stored, the ride's 500 m is not climb."""
        points, ride = _thinned_lift_day()
        untimed = [point[:3] for point in points]
        copy = RouteFactory.create(
            points=untimed,
            timing=copied_timing(points, _lift_timing([ride])),
            slope_samples=None,
        )

        store_terrain(copy, terrain_of(untimed))

        copy.refresh_from_db()
        assert copy.climb.ascent_m == pytest.approx(150.0, abs=0.5)
        assert len(_stored(copy)["lift_ranges"]) == 1


class TestAKeptLineWithGaps:
    """SNOW-1732: the Django half of a line with gaps."""

    # Two timed stretches an hour apart, four minutes each.
    POINTS: list[list[Any]] = [
        *([7.0, 46.0 + 0.001 * index, 2000.0, 60 * index] for index in range(5)),
        *([7.1, 46.0 + 0.001 * index, 3000.0, 3600 + 60 * index] for index in range(5)),
    ]

    def test_rides_are_placed_stretch_by_stretch(self) -> None:
        """A ride on the second stretch is in kept metres, the gap adding none."""
        timing = {"lifts": [[3660, 3780, "gondola"]]}
        (ride,) = lift_ranges_of(self.POINTS, timing, [5])
        first_m = metres_at(
            [0, 60, 120, 180, 240], cumulative_distances(self.POINTS[:5]), 240
        )
        assert ride["from_m"] == pytest.approx(first_m + 111.2, abs=1.0)
        assert ride["to_m"] == pytest.approx(first_m + 333.6, abs=1.0)
        assert lift_ranges_of(self.POINTS, {"lifts": []}, [5]) == []

    def test_kept_duration_is_the_windows_sum(self) -> None:
        """Eight minutes, not the hour between."""
        assert kept_duration(self.POINTS, [5]).total_seconds() == 480
        assert kept_duration([point[:3] for point in self.POINTS], [5]) is None

    def test_a_route_reads_its_gaps(self) -> None:
        """``duration`` and ``climb`` leave the gap out."""
        route = RouteFactory.create(
            points=self.POINTS,
            breaks=[5],
            started_at=datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime(2026, 3, 13, 10, 4, tzinfo=UTC),
            track_render=None,
        )
        assert route.duration is not None
        assert route.duration.total_seconds() == 480
        assert route.climb == (route.ascent_m, route.descent_m)

    def test_stamped_fields_draw_the_gaps(self) -> None:
        """A copy's render is built with its breaks."""
        fields = stamped_fields(
            {"points": self.POINTS, "breaks": [5], "ascent_m": 0.0, "descent_m": 0.0}
        )
        assert fields["track_render"]["breaks"] == [5]

    def test_copied_timing_places_the_rides_in_kept_metres(self) -> None:
        """A plan's rides are on the same kept line as the source's."""
        timing = {"lifts": [[3660, 3780, "gondola"]]}
        copied = copied_timing(self.POINTS, timing, [5])
        assert copied is not None
        assert copied["lift_ranges"][0]["from_m"] > 400

    def test_interim_windows_render_has_breaks(self) -> None:
        """Several windows of a terrain geometry, one line with gaps."""
        geometry: list[list[float | None]] = [
            [7.0, 46.0 + 0.001 * index, 2000.0 + index] for index in range(10)
        ]
        render = interim_windows_render(geometry, [[0.0, 300.0], [600.0, 900.0]])
        assert render["breaks"]
        assert render["ascent_m"] == pytest.approx(5.4, abs=0.2)
        whole = interim_windows_render(geometry, [[0.0, 300.0]])
        assert "breaks" not in whole


@pytest.mark.django_db
class TestFillOriginalTerrain:
    """SNOW-1732: a late walk fills an original that matches its points."""

    def test_it_fills_only_an_empty_matching_original(self) -> None:
        """Matching points and gaps: filled once; never overwritten."""
        route = RouteFactory.create()
        route.original = {"points": route.points, "breaks": [], "slope_samples": None}
        route.save(update_fields=["original"])

        assert fill_original_terrain(route, {"heights": [1.0]})
        route.refresh_from_db()
        assert route.original["slope_samples"] == {"heights": [1.0]}
        assert not fill_original_terrain(route, {"heights": [2.0]})

    def test_other_points_or_no_original_leave_it(self) -> None:
        """A cut's walk is not the original's."""
        route = RouteFactory.create()
        assert not fill_original_terrain(route, {"heights": [1.0]})
        route.original = {"points": [[0.0, 0.0, None]], "slope_samples": None}
        assert not fill_original_terrain(route, {"heights": [1.0]})
