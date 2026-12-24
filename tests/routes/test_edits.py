"""
tests/routes/test_edits.py — removing a route's start or its end (SNOW-1536).

apps/routes/services/edits.py:

edit_route:
  a first edit snapshots the route into ``original`` and cuts the points,
    with the figures re-derived from the kept part: the distance scaled,
    the climb summed, the bounds and count measured, the times cleared on
    an untimed track, the terrain cleared and the walk enqueued after the
    commit;
  removing the end keeps the front;
  a second edit is a cut of the ORIGINAL, never of the last cut;
  a kept window (Undo) cuts the original directly, and one that is the
    whole original restores it, keeping the original;
  a timed track (SNOW-751's fourth ordinate) moves started_at and
    finished_at on by the kept points' own times, re-bases its points to
    t = 0, cuts and re-bases its timing record (pauses and gaps dropped,
    clipped, or dropped below the grain; paused_s summed again), keeps
    the record in the snapshot and gets it back on Undo and Restore, and
    draws three-ordinate;
  the interim drawing is the pre-edit terrain cut to the kept part — the
    route's own when it covers the window, the original's otherwise — and
    the kept points as they are with no terrain at all;
  every malformed request is refused, and another user's route is not
    found.

restore_route:
  puts the original's fields back and KEEPS it, kept set to the whole
    line (never cleared); a second Restore rewrites the same fields; a
    restored route is cut again from the same original; the original's
    terrain is restored with it, so no walk is enqueued when it carries
    heights; a route never edited is refused.

a copy's rides (SNOW-1736): an untimed copy's lift rides, kept in metres,
  are clipped and re-based to the kept window, their climb left out of the
  kept part; a cut clear of every ride keeps no timing; Restore puts the
  whole ride back.

recorded fields: source_point_count is null after a cut and back on
  Restore; a drawn route (no heights) trims.

readers of an edited route: the GPX export is the kept line and says it
  was edited; a 3D share follow and an unclaimed share draw the kept line;
  a trip planned after the edit snapshots it and one planned before keeps
  its own; a share claimed before keeps its copy and one claimed after
  copies the kept line.

edit_recording / restore_recording (SNOW-1562): a tour (a Trip carrying a
  Route's recorded fields) is cut and restored exactly as its twin route
  is, its stored duration follows its times, the walk goes to the sampler
  the caller passes, and editing one tour leaves a second tour made from
  the same file unchanged; cutting its start moves its day and start time
  to the new start in Zurich wall-clock.

add_missed_rides / missed_lifts (SNOW-1740): a ride up a recorded signal
  gap is added to a route never edited (live fields only, no original), to
  a marks-only one and to a windowed one (original and live), and to the
  original alone when the kept line hides it; a stretch marked a lift, or
  a stored ride turned back into runs, is left alone; Restore keeps the
  ride; a second run adds nothing; the rides already stored are unchanged;
  an untimed line, a drawn route and a deleted one add nothing.

clean_stretches (SNOW-1743): Save as line's stretches are refused when
  unsorted, overlapping, off the line, empty, not finite or too many.

line_is_recorded (SNOW-1743): true for a timed trip and a timed Route,
  false for an untimed upload, a drawn route, an SAC route, a saved part
  and a planned trip.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from django.test import Client

from apps.routes.models import Route
from apps.routes.services import slope_segments
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.edits import (
    MAX_STRETCHES,
    MIN_KEPT_M,
    ORIGINAL_VERSION,
    RouteEditError,
    add_missed_rides,
    clean_marks,
    clean_stretches,
    detected_rides,
    edit_recording,
    edit_route,
    empty_marks,
    is_recording,
    is_trimmed,
    kept_window,
    line_is_recorded,
    missed_lifts,
    original_marks,
    recording_legs,
    restore_recording,
    restore_route,
    snapshot,
)
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.gpx_export import build_gpx
from apps.routes.services.lift_kinds import needs_lift_kinds
from apps.routes.services.shares import claim_route_share
from apps.trips.models import Trip
from apps.trips.services.trips import create_trip
from tests.factories import RouteFactory, RouteShareFactory, TripFactory, UserFactory
from tests.routes.gap_day import (
    GAP,
    MISSED,
    STORED_RIDE,
    gap_day_points,
    gap_day_timing,
)
from track.render import is_current
from track.terrain_heights import terrain_points
from track.trim import TrimError, cut_line, cut_profile, line_length_m

pytestmark = pytest.mark.django_db

_ENQUEUE = "apps.routes.services.edits.enqueue_route_slope_sampling"
_RECORDS = Path(__file__).parent / "fixtures" / "slope_records"


def _meridian(count: int = 11, timed: bool = False) -> list[list[Any]]:
    """Return ``count`` points 0.001° of latitude apart, about 111 m each.

    The track climbs 10 m a point; a timed one adds 60 s a point.
    """
    points: list[list[Any]] = []
    for index in range(count):
        point: list[Any] = [7.0, 46.0 + index * 0.001, 1000.0 + index * 10]
        if timed:
            point.append(index * 60)
        points.append(point)
    return points


def _route(**fields: Any) -> Route:
    """Return a stored meridian route, untimed unless points say otherwise."""
    points = fields.pop("points", _meridian())
    return RouteFactory.create(
        points=points,
        point_count=len(points),
        distance_m=1200.0,
        ascent_m=100.0,
        descent_m=0.0,
        **fields,
    )


def _canonical_route() -> Route:
    """Return a canonical track stored with its recorded terrain."""
    stem = "mont-fort-backside"
    parsed = parse_gpx((CANONICAL_DIR / f"{stem}.gpx").read_bytes())
    record = json.loads((_RECORDS / f"{stem}.json").read_text())
    return RouteFactory.create(
        points=parsed.points,
        point_count=parsed.point_count,
        distance_m=parsed.distance_m,
        ascent_m=parsed.ascent_m,
        descent_m=parsed.descent_m,
        bounds=parsed.bounds,
        slope_samples=record,
    )


def _assert_restored(route: Route) -> None:
    """Assert ``route`` is its whole original again, the original kept."""
    assert route.original is not None
    assert route.original["kept"] == [[0.0, pytest.approx(route.original["length_m"])]]
    assert not is_trimmed(route)


class TestFirstEdit:
    """A first edit: the snapshot, the cut and the figures."""

    def test_remove_the_start(self) -> None:
        """The front goes; the original keeps everything it was."""
        route = _route(crossed_regions=["CH-1111"])
        before = list(route.points)
        length = line_length_m(before)

        with patch(_ENQUEUE) as enqueue:
            result = edit_route(route.user, route.uuid, side="start", cut_m=300.0)

        route.refresh_from_db()
        assert result.previous_kept == [0.0, pytest.approx(length)]
        assert route.original is not None
        assert route.original["points"] == before
        assert route.original["kept"] == [[pytest.approx(300.0), pytest.approx(length)]]
        assert route.original["distance_m"] == 1200.0
        assert route.original["started_at"] == "2026-03-13T09:00:00+00:00"
        assert route.original["crossed_regions"] == ["CH-1111"]
        assert route.points == cut_line(before, 300.0, length).points
        assert route.point_count == len(route.points)
        assert route.bounds[1] == pytest.approx(route.points[0][1])
        assert route.distance_m == pytest.approx(1200.0 * (length - 300.0) / length)
        assert route.ascent_m == pytest.approx(1100.0 - route.points[0][2], abs=0.1)
        assert route.descent_m == 0.0
        assert route.started_at is None
        assert route.finished_at is None
        assert route.slope_samples is None
        assert route.crossed_regions == []
        assert is_current(route.track_render)
        assert "slope" not in route.track_render
        enqueue.assert_called_once()

    def test_remove_the_end(self) -> None:
        """The back goes; the window starts where the route did."""
        route = _route()
        before = list(route.points)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=500.0)

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["kept"] == [[0.0, pytest.approx(500.0)]]
        assert route.points[0] == before[0]
        assert line_length_m(route.points) == pytest.approx(500.0, abs=0.1)

    def test_timed_track_moves_its_times(self) -> None:
        """Kept times move started_at on, and the track starts at t = 0."""
        route = _route(points=_meridian(timed=True))
        leg = line_length_m(route.points[:2])

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 2)

        route.refresh_from_db()
        start = datetime(2026, 3, 13, 9, 0, tzinfo=UTC)
        assert route.points[0][3] == 0
        assert route.started_at == start + timedelta(seconds=120)
        assert route.finished_at == start + timedelta(seconds=600)


# A timing record at SNOW-751's grain for ``_meridian(timed=True)``, whose
# points are 60 s apart over 600 s: a 3-minute pause at 90-270 s, one at
# 400-560 s, and a 2-minute signal gap at 300-420 s.
_TIMING = {
    "v": 1,
    "grain": {"radius_m": 30, "pause_s": 120, "join_s": 120, "gap_s": 60},
    "paused_s": 340,
    "pauses": [[90, 270, 7.0, 46.0015], [400, 560, 7.0, 46.0067]],
    "gaps": [[300, 420]],
}


def _timed_route() -> Route:
    """Return a timed meridian route with its timing record."""
    return _route(
        points=_meridian(timed=True),
        timing=json.loads(json.dumps(_TIMING)),
        started_at=datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
        finished_at=datetime(2026, 3, 13, 9, 10, tzinfo=UTC),
    )


class TestTimedEdit:
    """SNOW-751: a timed route keeps ``t = 0`` at ``started_at`` through edits."""

    START = datetime(2026, 3, 13, 9, 0, tzinfo=UTC)

    def _leg(self, route: Route) -> float:
        """Return one 60-second leg's length, metres."""
        return line_length_m(route.points[:2])

    def test_the_kept_points_are_rebased(self) -> None:
        """The first kept point is t = 0 and the rest move back with it."""
        route = _timed_route()
        leg = self._leg(route)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 2.5)

        route.refresh_from_db()
        times = [point[3] for point in route.points]
        # The cut falls half way between t = 120 and t = 180.
        assert times[0] == 0
        assert times[1:] == [30 + 60 * k for k in range(len(times) - 1)]
        assert route.started_at == self.START + timedelta(seconds=150)
        assert route.finished_at == self.START + timedelta(seconds=600)

    def test_removing_the_start_cuts_and_rebases_the_timing(self) -> None:
        """A pause crossing the cut is clipped; paused_s is summed again."""
        route = _timed_route()
        leg = self._leg(route)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 2.5)

        route.refresh_from_db()
        assert route.timing is not None
        # [90, 270] keeps 150-270 (120 s, at the grain); the rest move back.
        assert route.timing["pauses"] == [
            [0, 120, 7.0, 46.0015],
            [250, 410, 7.0, 46.0067],
        ]
        assert route.timing["gaps"] == [[150, 270]]
        assert route.timing["paused_s"] == 120 + 160
        assert route.timing["v"] == 1
        assert route.timing["grain"] == _TIMING["grain"]

    def test_removing_the_end_drops_and_clips(self) -> None:
        """What lies past the cut goes; a clip under the grain goes too."""
        route = _timed_route()
        leg = self._leg(route)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=leg * 7)

        route.refresh_from_db()
        assert route.timing is not None
        # Kept 0-420 s: [400, 560] keeps 20 s, under the grain; the gap is
        # whole.
        assert route.timing["pauses"] == [[90, 270, 7.0, 46.0015]]
        assert route.timing["gaps"] == [[300, 420]]
        assert route.timing["paused_s"] == 180
        assert route.started_at == self.START
        assert route.finished_at == self.START + timedelta(seconds=420)

    def test_undo_and_restore_bring_back_the_original_timing(self) -> None:
        """Undo cuts the original again; Restore puts it all back."""
        route = _timed_route()
        points = [list(point) for point in route.points]
        leg = self._leg(route)
        with patch(_ENQUEUE):
            first = edit_route(route.user, route.uuid, side="start", cut_m=leg * 2)
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 2)
            edit_route(route.user, route.uuid, kept=first.previous_kept)

        route.refresh_from_db()
        _assert_restored(route)
        assert route.timing == _TIMING
        assert route.points == points
        assert route.started_at == self.START

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=leg * 3)
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        _assert_restored(route)
        assert route.timing == _TIMING
        assert route.points == points
        assert route.started_at == self.START
        assert route.finished_at == self.START + timedelta(seconds=600)

    def test_the_snapshot_keeps_the_timing(self) -> None:
        """The original holds the record a Restore needs."""
        route = _timed_route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=200.0)

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["timing"] == _TIMING

    def test_the_drawing_stays_three_ordinate(self) -> None:
        """No t reaches the render or the regions resolved (strip_time)."""
        route = _timed_route()
        with (
            patch(_ENQUEUE),
            patch("apps.routes.services.edits.resolve_track_regions") as regions,
        ):
            regions.return_value = None
            edit_route(route.user, route.uuid, side="start", cut_m=200.0)

        route.refresh_from_db()
        assert route.track_render is not None
        assert all(len(point) == 3 for point in route.track_render["geometry"])
        assert all(len(point) == 3 for point in regions.call_args.args[0])
        assert all(len(point) == 4 for point in route.points)

    def test_a_trimmed_routes_ascent_still_leaves_out_its_lift(self) -> None:
        """SNOW-994: the kept ride's climb is not summed back in."""
        timing = {**json.loads(json.dumps(_TIMING)), "lifts": [[240, 480, "chair"]]}
        route = _timed_route()
        route.timing = timing
        route.save(update_fields=["timing"])
        leg = self._leg(route)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 2.5)

        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts"] == [[90, 330, "chair"]]
        # 1025 m to 1100 m kept, 40 m of it on the chair.
        assert route.ascent_m == pytest.approx(35.0)
        assert route.track_render is not None
        assert route.track_render["lift_ranges"][0]["kind"] == "chair"

        with patch(_ENQUEUE):
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        assert route.track_render is not None
        assert route.track_render["lift_ranges"][0]["duration_s"] == 240

    def test_an_untimed_route_keeps_no_timing(self) -> None:
        """No record to cut, and no times for the part kept."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=200.0)

        route.refresh_from_db()
        assert route.timing is None
        assert route.started_at is None
        assert route.finished_at is None


class TestACopysRides:
    """SNOW-1736: a copy's rides, in metres, are cut with the line."""

    @staticmethod
    def _copy() -> tuple[Route, float]:
        """Return an untimed copy riding a chair over legs 4 to 8, and a leg."""
        points = _meridian()
        leg = line_length_m(points) / 10
        timing = {
            "lift_ranges": [
                {
                    "from_m": round(leg * 4, 1),
                    "to_m": round(leg * 8, 1),
                    "kind": "chair_lift",
                    "duration_s": None,
                }
            ]
        }
        return _route(points=points, timing=timing), leg

    def test_a_cut_inside_a_ride_keeps_the_rest_of_it_and_none_of_its_climb(
        self,
    ) -> None:
        """Kept from leg 6: two legs still on the chair, two walked."""
        route, leg = self._copy()

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 6)

        route.refresh_from_db()
        assert route.timing is not None
        (ride,) = route.timing["lift_ranges"]
        assert ride["from_m"] == 0.0
        assert ride["to_m"] == pytest.approx(leg * 2, abs=0.2)
        assert ride["kind"] == "chair_lift"
        assert route.ascent_m == pytest.approx(20.0)
        assert route.track_render is not None
        assert route.track_render["lift_ranges"][0]["kind"] == "chair_lift"
        assert route.started_at is None

    def test_a_cut_clear_of_every_ride_keeps_no_timing(self) -> None:
        """Nothing of the chair is kept, so nothing is left to carry."""
        route, leg = self._copy()

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=leg * 3)

        route.refresh_from_db()
        assert route.timing is None
        assert route.ascent_m == pytest.approx(30.0)

    def test_restore_puts_the_whole_ride_back(self) -> None:
        """The original's ranges, drawn again."""
        route, leg = self._copy()
        original = route.timing

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=leg * 6)
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.timing == original
        assert route.track_render is not None
        assert len(route.track_render["lift_ranges"]) == 1


