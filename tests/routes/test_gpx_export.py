"""
tests/routes/test_gpx_export.py — the stored-route GPX export (SNOW-988).

Covers ``build_gpx`` and ``gpx_filename``: what the document says about
itself, the three ways it differs from the upload, and that what comes out
can be read straight back in by the project's own parser. A timed route
(SNOW-751) writes each point's own time and round-trips to the same
offsets; an untimed one's export is pinned byte for byte. Since SNOW-1536
an edited route says it was edited and states its source count against
the points stored at upload rather than the kept part. Since SNOW-1562 a
tour (a Trip carrying a Route's recorded fields) exports as its twin route
does, named for the trip and described as a tour.
"""

from __future__ import annotations

import datetime
import re
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from apps.routes.models import Route
from apps.routes.services.edits import edit_route, restore_route
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.gpx_export import build_gpx, gpx_filename
from apps.trips.models import Trip
from tests.factories import (
    DRIFTING_TRACK,
    RouteFactory,
    TripFactory,
    drifting_track_record,
)
from track.trim import line_length_m

pytestmark = pytest.mark.django_db

# The export of the untimed route in ``test_an_untimed_route_s_export_is_
# unchanged``, as ``build_gpx`` wrote it before SNOW-751.
_UNTIMED_EXPORT = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<gpx version="1.1" creator="Snowdesk route export"\n'
    '     xmlns="http://www.topografix.com/GPX/1/1"\n'
    '     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
    '     xsi:schemaLocation="http://www.topografix.com/GPX/1/1'
    ' http://www.topografix.com/GPX/1/1/gpx.xsd">\n'
    "  <metadata>\n"
    "    <name>Col</name>\n"
    "    <desc>Reconstituted from Snowdesk stored points (route "
    "12345678-1234-5678-1234-567812345678). The uploaded file was parsed and "
    "discarded at ingest; this is not it. 2 points, the source file's own "
    "count — not simplified. Per-point timestamps are not stored and are "
    "absent here.</desc>\n"
    "    <time>2026-03-13T09:00:00Z</time>\n"
    '    <bounds minlat="46.0" minlon="7.0" maxlat="46.01" maxlon="7.01"/>\n'
    "  </metadata>\n"
    "  <trk>\n"
    "    <name>Col</name>\n"
    "    <trkseg>\n"
    '      <trkpt lat="46.000000" lon="7.000000"><ele>1000.0</ele></trkpt>\n'
    '      <trkpt lat="46.010000" lon="7.010000"></trkpt>\n'
    "    </trkseg>\n"
    "  </trk>\n"
    "</gpx>\n"
)


