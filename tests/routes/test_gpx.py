"""
tests/routes/test_gpx.py — per-point time in apps.routes.services.gpx (SNOW-751).

The rest of the parser is covered in ``tests/routes/test_services.py``;
this file holds what SNOW-751 added: a timed file's points carry ``t``,
whole seconds since ``started_at``, through simplification and the stride
fallback; a file timed with holes, backwards or not at all stays
three-ordinate with a null timing record; and the Verbier day's pauses,
stops and dropout, measured once on the real recording. SNOW-994's lift
rides are stored by time, and since SNOW-1546 with their two stations.

Offsets and durations are asserted, never wall-clock times, so the
fixtures survive SNOW-1002's timestamp shifting.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from shapely.geometry import LineString

from apps.routes.models import Route
from apps.routes.services import gpx
from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import (
    CREATOR_MAX_LENGTH,
    MAX_POINTS,
    _simplify,
    parse_gpx,
)
from track.geo import haversine_m
from track.lifts import ride_ranges_m
from track.timing import stops

FIXTURES = Path(__file__).parent / "fixtures"

_START = datetime(2026, 3, 13, 9, 0, tzinfo=UTC)


def _fixture(name: str) -> bytes:
    """Return the raw bytes of a GPX fixture."""
    return (FIXTURES / name).read_bytes()


def _stamp(offset_s: int) -> str:
    """Return a GPX ``<time>`` element ``offset_s`` after ``_START``."""
    moment = _START + timedelta(seconds=offset_s)
    return f"<time>{moment.strftime('%Y-%m-%dT%H:%M:%SZ')}</time>"


def _gpx(
    offsets: list[int | None], *, element: str = "trk", wiggle: bool = False
) -> bytes:
    """Build a GPX file with one point per offset.

    Args:
        offsets: Each point's seconds after ``_START``, or None for a
            point with no ``<time>``.
        element: ``"trk"`` or ``"rte"``.
        wiggle: Swing the line sideways so Douglas-Peucker keeps a
            subsequence rather than the two ends.

    Returns:
        Raw GPX bytes.

    """
    point_tag = "trkpt" if element == "trk" else "rtept"
    points = "".join(
        f'<{point_tag} lat="{46.0 + index * 0.0001:.6f}" '
        f'lon="{7.0 + (math.sin(index / 10) * 0.001 if wiggle else 0):.6f}">'
        f"<ele>{1000.0 + index * 0.1:.1f}</ele>"
        f"{'' if offset is None else _stamp(offset)}</{point_tag}>"
        for index, offset in enumerate(offsets)
    )
    body = (
        f"<trk><name>Timed</name><trkseg>{points}</trkseg></trk>"
        if element == "trk"
        else f"<rte><name>Timed</name>{points}</rte>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">{body}</gpx>'
    ).encode()


class TestTimedFile:
    """A file timed on every point gives every stored point its ``t``."""

    def test_a_timed_track_gives_four_ordinates(self) -> None:
        """``t`` runs from 0 at the start to the elapsed span at the end."""
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.started_at is not None
        assert parsed.finished_at is not None
        assert all(len(point) == 4 for point in parsed.points)
        assert parsed.points[0][3] == 0
        assert (
            parsed.points[-1][3]
            == (parsed.finished_at - parsed.started_at).total_seconds()
        )

    def test_a_fully_timed_route_is_timed_too(self) -> None:
        """A file is untimed for its times, never for its element type."""
        parsed = parse_gpx(_gpx([0, 60, 180], element="rte"))
        assert [point[3] for point in parsed.points] == [0, 60, 180]
        assert parsed.finished_at - parsed.started_at == timedelta(seconds=180)  # type: ignore[operator]
        assert parsed.timing is not None

    def test_the_timing_record_is_returned(self) -> None:
        """Read off the full series, before it is thinned."""
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.timing is not None
        assert parsed.timing["v"] == 1
        assert parsed.timing["paused_s"] > 0

    def test_a_surviving_point_keeps_its_own_t_after_simplifying(self) -> None:
        """Douglas-Peucker keeps whole entries, so ``t`` is the point's own."""
        count = 5_000
        parsed = parse_gpx(_gpx([index * 2 for index in range(count)], wiggle=True))
        assert parsed.point_count <= MAX_POINTS
        for point in parsed.points:
            index = round((point[1] - 46.0) / 0.0001)  # type: ignore[operator]
            assert point[3] == index * 2

    def test_a_surviving_point_keeps_its_own_t_after_the_stride_fallback(
        self,
    ) -> None:
        """The fallback samples whole entries too."""
        count = 5_000
        shifted = LineString([(7.5, 46.5), (7.6, 46.6)])
        with patch("shapely.geometry.LineString.simplify", return_value=shifted):
            parsed = parse_gpx(_gpx([index * 2 for index in range(count)]))
        assert parsed.point_count <= MAX_POINTS
        assert parsed.points[-1][3] == (count - 1) * 2
        for point in parsed.points:
            index = round((point[1] - 46.0) / 0.0001)  # type: ignore[operator]
            assert point[3] == index * 2


