"""
tests/routes/test_fit.py — Tests for apps.routes.services.fit (SNOW-1652).

parse_fit:
  a FIT activity gives a timed ParsedRoute: its two ends, every point's
    offset, the timing record, element "trk" and the watch's maker;
  its distance, climb and timing match parse_gpx for the same track;
  a record before the GPS fix is skipped, and a record with no altitude
    is a gap in the elevation series;
  a file with no positioned records, a truncated file and bytes that are
    not FIT are refused.

The FIT files are built in memory by tests/routes/fit_files.py.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from apps.routes.services.fit import FITNoTrackError, FITParseError, parse_fit
from apps.routes.services.gpx import parse_gpx
from tests.routes.fit_files import fit_activity

_START = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

# Four points twenty minutes apart, climbing north up a valley.
_POINTS = [
    (7.0, 46.0 + index * 0.01, 1000.0 + index * 50, index * 1200) for index in range(4)
]


def _gpx_of(points: list[tuple[float, float, float, int]]) -> bytes:
    """Return a GPX of the same track, timed from ``_START``."""
    rows = "".join(
        f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}"><ele>{ele:.1f}</ele>'
        f"<time>{datetime.fromtimestamp(_START.timestamp() + seconds, UTC):%Y-%m-%dT%H:%M:%SZ}</time>"
        "</trkpt>"
        for lon, lat, ele, seconds in points
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="Suunto app" '
        'xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><trkseg>{rows}</trkseg></trk></gpx>"
    ).encode()


class TestParseFit:
    """A FIT activity is a timed track."""

    def test_a_fit_activity_is_a_timed_track(self) -> None:
        parsed = parse_fit(fit_activity(_POINTS, start=_START))

        assert parsed.started_at == _START
        assert parsed.finished_at == datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
        assert [point[3] for point in parsed.points] == [0, 1200, 2400, 3600]
        assert parsed.timing is not None
        assert parsed.element == "trk"
        assert parsed.creator == "Suunto"
        assert parsed.source_point_count == 4

    def test_the_figures_match_the_gpx_path(self) -> None:
        from_fit = parse_fit(fit_activity(_POINTS, start=_START))
        from_gpx = parse_gpx(_gpx_of(_POINTS))

        assert from_fit.distance_m == pytest.approx(from_gpx.distance_m, rel=1e-6)
        assert from_fit.ascent_m == pytest.approx(from_gpx.ascent_m)
        assert from_fit.descent_m == pytest.approx(from_gpx.descent_m)
        assert from_fit.started_at == from_gpx.started_at
        assert from_fit.finished_at == from_gpx.finished_at
        assert [p[3] for p in from_fit.points] == [p[3] for p in from_gpx.points]
        assert from_fit.timing == from_gpx.timing

    def test_a_record_before_the_gps_fix_is_skipped(self) -> None:
        parsed = parse_fit(fit_activity(_POINTS, start=_START, no_position=True))

        assert parsed.source_point_count == 4
        assert parsed.started_at == _START

    def test_a_record_with_no_altitude_is_an_elevation_gap(self) -> None:
        points = [(7.0, 46.0, None, 0), (7.0, 46.01, None, 600)]

        parsed = parse_fit(fit_activity(points, start=_START))

        assert parsed.ascent_m is None
        assert parsed.points[0][2] is None

    def test_no_positioned_records_is_refused(self) -> None:
        with pytest.raises(FITNoTrackError, match="positioned"):
            parse_fit(fit_activity([], start=_START, no_position=True))

    def test_a_truncated_file_is_refused(self) -> None:
        raw = fit_activity(_POINTS, start=_START)

        with pytest.raises(FITParseError) as caught:
            parse_fit(raw[: len(raw) - 20])
        assert not isinstance(caught.value, FITNoTrackError)

    def test_bytes_that_are_not_fit_are_refused(self) -> None:
        with pytest.raises(FITParseError):
            parse_fit(b"<gpx></gpx>")