class TestLaterEdits:
    """Every edit after the first is a cut of the original."""

    def test_second_edit_cuts_the_original(self) -> None:
        """The window moves; the original's points never do."""
        route = _route()
        original_points = list(route.points)
        length = line_length_m(original_points)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=200.0)
            result = edit_route(route.user, route.uuid, side="end", cut_m=400.0)

        route.refresh_from_db()
        assert result.previous_kept == [
            pytest.approx(200.0),
            pytest.approx(length),
        ]
        assert route.original is not None
        assert route.original["points"] == original_points
        assert kept_window(route) == [pytest.approx(200.0), pytest.approx(600.0)]
        assert route.points == cut_line(original_points, 200.0, 600.0).points

    def test_kept_window_undoes_an_edit(self) -> None:
        """Undo sends the window back; it is cut from the original."""
        route = _route()
        length = line_length_m(route.points)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=200.0)
            first = edit_route(route.user, route.uuid, side="start", cut_m=200.0)
            edit_route(route.user, route.uuid, kept=first.previous_kept)

        route.refresh_from_db()
        assert kept_window(route) == [pytest.approx(200.0), pytest.approx(length)]

    def test_whole_window_restores(self) -> None:
        """Undo of a first edit is the original back, not an edit of nothing."""
        route = _route()
        before = list(route.points)

        with patch(_ENQUEUE):
            result = edit_route(route.user, route.uuid, side="start", cut_m=200.0)
            edit_route(route.user, route.uuid, kept=result.previous_kept)

        route.refresh_from_db()
        _assert_restored(route)
        assert route.points == before
        assert route.distance_m == 1200.0
        assert route.started_at == datetime(2026, 3, 13, 9, 0, tzinfo=UTC)


