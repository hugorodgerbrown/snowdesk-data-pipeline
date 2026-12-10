"""
tests/explorer/test_analyse.py — one GPX file analysed in memory (SNOW-1540).

Covers ``apps/explorer/services/analyse.py``: the payload the explorer's map
and profile draw, the supported-area flag, the parse error passed through,
and that nothing is written. SNOW-1545: on the Verbier day, the lift
rides and the timing summary on the Feature, the day breakdown's five
lift rows, and moving time agreeing with the summary; an untimed file
carrying none of the timed keys. SNOW-1571: ``analyse_recording`` answers
as ``analyse_gpx`` does when fed what it reads off the file. The terrain walk is patched to a recorded
slope record where a test needs one; otherwise the autouse
``_no_live_terrain_origin`` fixture makes it answer None, as it does
outside the terrain model's coverage.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from pytest_django.fixtures import Settings

from apps.explorer.services.analyse import (
    analyse_gpx,
    analyse_recording,
    outside_supported_area,
)
from apps.regions.services.basemap_tiles import SUPPORTED_AREA_BOUNDS
from apps.routes.models import Route
from apps.routes.services.canonical import CANONICAL_DIR, recording_documents
from apps.routes.services.gpx import GPXParseError, parse_gpx
from apps.routes.services.track_render import lift_ranges_of
from apps.trips.models import Trip
from track.render import build_track_render
from track.timing import strip_time
from track.timing_summary import timing_summary

_FIXTURES = Path(__file__).resolve().parents[1] / "routes" / "fixtures"
_SAMPLES = "apps.explorer.services.analyse.build_slope_samples"


def _gpx(name: str) -> bytes:
    """Return one of the routes app's GPX fixtures."""
    return (_FIXTURES / name).read_bytes()


def _outside_gpx() -> bytes:
    """Return a short GPX track in Norway, outside the supported area."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="tests" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Lyngen</name><trkseg>
    <trkpt lat="69.60" lon="20.10"><ele>100</ele></trkpt>
    <trkpt lat="69.61" lon="20.10"><ele>400</ele></trkpt>
    <trkpt lat="69.62" lon="20.10"><ele>200</ele></trkpt>
  </trkseg></trk>
</gpx>"""