class TestBuildGpx:
    """Rendering one stored route as a GPX document."""

    def test_round_trips_through_the_projects_own_parser(self) -> None:
        """What we emit, ``parse_gpx`` reads back with the same geometry."""
        route = RouteFactory.create()

        parsed = parse_gpx(build_gpx(route).encode("utf-8"))

        assert parsed.point_count == route.point_count
        for original, returned in zip(route.points, parsed.points, strict=True):
            assert returned[0] == pytest.approx(original[0], abs=1e-6)
            assert returned[1] == pytest.approx(original[1], abs=1e-6)
            assert returned[2] == pytest.approx(original[2], abs=0.1)

    def test_carries_no_per_point_timestamp(self) -> None:
        """An untimed route stores no per-point time, so none is invented."""
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 41, 38, tzinfo=datetime.UTC),
            finished_at=datetime.datetime(2026, 3, 13, 14, 41, 35, tzinfo=datetime.UTC),
        )

        document = build_gpx(route)

        assert "<trkpt" in document
        assert "<time>" in document.split("</metadata>")[0]
        assert "<time>" not in document.split("</metadata>")[1]

    def test_a_timed_route_writes_a_time_on_every_point(self) -> None:
        """SNOW-751: ``started_at + t`` on each ``<trkpt>``."""
        route = RouteFactory.create(timed=True)

        track = build_gpx(route).split("</metadata>")[1]

        assert track.count("<time>") == track.count("<trkpt") == 3

    def test_a_timed_route_round_trips_to_the_same_offsets(self) -> None:
        """Uploading the export again gives a timed route with the same ``t``."""
        route = RouteFactory.create(timed=True)

        parsed = parse_gpx(build_gpx(route).encode("utf-8"))

        assert [point[3] for point in parsed.points] == [
            point[3] for point in route.points
        ]
        assert parsed.timing is not None

    def test_a_timed_route_does_not_say_its_times_are_absent(self) -> None:
        """The untimed sentence would be false of it."""
        route = RouteFactory.create(timed=True)

        assert "Per-point timestamps are not stored" not in build_gpx(route)

    def test_an_untimed_route_s_export_is_unchanged(self) -> None:
        """Byte for byte what it was before SNOW-751."""
        route = Route(
            uuid=UUID("12345678-1234-5678-1234-567812345678"),
            name="Col",
            points=[[7.0, 46.0, 1000.0], [7.01, 46.01, None]],
            point_count=2,
            source_point_count=2,
            bounds=[7.0, 46.0, 7.01, 46.01],
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=datetime.UTC),
            finished_at=datetime.datetime(2026, 3, 13, 11, 0, tzinfo=datetime.UTC),
        )

        assert build_gpx(route) == _UNTIMED_EXPORT

    def test_states_that_it_is_not_the_upload(self) -> None:
        """The description says so, so a travelling copy cannot mislead."""
        route = RouteFactory.create()

        document = build_gpx(route)

        assert "parsed and discarded at ingest; this is not it" in document

    def test_reports_a_simplified_track_as_simplified(self) -> None:
        """A thinned route says what it was thinned from."""
        route = RouteFactory.create(point_count=3, source_point_count=30_000)

        assert "simplified from 30000 in the source file" in build_gpx(route)

    def test_reports_an_unsimplified_track_as_the_sources_own_count(self) -> None:
        """Equal counts mean the file was stored whole, and it says that."""
        route = RouteFactory.create(point_count=3, source_point_count=3)

        assert "the source file's own count — not simplified" in build_gpx(route)

    def test_reports_an_unrecorded_source_count_as_unrecorded(self) -> None:
        """A pre-SNOW-988 row claims neither zero nor equality."""
        route = RouteFactory.create(point_count=3, source_point_count=None)

        document = build_gpx(route)

        assert "source count was not recorded" in document
        assert "not simplified" not in document

    def test_omits_the_element_for_a_point_with_no_elevation(self) -> None:
        """A null ``ele`` is left out rather than defaulted to zero."""
        route = RouteFactory.create(
            points=[[7.4, 46.1, None], [7.41, 46.11, 2000.0]],
            point_count=2,
            source_point_count=2,
            ascent_m=None,
            descent_m=None,
        )

        document = build_gpx(route)

        assert '<trkpt lat="46.100000" lon="7.400000"></trkpt>' in document
        assert "<ele>2000.0</ele>" in document
        assert "<ele>0" not in document

    def test_writes_the_stored_bounds(self) -> None:
        """Bounds ride in the metadata, in GPX's lat/lon attribute order."""
        route = RouteFactory.create(bounds=[7.4, 46.1, 7.42, 46.12])

        assert (
            '<bounds minlat="46.1" minlon="7.4" maxlat="46.12" maxlon="7.42"/>'
            in build_gpx(route)
        )