class TestInterimRender:
    """What an edited route draws until its new walk lands."""

    def test_first_edit_draws_the_pre_edit_terrain(self) -> None:
        """The terrain geometry, cut, with its own climb."""
        route = _canonical_route()
        geometry = terrain_points(route.points, route.slope_samples)

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=1000.0)

        route.refresh_from_db()
        assert route.original is not None
        scale = line_length_m(geometry) / route.original["length_m"]
        expected = cut_profile(geometry, 1000.0 * scale, line_length_m(geometry))
        assert route.track_render is not None
        assert route.track_render["geometry"] == expected.geometry
        assert route.track_render["ascent_m"] == expected.ascent_m
        assert route.track_render["descent_m"] == expected.descent_m
        assert route.climb.ascent_m == expected.ascent_m

    def test_second_edit_inside_the_first_reads_the_current_render(self) -> None:
        """A walked cut is cut again from its own terrain."""
        route = _canonical_route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=1000.0)
        route.refresh_from_db()
        assert route.original is not None
        assert route.track_render is not None
        # The walk of the cut line landing, stood in for by the original's
        # record: any record with heights for these points will do.
        route.slope_samples = route.original["slope_samples"]
        route.save(update_fields=["slope_samples"])
        render = route.track_render
        current = dict(render)
        current["marker"] = True

        with (
            patch(_ENQUEUE),
            patch("apps.routes.services.edits.has_terrain_heights", return_value=True),
            patch("apps.routes.services.edits.interim_render") as interim,
        ):
            interim.return_value = current
            edit_route(route.user, route.uuid, side="end", cut_m=500.0)

        geometry, from_m, to_m = interim.call_args.args
        assert geometry == render["geometry"]
        assert from_m == 0.0
        assert to_m == pytest.approx(500.0, rel=1e-3)

    def test_no_terrain_draws_the_kept_points(self) -> None:
        """Without any terrain the kept points are the drawing."""
        route = _route()

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)

        route.refresh_from_db()
        assert route.track_render is not None
        assert route.track_render["geometry"] == route.points


class TestRefused:
    """Requests an edit cannot honour."""

    @pytest.mark.parametrize(
        "request_",
        [
            {},
            {"side": "middle", "cut_m": 100.0},
            {"side": "start", "cut_m": 0.0},
            {"side": "start", "cut_m": 5000.0},
            {"side": "start", "cut_m": float("nan")},
            {"side": "start", "cut_m": True},
            {"side": "start", "cut_m": "100"},
            {"side": "end", "cut_m": MIN_KEPT_M - 1},
            {"kept": [0.0, 100.0], "side": "start"},
            {"kept": [0.0]},
            {"kept": [-50.0, 500.0]},
            {"kept": [0.0, 99_999.0]},
            {"kept": [0.0, 1111.0]},
            {"kept": [0.0, 10**400]},
            {"kept": [[0.0, 10**400]]},
            {"side": "start", "cut_m": 10**400},
        ],
    )
    def test_bad_request(self, request_: dict[str, Any]) -> None:
        """Each is a RouteEditError, and the route is untouched."""
        route = _route()
        before = list(route.points)

        with patch(_ENQUEUE) as enqueue, pytest.raises(RouteEditError):
            edit_route(route.user, route.uuid, **request_)

        route.refresh_from_db()
        assert route.points == before
        assert route.original is None
        enqueue.assert_not_called()

    def test_another_users_route_is_not_found(self) -> None:
        """Owner-scoped: a stranger's uuid does not exist."""
        route = _route()

        with pytest.raises(Route.DoesNotExist):
            edit_route(UserFactory.create(), route.uuid, side="start", cut_m=100.0)


class TestRestore:
    """restore_route — the original back, and kept: it is never cleared."""

    def test_keeps_the_original(self) -> None:
        """The snapshot stays, with kept set to the whole line."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
        route.refresh_from_db()
        assert route.original is not None
        snapshot_points = route.original["points"]

        with patch(_ENQUEUE):
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        _assert_restored(route)
        assert route.original["points"] == snapshot_points

    def test_a_second_restore_succeeds(self) -> None:
        """It rewrites the same fields and raises nothing."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=400.0)
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        first = (list(route.points), route.distance_m, route.original)

        with patch(_ENQUEUE):
            result = restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert (list(route.points), route.distance_m, route.original) == first
        assert route.original is not None
        assert result.previous_kept == [0.0, pytest.approx(route.original["length_m"])]

    def test_a_restored_route_is_cut_again_from_the_same_original(self) -> None:
        """A later edit cuts the original the first edit snapshot."""
        route = _route()
        original_points = [list(point) for point in route.points]
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
            restore_route(route.user, route.uuid)
            edit_route(route.user, route.uuid, side="end", cut_m=500.0)

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["points"] == original_points
        assert route.original["kept"] == [[0.0, pytest.approx(500.0)]]
        assert is_trimmed(route)
        assert route.points[0] == original_points[0]

    def test_puts_the_original_back(self) -> None:
        """Every field the edit rewrote is the original's again."""
        route = _route()
        before = list(route.points)
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=400.0)

        with patch(_ENQUEUE) as enqueue:
            result = restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert result.previous_kept == [0.0, pytest.approx(400.0)]
        _assert_restored(route)
        assert route.points == before
        assert route.distance_m == 1200.0
        assert route.ascent_m == 100.0
        assert route.finished_at == datetime(2026, 3, 13, 11, 0, tzinfo=UTC)
        # Never walked before the edit, so it is walked now.
        enqueue.assert_called_once()

    def test_original_terrain_comes_back_without_a_walk(self) -> None:
        """A sampled original is drawn from its own record at once."""
        route = _canonical_route()
        record = route.slope_samples
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=1000.0)

        with patch(_ENQUEUE) as enqueue:
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.slope_samples == record
        assert route.track_render is not None
        assert "slope" in route.track_render
        enqueue.assert_not_called()

    @pytest.mark.parametrize(
        ("extra", "walked"), [({}, True), ({"steepest": [None]}, False)]
    )
    def test_an_original_without_the_40_m_figure_is_walked_for_it(
        self, settings: Any, extra: dict[str, Any], walked: bool
    ) -> None:
        """SNOW-1728: while its tileset is set, and only for a route."""
        settings.TERRAIN_MSA_TILE_URL = "https://tiles.example.test/{z}/{x}/{y}.png"
        route = _canonical_route()
        route.slope_samples = {**(route.slope_samples or {}), **extra}
        route.save(update_fields=["slope_samples"])
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=1000.0)

        with patch(_ENQUEUE) as enqueue:
            restore_route(route.user, route.uuid)

        assert enqueue.called is walked

    def test_factory_edited_route_restores(self) -> None:
        """The factory's trait is an original restore can read."""
        route = RouteFactory.create(edited=True)

        with patch(_ENQUEUE):
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.point_count == 4
        assert route.started_at == datetime(2026, 3, 13, 8, 30, tzinfo=UTC)

    def test_not_edited_refused(self) -> None:
        """There is no original to restore."""
        route = _route()

        with pytest.raises(RouteEditError):
            restore_route(route.user, route.uuid)


class TestRecordedFields:
    """What a cut clears that only the file could say, and Restore brings back."""

    def test_source_point_count_is_null_after_a_cut_and_back_on_restore(self) -> None:
        """It counts the file's coordinates, and the kept points are not those."""
        route = _route(source_point_count=500)
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)

        route.refresh_from_db()
        assert route.source_point_count is None
        assert route.original is not None
        assert route.original["source_point_count"] == 500

        with patch(_ENQUEUE):
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.source_point_count == 500

    def test_a_drawn_route_trims(self) -> None:
        """Waypoints with no heights cut like any other line."""
        points = [[7.0, 46.0 + index * 0.001, None] for index in range(11)]
        route = RouteFactory.create(
            points=points,
            point_count=len(points),
            source=Route.Source.DRAWN,
            ascent_m=None,
            descent_m=None,
            started_at=None,
            finished_at=None,
            source_point_count=None,
        )
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="end", cut_m=500.0)

        route.refresh_from_db()
        assert route.original is not None
        assert line_length_m(route.points) == pytest.approx(500.0, abs=0.1)
        assert all(point[2] is None for point in route.points)
        assert route.ascent_m is None
        assert route.descent_m is None


class TestReadersOfAnEditedRoute:
    """Every surface that reads the route reads the kept line; copies keep theirs."""

    DATE = datetime(2026, 3, 14, tzinfo=UTC).date()
    TIME = datetime(2026, 3, 14, 7, 30, tzinfo=UTC).time()

    def _edited(self) -> Route:
        """Return a meridian route with its first 300 m removed."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
        route.refresh_from_db()
        return route

    def test_the_gpx_export_is_the_kept_line(self) -> None:
        """Its trkpts are the cut points, and its desc says it was edited."""
        route = self._edited()

        document = build_gpx(route)
        parsed = parse_gpx(document.encode("utf-8"))

        assert [point[:2] for point in parsed.points] == [
            pytest.approx(point[:2], abs=1e-6) for point in route.points
        ]
        assert "Edited in Snowdesk: its owner removed its start or its end" in document

    def test_the_3d_follow_frames_the_kept_line(self, client: Client) -> None:
        """A share minted before the edit opens on the route as it is now."""
        route = _route()
        share = RouteShareFactory.create(route=route, created_by=route.user)
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=600.0)
        route.refresh_from_db()
        assert route.bounds is not None
        west, south, east, north = route.bounds

        response = client.get(f"/routes/s/{share.token}/3d/")

        centre = f"&at={(west + east) / 2:.5f},{(south + north) / 2:.5f},"
        assert centre in response["Location"]

    def test_an_unclaimed_share_draws_the_kept_line(self, client: Client) -> None:
        """The pending feature is the edited route's drawing."""
        route = _route()
        share = RouteShareFactory.create(route=route, created_by=route.user)
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
        route.refresh_from_db()
        assert route.track_render is not None
        assert client.get(f"/routes/s/{share.token}/").status_code == 302

        features = client.get("/routes/routes.geojson").json()["features"]

        assert len(features) == 1
        assert features[0]["properties"]["token"] == share.token
        assert features[0]["geometry"]["coordinates"] == route.track_render["geometry"]

    def test_a_trip_planned_after_the_edit_snapshots_the_kept_line(self) -> None:
        """create_trip copies the route as it is."""
        route = self._edited()

        trip = create_trip(
            route.user, route_uuid=route.uuid, date=self.DATE, start_time=self.TIME
        )

        assert trip.points == route.points
        assert trip.distance_m == route.distance_m

    def test_a_trip_planned_before_the_edit_keeps_its_line(self) -> None:
        """The trip's snapshot is never re-read from the route."""
        route = _route()
        before = [list(point) for point in route.points]
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=self.DATE, start_time=self.TIME
        )
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)

        trip.refresh_from_db()
        assert trip.points == before

    def test_a_share_claimed_before_the_edit_keeps_its_copy(self) -> None:
        """The claimer's copy is their own row; the sharer's edit leaves it."""
        route = _route()
        before = [list(point) for point in route.points]
        share = RouteShareFactory.create(route=route, created_by=route.user)
        copy = claim_route_share(UserFactory.create(), share.token)
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)

        copy.refresh_from_db()
        assert copy.points == before
        assert copy.original is None

    def test_a_share_claimed_after_the_edit_copies_the_kept_line(self) -> None:
        """The copy is the route as it now is, not its original."""
        route = self._edited()
        share = RouteShareFactory.create(route=route, created_by=route.user)

        copy = claim_route_share(UserFactory.create(), share.token)

        assert copy.points == route.points
        assert copy.distance_m == route.distance_m


