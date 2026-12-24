"""
tests/routes/test_services.py — Tests for apps.routes.services.

apps.routes.services.gpx.parse_gpx:
  single-track GPX — name, points in GeoJSON axis order, derived figures;
  multiple <trkseg> concatenated in document order;
  an <rte>-only file is accepted;
  a waypoint-only file is rejected (a <wpt> is not part of any path);
  a multi-track file imports the first and reports how many it saw;
  a file with no <ele> leaves ascent_m and descent_m null, not zero;
  ascent and descent are measured independently and never netted;
  malformed XML is rejected;
  an XXE payload is rejected by defusedxml rather than by our validation;
  a non-<gpx> root, a too-short track and out-of-range coordinates are
    rejected;
  simplification honours MAX_POINTS, keeps both endpoints, returns a
    subsequence of the source, and carries each surviving point's
    elevation with it;
  distance, ascent and descent are measured on the full-resolution track,
    so simplification does not shorten or flatten them;
  _stride_sample — the bound is guaranteed even when Douglas-Peucker
    cannot reach it.

apps.routes.services.routes:
  create_route stores the parsed result — descent_m included — and
    truncates over-long names;
  create_route enforces settings.ROUTES_MAX_PER_USER and does not parse
    when already at the cap;
  create_route re-checks the cap inside the transaction (SNOW-465 pattern);
  upload_route writes through save_parsed_route, which stores a parsed
    track on its own and holds the cap by its locked re-check (SNOW-1542);
  delete_route is owner-scoped;
  upload_route stores a timed file's timing record, and its regions and
    slope samples read the same time-free track as its untimed twin's
    (SNOW-751);
  save_recording_part (SNOW-1743) cuts one stretch or several from the
    original, ends interpolated, into an untimed line with gaps that add
    no distance, climb or region; an edited recording is cut from its
    original; the recording is unchanged; the name is the legs, the place
    and the day (a trip's date, a timed Route's Swiss day, none for an
    untimed upload), held to 100 characters; bad stretches and the cap
    are refused; the terrain walk is queued.

The distance figures are checked against a hand-worked fixture: every leg
in ``single_track.gpx`` is 0.01° of latitude along one meridian, which is
R·0.01·π/180 = 1111.95 m for R = 6 371 008.8 m.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from shapely.geometry import LineString

from apps.routes.models import Route
from apps.routes.services.canonical import canonical_documents
from apps.routes.services.edits import RouteEditError, edit_route
from apps.routes.services.gpx import (
    MAX_POINTS,
    GPXParseError,
    _stride_sample,
    _total_distance_m,
    parse_gpx,
)
from apps.routes.services.routes import (
    RouteLimitReached,
    TrackImport,
    create_route,
    delete_route,
    save_parsed_route,
    save_recording_part,
    upload_route,
)
from apps.trips.services.trip_naming import place_name
from tests.factories import (
    MicroRegionFactory,
    ResortFactory,
    RouteFactory,
    TripFactory,
    UserFactory,
)
from track.trim import line_length_m

FIXTURES = Path(__file__).parent / "fixtures"

# One 0.01° step along a meridian, in metres — see the module docstring.
LEG_M = 1111.9508023352598


def _fixture(name: str) -> bytes:
    """Return the raw bytes of a GPX fixture."""
    return (FIXTURES / name).read_bytes()


def _synthetic_gpx(point_count: int) -> bytes:
    """Build a GPX track of ``point_count`` wiggling, climbing points.

    The lateral sine wiggle matters: a dead-straight line collapses to two
    points at any tolerance, which would let the simplification tests pass
    without exercising the vertex walk that re-attaches elevations.

    Args:
        point_count: How many <trkpt> elements to emit.

    Returns:
        Raw GPX bytes.

    """
    points = "".join(
        f'<trkpt lat="{46.0 + index * 0.0001:.6f}" '
        f'lon="{7.0 + math.sin(index / 10) * 0.001:.6f}">'
        f"<ele>{1000.0 + index * 0.1:.1f}</ele></trkpt>"
        for index in range(point_count)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><name>Long</name><trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


# ---------------------------------------------------------------------------
# parse_gpx — accepted shapes
# ---------------------------------------------------------------------------


class TestParseGpxSingleTrack:
    """A plain one-track, one-segment file."""

    def test_name_comes_from_the_track_not_the_metadata(self) -> None:
        """<trk><name> wins over <metadata><name>."""
        assert parse_gpx(_fixture("single_track.gpx")).name == "Col de Balme"

    def test_points_are_lon_lat_ele_in_geojson_axis_order(self) -> None:
        """Stored points put longitude first, per RFC 7946."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.points[0] == [7.0, 46.0, 1000.0]
        assert parsed.points[-1] == [7.0, 46.03, 1250.0]

    def test_point_count_matches_the_stored_points(self) -> None:
        """point_count describes what is stored, not what was read."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.point_count == len(parsed.points) == 4

    def test_bounds_are_a_geojson_bbox(self) -> None:
        """bounds is [min_lon, min_lat, max_lon, max_lat]."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.bounds == [7.0, 46.0, 7.0, 46.03]

    def test_distance_is_the_summed_great_circle_length(self) -> None:
        """Three 0.01° meridian legs — hand-checked against LEG_M."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.distance_m == pytest.approx(3 * LEG_M)

    def test_ascent_counts_only_the_climbs(self) -> None:
        """1000→1100→1050→1250 is +100 and +200; the descent is not subtracted."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.ascent_m == pytest.approx(300.0)

    def test_descent_counts_only_the_drops(self) -> None:
        """The same track's one -50 leg, reported as a positive magnitude."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.descent_m == pytest.approx(50.0)

    def test_ascent_and_descent_are_not_netted_against_each_other(self) -> None:
        """Both figures are whole: 300 up and 50 down, never a net 250.

        The pair is the point — an out-and-back and a one-way traverse can
        carry the same length and the same climb, and only the descent
        separates them.
        """
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert (parsed.ascent_m, parsed.descent_m) == (
            pytest.approx(300.0),
            pytest.approx(50.0),
        )

    def test_track_count_is_one(self) -> None:
        """A single-track file reports one track, so nothing was dropped."""
        assert parse_gpx(_fixture("single_track.gpx")).track_count == 1

    def test_metadata_name_is_the_fallback_when_the_track_is_unnamed(self) -> None:
        """A track with no <name> of its own falls back to <metadata><name>."""
        raw = _fixture("single_track.gpx").replace(b"<name>Col de Balme</name>", b"", 1)
        assert parse_gpx(raw).name == "File level name"


class TestParseGpxMultipleSegments:
    """Multiple <trkseg> are one polyline, concatenated in document order."""

    def test_segments_are_concatenated(self) -> None:
        """Two two-point segments become one four-point track."""
        parsed = parse_gpx(_fixture("multi_segment.gpx"))
        assert parsed.point_count == 4

    def test_segments_are_joined_in_document_order(self) -> None:
        """The second segment's points follow the first's, unreordered."""
        parsed = parse_gpx(_fixture("multi_segment.gpx"))
        latitudes = [point[1] for point in parsed.points]
        assert latitudes == [46.0, 46.01, 46.02, 46.03]

    def test_the_segment_join_counts_towards_distance(self) -> None:
        """The gap between segments is a leg, not a discontinuity."""
        parsed = parse_gpx(_fixture("multi_segment.gpx"))
        assert parsed.distance_m == pytest.approx(3 * LEG_M)


class TestParseGpxRouteElement:
    """An <rte>-only file is a route too."""

    def test_rte_only_file_is_accepted(self) -> None:
        """<rtept> points are read when there is no <trk>."""
        parsed = parse_gpx(_fixture("route_only.gpx"))
        assert parsed.point_count == 3
        assert parsed.name == "Planned line"

    def test_rte_derived_figures_are_computed(self) -> None:
        """A route gets the same derived figures a track does."""
        parsed = parse_gpx(_fixture("route_only.gpx"))
        assert parsed.distance_m == pytest.approx(2 * LEG_M)
        assert parsed.ascent_m == pytest.approx(200.0)

    def test_trk_wins_when_a_file_holds_both(self) -> None:
        """A file with both imports the track, not the route."""
        raw = _fixture("single_track.gpx").replace(
            b"</gpx>",
            b'<rte><name>Ignored</name><rtept lat="1.0" lon="1.0"></rtept>'
            b'<rtept lat="2.0" lon="2.0"></rtept></rte></gpx>',
        )
        assert parse_gpx(raw).name == "Col de Balme"


class TestParseGpxMultipleTracks:
    """A multi-track file imports the first and says how many it saw."""

    def test_first_track_is_imported(self) -> None:
        """Points come from the first <trk> only."""
        parsed = parse_gpx(_fixture("multi_track.gpx"))
        assert parsed.name == "First track"
        assert parsed.bounds == [7.0, 46.0, 7.0, 46.01]

    def test_track_count_reports_the_dropped_tracks(self) -> None:
        """track_count lets the caller say what it took."""
        assert parse_gpx(_fixture("multi_track.gpx")).track_count == 2


_GPX_HEAD = b'<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'


def _trk(name: str, points: int, lat: float = 46.0) -> bytes:
    """Return one ``<trk>`` holding ``points`` points one hundredth apart."""
    body = b"".join(
        b'<trkpt lat="%.2f" lon="7.0"></trkpt>' % (lat + index / 100)
        for index in range(points)
    )
    return b"<trk><name>%s</name><trkseg>%s</trkseg></trk>" % (name.encode(), body)


def _rte(name: str, points: int) -> bytes:
    """Return one ``<rte>`` holding ``points`` points."""
    body = b"".join(
        b'<rtept lat="%.2f" lon="8.0"></rtept>' % (47 + index / 100)
        for index in range(points)
    )
    return b"<rte><name>%s</name>%s</rte>" % (name.encode(), body)


def _gpx(*elements: bytes) -> bytes:
    """Wrap ``<trk>`` / ``<rte>`` elements in a GPX 1.1 document."""
    return _GPX_HEAD + b"".join(elements) + b"</gpx>"


class TestParseGpxFirstUsableTrack:
    """The first track with two points wins, and its position is reported (SNOW-996)."""

    def test_an_empty_first_track_is_skipped(self) -> None:
        """An empty first <trk> no longer sinks a file whose second is fine."""
        parsed = parse_gpx(_gpx(_trk("Empty", 0), _trk("Real", 3)))
        assert parsed.name == "Real"
        assert (parsed.track_position, parsed.track_count) == (2, 2)

    def test_a_one_point_first_track_is_skipped(self) -> None:
        """One point is not a polyline, so it is skipped like an empty one."""
        parsed = parse_gpx(_gpx(_trk("Dot", 1), _trk("Real", 2), _trk("Later", 2)))
        assert parsed.name == "Real"
        assert (parsed.track_position, parsed.track_count) == (2, 3)

    def test_single_track_is_one_of_one(self) -> None:
        """A one-track file reports position 1 of 1."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert (parsed.track_position, parsed.track_count) == (1, 1)

    def test_a_usable_first_track_is_position_one(self) -> None:
        """The first track still wins when it is usable."""
        parsed = parse_gpx(_fixture("multi_track.gpx"))
        assert (parsed.track_position, parsed.track_count) == (1, 2)

    def test_unusable_tracks_fall_back_to_a_route_counting_routes(self) -> None:
        """Every <trk> unusable: the <rte> is read, and the count is of routes."""
        parsed = parse_gpx(_gpx(_trk("Empty", 0), _trk("Dot", 1), _rte("Planned", 3)))
        assert parsed.name == "Planned"
        assert (parsed.track_position, parsed.track_count) == (1, 1)

    def test_fallback_counts_every_route(self) -> None:
        """With two routes, the first usable one is taken, counted among both."""
        raw = _gpx(_trk("Empty", 0), _rte("Short", 1), _rte("Planned", 2))
        parsed = parse_gpx(raw)
        assert parsed.name == "Planned"
        assert (parsed.track_position, parsed.track_count) == (2, 2)

    def test_nothing_usable_is_still_rejected(self) -> None:
        """No candidate with two points keeps the old point-count rejection."""
        with pytest.raises(GPXParseError, match="at least 2 points; found 0"):
            parse_gpx(_gpx(_trk("Empty", 0), _trk("Also empty", 0)))

    def test_malformed_coordinates_in_the_chosen_track_still_raise(self) -> None:
        """Selection counts point elements; coordinates are checked after."""
        raw = _gpx(
            _trk("Empty", 0),
            b'<trk><trkseg><trkpt lat="x" lon="7.0"></trkpt>'
            b'<trkpt lat="46.0" lon="7.0"></trkpt></trkseg></trk>',
        )
        with pytest.raises(GPXParseError):
            parse_gpx(raw)


