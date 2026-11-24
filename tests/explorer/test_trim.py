"""
tests/explorer/test_trim.py — a GPX file cut to a window of time (SNOW-1560).

``apps.explorer.services.trim.trim_gpx`` drops the points outside the
window, and the segments left empty, keeps untimed points, keeps the
file's namespace prefixes and its XML declaration, refuses what
``parse_gpx`` refuses, and refuses a cut that leaves under two points.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from apps.explorer.services.trim import trim_gpx
from apps.routes.services.gpx import GPXParseError, parse_gpx

_FIXTURES = Path(__file__).resolve().parents[1] / "routes" / "fixtures"

_T0 = datetime(2026, 3, 13, 9, 0, tzinfo=UTC)


def _at(minutes: int) -> datetime:
    """Return the instant ``minutes`` after the test day's start."""
    return _T0 + timedelta(minutes=minutes)


def _point(minutes: int | None, lat: float = 46.0) -> str:
    """Return one ``<trkpt>``, timed ``minutes`` into the day or untimed."""
    time = "" if minutes is None else f"<time>{_at(minutes):%Y-%m-%dT%H:%M:%SZ}</time>"
    return f'<trkpt lat="{lat}" lon="7.0"><ele>1000</ele>{time}</trkpt>'


def _gpx(*segments: list[int | None], extra_ns: bool = False) -> bytes:
    """Return a GPX 1.1 file with one ``<trkseg>`` per list of point times."""
    ns = (
        ' xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"'
        if extra_ns
        else ""
    )
    body = "".join(
        "<trkseg>"
        + "".join(_point(m, 46.0 + i * 0.001) for i, m in enumerate(seg))
        + "</trkseg>"
        for seg in segments
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<gpx version="1.1" creator="tests" xmlns="http://www.topografix.com/GPX/1/1"{ns}>'
        f"<trk><name>Day</name>{body}</trk></gpx>"
    ).encode()


def test_drops_the_points_outside_the_window() -> None:
    """Only the points from start to end, inclusive, are left."""
    trimmed = trim_gpx(_gpx([0, 10, 20, 30, 40]), _at(10), _at(30))

    parsed = parse_gpx(trimmed)
    assert parsed.started_at == _at(10)
    assert parsed.finished_at == _at(30)
    assert parsed.source_point_count == 3


def test_drops_a_segment_left_empty() -> None:
    """A ``<trkseg>`` with every point outside the window goes too."""
    trimmed = trim_gpx(_gpx([0, 5], [20, 30, 40]), _at(20), _at(40))

    assert trimmed.count(b"<trkseg>") == 1
    assert parse_gpx(trimmed).started_at == _at(20)


def test_keeps_untimed_points() -> None:
    """A point with no time cannot be outside the window, so it stays."""
    trimmed = trim_gpx(_gpx([None, 0, 10, 20, None]), _at(10), _at(20))

    assert trimmed.count(b"<trkpt") == 4


def test_keeps_the_namespace_prefixes_and_declaration() -> None:
    """No ``ns0:`` prefixes: the file's default namespace and its own prefixes."""
    raw = (_FIXTURES / "timed_track.gpx").read_bytes()
    parsed = parse_gpx(raw)
    assert parsed.started_at is not None
    assert parsed.finished_at is not None

    trimmed = trim_gpx(
        raw, parsed.started_at + timedelta(minutes=1), parsed.finished_at
    )

    assert trimmed.startswith(b"<?xml version='1.0' encoding='UTF-8'?>")
    assert b"ns0" not in trimmed
    assert b'xmlns="http://www.topografix.com/GPX/1/1"' in trimmed
    assert b"<gpxtpx:TrackPointExtension>" in trimmed
    assert b"<trkpt " in trimmed
    after = parse_gpx(trimmed)
    assert after.started_at is not None
    assert after.started_at >= parsed.started_at + timedelta(minutes=1)
    assert after.source_point_count < parsed.source_point_count


def test_leaves_the_namespace_registry_as_it_found_it() -> None:
    """An upload's prefixes do not outlive it in the worker's memory."""
    # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
    from xml.etree import ElementTree  # noqa: PLC0415, S405

    raw = (_FIXTURES / "timed_track.gpx").read_bytes()
    parsed = parse_gpx(raw)
    assert parsed.started_at is not None
    assert parsed.finished_at is not None
    before = dict(vars(ElementTree)["_namespace_map"])

    trim_gpx(raw, parsed.started_at + timedelta(minutes=1), parsed.finished_at)

    assert dict(vars(ElementTree)["_namespace_map"]) == before


def test_an_unnamespaced_file_stays_unnamespaced() -> None:
    """A file with no xmlns is written back with none."""
    raw = (
        b'<gpx version="1.0"><trk><trkseg>'
        + _point(0).encode()
        + _point(10, 46.01).encode()
        + _point(20, 46.02).encode()
        + b"</trkseg></trk></gpx>"
    )

    trimmed = trim_gpx(raw, _at(10), _at(20))

    assert b"xmlns" not in trimmed
    assert parse_gpx(trimmed).source_point_count == 2


def test_a_route_is_trimmed_too() -> None:
    """A timed ``<rte>``'s ``<rtept>`` elements are cut on the same rule."""
    points = "".join(
        _point(m, 46.0 + i * 0.001).replace("trkpt", "rtept")
        for i, m in enumerate([0, 10, 20])
    )
    raw = (
        '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
        f"<rte>{points}</rte></gpx>"
    ).encode()

    trimmed = trim_gpx(raw, _at(10), _at(20))

    assert trimmed.count(b"<rtept") == 2


def test_leaving_under_two_points_is_refused() -> None:
    """A window that keeps one point is not a route."""
    with pytest.raises(GPXParseError, match="at least 2 points"):
        trim_gpx(_gpx([0, 10, 20]), _at(10), _at(10))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"<gpx><trk>", "well-formed"),
        ((_FIXTURES / "xxe.gpx").read_bytes(), "Rejected"),
        (b"<kml></kml>", "Not a <gpx>"),
    ],
)
def test_what_parse_gpx_refuses_is_refused(raw: bytes, message: str) -> None:
    """Malformed XML, an entity payload and a non-GPX root are each refused."""
    with pytest.raises(GPXParseError, match=message):
        trim_gpx(raw, _at(0), _at(10))


def test_a_default_namespace_undeclared_inside_is_refused() -> None:
    """An element under ``xmlns=""`` would change namespace; it is refused."""
    raw = (
        b'<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
        + _point(0).encode()
        + _point(10, 46.01).encode()
        + b'</trkseg></trk><extensions xmlns=""><x/></extensions></gpx>'
    )

    with pytest.raises(GPXParseError, match="undeclares"):
        trim_gpx(raw, _at(0), _at(10))