class TestAnalyseGpx:
    """The payload the explorer's map and profile are drawn from."""

    def test_a_good_file_gives_a_route_feature(self) -> None:
        """The route is a LineString with its figures and legs."""
        analysis = analyse_gpx(_gpx("single_track.gpx"))

        route = analysis.payload["route"]
        assert route["type"] == "Feature"
        assert route["geometry"]["type"] == "LineString"
        assert len(route["geometry"]["coordinates"]) >= 2
        assert route["properties"]["distance_m"] == analysis.distance_m
        assert route["properties"]["legs"]
        assert analysis.name == "Col de Balme"
        assert analysis.distance_km == round(analysis.distance_m / 1000, 1)

    def test_the_payload_carries_the_bounds_and_the_supported_area(self) -> None:
        """The map fits the track and is held inside the supported area."""
        analysis = analyse_gpx(_gpx("single_track.gpx"))

        assert analysis.payload["bounds"] == [7.0, 46.0, 7.0, 46.03]
        assert analysis.payload["max_bounds"] == list(SUPPORTED_AREA_BOUNDS)
        assert analysis.payload["outside_supported_area"] is False
        assert analysis.outside_supported_area is False

    def test_an_unsampled_track_sends_no_slope(self) -> None:
        """Outside the terrain model the route carries no ``slope`` key."""
        with patch(_SAMPLES, return_value=None):
            analysis = analyse_gpx(_gpx("single_track.gpx"))

        assert "slope" not in analysis.payload["route"]["properties"]
        assert analysis.ascent_m == pytest.approx(300.0)

    def test_a_sampled_track_sends_its_slope(self) -> None:
        """Inside it, the slope record rides on the route for the profile."""
        raw = (CANONICAL_DIR / "hidden-valley.gpx").read_bytes()
        record = json.loads(
            (_FIXTURES / "slope_records" / "hidden-valley.json").read_text()
        )
        with patch(_SAMPLES, return_value=record):
            analysis = analyse_gpx(raw)

        assert "slope" in analysis.payload["route"]["properties"]
        assert analysis.payload["route"]["properties"]["legs"]

    def test_a_track_outside_the_area_is_flagged(self) -> None:
        """A file in Norway is still analysed, and flagged."""
        analysis = analyse_gpx(_outside_gpx())

        assert analysis.outside_supported_area is True
        assert analysis.payload["outside_supported_area"] is True
        assert analysis.payload["route"]["geometry"]["coordinates"]

    def test_a_track_beyond_the_distance_budget_is_not_sampled(self) -> None:
        """A small file whose points leap across the Alps skips the sampler."""
        hops = "\n".join(
            f'<trkpt lat="{45.0 if i % 2 else 47.5}" lon="{6.0 if i % 2 else 14.0}">'
            "<ele>1000</ele></trkpt>"
            for i in range(100)
        )
        raw = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gpx version="1.1" creator="tests" '
            'xmlns="http://www.topografix.com/GPX/1/1">'
            f"<trk><name>Hops</name><trkseg>{hops}</trkseg></trk></gpx>"
        ).encode()
        with patch(_SAMPLES) as sampler:
            analysis = analyse_gpx(raw)

        sampler.assert_not_called()
        assert analysis.distance_m > 100_000
        assert analysis.payload["route"]["geometry"]["coordinates"]

    def test_a_track_outside_the_area_is_not_sampled(self) -> None:
        """No terrain model covers Norway, so the sampler is not run."""
        with patch(_SAMPLES) as sampler:
            analyse_gpx(_outside_gpx())

        sampler.assert_not_called()

    def test_a_track_inside_the_budget_is_sampled(self) -> None:
        """An ordinary day in the Alps goes through the sampler."""
        with patch(_SAMPLES, return_value=None) as sampler:
            analyse_gpx(_gpx("single_track.gpx"))

        sampler.assert_called_once()

    @pytest.mark.parametrize("name", ["malformed.gpx", "xxe.gpx", "waypoints_only.gpx"])
    def test_a_bad_file_raises_the_parse_error(self, name: str) -> None:
        """Malformed XML, an XXE payload and a file with no track all raise."""
        with pytest.raises(GPXParseError):
            analyse_gpx(_gpx(name))

    @pytest.mark.django_db
    def test_nothing_is_written(self) -> None:
        """No Route and no Trip row is created."""
        analyse_gpx(_gpx("single_track.gpx"))

        assert Route.objects.count() == 0
        assert Trip.objects.count() == 0


@pytest.fixture(scope="module")
def verbier_gpx() -> bytes:
    """Return the canonical lift-served day's GPX bytes."""
    return dict(recording_documents())["verbier-lift-served-day.gpx"]