class TestGpxFilename:
    """Naming the download."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Col de la Chaux", "Col-de-la-Chaux.gpx"),
            ("Mont Fort // north face", "Mont-Fort-north-face.gpx"),
            ("  spaced  out  ", "spaced-out.gpx"),
        ],
    )
    def test_reduces_a_label_to_a_safe_name(self, name: str, expected: str) -> None:
        """Punctuation collapses to single hyphens and the ends are trimmed."""
        route = RouteFactory.create(name=name)

        assert gpx_filename(route) == expected

    def test_falls_back_to_the_uuid_when_a_label_reduces_to_nothing(self) -> None:
        """An unnameable route still downloads under a stable name."""
        route = RouteFactory.create(name="🏔️🏔️", source_filename="")

        assert gpx_filename(route) == f"route-{route.uuid}.gpx"


class TestBuildGpxForAnEditedRoute:
    """SNOW-1536: a route its owner cut says so."""

    def test_says_it_was_edited_and_how_much_was_kept(self) -> None:
        """The kept count against the stored count, the source against that."""
        route = RouteFactory.create(edited=True, source_point_count=4)

        document = build_gpx(route)

        assert "removed its start or its end, keeping 3 of the 4 points" in document
        assert "4 points, the source file's own count — not simplified" in document

    def test_a_cut_is_not_reported_as_a_simplification(self) -> None:
        """Fewer points than the file is the cut, not a thinning."""
        route = RouteFactory.create(edited=True, source_point_count=4)

        assert "simplified from" not in build_gpx(route)

    def test_an_edited_timed_route_writes_its_rebased_times(self) -> None:
        """SNOW-751: every <time> runs from the new started_at, t re-based."""
        route = RouteFactory.create(timed=True)
        start = route.started_at
        assert start is not None
        with patch("apps.routes.services.edits.enqueue_route_slope_sampling"):
            # Half way along the first leg: t = 1800 there, before the re-base.
            leg = line_length_m(route.points[:2])
            edit_route(route.user, route.uuid, side="start", cut_m=leg / 2)
        route.refresh_from_db()
        assert route.started_at == start + datetime.timedelta(seconds=1800)

        document = build_gpx(route)
        track = document.split("</metadata>")[1]
        times = re.findall(r"<time>([^<]+)</time>", track)

        assert times == [
            "2026-03-13T09:30:00Z",
            "2026-03-13T10:00:00Z",
            "2026-03-13T11:00:00Z",
        ]
        assert "Its times start at the first point kept." in document
        parsed = parse_gpx(document.encode("utf-8"))
        assert [point[3] for point in parsed.points] == [0, 1800, 5400]

    def test_an_edited_untimed_route_says_its_times_are_left_out(self) -> None:
        """Its original had two ends, but the kept part has none of its own."""
        route = RouteFactory.create(edited=True, started_at=None, finished_at=None)

        document = build_gpx(route)

        assert "start and finish times are left out" in document
        assert "Per-point timestamps are not stored" in document

    def test_a_route_restored_to_the_whole_line_is_described_as_its_upload(
        self,
    ) -> None:
        """original is kept after a Restore, but nothing is trimmed."""
        route = RouteFactory.create(source_point_count=3)
        with patch("apps.routes.services.edits.enqueue_route_slope_sampling"):
            edit_route(route.user, route.uuid, side="end", cut_m=1000.0)
            restore_route(route.user, route.uuid)
        route.refresh_from_db()
        assert route.original is not None

        document = build_gpx(route)

        assert "Edited in Snowdesk" not in document
        assert "removed its start or its end" not in document
        assert "3 points, the source file's own count — not simplified" in document

    def test_an_edited_drawn_route_says_so(self) -> None:
        """The drawn description carries the edit too."""
        route = RouteFactory.create(source=Route.Source.DRAWN, edited=True)

        assert "has since removed its start or its end" in build_gpx(route)


class TestBuildGpxForADrawnRoute:
    """A drawn route exports its terrain track, and says it was drawn."""

    def test_says_it_was_drawn(self) -> None:
        """No upload to disclaim; the description names the source."""
        route = RouteFactory.create(source=Route.Source.DRAWN)

        document = build_gpx(route)

        assert "Drawn on the map in Snowdesk" in document
        assert "this is not it" not in document

    def test_writes_the_terrain_track_with_the_models_heights(self) -> None:
        """Densified at the sampler's boundaries, a height on every point."""
        route = RouteFactory.create(
            source=Route.Source.DRAWN,
            points=[[lon, lat, None] for lon, lat, _ele in DRIFTING_TRACK],
            slope_samples=drifting_track_record(),
        )

        parsed = parse_gpx(build_gpx(route).encode("utf-8"))

        assert parsed.point_count > len(route.points)
        assert all(point[2] is not None for point in parsed.points)
        assert parsed.points[0][2] == pytest.approx(2000.0)

    def test_an_unsampled_drawn_route_writes_its_waypoints(self) -> None:
        """Outside the model, the waypoints alone, with no heights."""
        route = RouteFactory.create(
            source=Route.Source.DRAWN,
            points=[[7.0, 46.0, None], [7.0, 46.001, None]],
            slope_samples=None,
        )

        document = build_gpx(route)

        assert document.count("<trkpt") == 2
        assert "<ele>" not in document