def _tour_like(route: Route) -> Trip:
    """Return a tour holding exactly ``route``'s recorded fields (SNOW-1562)."""
    return TripFactory.create(
        tour=True,
        points=json.loads(json.dumps(route.points)),
        point_count=route.point_count,
        distance_m=route.distance_m,
        ascent_m=route.ascent_m,
        descent_m=route.descent_m,
        bounds=route.bounds,
        timing=json.loads(json.dumps(route.timing)),
        started_at=route.started_at,
        finished_at=route.finished_at,
        source_point_count=route.source_point_count,
    )


class TestTourParity:
    """SNOW-1562: a tour is edited as its twin route is."""

    _FIELDS = (
        "points",
        "point_count",
        "distance_m",
        "ascent_m",
        "descent_m",
        "bounds",
        "timing",
        "started_at",
        "finished_at",
        "source_point_count",
        "original",
    )

    def test_a_cut_writes_what_the_routes_cut_writes(self) -> None:
        """Same fields in, same fields out; the duration follows the times."""
        route = _timed_route()
        tour = _tour_like(route)
        walks: list[Any] = []

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
        result = edit_recording(
            Trip, tour.pk, enqueue_walk=walks.append, side="start", cut_m=300.0
        )

        route.refresh_from_db()
        tour.refresh_from_db()
        for field in self._FIELDS:
            assert getattr(tour, field) == getattr(route, field), field
        assert tour.duration == route.duration
        assert result.route.pk == tour.pk
        assert [walked.pk for walked in walks] == [tour.pk]

    def test_restore_puts_the_tour_back(self) -> None:
        """Restore rewrites the original's fields, as the route's does."""
        route = _timed_route()
        tour = _tour_like(route)
        before = [list(point) for point in tour.points]
        edit_recording(
            Trip, tour.pk, enqueue_walk=lambda _: None, side="end", cut_m=300.0
        )

        restore_recording(Trip, tour.pk, enqueue_walk=lambda _: None)

        tour.refresh_from_db()
        assert tour.points == before
        assert tour.duration == timedelta(minutes=10)

    def test_a_restored_tour_is_not_walked_for_the_40_m_figure(
        self, settings: Any
    ) -> None:
        """SNOW-1728: a tour never carries it, so its lack means nothing."""
        settings.TERRAIN_MSA_TILE_URL = "https://tiles.example.test/{z}/{x}/{y}.png"
        route = _canonical_route()
        tour = _tour_like(route)
        Trip.objects.filter(pk=tour.pk).update(slope_samples=route.slope_samples)
        edit_recording(
            Trip, tour.pk, enqueue_walk=lambda _: None, side="start", cut_m=1000.0
        )
        walks: list[Any] = []

        restore_recording(Trip, tour.pk, enqueue_walk=walks.append)

        assert walks == []

    def test_editing_one_tour_leaves_its_twin(self) -> None:
        """Two tours made from one file are two rows: a cut reaches one."""
        route = _timed_route()
        first, second = _tour_like(route), _tour_like(route)
        before = [list(point) for point in second.points]

        edit_recording(
            Trip, first.pk, enqueue_walk=lambda _: None, side="start", cut_m=300.0
        )

        second.refresh_from_db()
        assert second.points == before
        assert second.original is None

    def test_cutting_the_start_moves_the_day_and_start_time(self) -> None:
        """The tour's day and start are its new start in Zurich wall-clock.

        It starts at 23:58 in Zurich on the 13th, so a cut of a few minutes
        crosses midnight and the day moves with it.
        """
        route = _timed_route()
        tour = _tour_like(route)
        Trip.objects.filter(pk=tour.pk).update(
            started_at=datetime(2026, 3, 13, 22, 58, tzinfo=UTC),
            finished_at=datetime(2026, 3, 13, 23, 8, tzinfo=UTC),
        )

        edit_recording(
            Trip, tour.pk, enqueue_walk=lambda _: None, side="start", cut_m=300.0
        )

        tour.refresh_from_db()
        assert tour.started_at is not None
        local_start = tour.started_at.astimezone(ZoneInfo("Europe/Zurich"))
        assert tour.date == date(2026, 3, 14)
        assert tour.date == local_start.date()
        assert tour.start_time == local_start.time().replace(microsecond=0)


class TestKeptWindows:
    """SNOW-1732: an edit that keeps several windows, a gap between each."""

    def _leg(self) -> float:
        """Return one meridian leg's length, metres."""
        return line_length_m(_meridian(2))

    def test_a_window_list_keeps_a_line_with_a_gap(self) -> None:
        """One points array, ``breaks`` at the second window; no gap metres."""
        route = _route()
        leg = self._leg()
        length = line_length_m(route.points)
        windows = [[0.0, 2 * leg], [5 * leg, length]]

        with patch(_ENQUEUE) as enqueue:
            result = edit_route(route.user, route.uuid, kept=windows)

        route.refresh_from_db()
        assert route.breaks == [3]
        assert route.original is not None
        assert route.original["v"] == ORIGINAL_VERSION == 3
        assert route.original["kept"] == [
            [0.0, pytest.approx(2 * leg)],
            [pytest.approx(5 * leg), pytest.approx(length)],
        ]
        assert route.points == _meridian()[:3] + _meridian()[5:]
        # A gap adds no length, no climb and no share of the distance.
        kept_m = 2 * leg + (length - 5 * leg)
        assert line_length_m(route.points, route.breaks) == pytest.approx(kept_m)
        assert route.distance_m == pytest.approx(1200.0 * kept_m / length)
        assert route.ascent_m == pytest.approx(20.0 + 50.0)
        assert is_trimmed(route)
        assert (route.track_render or {})["breaks"] == [3]
        assert result.previous_kept == [0.0, pytest.approx(length)]
        enqueue.assert_called_once()

    def test_undo_sends_the_windows_back(self) -> None:
        """An edit from several windows answers them all for Undo."""
        route = _route()
        leg = self._leg()
        windows = [[0.0, 2 * leg], [5 * leg, 8 * leg]]
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, kept=windows)
            undo = edit_route(route.user, route.uuid, side="end", cut_m=leg)

        assert undo.previous_kept == [
            [0.0, pytest.approx(2 * leg)],
            [pytest.approx(5 * leg), pytest.approx(8 * leg)],
        ]
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, kept=undo.previous_kept)
        route.refresh_from_db()
        assert route.breaks == [3]

    def test_edit_route_after_a_choice_trims_the_kept_line(self) -> None:
        """A cut in kept metres: the first window goes, the second is cut."""
        route = _route()
        leg = self._leg()
        with patch(_ENQUEUE):
            edit_route(
                route.user, route.uuid, kept=[[0.0, 2 * leg], [5 * leg, 9 * leg]]
            )
            edit_route(route.user, route.uuid, side="start", cut_m=3 * leg)

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["kept"] == [
            [pytest.approx(6 * leg), pytest.approx(9 * leg)]
        ]
        assert route.breaks == []
        assert kept_window(route) == [pytest.approx(6 * leg), pytest.approx(9 * leg)]

    def test_restore_brings_back_the_whole_line(self) -> None:
        """No breaks, the original's points, kept as one whole window."""
        route = _route()
        before = [list(point) for point in route.points]
        leg = self._leg()
        with patch(_ENQUEUE):
            edit_route(
                route.user, route.uuid, kept=[[0.0, 2 * leg], [5 * leg, 8 * leg]]
            )
            result = restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.breaks == []
        assert route.points == before
        assert "breaks" not in (route.track_render or {})
        _assert_restored(route)
        assert len(result.previous_kept) == 2

    def test_a_timed_line_leaves_the_gaps_time_out(self) -> None:
        """Times keep their clock; the timing record and duration skip the gap."""
        route = _timed_route()
        leg = self._leg()
        with patch(_ENQUEUE):
            edit_route(
                route.user, route.uuid, kept=[[0.0, 2 * leg], [5 * leg, 8 * leg]]
            )

        route.refresh_from_db()
        assert [point[3] for point in route.points] == [0, 60, 120, 300, 360, 420, 480]
        assert route.started_at == datetime(2026, 3, 13, 9, 0, tzinfo=UTC)
        assert route.finished_at == datetime(2026, 3, 13, 9, 8, tzinfo=UTC)
        # 120 s and 180 s kept; the three minutes between them are not.
        assert route.duration == timedelta(seconds=300)
        assert route.timing is not None
        assert route.timing["pauses"] == []
        assert route.timing["gaps"] == [[300, 420]]

    def test_a_tours_duration_is_the_windows_sum(self) -> None:
        """A Trip stores its duration: the kept windows, not the span."""
        tour = _tour_like(_timed_route())
        leg = self._leg()
        edit_recording(
            Trip,
            tour.pk,
            enqueue_walk=lambda _: None,
            kept=[[0.0, 2 * leg], [5 * leg, 8 * leg]],
        )
        tour.refresh_from_db()
        assert tour.breaks == [3]
        assert tour.duration == timedelta(seconds=300)

    @pytest.mark.parametrize(
        "kept",
        [
            [[0.0, 300.0], [200.0, 500.0]],
            [[0.0, 300.0], [400.0, 400.0]],
            [[0.0, 300.0], "x"],
            [[0.0, 300.0], [400.0, 99999.0]],
        ],
    )
    def test_a_bad_window_list_is_refused(self, kept: Any) -> None:
        """Overlapping, empty, malformed or off-the-line windows."""
        route = _route()
        with pytest.raises(RouteEditError), patch(_ENQUEUE):
            edit_route(route.user, route.uuid, kept=kept)

    def test_the_interim_drawing_cuts_the_originals_terrain(self) -> None:
        """With heights, each window is cut from the original's terrain."""
        route = _canonical_route()
        length = line_length_m(route.points)
        with patch(_ENQUEUE):
            edit_route(
                route.user,
                route.uuid,
                kept=[[0.0, length / 3], [length / 2, length]],
            )
        route.refresh_from_db()
        render = route.track_render or {}
        assert render["breaks"]
        assert "slope" not in render
        assert render["ascent_m"] is not None