class TestDayBreakdown:
    """SNOW-1545: lifts, climbs, descents and stops, with speeds."""

    def test_the_feature_carries_the_rides_and_the_summary(
        self, verbier_gpx: bytes
    ) -> None:
        """The shared profile draws the lifts and the stop marks from these."""
        analysis = analyse_gpx(verbier_gpx)

        properties = analysis.payload["route"]["properties"]
        assert len(properties["lift_ranges"]) == 5
        assert len(properties["timing_summary"]["stops"]) == 9

    def test_five_lift_rows(self, verbier_gpx: bytes) -> None:
        """Each of the day's five rides, four up and one down, is one lift row."""
        analysis = analyse_gpx(verbier_gpx)

        kinds = [row["kind"] for row in analysis.breakdown]
        assert kinds.count("lift") == 5
        assert analysis.day is not None
        assert analysis.day["rides"] == 5
        assert analysis.timed is True
        assert analysis.payload["timed"] is True

    def test_moving_time_equals_the_timing_summary(self, verbier_gpx: bytes) -> None:
        """The rows' moving times add up to the summary's, and so do totals."""
        analysis = analyse_gpx(verbier_gpx)
        parsed = parse_gpx(verbier_gpx)
        summary = timing_summary(parsed.points, parsed.timing)

        assert summary is not None
        rows = analysis.breakdown
        assert sum(row["moving_s"] for row in rows) == summary["moving_s"]
        assert sum(row["duration_s"] for row in rows) == summary["total_s"]
        assert analysis.day is not None
        assert analysis.day["moving_hm"] == {"hours": "3", "minutes": "30"}
        assert analysis.day["total_hm"] == {"hours": "7", "minutes": "42"}

    def test_the_day_has_its_speeds_and_lift_gain(self, verbier_gpx: bytes) -> None:
        """Both speeds read, and the lifts' height is reported apart."""
        analysis = analyse_gpx(verbier_gpx)

        assert analysis.day is not None
        assert analysis.day["ascent_m_per_h"] > 0
        assert analysis.day["descent_km_per_h"] > 0
        assert analysis.day["lift_gain_m"] > 1000
        climbs = [row for row in analysis.breakdown if row["kind"] == "climb"]
        assert any(row["speed"] for row in climbs)

    def test_the_day_and_its_legs_carry_munter_over_leg_time(
        self, verbier_gpx: bytes
    ) -> None:
        """SNOW-1649: the stops at the tops of the climbs do not slow the rate.

        Counted, they would read about M3.7; left out, the day reads M6 to
        M7, as fast as the leg time allows (the figure moves with whether
        the terrain model is reachable, so it is bounded, not pinned).
        """
        analysis = analyse_gpx(verbier_gpx)

        assert analysis.day is not None
        climbs = [row for row in analysis.breakdown if row["kind"] == "climb"]
        units = sum(row["distance_m"] / 1000 + row["ascent_m"] / 100 for row in climbs)
        with_stops = units / (sum(row["duration_s"] for row in climbs) / 3600)
        assert with_stops < 4.5
        assert 5.5 < analysis.day["ascent_munter"] < 8
        assert analysis.day["descent_munter"] is not None
        legs = [row for row in analysis.breakdown if row["kind"] != "lift"]
        assert any(row["munter"] for row in legs)
        assert all(
            row["munter"] is None for row in analysis.breakdown if row["kind"] == "lift"
        )
        for row in legs:
            if row["duration_s"] is not None:
                assert row["leg_s"] == row["duration_s"] - row["stop_s"]
        key = {entry["kind"]: entry for entry in analysis.key}
        assert key["climb"]["munter"] == analysis.day["ascent_munter"]
        assert key["lift"]["munter"] is None

    def test_the_payload_rows_carry_the_highlight_indices(
        self, verbier_gpx: bytes
    ) -> None:
        """Each wire row has its two index pairs."""
        analysis = analyse_gpx(verbier_gpx)

        wire = analysis.payload["breakdown"]
        assert len(wire) == len(analysis.breakdown)
        for row in wire:
            assert {"kind", "from", "to", "point_from", "point_to"} <= set(row)

    def test_an_untimed_file_carries_no_timed_keys(self) -> None:
        """No times: no rides, no summary, rows from the legs with no time."""
        analysis = analyse_gpx(_gpx("single_track.gpx"))

        properties = analysis.payload["route"]["properties"]
        assert "lift_ranges" not in properties
        assert "timing_summary" not in properties
        assert analysis.timed is False
        assert analysis.payload["timed"] is False
        assert analysis.day is None
        assert analysis.breakdown
        assert {row["kind"] for row in analysis.breakdown} <= {"climb", "descent"}
        assert all(row["duration_s"] is None for row in analysis.breakdown)
        assert analysis.started_at is None
        assert analysis.payload["started_at"] is None

    def test_the_legs_are_numbered_through_the_day(self, verbier_gpx: bytes) -> None:
        """One count, whatever the kind: Leg 1, Leg 2, Leg 3."""
        analysis = analyse_gpx(verbier_gpx)

        numbers = [row["number"] for row in analysis.breakdown]
        assert numbers == list(range(1, len(analysis.breakdown) + 1))

    def test_the_day_reads_as_lifts_and_runs(self, verbier_gpx: bytes) -> None:
        """No stops, no climb or descent under the minimum, no two alike side by side."""
        analysis = analyse_gpx(verbier_gpx)

        kinds = [row["kind"] for row in analysis.breakdown]
        assert analysis.day is not None
        assert "stop" not in kinds
        assert kinds.count("lift") == analysis.day["rides"]
        for row in analysis.breakdown:
            if row["kind"] == "climb":
                assert row["ascent_m"] >= 50
            elif row["kind"] == "descent":
                assert row["descent_m"] >= 50
        for first, second in zip(kinds, kinds[1:], strict=False):
            assert first == "lift" or first != second

    def test_the_legs_keep_the_days_figures(self, verbier_gpx: bytes) -> None:
        """Joining rows moves no metre and no second."""
        analysis = analyse_gpx(verbier_gpx)

        total_s = sum(row["duration_s"] for row in analysis.breakdown)
        hours, minutes = divmod(round(total_s / 60), 60)
        assert analysis.day is not None
        assert analysis.day["total_hm"] == {
            "hours": str(hours),
            "minutes": f"{minutes:02d}",
        }

    def test_the_legs_are_every_row(self, verbier_gpx: bytes) -> None:
        """Each with its place in the payload's breakdown."""
        analysis = analyse_gpx(verbier_gpx)

        assert len(analysis.legs) == len(analysis.breakdown)
        for index, row in analysis.legs:
            assert analysis.breakdown[index] is row
        assert analysis.descents == sum(
            1 for r in analysis.breakdown if r["kind"] == "descent"
        )

    def test_a_recorded_day_carries_its_date(self, verbier_gpx: bytes) -> None:
        """When it started, for the day header."""
        analysis = analyse_gpx(verbier_gpx)

        assert analysis.started_at is not None
        assert analysis.started_at.date().isoformat() == "2026-03-13"

    def test_the_payload_carries_the_start_in_utc(self, verbier_gpx: bytes) -> None:
        """SNOW-1560: what the timeline counts from, for the page's trim."""
        analysis = analyse_gpx(verbier_gpx)

        assert analysis.payload["started_at"] == "2026-03-13T09:18:37+00:00"

    def test_the_key_sums_each_kind_of_leg(self, verbier_gpx: bytes) -> None:
        """Lifts, climbs then descents: count, height and the day's speed."""
        analysis = analyse_gpx(verbier_gpx)
        assert analysis.day is not None

        key = {entry["kind"]: entry for entry in analysis.key}

        assert list(key) == ["lift", "climb", "descent"]
        for kind, height in (
            ("lift", "ascent_m"),
            ("climb", "ascent_m"),
            ("descent", "descent_m"),
        ):
            rows = [r for r in analysis.breakdown if r["kind"] == kind]
            assert key[kind]["count"] == len(rows)
            assert key[kind]["height_m"] == round(sum(r[height] for r in rows))
        assert key["lift"]["count"] == 5
        # SNOW-1559: the ride down into Verbier is a lift, so its drop is not
        # in the descents' total.
        (down,) = [
            r
            for r in analysis.breakdown
            if r["kind"] == "lift" and r["descent_m"] > r["ascent_m"]
        ]
        assert down["descent_m"] > 500
        assert key["lift"]["speed"] is None
        assert key["climb"]["speed"] == analysis.day["ascent_m_per_h"]
        assert key["descent"]["speed"] == analysis.day["descent_km_per_h"]

    def test_the_timeline_spans_the_day(self, verbier_gpx: bytes) -> None:
        """Blocks end to end from 0, over the whole recorded time, in Alps time."""
        analysis = analyse_gpx(verbier_gpx)
        wire = analysis.payload["timeline"]

        assert wire is not None
        assert wire["clock_s"] == 10 * 3600 + 18 * 60 + 37
        blocks = wire["blocks"]
        assert blocks[0]["start_s"] == 0
        for before, after in zip(blocks, blocks[1:], strict=False):
            assert abs(after["start_s"] - before["start_s"] - before["duration_s"]) <= 1
        assert wire["total_s"] // 60 == 7 * 60 + 42
        assert analysis.timeline_length == "07h42m"
        legs = {b["leg"] for b in blocks if b["kind"] != "stop"}
        assert legs == set(range(len(analysis.breakdown)))

    def test_each_stop_reads_its_clock_in_alps_time(self, verbier_gpx: bytes) -> None:
        """Strings, not datetimes: a template would show UTC."""
        analysis = analyse_gpx(verbier_gpx)

        stops = analysis.stops

        assert stops
        assert all(analysis.timeline[i]["kind"] == "stop" for i, _ in stops)
        assert ("17:10", "17:56") in [(s["started"], s["ended"]) for _, s in stops]
        assert analysis.stopped_hm is not None

    def test_an_untimed_file_has_no_timeline_or_stops(self) -> None:
        """A plan has no clock to lay out."""
        analysis = analyse_gpx(_gpx("single_track.gpx"))

        assert analysis.payload["timeline"] is None
        assert analysis.stops == []
        assert analysis.stopped_hm is None
        assert analysis.timeline_length == ""