class TestParseGpxMissingElevation:
    """A file with no <ele> yields null vertical figures, not zeroes."""

    def test_ascent_is_none(self) -> None:
        """A file that never recorded elevation says nothing, not "flat"."""
        assert parse_gpx(_fixture("no_elevation.gpx")).ascent_m is None

    def test_descent_is_none(self) -> None:
        """Descent is unknown on exactly the same terms as ascent."""
        assert parse_gpx(_fixture("no_elevation.gpx")).descent_m is None

    def test_the_two_figures_are_unknown_together(self) -> None:
        """One elevation series produces both, so neither can be known alone."""
        parsed = parse_gpx(_fixture("no_elevation.gpx"))
        assert (parsed.ascent_m is None) is (parsed.descent_m is None)

    def test_points_carry_null_elevations(self) -> None:
        """Each stored point still has three slots, with ele null."""
        parsed = parse_gpx(_fixture("no_elevation.gpx"))
        assert all(point[2] is None for point in parsed.points)

    def test_distance_is_still_measured(self) -> None:
        """Missing elevation does not stop the horizontal maths."""
        parsed = parse_gpx(_fixture("no_elevation.gpx"))
        assert parsed.distance_m == pytest.approx(2 * LEG_M)

    def test_a_partial_elevation_series_skips_the_gap(self) -> None:
        """A gap in the series is skipped, not counted as a climb from zero."""
        raw = _fixture("single_track.gpx").replace(b"<ele>1100.0</ele>", b"", 1)
        parsed = parse_gpx(raw)
        # 1000→(gap)→1050→1250: only the +200 leg has both ends.
        assert parsed.ascent_m == pytest.approx(200.0)

    def test_a_gap_is_not_counted_as_a_drop_either(self) -> None:
        """The same gap: dropping the 1100 removes the -50 leg with it.

        1000→(gap)→1050→1250 leaves one legal pair, and it climbs — so the
        descent is a true zero rather than the 50 the intact file carries,
        and certainly not a 1050-metre plunge from a missing reading.
        """
        raw = _fixture("single_track.gpx").replace(b"<ele>1100.0</ele>", b"", 1)
        assert parse_gpx(raw).descent_m == pytest.approx(0.0)

    def test_an_unparseable_elevation_is_a_gap_not_a_failure(self) -> None:
        """A malformed <ele> drops that point's elevation, keeping its position."""
        raw = _fixture("single_track.gpx").replace(
            b"<ele>1100.0</ele>", b"<ele>not-a-number</ele>", 1
        )
        parsed = parse_gpx(raw)
        assert parsed.point_count == 4
        assert parsed.points[1][2] is None