class TestVersionOneOriginal:
    """SNOW-1732: an original written before kept windows were a list."""

    def test_it_is_read_and_edited_again(self) -> None:
        """Its single pair is one window; the next edit writes version 2."""
        route = RouteFactory.create(edited_v1=True)
        assert route.original is not None
        (start, end) = route.original["kept"]
        assert kept_window(route) == [start, end]
        assert is_trimmed(route)

        with patch(_ENQUEUE):
            result = edit_route(route.user, route.uuid, side="end", cut_m=500.0)

        route.refresh_from_db()
        assert result.previous_kept == [start, end]
        assert route.original["v"] == ORIGINAL_VERSION
        assert route.original["kept"] == [[start, pytest.approx(start + 500.0)]]

    def test_restore_reads_it(self) -> None:
        """A Restore of a version-1 original is the whole line."""
        route = RouteFactory.create(edited_v1=True)
        with patch(_ENQUEUE):
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        _assert_restored(route)


class TestLateTerrainWalk:
    """SNOW-1732: an edit made before the first walk still gets its terrain."""

    def test_a_walk_of_the_originals_points_fills_it(self) -> None:
        """Restored before the walk lands: the walk fills both."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        assert route.original is not None
        assert route.original["slope_samples"] is None
        record = {
            "points": [[7.0, 46.0], [7.0, 46.01]],
            "segments": [{}],
            "heights": [1.0, 2.0],
        }

        with patch.object(slope_segments, "build_slope_samples", return_value=record):
            assert slope_segments._walk_and_store(route) == "sampled"

        route.refresh_from_db()
        assert route.original["slope_samples"] == record

    def test_a_walk_of_a_cut_leaves_the_original(self) -> None:
        """The cut's points are not the original's: nothing is copied."""
        route = _route()
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, side="start", cut_m=300.0)
        route.refresh_from_db()
        record = {
            "points": [[7.0, 46.0], [7.0, 46.01]],
            "segments": [{}],
            "heights": [1.0, 2.0],
        }
        with patch.object(slope_segments, "build_slope_samples", return_value=record):
            slope_segments._walk_and_store(route)
        route.refresh_from_db()
        assert route.original is not None
        assert route.original["slope_samples"] is None


class TestCopiesOfAKeptLine:
    """SNOW-1732: Plan again and a claimed share keep the gaps."""

    def _gapped(self) -> Route:
        """Return a route edited to two windows."""
        route = _route()
        leg = line_length_m(_meridian(2))
        with patch(_ENQUEUE):
            edit_route(
                route.user, route.uuid, kept=[[0.0, 2 * leg], [5 * leg, 8 * leg]]
            )
        route.refresh_from_db()
        return route

    def test_a_trip_planned_from_it_keeps_its_breaks(self) -> None:
        """The snapshot carries ``breaks``; its render is drawn in stretches."""
        route = self._gapped()
        trip = create_trip(
            route.user,
            route_uuid=route.uuid,
            date=date(2026, 3, 20),
            start_time=datetime(2026, 3, 20, 8, 0).time(),
        )
        assert trip.breaks == route.breaks
        assert (trip.track_render or {})["breaks"] == (route.track_render or {})[
            "breaks"
        ]

    def test_a_claimed_share_keeps_its_breaks(self) -> None:
        """The claimer's copy is the same line, gaps and all."""
        route = self._gapped()
        share = RouteShareFactory.create(route=route, created_by=route.user)
        claimer = UserFactory.create()
        copy = claim_route_share(claimer, share.token)
        assert copy.breaks == route.breaks
        assert (copy.track_render or {})["breaks"] == [3]


def _day_points(*, timed: bool, heights: bool = True) -> list[list[Any]]:
    """Return a day on one meridian: lift up, ski down, skin up, ski down.

    Points about 22 m apart, ten seconds each when timed: 300 m up by
    lift, 300 m down, 200 m up on skins, 200 m down.
    """
    height = 2000.0
    points: list[list[Any]] = [[7.0, 46.0, height]]
    for count, climb in ((30, 300.0), (30, -300.0), (30, 200.0), (30, -200.0)):
        for _ in range(count):
            height += climb / count
            points.append([7.0, 46.0 + 0.0002 * len(points), round(height, 1)])
    if not heights:
        for point in points:
            point[2] = None
    if timed:
        for index, point in enumerate(points):
            point.append(index * 10)
    return points


def _day_route(*, timed: bool = True, **fields: Any) -> Route:
    """Return an uploaded day, its lift ride in the timing record when timed."""
    points = _day_points(timed=timed, heights=fields.pop("heights", True))
    start = datetime(2026, 3, 13, 8, 0, tzinfo=UTC)
    return RouteFactory.create(
        points=points,
        point_count=len(points),
        distance_m=line_length_m(points),
        ascent_m=500.0,
        descent_m=500.0,
        started_at=start if timed else None,
        finished_at=start + timedelta(seconds=10 * (len(points) - 1))
        if timed
        else None,
        timing={"lifts": [[0, 300, "chairlift"]]} if timed else None,
        **fields,
    )


def _legs(route: Route) -> list[dict[str, Any]]:
    """Return the pieces Edit recording lists for a route, re-read."""
    route.refresh_from_db()
    pieces: list[dict[str, Any]] = recording_legs(route)["pieces"]
    return pieces


def _orig(route: Route) -> dict[str, Any]:
    """Return a route's original, which an edit has written."""
    assert route.original is not None
    original: dict[str, Any] = route.original
    return original


def _render(route: Route) -> dict[str, Any]:
    """Return a route's render, which the edit has written."""
    assert route.track_render is not None
    render: dict[str, Any] = route.track_render
    return render


def _timing(route: Route) -> dict[str, Any]:
    """Return a route's timing record, which the edit has written."""
    assert route.timing is not None
    timing: dict[str, Any] = route.timing
    return timing


def _save(route: Route, **body: Any) -> Any:
    """Save an Edit recording change, the walk and the naming stubbed."""
    with patch(_ENQUEUE), patch(_KINDS):
        return edit_route(route.user, route.uuid, **body)


def _whole(route: Route) -> list[float]:
    """Return a route's whole original as one kept window."""
    return [0.0, line_length_m(route.points)]


_KINDS = "apps.routes.services.edits.enqueue_lift_kinds"