class TestASurvivorIsItsOwnOriginal:
    """Simplification maps each kept vertex to the entry it was, by index."""

    def test_a_later_duplicate_keeps_its_own_t(self) -> None:
        """Of identical fixes, the one Douglas-Peucker kept carries its time.

        GEOS is made to keep the second of three identical fixes; a
        coordinate walk would hand it the first one's time.
        """
        points = [
            (7.0 + index * 0.0001, 46.0, 1000.0, index * 10)
            for index in range(MAX_POINTS + 10)
        ]
        points[5:8] = [(7.0005, 46.001, 1000.0, t) for t in (50, 60, 70)]
        last = len(points) - 1
        kept = LineString(
            [(*points[i][:2], i) for i in (0, 6, last)],
        )
        with patch("shapely.geometry.LineString.simplify", return_value=kept):
            simplified = _simplify(points)
        assert simplified == [points[0], points[6], points[last]]
        assert simplified[1][3] == 60

    def test_a_result_without_indices_falls_back_to_the_walk(self) -> None:
        """A vertex with no index is matched by its coordinates, as before."""
        points = [
            (7.0 + index * 0.0001, 46.0, 1000.0, index * 10)
            for index in range(MAX_POINTS + 10)
        ]
        last = len(points) - 1
        kept = LineString([points[0][:2], points[last][:2]])
        with patch("shapely.geometry.LineString.simplify", return_value=kept):
            assert _simplify(points) == [points[0], points[last]]


class TestUntimedFile:
    """Times absent, incomplete or backwards leave the whole file untimed."""

    @pytest.mark.parametrize(
        ("raw", "label"),
        [
            (_gpx([0, None, 120]), "one point missing its time"),
            (_gpx([0, 120, 60]), "a time running backwards"),
            (_gpx([None, None, None]), "no times"),
            (_gpx([None, None, None], element="rte"), "an untimed route"),
        ],
    )
    def test_three_ordinates_and_no_timing(self, raw: bytes, label: str) -> None:
        """The same shape, and the same nulls, as before SNOW-751."""
        parsed = parse_gpx(raw)
        assert all(len(point) == 3 for point in parsed.points), label
        assert parsed.started_at is None, label
        assert parsed.finished_at is None, label
        assert parsed.timing is None, label

    def test_equal_times_are_not_backwards(self) -> None:
        """A series that stands still for a fix is still in order."""
        parsed = parse_gpx(_gpx([0, 0, 30]))
        assert [point[3] for point in parsed.points] == [0, 0, 30]


class TestVerbierDay:
    """The real lift-served day the scope's figures were measured on."""

    def test_the_verbier_day(self) -> None:
        """7,217 fixes thin to 1,724; nine stops; the 403 s dropout is a gap."""
        raw = dict(recording_documents())["verbier-lift-served-day.gpx"]
        parsed = parse_gpx(raw)

        assert parsed.source_point_count == 7_217
        assert parsed.point_count == 1_724
        assert parsed.timing is not None
        # 3h39 of pauses at the 30 m / 2 min grain, joined.
        assert 3 * 3600 + 30 * 60 <= parsed.timing["paused_s"] <= 3 * 3600 + 45 * 60
        ten_minute = stops(parsed.timing)
        assert len(ten_minute) == 9
        assert parsed.timing["paused_s"] == 13_125
        assert sum(to - start for start, to, *_ in ten_minute) == 10_910
        # 3h02 of them.
        assert sum(to - start for start, to, *_ in ten_minute) == pytest.approx(
            3 * 3600 + 2 * 60, abs=60
        )
        assert len(stops(parsed.timing, min_s=300)) == 11
        assert len(stops(parsed.timing, min_s=900)) == 6
        assert any(to - start == 403 for start, to in parsed.timing["gaps"])

    def test_the_verbier_day_rode_five_lifts(self) -> None:
        """Jumbo, Tortin, Chassoure, Lac des Vaux 1, then down into Verbier.

        SNOW-994 found the four rides up; the Jumbo is the 403 s dropout.
        SNOW-1559 adds the last, a ride down to the village. The midday climb
        on foot (about 0.1 m/s vertical) and every ski run are the skier's own.
        """
        raw = dict(recording_documents())["verbier-lift-served-day.gpx"]
        parsed = parse_gpx(raw)

        assert parsed.timing is not None
        rides = parsed.timing["lifts"]
        assert [ride[:2] for ride in rides] == [
            [972, 1375],
            [19467, 20109],
            [21313, 21718],
            [22055, 22234],
            [22779, 23277],
        ]
        assert all(ride[2] is None for ride in rides)
        # SNOW-1546: every ride carries both stations.
        assert all(len(ride) == 7 for ride in rides)
        assert parsed.timing["lifts_checked"] is False
        # The ascent is the climb on foot alone; the rides' 1,800 m is not.
        assert parsed.ascent_m == pytest.approx(765.0, abs=1)


