"""
tests/routes/test_gpx.py — per-point time in apps.routes.services.gpx (SNOW-751).

The rest of the parser is covered in ``tests/routes/test_services.py``;
this file holds what SNOW-751 added: a timed file's points carry ``t``,
whole seconds since ``started_at``, through simplification and the stride
fallback; a file timed with holes, backwards or not at all stays
three-ordinate with a null timing record; and the Verbier day's pauses,
stops and dropout, measured once on the real recording.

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

from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import MAX_POINTS, _simplify, parse_gpx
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