# ---------------------------------------------------------------------------
# parse_gpx — rejected shapes
# ---------------------------------------------------------------------------


class TestParseGpxRejections:
    """Everything parse_gpx refuses, and why."""

    def test_waypoint_only_file_is_rejected(self) -> None:
        """A <wpt> is a standalone marker, not part of a path."""
        with pytest.raises(GPXParseError, match="No <trk> or <rte>"):
            parse_gpx(_fixture("waypoints_only.gpx"))

    def test_malformed_xml_is_rejected(self) -> None:
        """A mismatched tag is a parse failure, not a 500."""
        with pytest.raises(GPXParseError, match="well-formed"):
            parse_gpx(_fixture("malformed.gpx"))

    def test_xxe_payload_is_rejected_by_defusedxml(self) -> None:
        """The external-entity declaration never reaches expansion.

        This is the whole reason parsing goes through defusedxml rather
        than the stdlib parser: the rejection happens in the parser, not in
        validation we would have to remember to write.
        """
        with pytest.raises(GPXParseError, match="Rejected XML document"):
            parse_gpx(_fixture("xxe.gpx"))

    def test_xxe_payload_does_not_leak_the_targeted_file(self) -> None:
        """Nothing from /etc/passwd reaches the parsed output — it never parses."""
        with pytest.raises(GPXParseError) as excinfo:
            parse_gpx(_fixture("xxe.gpx"))
        assert "root:" not in str(excinfo.value)

    def test_non_gpx_root_is_rejected(self) -> None:
        """Well-formed XML that is not GPX is still not importable."""
        with pytest.raises(GPXParseError, match="not <gpx>"):
            parse_gpx(b"<?xml version='1.0'?><kml><Placemark/></kml>")

    def test_empty_body_is_rejected(self) -> None:
        """An empty upload is a parse failure, not an empty route."""
        with pytest.raises(GPXParseError):
            parse_gpx(b"")

    def test_single_point_track_is_rejected(self) -> None:
        """A polyline needs two ends."""
        raw = (
            '<?xml version="1.0"?>'
            '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            '<trkpt lat="46.0" lon="7.0"/>'
            "</trkseg></trk></gpx>"
        ).encode()
        with pytest.raises(GPXParseError, match="at least 2 points"):
            parse_gpx(raw)

    def test_point_missing_lat_lon_is_rejected(self) -> None:
        """A <trkpt> with no coordinates is a broken file."""
        raw = (
            '<?xml version="1.0"?>'
            '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            '<trkpt lat="46.0"/><trkpt lat="46.1" lon="7.0"/>'
            "</trkseg></trk></gpx>"
        ).encode()
        with pytest.raises(GPXParseError, match="missing its lat/lon"):
            parse_gpx(raw)

    @pytest.mark.parametrize(
        ("lat", "lon"),
        [("95.0", "7.0"), ("46.0", "200.0"), ("nan", "7.0"), ("46.0", "inf")],
    )
    def test_out_of_range_or_non_finite_coordinates_are_rejected(
        self, lat: str, lon: str
    ) -> None:
        """SNOW-464: NaN/±Inf and out-of-WGS-84 values never reach a write."""
        raw = (
            '<?xml version="1.0"?>'
            '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            f'<trkpt lat="{lat}" lon="{lon}"/><trkpt lat="46.1" lon="7.0"/>'
            "</trkseg></trk></gpx>"
        ).encode()
        with pytest.raises(GPXParseError, match="out of range"):
            parse_gpx(raw)

    def test_unparseable_coordinate_is_rejected(self) -> None:
        """A non-numeric lat is a parse failure, not a crash."""
        raw = (
            '<?xml version="1.0"?>'
            '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            '<trkpt lat="north" lon="7.0"/><trkpt lat="46.1" lon="7.0"/>'
            "</trkseg></trk></gpx>"
        ).encode()
        with pytest.raises(GPXParseError, match="Unparseable"):
            parse_gpx(raw)


