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
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.test import Client

from apps.routes.models import Route
from apps.routes.services import slope_segments
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.edits import (
    MIN_KEPT_M,
    ORIGINAL_VERSION,
    RouteEditError,
    edit_recording,
    edit_route,
    is_recording,
    is_trimmed,
    kept_window,
    recording_runs,
    restore_recording,
    restore_route,
)
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.gpx_export import build_gpx
from apps.routes.services.shares import claim_route_share
from apps.trips.models import Trip
from apps.trips.services.trips import create_trip
from tests.factories import RouteFactory, RouteShareFactory, TripFactory, UserFactory
from track.render import is_current
from track.terrain_heights import terrain_points
from track.trim import cut_line, cut_profile, line_length_m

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
        assert route.original["v"] == ORIGINAL_VERSION == 2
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
        assert route.original["v"] == 2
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


class TestChooseRuns:
    """SNOW-1732: the runs a recording offers, and keeping some of them."""

    def test_a_timed_day_never_offers_its_lift(self) -> None:
        """Descent, climb, descent: the lift up is not a run."""
        route = _day_route()

        answer = recording_runs(route)

        assert answer["ready"] is True
        assert answer["timed"] is True
        assert [run["kind"] for run in answer["runs"]] == [
            "descent",
            "climb",
            "descent",
        ]
        assert [run["number"] for run in answer["runs"]] == [1, 1, 2]
        # Nothing edited yet: every run is kept.
        assert all(run["kept"] for run in answer["runs"])
        # So the chooser can tell keeping the whole original (no change).
        assert answer["edited"] is False
        assert answer["length_m"] > 0
        # Swiss wall-clock: 08:00 UTC is 09:00 in March, plus ~5 minutes.
        assert answer["runs"][0]["start"] == "09:05"
        assert answer["runs"][0]["duration_s"] > 0

    def test_an_untimed_day_offers_climbs_and_descents(self) -> None:
        """No times: no lift, so the first climb is a run, with no start."""
        route = _day_route(timed=False)

        answer = recording_runs(route)

        assert answer["timed"] is False
        assert [run["kind"] for run in answer["runs"]] == [
            "climb",
            "descent",
            "climb",
            "descent",
        ]
        assert answer["runs"][0]["start"] is None
        assert answer["runs"][0]["duration_s"] is None

    def test_no_heights_is_not_ready(self) -> None:
        """A file without heights waits for its terrain walk."""
        route = _day_route(timed=False, heights=False)

        answer = recording_runs(route)
        assert answer["ready"] is False
        assert answer["timed"] is False
        assert answer["runs"] == []

    def test_keeping_two_runs_leaves_one_line_with_a_gap(self) -> None:
        """The kept runs stay one route; the lift and the climb are gone."""
        route = _day_route()
        runs = recording_runs(route)["runs"]
        windows = [
            [runs[0]["from_m"], runs[0]["to_m"]],
            [runs[2]["from_m"], runs[2]["to_m"]],
        ]

        with patch(_ENQUEUE):
            result = edit_route(route.user, route.uuid, kept=windows)

        route.refresh_from_db()
        assert route.breaks and len(route.breaks) == 1
        assert route.original is not None
        assert route.original["kept"] == [pytest.approx(w, abs=0.1) for w in windows]
        # The day starts at the first kept run, after the lift.
        assert route.started_at is not None
        assert route.started_at >= datetime(2026, 3, 13, 8, 4, 50, tzinfo=UTC)
        # Undo goes back to the whole day.
        assert result.previous_kept == [
            0.0,
            pytest.approx(line_length_m(route.original["points"])),
        ]
        # Reopening ticks the runs kept, and only those.
        assert [run["kept"] for run in recording_runs(route)["runs"]] == [
            True,
            False,
            True,
        ]

    def test_one_short_run_can_be_kept(self) -> None:
        """MIN_KEPT_M holds a cut, never a chosen run."""
        route = _route()

        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, kept=[[400.0, 410.0]])

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["kept"] == [[400.0, 410.0]]

    def test_undo_returns_the_previous_choice(self) -> None:
        """A second choice's previous_kept is the first choice."""
        route = _day_route()
        runs = recording_runs(route)["runs"]
        first = [
            [runs[0]["from_m"], runs[0]["to_m"]],
            [runs[2]["from_m"], runs[2]["to_m"]],
        ]
        second = [[runs[1]["from_m"], runs[1]["to_m"]]]
        with patch(_ENQUEUE):
            edit_route(route.user, route.uuid, kept=first)
            result = edit_route(route.user, route.uuid, kept=second)
            edit_route(route.user, route.uuid, kept=result.previous_kept)

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["kept"] == [pytest.approx(w, abs=0.1) for w in first]

    def test_restore_returns_the_whole_day(self) -> None:
        """Restore original after a choice puts every point back."""
        route = _day_route()
        runs = recording_runs(route)["runs"]
        with patch(_ENQUEUE):
            edit_route(
                route.user, route.uuid, kept=[[runs[0]["from_m"], runs[0]["to_m"]]]
            )
            restore_route(route.user, route.uuid)

        route.refresh_from_db()
        assert route.original is not None
        assert route.points == route.original["points"]
        assert route.breaks == []
        assert all(run["kept"] for run in recording_runs(route)["runs"])

    def test_only_a_recording_offers_runs(self) -> None:
        """An upload and a trip's file are recordings; a drawn line is not."""
        assert is_recording(_route()) is True
        assert is_recording(_route(source=Route.Source.DRAWN)) is False
        assert is_recording(TripFactory.create(tour=True)) is True
        assert is_recording(TripFactory.create()) is False