class TestRecordingLegs:
    """SNOW-1741: the pieces Edit recording lists."""

    def test_a_timed_day_lists_its_lift_and_legs(self) -> None:
        """Lift, descent, climb, descent: the detected ride is a lift piece."""
        route = _day_route()

        answer = recording_legs(route)

        assert answer["ready"] is True
        assert answer["timed"] is True
        assert answer["edited"] is False
        assert answer["marks"] == {
            "lifts_added": [],
            "lifts_removed": [],
            "joins": [],
        }
        kinds = [piece["kind"] for piece in answer["pieces"]]
        assert kinds == ["lift", "descent", "climb", "descent"]
        lift = answer["pieces"][0]
        assert lift["lift"]["source"] == "detected"
        assert lift["lift"]["kind"] == "chairlift"
        assert [piece["kind"] for piece in lift["under"]] == ["climb"]
        assert all(piece["kept"] for piece in answer["pieces"])
        # Swiss wall-clock: 08:00 UTC is 09:00 in March, plus ~5 minutes.
        assert answer["pieces"][1]["start"] == "09:05"
        assert answer["pieces"][1]["duration_s"] > 0
        assert answer["kept"] == [_whole(route)]

    def test_an_untimed_day_lists_climbs_and_descents(self) -> None:
        """No times: no lift, and no start."""
        route = _day_route(timed=False)

        answer = recording_legs(route)

        assert answer["timed"] is False
        assert [piece["kind"] for piece in answer["pieces"]] == [
            "climb",
            "descent",
            "climb",
            "descent",
        ]
        assert answer["pieces"][0]["start"] is None

    def test_no_heights_is_not_ready(self) -> None:
        """A file without heights waits for its terrain walk."""
        answer = recording_legs(_day_route(timed=False, heights=False))

        assert answer["ready"] is False
        assert answer["pieces"] == []

    def test_only_a_recording_offers_it(self) -> None:
        """An upload and a trip's file are recordings; a drawn line is not."""
        assert is_recording(_route()) is True
        assert is_recording(_route(source=Route.Source.DRAWN)) is False
        assert is_recording(TripFactory.create(tour=True)) is True
        assert is_recording(TripFactory.create()) is False


class TestCleanMarks:
    """SNOW-1741: the marks contract, checked on the way in."""

    def _original(self, *, timed: bool = True) -> dict[str, Any]:
        """Return the snapshot a first save of a day would write."""
        return snapshot(_day_route(timed=timed))

    def test_none_is_no_marks(self) -> None:
        """Left out, there are no marks."""
        assert clean_marks(None, self._original()) == empty_marks()

    def test_well_formed_marks_are_rounded_and_kept(self) -> None:
        """Positions are placed to 0.1 m; a kind is kept, a missing one null."""
        original = self._original()
        marks = {
            "lifts_added": [[700.04, 900.0], [1200.0, 1400.0, "gondola"]],
            "lifts_removed": [[0.0, 650.0]],
            "joins": [1000.06],
        }

        cleaned = clean_marks(marks, original)

        assert cleaned == {
            "lifts_added": [[700.0, 900.0, None], [1200.0, 1400.0, "gondola"]],
            "lifts_removed": [[0.0, 650.0]],
            "joins": [1000.1],
        }

    @pytest.mark.parametrize(
        "marks",
        [
            "lifts",
            {"lifts": []},
            {"joins": "1"},
            {"joins": [500.0, 400.0]},
            {"joins": [-50.0]},
            {"joins": [True]},
            {"lifts_added": [[900.0, 700.0]]},
            {"lifts_added": [[700.0, 700.5]]},
            {"lifts_added": [[700.0, 900.0], [800.0, 1000.0]]},
            {"lifts_added": [[700.0, 900.0, 7]]},
            {"lifts_added": [[700.0]]},
            {"lifts_added": [[700.0, 1e9]]},
            {"lifts_removed": [[float("nan"), 10.0]]},
            {"lifts_added": [[700.0, 10**400]]},
            {"lifts_removed": [[10**400, 10.0]]},
            {"joins": [10**400]},
            {"joins": list(range(1, 202))},
        ],
    )
    def test_a_mark_off_the_contract_is_refused(self, marks: Any) -> None:
        """Unknown keys, disorder, overlap, off the line, too many."""
        with pytest.raises(RouteEditError):
            clean_marks(marks, self._original())

    def test_an_added_lift_over_a_live_ride_is_refused(self) -> None:
        """A detected ride still in force cannot be marked again."""
        with pytest.raises(RouteEditError):
            clean_marks({"lifts_added": [[100.0, 300.0]]}, self._original())

    def test_an_added_lift_over_a_removed_ride_is_taken(self) -> None:
        """Once the ride is turned back into runs, it may be marked anew."""
        original = self._original()
        ride = detected_rides(original)[0]
        marks = {
            "lifts_added": [[100.0, 300.0]],
            "lifts_removed": [[ride["from_m"], ride["to_m"]]],
        }

        assert clean_marks(marks, original)["lifts_added"] == [[100.0, 300.0, None]]

    def test_an_unknown_lift_kind_from_the_client_is_dropped(self) -> None:
        """A kind no lift is named, and none stored for the range, is null."""
        marks = {"lifts_added": [[700.0, 900.0, "teleporter"]]}

        cleaned = clean_marks(marks, self._original())

        assert cleaned["lifts_added"] == [[700.0, 900.0, None]]

    def test_the_stored_kind_for_the_same_range_is_kept(self) -> None:
        """A kind the original already holds for the range comes back."""
        original = {
            **self._original(),
            "marks": {
                "lifts_added": [[700.0, 900.0, "funicular"]],
                "lifts_removed": [],
                "joins": [],
            },
        }

        same = clean_marks({"lifts_added": [[700.2, 900.0, "funicular"]]}, original)
        moved = clean_marks({"lifts_added": [[750.0, 900.0, "funicular"]]}, original)

        assert same["lifts_added"] == [[700.2, 900.0, "funicular"]]
        assert moved["lifts_added"] == [[750.0, 900.0, None]]