class TestOutsideSupportedArea:
    """The flag is raised when any part of the track leaves the area."""

    def test_inside(self) -> None:
        """A bbox wholly inside is not flagged."""
        assert outside_supported_area([7.0, 46.0, 7.1, 46.1]) is False

    def test_wholly_outside(self) -> None:
        """A bbox wholly outside is flagged."""
        assert outside_supported_area([20.0, 69.0, 20.1, 69.1]) is True

    def test_crossing_the_edge(self) -> None:
        """A bbox that crosses the edge is flagged."""
        east = SUPPORTED_AREA_BOUNDS[2]
        assert outside_supported_area([east - 0.1, 46.0, east + 0.1, 46.1]) is True


class TestMinLegHeightSetting:
    """``EXPLORER_MIN_LEG_HEIGHT_M`` sets how small a leg may be (Hugo, 23 Nov)."""

    def test_a_higher_minimum_makes_fewer_legs(
        self, verbier_gpx: bytes, settings: Settings
    ) -> None:
        """Raised, more small climbs and descents join their neighbours."""
        settings.EXPLORER_MIN_LEG_HEIGHT_M = 25.0
        default = len(analyse_gpx(verbier_gpx).breakdown)
        settings.EXPLORER_MIN_LEG_HEIGHT_M = 200.0
        raised = len(analyse_gpx(verbier_gpx).breakdown)

        assert raised < default