# ---------------------------------------------------------------------------
# parse_gpx — simplification
# ---------------------------------------------------------------------------


class TestParseGpxSimplification:
    """A long track is thinned to a bounded point count."""

    def test_a_short_track_is_left_alone(self) -> None:
        """Below the bound, nothing is dropped."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.point_count == parsed.source_point_count == 4

    def test_a_long_track_is_reduced_to_the_bound(self) -> None:
        """A 5,000-point track does not become a 5,000-point JSON column."""
        parsed = parse_gpx(_synthetic_gpx(5_000))
        assert parsed.source_point_count == 5_000
        assert parsed.point_count <= MAX_POINTS

    def test_endpoints_survive_simplification(self) -> None:
        """The stored line still starts and finishes where the track did."""
        parsed = parse_gpx(_synthetic_gpx(5_000))
        assert parsed.points[0][1] == pytest.approx(46.0)
        assert parsed.points[-1][1] == pytest.approx(46.0 + 4_999 * 0.0001)

    def test_stored_points_are_a_subsequence_of_the_source(self) -> None:
        """Simplification drops vertices; it never invents or moves one."""
        parsed = parse_gpx(_synthetic_gpx(5_000))
        source = {
            (round(46.0 + index * 0.0001, 6), round(1000.0 + index * 0.1, 1))
            for index in range(5_000)
        }
        for _lon, lat, ele in parsed.points:
            assert (lat, ele) in source

    def test_each_surviving_point_keeps_its_own_elevation(self) -> None:
        """The vertex walk re-attaches the right ele, not a shifted one.

        The synthetic track's elevation is a fixed function of its latitude
        (both are linear in the point index), so a mis-aligned walk would
        show up immediately as a broken pairing.
        """
        parsed = parse_gpx(_synthetic_gpx(5_000))
        for _lon, lat, ele in parsed.points:
            assert lat is not None
            index = round((lat - 46.0) / 0.0001)
            assert ele == pytest.approx(1000.0 + index * 0.1)

    def test_distance_is_measured_before_simplification(self) -> None:
        """A coarser stored geometry must not shorten the reported distance.

        Dropping vertices can only shorten a polyline (triangle
        inequality), so re-measuring the *stored* points with the same
        haversine must come out under the reported figure — which is what
        proves the reported figure was taken before the thinning.
        """
        parsed = parse_gpx(_synthetic_gpx(5_000))
        stored_length = _total_distance_m(
            [
                (float(lon), float(lat), ele)  # type: ignore[arg-type]
                for lon, lat, ele in parsed.points
            ]
        )
        assert stored_length < parsed.distance_m

    def test_ascent_is_measured_before_simplification(self) -> None:
        """The synthetic track climbs monotonically: 4,999 steps of 0.1 m."""
        parsed = parse_gpx(_synthetic_gpx(5_000))
        assert parsed.ascent_m == pytest.approx(499.9)

    def test_descent_is_zero_not_none_on_a_monotonic_climb(self) -> None:
        """A track that only ever climbs has no drop — and we know that.

        The distinction this asserts is the one Route's docstring turns on:
        zero is a measurement, null is the absence of one. This track has
        elevation on every point, so its descent is measured, and measures 0.
        """
        parsed = parse_gpx(_synthetic_gpx(5_000))
        assert parsed.descent_m == pytest.approx(0.0)

    def test_stride_sampling_guarantees_the_bound(self) -> None:
        """The backstop behind Douglas-Peucker cannot fail to meet the limit."""
        points: list[tuple[float, float, float | None]] = [
            (7.0, 46.0 + index * 0.0001, None) for index in range(1_000)
        ]
        sampled = _stride_sample(points, 100)
        assert len(sampled) <= 100
        assert sampled[0] == points[0]
        assert sampled[-1] == points[-1]

    def test_simplification_falls_back_when_douglas_peucker_cannot_converge(
        self,
    ) -> None:
        """If tolerance doubling runs out, the bound is still honoured."""
        # Pin the iteration budget to zero doublings so the for/else fallback
        # is the only path that can produce a result.
        with patch("apps.routes.services.gpx._MAX_SIMPLIFY_ITERATIONS", 0):
            parsed = parse_gpx(_synthetic_gpx(5_000))
        assert parsed.point_count <= MAX_POINTS

    def test_a_vertex_absent_from_the_source_degrades_rather_than_raising(
        self,
    ) -> None:
        """The guard on the subsequence assumption returns a route, not a 500.

        Douglas-Peucker returns input vertices verbatim, so this cannot
        happen today — but an upload is user-facing, and an IndexError from
        a surprise in GEOS would be a 500 rather than a coarser line.
        """
        shifted = LineString([(7.5, 46.5), (7.6, 46.6)])
        with patch("shapely.geometry.LineString.simplify", return_value=shifted):
            parsed = parse_gpx(_synthetic_gpx(5_000))

        assert parsed.point_count <= MAX_POINTS
        assert parsed.points[0] == [7.0, 46.0, 1000.0]


# ---------------------------------------------------------------------------
# create_route / delete_route
# ---------------------------------------------------------------------------


class TestParseGpxTiming:
    """The recording's two ends, and the several ways they are unknown."""

    def test_a_timed_track_yields_both_ends(self) -> None:
        """A real device export gives a start and a finish."""
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.started_at == datetime(2026, 3, 13, 13, 6, 5, tzinfo=UTC)
        assert parsed.finished_at == datetime(2026, 3, 13, 13, 48, 2, tzinfo=UTC)

    def test_the_span_is_the_elapsed_time(self) -> None:
        """Start to finish, stops included — the figure the popup shows.

        The fixture is trimmed around its recording's longest stationary
        gap, so this span really does contain 988 seconds of standing
        still. Elapsed is what is claimed and elapsed is what is measured.
        """
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.started_at is not None
        assert parsed.finished_at is not None
        assert parsed.finished_at - parsed.started_at == timedelta(
            minutes=41, seconds=57
        )

    def test_a_time_inside_extensions_is_not_the_points_own(self) -> None:
        """The read takes a direct child, not the first time-named descendant.

        Every point in a real export carries an <extensions> subtree, and
        ``_find_all`` walks ``element.iter()``. This fixture puts a
        plausible <time> inside that subtree and none on the point itself:
        a descendant search reports a duration the file does not state.
        """
        parsed = parse_gpx(_fixture("timed_in_extensions.gpx"))
        assert parsed.started_at is None
        assert parsed.finished_at is None

    def test_an_untimed_track_yields_neither_end(self) -> None:
        """No <time> anywhere means unknown, on the ascent_m rule."""
        parsed = parse_gpx(_fixture("single_track.gpx"))
        assert parsed.started_at is None
        assert parsed.finished_at is None

    def test_a_naive_timestamp_is_stamped_utc(self) -> None:
        """GPX 1.1 mandates UTC, so an offset-less stamp is not rejected."""
        parsed = parse_gpx(_fixture("timed_naive.gpx"))
        assert parsed.started_at == datetime(2026, 3, 13, 9, 0, tzinfo=UTC)
        assert parsed.finished_at == datetime(2026, 3, 13, 10, 30, tzinfo=UTC)

    def test_a_malformed_timestamp_yields_neither_end(self) -> None:
        """An unparseable <time> is a gap in the data, not a broken file.

        The same call a malformed <ele> gets: the file still parses, and
        the points still carry their positions.
        """
        parsed = parse_gpx(_fixture("timed_malformed.gpx"))
        assert parsed.started_at is None
        assert parsed.finished_at is None
        assert parsed.point_count == 3

    def test_a_track_timed_at_one_end_only_yields_neither(self) -> None:
        """Half a fact is no duration, so neither half is kept."""
        parsed = parse_gpx(_fixture("timed_one_end.gpx"))
        assert parsed.started_at is None
        assert parsed.finished_at is None

    def test_a_last_before_first_pair_is_rejected(self) -> None:
        """A negative span is corrupt data, not a duration to render."""
        parsed = parse_gpx(_fixture("timed_reversed.gpx"))
        assert parsed.started_at is None
        assert parsed.finished_at is None

    def test_the_two_ends_are_unknown_together(self) -> None:
        """One read produces both, so neither can be known alone."""
        for name in (
            "timed_track.gpx",
            "single_track.gpx",
            "timed_one_end.gpx",
            "timed_reversed.gpx",
            "timed_malformed.gpx",
        ):
            parsed = parse_gpx(_fixture(name))
            assert (parsed.started_at is None) is (parsed.finished_at is None), name

    def test_timing_does_not_disturb_the_derived_figures(self) -> None:
        """Reading the ends changes nothing about the geometry."""
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        assert parsed.point_count == 300
        assert parsed.ascent_m is not None
        assert parsed.distance_m > 0