class TestBrusonDay:
    """SNOW-1559: the Bruson day Hugo shared, with a ride down into Le Châble."""

    def test_nine_rides_up_and_one_down(self) -> None:
        """The fifth ride falls into Le Châble; no ski run is a ride.

        The third is the drag Hugo spotted (SNOW-1561), at 2.2 to 2.4 m/s.
        """
        raw = dict(recording_documents())["bruson-lift-served-day.gpx"]
        parsed = parse_gpx(raw)

        assert parsed.timing is not None
        rides = parsed.timing["lifts"]
        assert [ride[:2] for ride in rides] == [
            [0, 385],
            [772, 1168],
            [1287, 1537],
            [7778, 7940],
            [9681, 10212],
            [10318, 10871],
            [10995, 11376],
            [11594, 11924],
            [14119, 14476],
            [14575, 14910],
        ]
        heights: dict[float, float] = {
            point[3]: point[2]
            for point in parsed.points
            if point[2] is not None and point[3] is not None
        }
        falls = [
            ride[:2]
            for ride in rides
            if ride[0] in heights
            and ride[1] in heights
            and heights[ride[1]] < heights[ride[0]]
        ]
        assert falls == [[9681, 10212]]
        # Its bottom station is in Le Châble, under a kilometre from the village.
        assert haversine_m(rides[4][6], rides[4][5], 46.0806, 7.2117) < 1000.0