class TestAnalyseRecording:
    """SNOW-1571: the back half of ``analyse_gpx``, from plain values."""

    def test_agrees_with_analyse_gpx(self, verbier_gpx: bytes) -> None:
        """Fed what ``analyse_gpx`` reads off the file, it answers the same."""
        parsed = parse_gpx(verbier_gpx)
        whole = analyse_gpx(verbier_gpx)
        render = build_track_render(
            strip_time(parsed.points),
            None,
            ascent_m=parsed.ascent_m,
            descent_m=parsed.descent_m,
            lifts=lift_ranges_of(parsed.points, parsed.timing) or None,
        )

        half = analyse_recording(
            name=parsed.name,
            points=parsed.points,
            timing=parsed.timing,
            started_at=parsed.started_at,
            render=render,
            slope_samples=None,
            bounds=parsed.bounds,
            distance_m=parsed.distance_m,
        )

        assert half == whole

    def test_an_untimed_track_has_no_day(self) -> None:
        """With no timing, there is no timeline, no day and no stop."""
        parsed = parse_gpx(_gpx("single_track.gpx"))
        render = build_track_render(
            strip_time(parsed.points),
            None,
            ascent_m=parsed.ascent_m,
            descent_m=parsed.descent_m,
        )

        analysis = analyse_recording(
            name=parsed.name,
            points=parsed.points,
            timing=None,
            started_at=None,
            render=render,
            slope_samples=None,
            bounds=parsed.bounds,
            distance_m=parsed.distance_m,
        )

        assert analysis.timed is False
        assert analysis.day is None
        assert analysis.payload["timeline"] is None
        assert analysis.payload["route"]["properties"]["distance_m"] == (
            parsed.distance_m
        )