@pytest.mark.django_db
class TestCreateRoute:
    """create_route parses, stores, and enforces the per-user cap."""

    def test_stores_the_parsed_track(self) -> None:
        """The derived figures land on the row."""
        user = UserFactory.create()
        route = create_route(
            user, _fixture("single_track.gpx"), source_filename="ride.gpx"
        )

        assert route.user == user
        assert route.name == "Col de Balme"
        assert route.source_filename == "ride.gpx"
        assert route.point_count == 4
        assert route.points[0] == [7.0, 46.0, 1000.0]
        assert route.bounds == [7.0, 46.0, 7.0, 46.03]
        assert route.distance_m == pytest.approx(3 * LEG_M)
        assert route.ascent_m == pytest.approx(300.0)
        assert route.descent_m == pytest.approx(50.0)

    def test_stores_null_ascent_for_an_elevation_free_file(self) -> None:
        """The null survives the write."""
        user = UserFactory.create()
        route = create_route(user, _fixture("no_elevation.gpx"))
        route.refresh_from_db()
        assert route.ascent_m is None

    def test_stores_null_descent_for_an_elevation_free_file(self) -> None:
        """Descent's null survives the write on the same terms as ascent's."""
        user = UserFactory.create()
        route = create_route(user, _fixture("no_elevation.gpx"))
        route.refresh_from_db()
        assert route.descent_m is None

    def test_over_long_gpx_name_is_truncated_not_a_db_error(self) -> None:
        """A GPX may name itself anything; the column may not."""
        user = UserFactory.create()
        raw = _fixture("single_track.gpx").replace(
            b"<name>Col de Balme</name>",
            b"<name>" + b"x" * 500 + b"</name>",
            1,
        )
        route = create_route(user, raw)
        assert len(route.name) == 100

    def test_over_long_filename_is_truncated(self) -> None:
        """Same guard on the filename label."""
        user = UserFactory.create()
        route = create_route(
            user, _fixture("single_track.gpx"), source_filename="y" * 500 + ".gpx"
        )
        assert len(route.source_filename) == 255

    def test_parse_failure_propagates_and_writes_nothing(self) -> None:
        """A bad file leaves no row behind."""
        user = UserFactory.create()
        with pytest.raises(GPXParseError):
            create_route(user, _fixture("malformed.gpx"))
        assert not Route.objects.for_user(user).exists()

    def test_cap_is_enforced(self, settings: Any) -> None:
        """At the cap, create_route refuses."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)

        with pytest.raises(RouteLimitReached):
            create_route(user, _fixture("single_track.gpx"))

    def test_at_the_cap_the_file_is_never_parsed(self, settings: Any) -> None:
        """The up-front check exists so a doomed upload costs no parsing."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)

        with (
            patch("apps.routes.services.routes.parse_gpx") as mock_parse,
            pytest.raises(RouteLimitReached),
        ):
            create_route(user, _fixture("single_track.gpx"))
        mock_parse.assert_not_called()

    def test_cap_is_rechecked_inside_the_transaction(self, settings: Any) -> None:
        """SNOW-465 pattern: the locked re-check is what holds under a race.

        Simulated by letting the up-front check pass and having a competing
        row appear during the parse, which is exactly the window the
        select_for_update re-check exists to close.
        """
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        real_parse = parse_gpx

        def _parse_then_race(raw: bytes) -> Any:
            """Stand in for a concurrent request winning the slot."""
            RouteFactory.create(user=user)
            return real_parse(raw)

        with (
            patch(
                "apps.routes.services.routes.parse_gpx", side_effect=_parse_then_race
            ),
            pytest.raises(RouteLimitReached),
        ):
            create_route(user, _fixture("single_track.gpx"))

        assert Route.objects.for_user(user).count() == 1

    def test_the_cap_is_per_user(self, settings: Any) -> None:
        """One user at the cap does not block another."""
        settings.ROUTES_MAX_PER_USER = 1
        user_a = UserFactory.create()
        user_b = UserFactory.create()
        RouteFactory.create(user=user_a)

        route = create_route(user_b, _fixture("single_track.gpx"))
        assert route.user == user_b