class TestMarks:
    """SNOW-1741: Lift, Run, Combine and Hide, saved as marks and windows."""

    def _descent_m(self, route: Route) -> tuple[float, float]:
        """Return the first descent's range, metres along the original."""
        piece = next(p for p in _legs(route) if p["kind"] == "descent")
        return piece["from_m"], piece["to_m"]

    def test_adding_a_lift_to_a_timed_day(self) -> None:
        """A descent marked as a lift is ridden: out of the climb and drop."""
        route = _day_route()
        before = (route.ascent_m or 0.0, route.descent_m or 0.0)
        start, end = self._descent_m(route)

        with patch(_ENQUEUE), patch(_KINDS) as kinds:
            result = edit_route(
                route.user,
                route.uuid,
                kept=[_whole(route)],
                marks={"lifts_added": [[start, end, None]]},
            )

        route.refresh_from_db()
        assert result.previous_marks == empty_marks()
        assert route.original is not None
        assert _orig(route)["marks"]["lifts_added"] == [[start, end, None]]
        # The stored ride is untouched; the live record carries both.
        assert _orig(route)["timing"]["lifts"] == [[0, 300, "chairlift"]]
        assert len(_timing(route)["lifts"]) == 2
        assert _timing(route)["lifts_checked"] is False
        kinds.assert_called_once()
        assert route.descent_m is not None
        assert route.descent_m < before[1] - 250
        assert len(_render(route)["lift_ranges"]) == 2
        assert [p["kind"] for p in _legs(route)][:2] == ["lift", "lift"]
        assert _legs(route)[1]["lift"]["source"] == "added"

    def test_adding_a_lift_to_an_untimed_day(self) -> None:
        """An untimed line's lift is a range in metres: lift_ranges."""
        route = _day_route(timed=False)
        start, end = self._descent_m(route)

        _save(route, kept=[_whole(route)], marks={"lifts_added": [[start, end, None]]})

        route.refresh_from_db()
        assert _timing(route)["lift_ranges"] == [
            {"from_m": start, "to_m": end, "kind": None, "duration_s": None}
        ]
        assert route.descent_m is not None and route.descent_m < 250
        assert len(_render(route)["lift_ranges"]) == 1
        assert [p["kind"] for p in _legs(route)] == [
            "climb",
            "lift",
            "climb",
            "descent",
        ]

    def test_turning_a_detected_lift_into_runs(self) -> None:
        """Run removes the ride: its climb counts again, the record keeps it."""
        route = _day_route()
        ride = detected_rides(snapshot(route))[0]

        _save(
            route,
            kept=[_whole(route)],
            marks={"lifts_removed": [[ride["from_m"], ride["to_m"]]]},
        )

        route.refresh_from_db()
        assert _timing(route)["lifts"] == []
        assert _orig(route)["timing"]["lifts"] == [[0, 300, "chairlift"]]
        assert route.ascent_m is not None and route.ascent_m > 450
        assert _render(route).get("lift_ranges") in (None, [])
        assert _legs(route)[0]["kind"] == "climb"

    def test_a_marks_only_save_keeps_the_terrain(self) -> None:
        """The line is unchanged: its terrain record stays, no walk queued."""
        route = _canonical_route()
        record = route.slope_samples
        pieces = recording_legs(route)["pieces"]
        target = next(p for p in pieces if p["kind"] == "descent")

        with patch(_ENQUEUE) as walk, patch(_KINDS):
            edit_route(
                route.user,
                route.uuid,
                kept=[[0.0, recording_legs(route)["length_m"]]],
                marks={"lifts_added": [[target["from_m"], target["to_m"], None]]},
            )

        route.refresh_from_db()
        # The first save snapshots the original.
        assert route.original is not None
        assert _orig(route)["slope_samples"] == record
        assert route.slope_samples == record
        assert route.points == _orig(route)["points"]
        walk.assert_not_called()

    def test_a_save_that_changes_nothing_is_refused(self) -> None:
        """The whole line and no marks, never edited: nothing to save."""
        route = _day_route()

        with pytest.raises(RouteEditError, match="removes nothing"):
            _save(route, kept=[_whole(route)], marks=empty_marks())

    def test_a_save_that_hides_everything_is_refused(self) -> None:
        """No window kept is no line."""
        route = _day_route()

        with pytest.raises(RouteEditError):
            _save(route, kept=[], marks=empty_marks())

    def test_hiding_and_showing_a_middle_leg(self) -> None:
        """Hide leaves a gap; Show brings the whole line back with its marks."""
        route = _day_route()
        pieces = _legs(route)
        climb = pieces[2]
        whole = _whole(route)
        joins = {"joins": [climb["from_m"]]}

        _save(
            route,
            kept=[[0.0, climb["from_m"]], [climb["to_m"], whole[1]]],
            marks=joins,
        )
        route.refresh_from_db()
        assert route.breaks and len(route.breaks) == 1
        assert [p["kept"] for p in _legs(route)] == [True, True, False, True]
        assert _orig(route)["marks"]["joins"] == [climb["from_m"]]

        _save(route, kept=[whole], marks=joins)
        route.refresh_from_db()
        assert route.breaks == []
        assert all(p["kept"] for p in _legs(route))
        # Joins survive Hide and Show alike.
        assert _orig(route)["marks"]["joins"] == [climb["from_m"]]

    def test_joins_survive_lift_run_and_trim(self) -> None:
        """A join is kept through a Lift, a Run and a trim of the end."""
        route = _day_route(timed=False)
        pieces = _legs(route)
        join = pieces[2]["from_m"]
        start, end = pieces[1]["from_m"], pieces[1]["to_m"]
        whole = _whole(route)

        _save(
            route,
            kept=[whole],
            marks={"lifts_added": [[start, end, None]], "joins": [join]},
        )
        _save(route, kept=[[0.0, pieces[2]["to_m"]]], marks=None)
        route.refresh_from_db()
        assert _orig(route)["marks"]["joins"] == [join]
        assert _orig(route)["marks"]["lifts_added"] == [[start, end, None]]

        _save(route, kept=[[0.0, pieces[2]["to_m"]]], marks={"joins": [join]})
        route.refresh_from_db()
        assert _orig(route)["marks"] == {
            "lifts_added": [],
            "lifts_removed": [],
            "joins": [join],
        }

    def test_an_untimed_added_lift_is_named_after_a_trim(self) -> None:
        """A hidden end leaves the added lift waiting for its kind."""
        route = _day_route(timed=False)
        start, end = self._descent_m(route)

        _save(
            route,
            kept=[[0.0, _whole(route)[1] - 50]],
            marks={"lifts_added": [[start, end, None]]},
        )

        route.refresh_from_db()
        assert _timing(route)["lifts_checked"] is False
        assert needs_lift_kinds(route.timing) is True

    def test_a_drawn_route_holds_no_marks(self) -> None:
        """Marks are for a recording; a drawn line refuses them, untouched."""
        route = _route(source=Route.Source.DRAWN)
        whole = [0.0, line_length_m(route.points)]

        with pytest.raises(RouteEditError, match="recording"):
            _save(route, kept=[whole], marks={"joins": [500.0]})

        route.refresh_from_db()
        assert route.original is None

    def test_marks_survive_a_later_cut(self) -> None:
        """Edit route's side-and-cut keeps the marks the original holds."""
        route = _day_route(timed=False)
        start, end = self._descent_m(route)
        marks = {"lifts_added": [[start, end, None]]}
        _save(route, kept=[_whole(route)], marks=marks)

        _save(route, side="end", cut_m=line_length_m(route.points) - 200)

        route.refresh_from_db()
        assert _orig(route)["marks"]["lifts_added"] == [[start, end, None]]
        assert _timing(route)["lift_ranges"][0]["from_m"] == pytest.approx(start)

    def test_a_removal_that_names_no_ride_is_dropped(self) -> None:
        """Re-detection moved the ride: the stale removal goes on the next save."""
        route = _day_route()
        ride = detected_rides(snapshot(route))[0]
        _save(
            route,
            kept=[_whole(route)],
            marks={"lifts_removed": [[ride["from_m"], ride["to_m"]]]},
        )
        route.refresh_from_db()
        original = _orig(route)
        original["timing"] = {"lifts": [[0, 200, "chairlift"]]}
        Route.objects.filter(pk=route.pk).update(original=original)
        route.refresh_from_db()

        assert recording_legs(route)["marks"]["lifts_removed"] == []
        _save(route, kept=[[0.0, _whole(route)[1] - 50]], marks=None)
        route.refresh_from_db()
        assert _orig(route)["marks"]["lifts_removed"] == []

    def test_restore_clears_marks_and_undo_brings_them_back(self) -> None:
        """Restore is the original with no marks; Undo is kept and marks."""
        route = _day_route(timed=False)
        start, end = self._descent_m(route)
        marks = {"lifts_added": [[start, end, None]], "lifts_removed": [], "joins": []}
        _save(route, kept=[[0.0, end]], marks=marks)

        with patch(_ENQUEUE), patch(_KINDS):
            result = restore_route(route.user, route.uuid)
        route.refresh_from_db()
        assert _orig(route)["marks"] == empty_marks()
        assert route.timing is None
        assert result.previous_marks == marks

        _save(route, kept=result.previous_kept, marks=result.previous_marks)
        route.refresh_from_db()
        assert _orig(route)["marks"] == marks
        assert _orig(route)["kept"] == [[0.0, end]]

    def test_a_version_two_original_reads_as_no_marks(self) -> None:
        """An original from before marks has none, and is edited as before."""
        route = _day_route()
        _save(route, kept=[[0.0, 1000.0]])
        route.refresh_from_db()
        original = {**_orig(route), "v": 2}
        del original["marks"]
        Route.objects.filter(pk=route.pk).update(original=original)
        route.refresh_from_db()

        assert original_marks(route.original) == empty_marks()
        assert recording_legs(route)["marks"] == empty_marks()
        result = _save(route, kept=[[0.0, 900.0]])
        assert result.previous_marks == empty_marks()
        route.refresh_from_db()
        assert _orig(route)["v"] == ORIGINAL_VERSION


def _gap_day(**fields: Any) -> Route:
    """Return the gap day stored as an upload saved before PR #2080."""
    points = gap_day_points()
    start = datetime(2026, 12, 15, 9, 33, tzinfo=UTC)
    fields.setdefault("started_at", start)
    fields.setdefault("finished_at", start + timedelta(seconds=points[-1][3]))
    return RouteFactory.create(
        points=points,
        point_count=len(points),
        distance_m=line_length_m(points),
        ascent_m=563.0,
        descent_m=540.0,
        timing=gap_day_timing(),
        **fields,
    )


def _add(route: Route) -> tuple[int, MagicMock, MagicMock]:
    """Run add_missed_rides on a route; return the count and the two queues."""
    walk, kinds = MagicMock(), MagicMock()
    result = add_missed_rides(Route, route.pk, enqueue_walk=walk, enqueue_kinds=kinds)
    route.refresh_from_db()
    return result.added, walk, kinds


def _times_of(timing: dict[str, Any]) -> list[list[Any]]:
    """Return each ride's ``[t_from, t_to, kind]``."""
    return [ride[:3] for ride in timing["lifts"]]