def _lift_gpx(*, down: bool = False) -> bytes:
    """Build a timed GPX: a stand, a 300 s chair up 300 m, a run back down.

    Args:
        down: Ride the cabin 300 m down instead (SNOW-1559); the run after
            it still goes down 300 m.

    Returns:
        Raw GPX bytes, one fix a second.

    """
    fixes: list[tuple[float, float]] = []
    north_m, ele = 0.0, 1500.0
    for _ in range(60):
        fixes.append((north_m, ele))
    for _ in range(300):
        north_m += 4.0
        ele += -1.0 if down else 1.0
        fixes.append((north_m, ele))
    for _ in range(60):
        fixes.append((north_m, ele))
    for _ in range(150):
        north_m -= 8.0
        ele -= 2.0
        fixes.append((north_m, ele))
    metres_per_degree = 6_371_008.8 * math.pi / 180
    points = "".join(
        f'<trkpt lat="{46.0 + north / metres_per_degree:.7f}" lon="7.0">'
        f"<ele>{height:.1f}</ele>{_stamp(offset)}</trkpt>"
        for offset, (north, height) in enumerate(fixes)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


class TestLiftRides:
    """SNOW-994: a ride is stored by time and its climb is not counted."""

    def test_a_ride_is_stored_by_time_with_no_kind_yet(self) -> None:
        """Seven items: the times, no kind yet, and the two stations.

        ``[t_from, t_to, None, lon_from, lat_from, lon_to, lat_to]``
        (SNOW-1546): the stations are the first and last fix on the chair,
        at the bottom of the line and 1,200 m up it.
        """
        parsed = parse_gpx(_lift_gpx())
        assert parsed.timing is not None
        (ride,) = parsed.timing["lifts"]
        assert ride[:3] == [59, 359, None]
        metres_per_degree = 6_371_008.8 * math.pi / 180
        assert ride[3:] == [
            7.0,
            pytest.approx(46.0, abs=1e-7),
            7.0,
            pytest.approx(46.0 + 1200.0 / metres_per_degree, abs=1e-7),
        ]
        assert parsed.timing["lifts_checked"] is False

    def test_a_thinned_track_keeps_its_ascent_and_its_stations(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Thinned to its turns, the ride still runs station to station.

        ``ascent_m`` is read off the full series by the ride's times, so
        thinning cannot move it; the stored line keeps only the start, the
        top of the chair and the end, so the ride's start placed by time
        would land 59 s into the 419 s leg, about 170 m up. Its anchor puts
        it back at the bottom station.
        """
        whole = parse_gpx(_lift_gpx())
        monkeypatch.setattr(gpx, "MAX_POINTS", 10)
        thinned = parse_gpx(_lift_gpx())
        assert thinned.point_count < whole.point_count
        assert thinned.ascent_m == whole.ascent_m
        assert thinned.timing is not None
        (placed,) = ride_ranges_m(thinned.points, thinned.timing["lifts"])
        assert placed["from_m"] == pytest.approx(0.0, abs=1.0)
        assert placed["to_m"] == pytest.approx(1200.0, abs=1.0)
        (by_time,) = ride_ranges_m(
            thinned.points, [ride[:3] for ride in thinned.timing["lifts"]]
        )
        assert by_time["from_m"] > 100.0

    def test_the_rides_climb_is_left_out_and_the_descent_kept(self) -> None:
        """300 m up on the chair is not ascent; the 300 m run down is descent."""
        parsed = parse_gpx(_lift_gpx())
        assert parsed.ascent_m == pytest.approx(0.0, abs=0.5)
        assert parsed.descent_m == pytest.approx(300.0, abs=0.5)

    def test_a_ride_down_is_left_out_of_the_descent(self) -> None:
        """SNOW-1559: 300 m down in the cabin is not descent; the run is."""
        parsed = parse_gpx(_lift_gpx(down=True))
        assert parsed.timing is not None
        assert [ride[:2] for ride in parsed.timing["lifts"]] == [[59, 359]]
        assert parsed.ascent_m == pytest.approx(0.0, abs=0.5)
        assert parsed.descent_m == pytest.approx(300.0, abs=0.5)

    def test_a_track_with_no_ride_is_checked_already(self) -> None:
        """Nothing to name, so nothing pending."""
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.timing is not None
        assert parsed.timing["lifts"] == []
        assert parsed.timing["lifts_checked"] is True

    def test_an_untimed_track_has_no_ride(self) -> None:
        """No time, no timing record, no rides: the climb is all counted."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.timing is None


def _with_creator(creator: str | None, *, element: str = "trk") -> bytes:
    """Return a two-point file whose root carries ``creator`` (or none)."""
    attribute = "" if creator is None else f' creator="{creator}"'
    return _gpx([0, 60], element=element).replace(
        b'<gpx version="1.1"', f'<gpx version="1.1"{attribute}'.encode(), 1
    )


class TestProvenance:
    """SNOW-1537: which element the points came from, and who wrote the file."""

    def test_a_track_is_trk(self) -> None:
        """Points read from a ``<trk>`` say so."""
        assert parse_gpx(_gpx([0, 60])).element == "trk"

    def test_a_route_is_rte(self) -> None:
        """Points read from a ``<rte>`` say so."""
        assert parse_gpx(_gpx([0, 60], element="rte")).element == "rte"

    def test_a_trk_wins_over_a_rte(self) -> None:
        """A file holding both is read, and labelled, from its track."""
        route = _gpx([0, 60], element="rte")
        track = _gpx([0, 60]).split(b"<trk>", 1)[1].split(b"</trk>", 1)[0]
        both = route.replace(b"</gpx>", b"<trk>" + track + b"</trk></gpx>")
        assert parse_gpx(both).element == "trk"

    def test_a_planning_export_is_rte(self) -> None:
        """A route-only fixture reads as planned."""
        assert parse_gpx(_fixture("route_only.gpx")).element == "rte"

    def test_the_creator_is_read(self) -> None:
        """The real Suunto export names its app."""
        assert parse_gpx(_fixture("timed_track.gpx")).creator == "Suunto app"

    def test_the_creator_is_stripped(self) -> None:
        """Whitespace around the name is dropped."""
        assert parse_gpx(_with_creator("  Garmin Connect  ")).creator == (
            "Garmin Connect"
        )

    def test_the_creator_is_cut_to_64_characters(self) -> None:
        """A long device name is cut, not refused."""
        parsed = parse_gpx(_with_creator("x" * 80))
        assert parsed.creator == "x" * CREATOR_MAX_LENGTH
        assert CREATOR_MAX_LENGTH == 64
        assert Route._meta.get_field("gpx_creator").max_length == 64

    def test_no_creator_is_blank(self) -> None:
        """A file naming no device reads blank."""
        assert parse_gpx(_with_creator(None)).creator == ""

    def test_an_empty_creator_is_blank(self) -> None:
        """An empty or blank attribute reads blank too."""
        assert parse_gpx(_with_creator("   ")).creator == ""