@pytest.mark.django_db
class TestUploadRoute:
    """upload_route stores the route and says which track it took (SNOW-996)."""

    def test_returns_the_route_and_its_track_import(self) -> None:
        """An empty first track: the second is stored, reported as 2 of 2."""
        user = UserFactory.create()
        route, track_import = upload_route(
            user, _gpx(_trk("Empty", 0), _trk("Real", 3))
        )
        assert route.name == "Real"
        assert Route.objects.filter(user=user).count() == 1
        assert track_import == TrackImport(count=2, position=2)

    def test_a_route_fallback_reports_the_routes(self) -> None:
        """Every <trk> unusable: the import is the routes' count and position."""
        user = UserFactory.create()
        _, track_import = upload_route(
            user, _gpx(_trk("Empty", 0), _trk("Dot", 1), _rte("Planned", 3))
        )
        assert track_import == TrackImport(count=1, position=1)

    def test_create_route_still_returns_the_route(self) -> None:
        """The seeding commands' entry point keeps its return contract."""
        route = create_route(UserFactory.create(), _fixture("multi_track.gpx"))
        assert isinstance(route, Route)
        assert route.name == "First track"

    def test_the_write_goes_through_save_parsed_route(self) -> None:
        """SNOW-1542: the upload's write is the shared one, given its parse."""
        user = UserFactory.create()
        with patch(
            "apps.routes.services.routes.save_parsed_route",
            wraps=save_parsed_route,
        ) as spy:
            route, _ = upload_route(
                user, _fixture("single_track.gpx"), source_filename="ride.gpx"
            )
        spy.assert_called_once()
        assert spy.call_args.args[0] == user
        assert spy.call_args.kwargs == {"source_filename": "ride.gpx"}
        assert Route.objects.for_user(user).get() == route


@pytest.mark.django_db
class TestSaveParsedRoute:
    """save_parsed_route stores a parsed track (SNOW-1542's extraction)."""

    def test_stores_the_parsed_track(self) -> None:
        """Every figure the upload stored lands, and terrain is enqueued."""
        user = UserFactory.create()
        parsed = parse_gpx(_fixture("timed_track.gpx"))
        with patch(
            "apps.routes.services.routes.enqueue_route_slope_sampling"
        ) as enqueue:
            route = save_parsed_route(user, parsed, source_filename="ride.gpx")

        route.refresh_from_db()
        assert route.user == user
        assert route.source_filename == "ride.gpx"
        assert route.points == parsed.points
        assert route.started_at == parsed.started_at
        assert route.finished_at == parsed.finished_at
        assert route.timing == parsed.timing
        assert route.gpx_element == "TRK"
        assert route.track_render is not None
        enqueue.assert_called_once_with(route)

    def test_the_locked_recheck_holds_the_cap(self, settings: Any) -> None:
        """No unlocked early exit here; the locked re-check still refuses."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)

        with pytest.raises(RouteLimitReached):
            save_parsed_route(user, parse_gpx(_fixture("single_track.gpx")))
        assert Route.objects.for_user(user).count() == 1


@pytest.mark.django_db
class TestDeleteRoute:
    """delete_route is owner-scoped."""

    def test_owner_can_delete(self) -> None:
        """The owner's route is removed."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user)

        delete_route(user, route.uuid)

        assert not Route.objects.filter(pk=route.pk).exists()

    def test_non_owner_cannot_delete(self) -> None:
        """Another user's uuid raises DoesNotExist and leaves the row alone."""
        owner = UserFactory.create()
        other = UserFactory.create()
        route = RouteFactory.create(user=owner)

        with pytest.raises(Route.DoesNotExist):
            delete_route(other, route.uuid)

        assert Route.objects.filter(pk=route.pk).exists()


class TestSourcePointCountIsPersisted:
    """create_route keeps what the parser counted (SNOW-988)."""

    @pytest.mark.django_db
    def test_matches_point_count_for_a_track_under_the_cap(self) -> None:
        """A short track is stored whole, so the two counts agree."""
        user = UserFactory.create()
        gpx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gpx version="1.1" creator="t" '
            'xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            '<trkpt lat="46.1" lon="7.4"><ele>2000</ele></trkpt>'
            '<trkpt lat="46.11" lon="7.41"><ele>2100</ele></trkpt>'
            '<trkpt lat="46.12" lon="7.42"><ele>2200</ele></trkpt>'
            "</trkseg></trk></gpx>"
        ).encode("utf-8")

        route = create_route(user, gpx, source_filename="t.gpx")

        assert route.source_point_count == 3
        assert route.point_count == 3


def _crossed_box(
    west: float, south: float, east: float, north: float
) -> dict[str, object]:
    """Return a GeoJSON Polygon for a lon/lat rectangle (SNOW-945 tests)."""
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]],
        ],
    }