class TestMissedRides:
    """SNOW-1740: a saved day gets back the lift it missed in a signal gap."""

    def test_the_check_finds_the_gap_ride_and_writes_nothing(self) -> None:
        """Read-only: one ride, 660 s to 903 s, and the row unchanged."""
        route = _gap_day()
        (found,) = missed_lifts(route)
        assert found["ride"][:2] == MISSED
        assert found["from_m"] == pytest.approx(1110.0, abs=2.0)
        assert found["to_m"] == pytest.approx(1930.0, abs=2.0)
        route.refresh_from_db()
        assert _times_of(_timing(route)) == [STORED_RIDE]

    def test_a_route_never_edited_gets_the_ride_live(self) -> None:
        """No original written; timing, climb, drop and render rewritten."""
        route = _gap_day()
        stored = list(_timing(route)["lifts"][0])

        added, walk, kinds = _add(route)

        assert added == 1
        assert route.original is None
        assert _times_of(_timing(route)) == [STORED_RIDE, [*MISSED, None]]
        assert _timing(route)["lifts"][0] == stored
        assert _timing(route)["lifts_checked"] is False
        assert _timing(route)["gaps"] == [GAP]
        assert route.ascent_m is not None and route.ascent_m < 50.0
        assert len(_render(route)["lift_ranges"]) == 2
        kinds.assert_called_once()
        walk.assert_not_called()
        assert needs_lift_kinds(route.timing)

    def test_a_second_run_changes_nothing(self) -> None:
        """The ride now overlaps a stored one: nothing to add, nothing written."""
        route = _gap_day()
        _add(route)
        before = (route.timing, route.ascent_m, route.track_render, route.updated_at)

        added, walk, kinds = _add(route)

        assert added == 0
        assert (
            route.timing,
            route.ascent_m,
            route.track_render,
            route.updated_at,
        ) == before
        walk.assert_not_called()
        kinds.assert_not_called()

    def test_a_marks_only_route_keeps_its_marks(self) -> None:
        """The ride joins the original; the live line keeps the chair removed."""
        route = _gap_day()
        ride = detected_rides(snapshot(route))[0]
        removed = [[ride["from_m"], ride["to_m"]]]
        _save(route, kept=[_whole(route)], marks={"lifts_removed": removed})
        route.refresh_from_db()

        added, _walk, _kinds = _add(route)

        assert added == 1
        assert _times_of(_orig(route)["timing"]) == [STORED_RIDE, [*MISSED, None]]
        assert _orig(route)["marks"]["lifts_removed"] == removed
        assert _times_of(_timing(route)) == [[*MISSED, None]]
        assert len(_render(route)["lift_ranges"]) == 1

    def test_a_windowed_route_keeps_its_windows(self) -> None:
        """A hidden leg stays hidden; the ride in a kept window is drawn."""
        route = _gap_day()
        windows = [[0.0, 600.0], [1000.0, _whole(route)[1]]]
        _save(route, kept=windows)
        route.refresh_from_db()
        points_before = route.points

        added, walk, kinds = _add(route)

        assert added == 1
        assert _orig(route)["kept"] == windows
        assert route.points == points_before
        assert [ride[2] for ride in _timing(route)["lifts"]] == ["chairlift", None]
        assert _times_of(_orig(route)["timing"])[1] == [*MISSED, None]
        assert route.ascent_m is not None and route.ascent_m < 50.0
        kinds.assert_called_once()
        walk.assert_called_once()

    def test_a_ride_in_a_hidden_stretch_changes_the_original_alone(self) -> None:
        """The kept line is untouched; Restore brings the day back with the ride."""
        route = _gap_day()
        windows = [[0.0, 1000.0], [2000.0, _whole(route)[1]]]
        _save(route, kept=windows)
        route.refresh_from_db()
        live = (route.points, route.timing, route.ascent_m, route.track_render)

        added, walk, kinds = _add(route)

        assert added == 1
        assert (route.points, route.timing, route.ascent_m, route.track_render) == (
            live
        )
        assert _times_of(_orig(route)["timing"])[1] == [*MISSED, None]
        assert _orig(route)["ascent_m"] < 50.0
        walk.assert_not_called()
        kinds.assert_called_once()

        with patch(_ENQUEUE), patch(_KINDS):
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        assert _times_of(_timing(route)) == [STORED_RIDE, [*MISSED, None]]
        assert route.ascent_m == _orig(route)["ascent_m"]

    def test_restore_keeps_the_added_ride(self) -> None:
        """A windowed day restored after the run still rides the cable car."""
        route = _gap_day()
        _save(route, kept=[[0.0, 600.0], [1000.0, _whole(route)[1]]])
        _add(route)

        with patch(_ENQUEUE), patch(_KINDS):
            restore_route(route.user, route.uuid)
        route.refresh_from_db()

        assert _times_of(_timing(route)) == [STORED_RIDE, [*MISSED, None]]

    def test_a_stretch_marked_a_lift_is_left_alone(self) -> None:
        """The owner marked the cable car by hand: nothing is added."""
        route = _gap_day()
        (found,) = missed_lifts(route)
        mark = [found["from_m"], found["to_m"], "cable_car"]
        _save(route, kept=[_whole(route)], marks={"lifts_added": [mark]})
        route.refresh_from_db()
        original = route.original

        assert missed_lifts(route) == []
        added, _walk, _kinds = _add(route)
        assert added == 0
        assert route.original == original

    def test_a_ride_turned_back_into_runs_is_left_alone(self) -> None:
        """A stored ride the owner removed is not found again."""
        route = _gap_day()
        (found,) = missed_lifts(route)
        timing = {**_timing(route), "lifts": [STORED_RIDE, found["ride"][:2]]}
        Route.objects.filter(pk=route.pk).update(timing=timing)
        route.refresh_from_db()
        gondola = detected_rides(snapshot(route))[1]
        removed = [[gondola["from_m"], gondola["to_m"]]]
        _save(route, kept=[_whole(route)], marks={"lifts_removed": removed})
        route.refresh_from_db()

        added, _walk, _kinds = _add(route)

        assert added == 0
        assert _orig(route)["marks"]["lifts_removed"] == removed

    def test_an_untimed_line_and_a_drawn_route_add_nothing(self) -> None:
        """No times to judge a gap by; a drawn line is not a recording."""
        untimed = _gap_day(started_at=None, finished_at=None)
        drawn = _gap_day(source=Route.Source.DRAWN)
        assert missed_lifts(untimed) == []
        assert _add(untimed)[0] == 0
        assert _add(drawn)[0] == 0
        assert drawn.original is None

    def test_windows_that_no_longer_cut_are_an_edit_error(self) -> None:
        """A cut that fails writes nothing and says why."""
        route = _gap_day()
        _save(route, kept=[[0.0, 600.0], [1000.0, _whole(route)[1]]])
        route.refresh_from_db()
        original = route.original
        with (
            patch("apps.routes.services.edits.cut_windows", side_effect=TrimError("x")),
            pytest.raises(RouteEditError),
        ):
            _add(route)
        route.refresh_from_db()
        assert route.original == original

    def test_on_written_gets_the_written_row(self) -> None:
        """The derived record is built from the row as just written."""
        route = _gap_day()
        on_written = MagicMock()
        result = add_missed_rides(
            Route,
            route.pk,
            enqueue_walk=MagicMock(),
            enqueue_kinds=MagicMock(),
            on_written=on_written,
        )
        assert result.added == 1
        on_written.assert_called_once()
        written = on_written.call_args.args[0]
        route.refresh_from_db()
        assert written.timing == route.timing

    def test_on_written_shares_the_write_transaction(self) -> None:
        """A failure in it rolls the write back, so it ran inside the lock."""
        route = _gap_day()
        before = route.timing
        with pytest.raises(RuntimeError):
            add_missed_rides(
                Route,
                route.pk,
                enqueue_walk=MagicMock(),
                enqueue_kinds=MagicMock(),
                on_written=MagicMock(side_effect=RuntimeError("pace")),
            )
        route.refresh_from_db()
        assert route.timing == before

    def test_on_written_is_not_called_when_nothing_was_missed(self) -> None:
        """No write, no derived record."""
        route = _gap_day()
        _add(route)
        on_written = MagicMock()
        add_missed_rides(
            Route,
            route.pk,
            enqueue_walk=MagicMock(),
            enqueue_kinds=MagicMock(),
            on_written=on_written,
        )
        on_written.assert_not_called()

    def test_a_deleted_route_is_not_found(self) -> None:
        """The row went between the command and the task."""
        route = _gap_day()
        pk = route.pk
        route.delete()
        with pytest.raises(Route.DoesNotExist):
            add_missed_rides(
                Route, pk, enqueue_walk=MagicMock(), enqueue_kinds=MagicMock()
            )


class TestCleanStretches:
    """SNOW-1743: Save as line's stretches, checked on the way in."""

    def test_good_stretches_are_rounded(self) -> None:
        """Ascending, apart, inside the line: kept, to 0.1 m."""
        assert clean_stretches([[0.04, 100.06], [200, 300]], 1000.0) == [
            [0.0, 100.1],
            [200.0, 300.0],
        ]

    def test_an_end_a_hair_past_the_line_is_clamped(self) -> None:
        """Within a metre of either end is the end."""
        assert clean_stretches([[-0.5, 1000.5]], 1000.0) == [[0.0, 1000.0]]

    @pytest.mark.parametrize(
        "stretches",
        [
            None,
            [],
            "0,100",
            [[0, 100, 200]],
            [[200, 300], [0, 100]],
            [[0, 200], [100, 300]],
            [[0, 2000]],
            [[-50, 100]],
            [[100, 100]],
            [[300, 200]],
            [[0, float("nan")]],
            [[0, float("inf")]],
            [[True, 100]],
            [["0", "100"]],
        ],
    )
    def test_a_bad_value_is_refused(self, stretches: Any) -> None:
        """Unsorted, overlapping, off the line, empty, not finite: refused."""
        with pytest.raises(RouteEditError):
            clean_stretches(stretches, 1000.0)

    def test_too_many_are_refused(self) -> None:
        """At most MAX_STRETCHES."""
        many = [[i * 2.0, i * 2.0 + 1.0] for i in range(MAX_STRETCHES + 1)]
        with pytest.raises(RouteEditError):
            clean_stretches(many, 10_000.0)
        assert len(clean_stretches(many[:-1], 10_000.0)) == MAX_STRETCHES


class TestLineIsRecorded:
    """SNOW-1743: a line with a recorded time offers no Share line."""

    def test_a_timed_trip_and_a_timed_route_are_recorded(self) -> None:
        """Each carries started_at."""
        assert line_is_recorded(TripFactory.create(tour=True)) is True
        assert line_is_recorded(_day_route()) is True

    def test_untimed_lines_are_not(self) -> None:
        """An untimed upload, drawn, SAC, a saved part and a plan."""
        assert line_is_recorded(_day_route(timed=False)) is False
        untimed = {"started_at": None, "finished_at": None}
        assert line_is_recorded(_route(source=Route.Source.DRAWN, **untimed)) is False
        assert (
            line_is_recorded(_route(source=Route.Source.SKI_TOUR, **untimed)) is False
        )
        part = _route(source=Route.Source.RECORDING_PART, **untimed)
        assert line_is_recorded(part) is False
        assert is_recording(part) is False
        assert line_is_recorded(TripFactory.create()) is False