class TestBuildGpxForASkiTour:
    """A saved SAC tour exports its terrain track and credits its source (SNOW-1278)."""

    def test_credits_sac_and_swisstopo(self) -> None:
        """The description names the tour it was copied from."""
        tour_uuid = uuid4()
        route = RouteFactory.create(
            source=Route.Source.SKI_TOUR, ski_tour_uuid=tour_uuid
        )

        document = build_gpx(route)

        assert f"from SAC ski tour {tour_uuid}" in document
        assert "© swisstopo" in document

    def test_writes_the_terrain_track_with_the_models_heights(self) -> None:
        """As a drawn route: a height on every point."""
        route = RouteFactory.create(
            source=Route.Source.SKI_TOUR,
            points=[[lon, lat, None] for lon, lat, _ele in DRIFTING_TRACK],
            slope_samples=drifting_track_record(),
        )

        parsed = parse_gpx(build_gpx(route).encode("utf-8"))

        assert all(point[2] is not None for point in parsed.points)


class TestBuildGpxForATour:
    """SNOW-1562: a tour's export is its twin route's, named for the trip."""

    def _pair(self) -> tuple[Route, Trip]:
        """Return a timed route and a tour holding the same recording."""
        route = RouteFactory.create(timed=True, name="Pigne")
        tour = TripFactory.create(
            tour=True,
            name="Pigne",
            points=route.points,
            started_at=route.started_at,
            finished_at=route.finished_at,
            source_point_count=route.source_point_count,
        )
        return route, tour

    def test_the_track_is_the_twin_routes(self) -> None:
        """Every point and time written is the route's."""
        route, tour = self._pair()
        track = build_gpx(route).split("<trk>", 1)[1]
        assert build_gpx(tour).split("<trk>", 1)[1] == track

    def test_it_is_described_as_a_tour(self) -> None:
        """The desc names the tour, not a route the reader has not got."""
        _, tour = self._pair()
        gpx = build_gpx(tour)
        assert f"(tour {tour.uuid})" in gpx
        assert "(route " not in gpx

    def test_round_trips_as_a_timed_track(self) -> None:
        """A tour downloaded uploads again as a timed track."""
        _, tour = self._pair()
        parsed = parse_gpx(build_gpx(tour).encode())
        assert parsed.started_at == tour.started_at

    def test_the_filename_is_the_trips_name(self) -> None:
        """Named for the trip, falling back to its route's name."""
        _, tour = self._pair()
        assert gpx_filename(tour) == "Pigne.gpx"
        unnamed = TripFactory.create(tour=True, name="", route_name="Col de Mille")
        assert gpx_filename(unnamed) == "Col-de-Mille.gpx"


class TestAKeptLineWithGaps:
    """SNOW-1732: one ``<trkseg>`` per stretch."""

    def test_each_stretch_is_its_own_segment(self) -> None:
        """Two windows kept: two segments, nothing joins the gap."""
        route = RouteFactory.create(
            points=[[7.0, 46.0 + index * 0.001, 1000.0] for index in range(11)],
            point_count=11,
        )
        with patch("apps.routes.services.edits.enqueue_route_slope_sampling"):
            edit_route(route.user, route.uuid, kept=[[0.0, 250.0], [550.0, 1000.0]])
        route.refresh_from_db()

        document = build_gpx(route)

        segments = re.findall(r"<trkseg>(.*?)</trkseg>", document, re.S)
        assert len(segments) == 2
        first, second = (segment.count("<trkpt") for segment in segments)
        assert (first, second) == (route.breaks[0], len(route.points) - route.breaks[0])

    def test_a_whole_route_is_one_segment(self) -> None:
        """No gap, as before."""
        assert build_gpx(RouteFactory.create()).count("<trkseg>") == 1

    def test_a_drawn_line_with_gaps_writes_its_terrain_in_stretches(self) -> None:
        """A drawn route's terrain track is cut at the same gaps."""
        route = RouteFactory.create(
            source=Route.Source.DRAWN,
            points=[[7.0, 46.0 + index * 0.001, None] for index in range(11)],
            point_count=11,
            breaks=[5],
        )

        assert build_gpx(route).count("<trkseg>") == 2