@pytest.mark.django_db
class TestCreateRouteCrossedRegions:
    """SNOW-945: an upload stores the regions its track crosses."""

    def test_an_upload_stores_its_regions(self) -> None:
        """The fixture runs north from 7.0 E, 46.0 N."""
        MicroRegionFactory.create(
            region_id="CH-7001", boundary=_crossed_box(6.9, 45.9, 7.1, 46.1)
        )

        route = create_route(UserFactory.create(), _fixture("single_track.gpx"))

        assert route.crossed_regions == ["CH-7001"]

    def test_an_upload_outside_coverage_stores_an_empty_list(self) -> None:
        """Known to be outside, not unresolved."""
        route = create_route(UserFactory.create(), _fixture("single_track.gpx"))

        assert route.crossed_regions == []


def _timed_twin(raw: bytes) -> bytes:
    """Return ``raw`` with a ``<time>`` on every point, a minute apart.

    The same file otherwise, so the two parse to the same geometry.
    """
    text = raw.decode()
    pieces = text.split("</trkpt>")
    timed = [
        f"{piece}<time>2026-03-13T09:{index:02d}:00Z</time>"
        for index, piece in enumerate(pieces[:-1])
    ]
    return ("</trkpt>".join([*timed, pieces[-1]])).encode()


@pytest.mark.django_db
class TestUploadRouteTiming:
    """SNOW-751: an upload keeps its time; nothing downstream sees it."""

    def test_a_timed_upload_stores_its_timing_and_offsets(self) -> None:
        """The record and the fourth ordinate reach the row."""
        route, _ = upload_route(UserFactory.create(), _fixture("timed_track.gpx"))
        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["v"] == 1
        assert all(len(point) == 4 for point in route.points)
        assert route.points[0][3] == 0

    def test_an_upload_stores_its_provenance(self) -> None:
        """SNOW-1537: the element and the creator reach the row."""
        route, _ = upload_route(UserFactory.create(), _fixture("timed_track.gpx"))
        route.refresh_from_db()
        assert route.gpx_element == "TRK"
        assert route.gpx_creator == "Suunto app"

    def test_a_route_upload_stores_rte(self) -> None:
        """SNOW-1537: a planning tool's <rte> is kept as one."""
        route, _ = upload_route(UserFactory.create(), _fixture("route_only.gpx"))
        route.refresh_from_db()
        assert route.gpx_element == "RTE"

    def test_an_untimed_upload_stores_no_timing(self) -> None:
        """Untimed rows cost nothing."""
        route, _ = upload_route(UserFactory.create(), _fixture("single_track.gpx"))
        route.refresh_from_db()
        assert route.timing is None
        assert all(len(point) == 3 for point in route.points)

    def test_a_timed_route_crosses_the_regions_its_twin_does(self) -> None:
        """Regions read time-free points."""
        MicroRegionFactory.create(
            region_id="CH-7001", boundary=_crossed_box(6.9, 45.9, 7.1, 46.1)
        )
        raw = _fixture("single_track.gpx")
        user = UserFactory.create()
        untimed, _ = upload_route(user, raw)
        timed, _ = upload_route(user, _timed_twin(raw))
        assert timed.timing is not None
        assert timed.crossed_regions == untimed.crossed_regions == ["CH-7001"]

    def test_a_timed_route_is_slope_sampled_as_its_twin_is(self) -> None:
        """The sampler is handed the same three-ordinate track for both."""
        raw = _fixture("single_track.gpx")
        user = UserFactory.create()
        with (
            patch("apps.routes.services.slope_segments.load_grid"),
            patch(
                "apps.routes.services.slope_segments.walk_slope_samples",
                return_value=None,
            ) as walk,
        ):
            upload_route(user, raw)
            upload_route(user, _timed_twin(raw))
        untimed_points, timed_points = (call.args[0] for call in walk.call_args_list)
        assert timed_points == untimed_points
        assert all(len(point) == 3 for point in timed_points)

    def test_the_canonical_seeds_stay_three_ordinate(self) -> None:
        """The four canonical tracks are reconstitutions and carry no time."""
        for filename, raw in canonical_documents():
            parsed = parse_gpx(raw)
            assert parsed.timing is None, filename
            assert all(len(point) == 3 for point in parsed.points), filename


# ---------------------------------------------------------------------------
# save_recording_part (SNOW-1743)
# ---------------------------------------------------------------------------


def _day_points(*, timed: bool) -> list[list[Any]]:
    """Return a day on one meridian: lift up, ski down, skin up, ski down.

    Points 0.0002° of latitude apart (about 22 m), ten seconds each when
    timed: 300 m up, 300 m down, 200 m up, 200 m down.
    """
    height = 2000.0
    points: list[list[Any]] = [[7.0, 46.0, height]]
    for count, climb in ((30, 300.0), (30, -300.0), (30, 200.0), (30, -200.0)):
        for _ in range(count):
            height += climb / count
            points.append([7.0, 46.0 + 0.0002 * len(points), round(height, 1)])
    if timed:
        for index, point in enumerate(points):
            point.append(index * 10)
    return points


def _day(*, timed: bool = True, **fields: Any) -> Route:
    """Return an uploaded day, starting 08:00 UTC on Fri 13 Mar 2026."""
    points = _day_points(timed=timed)
    start = fields.pop("start", datetime(2026, 3, 13, 8, 0, tzinfo=UTC))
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


def _verbier(_bounds: Any, _crossed: Any) -> str:
    """Name every place Verbier, as trip_naming.place_name would near it."""
    return "Verbier"


def _part(recording: Any, stretches: Any, label: str = "Descent 1", **kw: Any) -> Route:
    """Save a part, the terrain walk and the lift naming stubbed."""
    with (
        patch("apps.routes.services.routes.enqueue_route_slope_sampling"),
        patch("apps.routes.services.routes.enqueue_lift_kinds"),
    ):
        part = save_recording_part(
            kw.pop("user", None) or recording.user,
            recording,
            stretches,
            label,
            place_of=kw.pop("place_of", _verbier),
        )
    part.refresh_from_db()
    return part


