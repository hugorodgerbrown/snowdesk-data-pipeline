"""
tests/explorer/test_analyse.py — one GPX file analysed in memory (SNOW-1540).

Covers ``apps/explorer/services/analyse.py``: the payload the explorer's map
and profile draw, the supported-area flag, the parse error passed through,
and that nothing is written. The terrain walk is patched to a recorded
slope record where a test needs one; otherwise the autouse
``_no_live_terrain_origin`` fixture makes it answer None, as it does
outside the terrain model's coverage.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.explorer.services.analyse import analyse_gpx, outside_supported_area
from apps.regions.services.basemap_tiles import SUPPORTED_AREA_BOUNDS
from apps.routes.models import Route
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.gpx import GPXParseError
from apps.trips.models import Trip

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