@pytest.mark.django_db
class TestSaveRecordingPart:
    """SNOW-1743: Edit recording's Save as line."""

    def test_one_stretch_is_an_untimed_line(self) -> None:
        """Cut to the stretch, times stripped, heights kept, figures its own."""
        route = _day()

        part = _part(route, [[700.0, 1300.0]])

        assert part.source == Route.Source.RECORDING_PART
        assert part.user == route.user
        assert part.breaks == []
        assert all(len(point) == 3 for point in part.points)
        assert all(point[2] is not None for point in part.points)
        assert part.started_at is None
        assert part.finished_at is None
        assert part.timing is None
        assert part.distance_m == pytest.approx(600.0, abs=0.5)
        assert part.ascent_m == pytest.approx(0.0, abs=0.1)
        assert part.descent_m == pytest.approx(270.0, abs=2.0)
        assert part.point_count == len(part.points)
        assert part.name == "Descent 1 · Verbier · Fri 13 Mar"

    def test_a_stretch_may_end_between_two_stored_points(self) -> None:
        """Its ends are interpolated, so the line starts off the grid."""
        part = _part(_day(), [[705.5, 1300.0]])

        first_lat = part.points[0][1]
        steps = (first_lat - 46.0) / 0.0002
        assert abs(steps - round(steps)) > 0.01
        assert part.distance_m == pytest.approx(594.5, abs=0.5)

    def test_a_gap_adds_no_distance_climb_or_region(self) -> None:
        """Two descents with a climb between: the climb is a gap."""
        # A region over the climb alone, between the two stretches.
        MicroRegionFactory.create(
            region_id="CH-GAP", boundary=_crossed_box(6.9, 46.0128, 7.1, 46.0172)
        )
        route = _day()

        part = _part(
            route, [[700.0, 1300.0], [2050.0, 2600.0]], "Descent 1 – Descent 2"
        )

        assert len(part.breaks) == 1
        assert part.distance_m == pytest.approx(1150.0, abs=1.0)
        assert part.ascent_m == pytest.approx(0.0, abs=0.1)
        assert "CH-GAP" not in (part.crossed_regions or [])
        assert (part.track_render or {})["breaks"] == part.breaks

    def test_an_edited_recording_is_cut_from_its_original(self) -> None:
        """A leg the recording no longer keeps can still be saved."""
        route = _day()
        with (
            patch("apps.routes.services.edits.enqueue_route_slope_sampling"),
            patch("apps.routes.services.edits.enqueue_lift_kinds"),
        ):
            edit_route(route.user, route.uuid, kept=[0.0, 1300.0])
        route.refresh_from_db()

        part = _part(route, [[2050.0, 2600.0]])

        assert part.distance_m == pytest.approx(550.0, abs=0.5)
        assert part.points[0][1] > route.points[-1][1]

    def test_the_recording_is_unchanged(self) -> None:
        """Nothing is written to the recording."""
        route = _day()
        before = Route.objects.filter(pk=route.pk).values().get()

        _part(route, [[700.0, 1300.0]])

        assert Route.objects.filter(pk=route.pk).values().get() == before

    def test_a_timed_route_near_midnight_takes_its_swiss_day(self) -> None:
        """23:30 UTC on the 13th is the 14th in Zurich."""
        route = _day(start=datetime(2026, 3, 13, 23, 30, tzinfo=UTC))

        part = _part(route, [[700.0, 1300.0]])

        assert part.name == "Descent 1 · Verbier · Sat 14 Mar"

    def test_an_untimed_upload_has_no_day(self) -> None:
        """The day is left out of the name (Hugo's answer)."""
        part = _part(_day(timed=False), [[700.0, 1300.0]])

        assert part.name == "Descent 1 · Verbier"

    def test_a_trip_names_its_own_day(self) -> None:
        """A trip's line is named for the trip's date."""
        points = _day_points(timed=True)
        trip = TripFactory.create(
            tour=True,
            points=points,
            point_count=len(points),
            date=datetime(2026, 2, 18, tzinfo=UTC).date(),
        )

        part = _part(
            trip, [[700.0, 1300.0]], "Climb 1 – Descent 1", user=trip.created_by
        )

        assert part.user == trip.created_by
        assert part.name == "Climb 1 – Descent 1 · Verbier · Wed 18 Feb"

    def test_an_untimed_upload_into_a_planned_trip_has_no_day(self) -> None:
        """The trip's date is a plan, not a recorded day, so it is left out."""
        points = _day_points(timed=False)
        trip = TripFactory.create(
            points=points,
            point_count=len(points),
            date=datetime(2026, 2, 18, tzinfo=UTC).date(),
            started_at=None,
        )

        part = _part(trip, [[700.0, 1300.0]], user=trip.created_by)

        assert part.name == "Descent 1 · Verbier"

    def test_the_place_is_shortened_to_fit(self) -> None:
        """A long place gives way; the legs and the day stay whole."""
        part = _part(_day(), [[700.0, 1300.0]], place_of=lambda _b, _c: "P" * 200)

        assert len(part.name) == 100
        assert part.name.startswith("Descent 1 · P")
        assert part.name.endswith("… · Fri 13 Mar")

    def test_the_place_comes_from_the_trip_namer(self) -> None:
        """With trip_naming.place_name, the nearest resort names it."""
        ResortFactory.create(name="Verbier", latitude=46.012, longitude=7.0)

        part = _part(_day(timed=False), [[700.0, 1300.0]], place_of=place_name)

        assert part.name == "Descent 1 · Verbier"

    def test_bad_stretches_are_refused(self) -> None:
        """A stretch off the line is a RouteEditError, and nothing is saved."""
        route = _day()
        with pytest.raises(RouteEditError):
            _part(route, [[700.0, 99999.0]])
        with pytest.raises(RouteEditError):
            _part(route, [[700.0, 1300.0]], label=None)  # type: ignore[arg-type]
        assert Route.objects.for_user(route.user).count() == 1

    def test_the_cap_holds(self, settings: Any) -> None:
        """At the cap nothing is saved."""
        settings.ROUTES_MAX_PER_USER = 1
        route = _day()

        with pytest.raises(RouteLimitReached):
            _part(route, [[700.0, 1300.0]])
        assert Route.objects.for_user(route.user).count() == 1

    def test_the_terrain_walk_is_queued(self) -> None:
        """The new line is walked, as an upload is."""
        route = _day()
        with patch(
            "apps.routes.services.routes.enqueue_route_slope_sampling"
        ) as enqueue:
            part = save_recording_part(
                route.user, route, [[700.0, 1300.0]], "Descent 1", place_of=_verbier
            )

        enqueue.assert_called_once_with(part)
