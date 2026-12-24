"""
tests/routes/test_lift_kinds.py — naming a ride's lift from the map (SNOW-994).

apps/routes/services/lift_kinds.py, with the tile fetch stubbed: real
vector tiles are encoded here with ``mapbox_vector_tile`` from lift lines
placed in degrees, so the decode and the coordinate maths run for real.
Covered: the kind map for both tilesets, the 50 m station match in
either order with the nearest winning, swisstopo asked first inside
Switzerland and OpenFreeMap alone beyond it, a failed fetch leaving the
kind unknown but checked, the stored write (timing, original and render
together), and the enqueue after the commit only for a route with rides.
SNOW-1546: a ride's stored station anchors are where the lookup reads its
stations, and every write keeps the ride whole, anchors and all.
"""

from __future__ import annotations

import math
from typing import Any
from unittest.mock import MagicMock, patch

import mapbox_vector_tile
import pytest
import requests
from django.core.cache import cache

from apps.core.command_tasks import backing_off, clear_back_off
from apps.routes.models import Route
from apps.routes.services import lift_kinds
from apps.routes.services.lift_kinds import (
    LIFT_TILE_ZOOM,
    LIFT_TILES,
    LiftTileError,
    _clipped,
    _kind_of,
    _Lookup,
    _pieces,
    _tile_of,
    enqueue_lift_kinds,
    fetch_tile,
    match_kind,
    name_lifts,
    name_route_lifts,
    named_original,
    named_timing,
    needs_lift_kinds,
    resolve_lift_kinds,
)
from apps.routes.services.track_render import render_of
from apps.trips.models import Trip
from tests.factories import RouteFactory, TripFactory
from track.geo import EARTH_RADIUS_M, haversine_m

pytestmark = pytest.mark.django_db

_TASK = "apps.routes.services.lift_kinds.resolve_lift_kinds"

_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180

# A ride in Verbier: bottom station, and a top station about 1.1 km north.
BOTTOM = (7.30, 46.10)
TOP = (7.30, 46.11)
# The same, beyond Switzerland's bounding box (Val d'Isère).
BOTTOM_FR = (6.98, 45.44)
TOP_FR = (6.98, 45.45)


def _north(point: tuple[float, float], metres: float) -> tuple[float, float]:
    """Return ``point`` moved ``metres`` north."""
    return point[0], point[1] + metres / _M_PER_DEG


def _tile_xy(lon: float, lat: float, x: int, y: int) -> tuple[float, float]:
    """Return a point in tile ``(x, y)``'s own units, y running down."""
    count = 2**LIFT_TILE_ZOOM
    px = (lon + 180.0) / 360.0 * count
    py = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * count
    return (px - x) * 4096, (py - y) * 4096


def _tile(
    lines: list[tuple[dict[str, Any], list[tuple[float, float]]]], x: int, y: int
) -> bytes:
    """Encode one tile's ``transportation`` layer from lines in degrees.

    Args:
        lines: ``(properties, [(lon, lat), …])`` per lift line.
        x: The tile's column.
        y: Its row.

    Returns:
        The tile's bytes.

    """
    features = [
        {
            "geometry": "LINESTRING ("
            + ", ".join(
                "{:.3f} {:.3f}".format(*_tile_xy(lon, lat, x, y)) for lon, lat in line
            )
            + ")",
            "properties": properties,
        }
        for properties, line in lines
    ]
    return bytes(
        mapbox_vector_tile.encode(
            [{"name": "transportation", "features": features}],
            default_options={"y_coord_down": True},
        )
    )


class _Tiles:
    """A stub tile host: every tile holds the same lines, by source."""

    def __init__(
        self, **sources: list[tuple[dict[str, Any], list[tuple[float, float]]]]
    ) -> None:
        """Hold each source's lines.

        Args:
            **sources: ``swisstopo`` and ``openfreemap`` line lists.

        """
        self.sources = sources
        self.urls: list[str] = []

    def fetch(self, url: str) -> bytes | None:
        """Answer one tile URL from its source's lines."""
        self.urls.append(url)
        source = "swisstopo" if "/ch/" in url else "openfreemap"
        z, x, y = (int(part) for part in url.rsplit(".", 1)[0].split("/")[-3:])
        assert z == LIFT_TILE_ZOOM
        return _tile(self.sources.get(source, []), x, y)

    def fetch_json(self, url: str) -> Any:
        """Answer OpenFreeMap's TileJSON."""
        self.urls.append(url)
        return {"tiles": ["http://tiles.test/planet/{z}/{x}/{y}.pbf"]}

    def lookup(self) -> _Lookup:
        """Return a lookup reading these tiles."""
        return _Lookup(self.fetch, self.fetch_json)


def _swisstopo(
    kind: str, line: list[tuple[float, float]]
) -> tuple[dict[str, Any], list[tuple[float, float]]]:
    """Return a swisstopo lift line: the kind is its ``class``."""
    return {"class": kind}, line


def _openmaptiles(
    kind: str, line: list[tuple[float, float]]
) -> tuple[dict[str, Any], list[tuple[float, float]]]:
    """Return an OpenMapTiles lift line: ``aerialway`` with the kind as subclass."""
    return {"class": "aerialway", "subclass": kind}, line


class TestKindMap:
    """The four kinds the route shows, from both tilesets."""

    @pytest.mark.parametrize(
        ("properties", "kind"),
        [
            ({"class": "cable_car"}, "cable_car"),
            ({"class": "gondola"}, "gondola"),
            ({"class": "chair_lift"}, "chair_lift"),
            ({"class": "drag_lift"}, "drag_lift"),
            ({"class": "aerialway", "subclass": "mixed_lift"}, "gondola"),
            ({"class": "aerialway", "subclass": "t-bar"}, "drag_lift"),
            ({"class": "aerialway", "subclass": "platter"}, "drag_lift"),
            ({"class": "aerialway", "subclass": "rope_tow"}, "drag_lift"),
            ({"class": "aerialway", "subclass": "zip_line"}, None),
            ({"class": "path"}, None),
            ({}, None),
        ],
    )
    def test_kind(self, properties: dict[str, Any], kind: str | None) -> None:
        """Swisstopo's class, OpenMapTiles' subclass, the same OSM values."""
        assert _kind_of(properties) == kind


class TestDecode:
    """A tile's lift lines come back where they were drawn."""

    def test_the_ends_round_trip(self) -> None:
        """Both ends within a metre, and the path beside them ignored."""
        x, y = _tile_of(*BOTTOM)
        raw = _tile(
            [
                _swisstopo("gondola", [BOTTOM, _north(BOTTOM, 300)]),
                ({"class": "path"}, [BOTTOM, TOP]),
            ],
            x,
            y,
        )

        pieces = _pieces(raw, x, y)

        assert len(pieces) == 1
        kind, start, end = pieces[0]
        assert kind == "gondola"
        assert lift_kinds._distance(start, BOTTOM) < 1.0
        assert lift_kinds._distance(end, _north(BOTTOM, 300)) < 1.0

    def test_a_lift_across_a_tile_edge_is_cut_there_and_joined(self) -> None:
        """Each tile keeps its own side of the edge; the two halves name it."""
        x, y = _tile_of(*BOTTOM)
        edge_lat = math.degrees(
            math.atan(math.sinh(math.pi * (1 - 2 * y / 2**LIFT_TILE_ZOOM)))
        )
        bottom, top = (BOTTOM[0], edge_lat - 0.003), (BOTTOM[0], edge_lat + 0.003)
        lines = [_swisstopo("gondola", [bottom, top])]

        below = _pieces(_tile(lines, x, y), x, y)
        above = _pieces(_tile(lines, x, y - 1), x, y - 1)

        assert len(below) == len(above) == 1
        assert lift_kinds._distance(below[0][2], (BOTTOM[0], edge_lat)) < 1.0
        assert lift_kinds._distance(above[0][1], (BOTTOM[0], edge_lat)) < 1.0
        assert match_kind(below + above, bottom, top) == "gondola"
        assert match_kind(below, bottom, top) is None

    def test_a_line_wholly_outside_the_tile_holds_nothing(self) -> None:
        """Drawn only in the buffer: not this tile's lift."""
        assert _clipped([[-50, 10], [-10, 40]], 4096) == []

    def test_a_line_leaving_and_re_entering_is_two_runs(self) -> None:
        """Out across one edge and back in: two pieces, not one."""
        runs = _clipped([[100, 100], [100, -100], [200, -100], [200, 100]], 4096)
        assert runs == [[(100.0, 100.0), (100.0, 0.0)], [(200.0, 0.0), (200.0, 100.0)]]

    def test_a_tile_without_the_layer_holds_nothing(self) -> None:
        """No ``transportation`` layer, no lift."""
        raw = bytes(mapbox_vector_tile.encode([{"name": "water", "features": []}]))
        assert _pieces(raw, 0, 0) == []


class TestMatch:
    """Both stations within 50 m of a line's two ends."""

    def test_both_ends_match(self) -> None:
        """A line from station to station names the ride."""
        pieces = [("gondola", _north(BOTTOM, 20), _north(TOP, -30))]
        assert match_kind(pieces, BOTTOM, TOP) == "gondola"

    def test_either_order(self) -> None:
        """A line drawn top to bottom is the same lift."""
        pieces = [("chair_lift", TOP, BOTTOM)]
        assert match_kind(pieces, BOTTOM, TOP) == "chair_lift"

    def test_beyond_50_m_does_not_match(self) -> None:
        """A line ending 60 m off a station is another lift's."""
        pieces = [("gondola", _north(BOTTOM, 60), TOP)]
        assert match_kind(pieces, BOTTOM, TOP) is None

    def test_the_nearest_wins(self) -> None:
        """Two lines from the same stations: the closer names the ride."""
        pieces = [
            ("chair_lift", _north(BOTTOM, 40), _north(TOP, 40)),
            ("drag_lift", _north(BOTTOM, 5), _north(TOP, -5)),
        ]
        assert match_kind(pieces, BOTTOM, TOP) == "drag_lift"

    def test_two_pieces_of_one_kind_join_across_a_tile_edge(self) -> None:
        """A clipped lift's two pieces each hold one station."""
        middle = _north(BOTTOM, 500)
        pieces = [("gondola", BOTTOM, middle), ("gondola", middle, TOP)]
        assert match_kind(pieces, BOTTOM, TOP) == "gondola"

    def test_two_lifts_of_one_kind_do_not_join(self) -> None:
        """Codex's case: two separate gondolas never name a ride between them."""
        pieces = [
            ("gondola", (7.30, 46.000), (7.30, 46.002)),
            ("gondola", (7.30, 46.008), (7.30, 46.010)),
        ]
        assert match_kind(pieces, (7.30, 46.000), (7.30, 46.010)) is None

    def test_a_joined_line_matches_only_its_free_ends(self) -> None:
        """The seam between two pieces is no station."""
        middle = _north(BOTTOM, 500)
        pieces = [("gondola", BOTTOM, middle), ("gondola", middle, TOP)]
        assert match_kind(pieces, BOTTOM, middle) is None

    def test_pieces_of_two_kinds_do_not_join(self) -> None:
        """A chair at the bottom and a drag at the top are not one lift."""
        middle = _north(BOTTOM, 500)
        pieces = [("chair_lift", BOTTOM, middle), ("drag_lift", middle, TOP)]
        assert match_kind(pieces, BOTTOM, TOP) is None


class TestLookup:
    """Which tileset is asked, and what a failure leaves."""

    def test_inside_switzerland_swisstopo_answers(self) -> None:
        """Swisstopo names it; OpenFreeMap is never asked."""
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])
        assert tiles.lookup().kind(BOTTOM, TOP) == "gondola"
        assert all("/ch/" in url for url in tiles.urls)

    def test_inside_switzerland_openfreemap_fills_a_gap(self) -> None:
        """Swisstopo names nothing there, so OpenFreeMap is asked."""
        tiles = _Tiles(openfreemap=[_openmaptiles("chair_lift", [BOTTOM, TOP])])
        assert tiles.lookup().kind(BOTTOM, TOP) == "chair_lift"

    def test_beyond_switzerland_only_openfreemap(self) -> None:
        """Val d'Isère: swisstopo is not asked."""
        tiles = _Tiles(
            swisstopo=[_swisstopo("cable_car", [BOTTOM_FR, TOP_FR])],
            openfreemap=[_openmaptiles("gondola", [BOTTOM_FR, TOP_FR])],
        )
        assert tiles.lookup().kind(BOTTOM_FR, TOP_FR) == "gondola"
        assert not any("/ch/" in url for url in tiles.urls)

    def test_a_failed_source_is_asked_once(self) -> None:
        """One refusal closes the source for the run; the kind is unknown."""
        calls: list[str] = []

        def refuse(url: str) -> bytes | None:
            """Refuse every tile, counting the asks."""
            calls.append(url)
            raise LiftTileError("refused")

        def no_json(url: str) -> Any:
            """Refuse the TileJSON."""
            raise requests.ConnectionError("refused")

        lookup = _Lookup(refuse, no_json)
        assert lookup.kind(BOTTOM, TOP) is None
        assert lookup.kind(BOTTOM, TOP) is None
        assert len(calls) == 1

    def test_a_held_lookup_answers_only_from_what_it_holds(self) -> None:
        """Once held, a tile already read still answers; an unread one is not fetched."""
        tiles = _Tiles(
            swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])],
            openfreemap=[_openmaptiles("gondola", [BOTTOM_FR, TOP_FR])],
        )
        lookup = tiles.lookup()
        assert lookup.kind(BOTTOM, TOP) == "gondola"
        asked = list(tiles.urls)

        lookup.hold()

        assert lookup.kind(BOTTOM, TOP) == "gondola"
        assert lookup.kind(BOTTOM_FR, TOP_FR) is None
        assert tiles.urls == asked

    def test_a_ride_spanning_too_many_tiles_is_not_looked_up(self) -> None:
        """Tens of km is no lift: nothing is fetched."""
        tiles = _Tiles()
        assert tiles.lookup().kind(BOTTOM, (7.6, 46.4)) is None
        assert tiles.urls == []


def _timed_line() -> list[list[Any]]:
    """Return a stored timed track: bottom station at 0 s, top at 300 s."""
    return [[*BOTTOM, 1500.0, 0], [*TOP, 2200.0, 300], [*_north(TOP, 200), 2150.0, 400]]


def _waiting() -> dict[str, Any]:
    """Return a timing record with one ride still to name."""
    return {
        "v": 1,
        "pauses": [],
        "gaps": [],
        "paused_s": 0,
        "lifts": [[0, 300, None]],
        "lifts_checked": False,
    }


class TestNamedTiming:
    """A record named, and checked, whatever the tiles said."""

    def test_a_ride_is_named_and_checked(self) -> None:
        """The kind is written into the ride; the rest is kept."""
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])
        named = named_timing(_timed_line(), _waiting(), tiles.lookup())
        assert named is not None
        assert named["lifts"] == [[0, 300, "gondola"]]
        assert named["lifts_checked"] is True
        assert named["paused_s"] == 0

    def test_nothing_on_the_map_is_checked_unknown(self) -> None:
        """No lift line there: unknown, and not waiting any more."""
        named = named_timing(_timed_line(), _waiting(), _Tiles().lookup())
        assert named is not None
        assert named["lifts"] == [[0, 300, None]]
        assert named["lifts_checked"] is True

    def test_a_stored_kind_survives_a_failed_lookup(self) -> None:
        """SNOW-1740: a ride named at upload keeps its name beside a new one."""

        def refuse(url: str) -> bytes | None:
            """Fail every tile, as a host that is down does."""
            raise LiftTileError(url)

        timing = {**_waiting(), "lifts": [[0, 300, "gondola"], [300, 400, None]]}
        named = named_timing(
            _timed_line(), timing, _Lookup(refuse, lambda url: {"tiles": []})
        )
        assert named is not None
        assert named["lifts"] == [[0, 300, "gondola"], [300, 400, None]]
        assert named["lifts_checked"] is True

    def test_a_stored_kind_survives_a_lookup_answering_another(self) -> None:
        """The map now draws a chair there: the stored gondola stays, unasked."""
        tiles = _Tiles(swisstopo=[_swisstopo("chair_lift", [BOTTOM, TOP])])
        timing = {**_waiting(), "lifts": [[0, 300, "gondola", *BOTTOM, *TOP]]}
        named = named_timing(_timed_line(), timing, tiles.lookup())
        assert named is not None
        assert named["lifts"] == [[0, 300, "gondola", *BOTTOM, *TOP]]
        assert tiles.urls == []

    def test_a_checked_record_is_left_alone(self) -> None:
        """Nothing to do, nothing fetched."""
        tiles = _Tiles()
        timing = {**_waiting(), "lifts_checked": True}
        assert named_timing(_timed_line(), timing, tiles.lookup()) is timing
        assert named_timing(_timed_line(), None, tiles.lookup()) is None
        assert tiles.urls == []


def _thinned_line() -> list[list[Any]]:
    """Return a thinned stored track: bottom wait from 0 s, top left at 500 s.

    Placed by time, a ride from 200 s to 300 s would sit 440 m above the
    bottom station and 440 m below the top: neither end within 50 m.
    """
    return [[*BOTTOM, 1500.0, 0], [*TOP, 2200.0, 500], [*_north(TOP, 200), 2150.0, 600]]


def _anchored() -> dict[str, Any]:
    """Return a timing record with one anchored ride still to name."""
    return {**_waiting(), "lifts": [[200, 300, None, *BOTTOM, *TOP]]}


class TestAnchoredStations:
    """SNOW-1546: the lookup reads a ride's stations from its anchors."""

    def test_the_anchors_are_the_stations_looked_up(self) -> None:
        """The thinned line's times miss both stations; the anchors hit them."""
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])
        named = named_timing(_thinned_line(), _anchored(), tiles.lookup())
        assert named is not None
        assert named["lifts"] == [[200, 300, "gondola", *BOTTOM, *TOP]]

    def test_by_time_alone_the_same_ride_names_nothing(self) -> None:
        """Without anchors the stations fall mid-cable, beyond 50 m."""
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])
        waiting = {**_waiting(), "lifts": [[200, 300, None]]}
        named = named_timing(_thinned_line(), waiting, tiles.lookup())
        assert named is not None
        assert named["lifts"] == [[200, 300, None]]

    def test_a_null_end_falls_back_to_the_track(self) -> None:
        """A trimmed start is read off the line; the top keeps its anchor."""
        lookup = MagicMock(spec=_Lookup)
        lookup.kind.return_value = "chair_lift"
        waiting = {**_waiting(), "lifts": [[0, 300, None, None, None, *TOP]]}
        named = named_timing(_thinned_line(), waiting, lookup)
        assert named is not None
        assert named["lifts"] == [[0, 300, "chair_lift", None, None, *TOP]]
        lookup.kind.assert_called_once_with(BOTTOM, TOP)

    def test_the_stored_rides_keep_their_anchors(self) -> None:
        """Timing, ``original`` and the render all keep the anchored ride."""
        route = RouteFactory.create(points=_thinned_line(), timing=_anchored())
        route.original = {
            "points": _thinned_line(),
            "timing": _anchored(),
            "kept": [0, 1],
        }
        route.save(update_fields=["original"])
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])

        assert name_route_lifts(route.pk, tiles.lookup()) == "named"

        route.refresh_from_db()
        anchored = [[200, 300, "gondola", *BOTTOM, *TOP]]
        assert route.timing is not None
        assert route.timing["lifts"] == anchored
        assert route.original is not None
        assert route.original["timing"]["lifts"] == anchored
        assert route.track_render is not None
        (wired,) = route.track_render["lift_ranges"]
        assert wired["kind"] == "gondola"
        geometry = route.track_render["geometry"]
        assert geometry[wired["point_from"]][:2] == pytest.approx(list(BOTTOM))
        assert geometry[wired["point_to"]][:2] == pytest.approx(list(TOP))


class TestStoredWrite:
    """The task's write: timing, original and render together."""

    def _route(self, **fields: Any) -> Route:
        """Return a stored timed route with one ride waiting for its kind."""
        return RouteFactory.create(points=_timed_line(), timing=_waiting(), **fields)

    def test_the_kind_reaches_timing_and_render(self) -> None:
        """One write: the record and the drawing agree."""
        route = self._route()
        tiles = _Tiles(swisstopo=[_swisstopo("chair_lift", [BOTTOM, TOP])])

        assert name_route_lifts(route.pk, tiles.lookup()) == "named"

        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts"] == [[0, 300, "chair_lift"]]
        assert route.timing["lifts_checked"] is True
        assert route.track_render is not None
        assert route.track_render["lift_ranges"][0]["kind"] == "chair_lift"

    def test_the_originals_rides_are_named_too(self) -> None:
        """An edited route's Restore brings back a named ride."""
        route = self._route()
        route.original = {"points": _timed_line(), "timing": _waiting(), "kept": [0, 1]}
        route.save(update_fields=["original"])
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])

        name_route_lifts(route.pk, tiles.lookup())

        route.refresh_from_db()
        assert route.original is not None
        assert route.original["timing"]["lifts"] == [[0, 300, "gondola"]]
        assert route.original["timing"]["lifts_checked"] is True

    def test_an_interim_render_has_its_kinds_written_in(self) -> None:
        """An edited route still waiting for its walk keeps its drawing."""
        route = self._route(slope_samples=None)
        render = {**render_of(route), "marker": True}
        route.original = {"points": _timed_line(), "timing": None, "kept": [0, 1]}
        route.track_render = render
        route.save(update_fields=["original", "track_render"])
        tiles = _Tiles(swisstopo=[_swisstopo("drag_lift", [BOTTOM, TOP])])

        name_route_lifts(route.pk, tiles.lookup())

        route.refresh_from_db()
        assert route.track_render is not None
        assert route.track_render["marker"] is True
        assert route.track_render["lift_ranges"][0]["kind"] == "drag_lift"

    def test_an_interim_render_with_another_ride_count_keeps_its_kinds(self) -> None:
        """Rides cannot be paired by position, so none is named in the interim."""
        route = self._route(slope_samples=None)
        render = render_of(route)
        extra = {**render["lift_ranges"][0], "i": 2}
        render = {**render, "lift_ranges": [*render["lift_ranges"], extra]}
        route.original = {"points": _timed_line(), "timing": None, "kept": [0, 1]}
        route.track_render = render
        route.save(update_fields=["original", "track_render"])
        tiles = _Tiles(swisstopo=[_swisstopo("drag_lift", [BOTTOM, TOP])])

        name_route_lifts(route.pk, tiles.lookup())

        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts"] == [[0, 300, "drag_lift"]]
        assert route.track_render is not None
        assert [entry["kind"] for entry in route.track_render["lift_ranges"]] == [
            None,
            None,
        ]

    def test_a_row_edited_before_the_lock_fetches_nothing_under_it(self) -> None:
        """A ride the prefetch never saw is left unknown, and checked."""
        route = self._route()
        french = [[*BOTTOM_FR, 1800.0, 0], [*TOP_FR, 2500.0, 300]]
        tiles = _Tiles(
            swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])],
            openfreemap=[_openmaptiles("gondola", [BOTTOM_FR, TOP_FR])],
        )
        asked: list[str] = []

        def fetch(url: str) -> bytes | None:
            """Answer the prefetch, then move the ride to France on the row."""
            asked.append(url)
            Route.objects.filter(pk=route.pk).update(points=french)
            return tiles.fetch(url)

        def fetch_json(url: str) -> Any:
            """Record a TileJSON read, which must not happen."""
            asked.append(url)
            return tiles.fetch_json(url)

        assert name_route_lifts(route.pk, _Lookup(fetch, fetch_json)) == "named"

        assert all("/ch/" in url for url in asked)
        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts"] == [[0, 300, None]]
        assert route.timing["lifts_checked"] is True

    def test_nothing_waiting_writes_nothing(self) -> None:
        """A checked route is left as it is."""
        route = RouteFactory.create(
            points=_timed_line(), timing={**_waiting(), "lifts_checked": True}
        )
        assert name_route_lifts(route.pk, _Tiles().lookup()) == "checked"

    def test_a_deleted_route_is_gone(self) -> None:
        """Deleted between the enqueue and the run."""
        assert name_route_lifts(0, _Tiles().lookup()) == "gone"


class TestTask:
    """The task, the breaker and the enqueue."""

    def test_the_task_against_a_refused_host_leaves_the_kind_unknown(self) -> None:
        """The tests' closed port: checked, kind null, no exception."""
        route = RouteFactory.create(points=_timed_line(), timing=_waiting())

        resolve_lift_kinds.call(route.pk)

        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts"] == [[0, 300, None]]
        assert route.timing["lifts_checked"] is True

    def test_an_open_breaker_fetches_nothing(self) -> None:
        """Backing off: checked unknown, not one request."""
        route = RouteFactory.create(points=_timed_line(), timing=_waiting())
        lift_kinds.back_off(LIFT_TILES, 60)
        try:
            with patch("apps.routes.services.lift_kinds.requests.get") as get:
                assert resolve_lift_kinds.call(route.pk) is None
            get.assert_not_called()
        finally:
            clear_back_off(LIFT_TILES)
        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lifts_checked"] is True

    def test_enqueued_after_the_commit_only_with_rides(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A route with rides waiting enqueues on commit; one without, never."""
        waiting = RouteFactory.create(points=_timed_line(), timing=_waiting())
        plain = RouteFactory.create()
        with patch(_TASK) as task_:
            with django_capture_on_commit_callbacks(execute=False) as callbacks:
                enqueue_lift_kinds(waiting)
                enqueue_lift_kinds(plain)
            task_.enqueue.assert_not_called()
            assert len(callbacks) == 1
            callbacks[0]()
        task_.enqueue.assert_called_once_with(waiting.pk)

    def test_a_ride_waiting_in_the_original_alone_enqueues(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """SNOW-1740: a ride added outside the kept line is still named."""
        route = RouteFactory.create(
            points=_timed_line(),
            timing={**_waiting(), "lifts": [], "lifts_checked": True},
            original={"points": _timed_line(), "timing": _waiting(), "kept": [0, 1]},
        )
        with patch(_TASK) as task_:
            with django_capture_on_commit_callbacks(execute=True):
                enqueue_lift_kinds(route)
        task_.enqueue.assert_called_once_with(route.pk)

    def test_an_enqueue_failure_is_logged_not_raised(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The upload has committed; its rides draw as a plain Lift."""
        waiting = RouteFactory.create(points=_timed_line(), timing=_waiting())
        with (
            patch(_TASK) as task_,
            django_capture_on_commit_callbacks(execute=True),
        ):
            task_.enqueue.side_effect = RuntimeError
            enqueue_lift_kinds(waiting)
        task_.enqueue.assert_called_once_with(waiting.pk)

    def test_needs_lift_kinds(self) -> None:
        """Only rides still waiting."""
        assert needs_lift_kinds(_waiting())
        assert not needs_lift_kinds({**_waiting(), "lifts_checked": True})
        assert not needs_lift_kinds({**_waiting(), "lifts": []})
        assert not needs_lift_kinds(None)


class TestMarkedLifts:
    """SNOW-1741: a lift the owner marked is named, and the mark with it."""

    def _untimed(self) -> list[list[Any]]:
        """Return the timed line without its times: a lift the owner marked."""
        return [point[:3] for point in _timed_line()]

    def test_a_marked_range_on_an_untimed_line_is_named(self) -> None:
        """A range waiting in lift_ranges is named at its two ends."""
        points = self._untimed()
        top_m = haversine_m(BOTTOM[1], BOTTOM[0], TOP[1], TOP[0])
        timing = {
            "lift_ranges": [
                {"from_m": 0.0, "to_m": top_m, "kind": None, "duration_s": None}
            ],
            "lifts_checked": False,
        }
        tiles = _Tiles(swisstopo=[_swisstopo("gondola", [BOTTOM, TOP])])

        named = named_timing(points, timing, tiles.lookup())

        assert named is not None
        assert named["lift_ranges"][0]["kind"] == "gondola"
        assert named["lifts_checked"] is True
        assert "lifts" not in named

    def test_an_added_lift_is_named_and_written_into_its_mark(self) -> None:
        """The task names the live ride and writes the kind into the mark."""
        points = self._untimed()
        top_m = round(haversine_m(BOTTOM[1], BOTTOM[0], TOP[1], TOP[0]), 1)
        route = RouteFactory.create(
            points=points,
            timing={
                "lift_ranges": [
                    {"from_m": 0.0, "to_m": top_m, "kind": None, "duration_s": None}
                ],
                "lifts_checked": False,
            },
        )
        route.original = {
            "points": points,
            "timing": None,
            "kept": [[0.0, 1.0]],
            "marks": {
                "lifts_added": [[0.0, top_m, None]],
                "lifts_removed": [],
                "joins": [],
            },
        }
        route.save(update_fields=["original"])
        tiles = _Tiles(swisstopo=[_swisstopo("cable_car", [BOTTOM, TOP])])

        assert name_route_lifts(route.pk, tiles.lookup()) == "named"

        route.refresh_from_db()
        assert route.timing is not None
        assert route.timing["lift_ranges"][0]["kind"] == "cable_car"
        assert route.original is not None
        assert route.original["marks"]["lifts_added"] == [[0.0, top_m, "cable_car"]]

    def test_a_named_mark_is_not_looked_up_again(self) -> None:
        """An original with every mark named is left as it is."""
        original = {
            "points": self._untimed(),
            "timing": None,
            "marks": {"lifts_added": [[0.0, 10.0, "gondola"]]},
        }
        tiles = _Tiles()

        assert named_original(original, tiles.lookup()) is original
        assert named_original(None, tiles.lookup()) is None
        assert tiles.urls == []

    def test_needs_lift_kinds_for_a_range_in_metres(self) -> None:
        """An untimed line's waiting ranges need naming too."""
        assert needs_lift_kinds(
            {"lift_ranges": [{"from_m": 0, "to_m": 5}], "lifts_checked": False}
        )


class TestFetchTile:
    """One paced request, and what each answer means."""

    def _response(self, status: int, content: bytes = b"tile") -> MagicMock:
        """Return a stub response."""
        response = MagicMock(status_code=status, content=content)
        return response

    def setup_method(self) -> None:
        """Start every test with the breaker closed and no slot held."""
        cache.clear()

    def test_200_is_the_tile(self) -> None:
        """An answer is the tile's bytes."""
        with patch("requests.get", return_value=self._response(200)):
            assert fetch_tile("http://tiles.test/1.pbf") == b"tile"

    def test_404_is_no_data(self) -> None:
        """Nothing there is an empty tile, not a failure."""
        with patch("requests.get", return_value=self._response(404)):
            assert fetch_tile("http://tiles.test/1.pbf") is None

    def test_429_opens_the_breaker(self) -> None:
        """Too many requests fails and closes the hosts."""
        with patch("requests.get", return_value=self._response(429)):
            with pytest.raises(LiftTileError):
                fetch_tile("http://tiles.test/1.pbf")
        assert backing_off(LIFT_TILES)
        clear_back_off(LIFT_TILES)

    def test_403_fails_without_the_breaker(self) -> None:
        """A refusal fails this tile alone."""
        with patch("requests.get", return_value=self._response(403)):
            with pytest.raises(LiftTileError):
                fetch_tile("http://tiles.test/1.pbf")
        assert not backing_off(LIFT_TILES)

    def test_a_refused_connection_fails(self) -> None:
        """No host, no tile."""
        with patch("requests.get", side_effect=requests.ConnectionError("no")):
            with pytest.raises(LiftTileError):
                fetch_tile("http://tiles.test/1.pbf")


class TestUpload:
    """upload_route enqueues the lookup for a route that rode a lift."""

    def test_an_upload_with_a_ride_enqueues(self) -> None:
        """Called with the stored route, after the slope walk is enqueued."""
        from apps.routes.services.canonical import recording_documents
        from apps.routes.services.routes import upload_route
        from tests.factories import UserFactory

        raw = dict(recording_documents())["verbier-lift-served-day.gpx"]
        with (
            patch("apps.routes.services.routes.enqueue_route_slope_sampling"),
            patch("apps.routes.services.routes.enqueue_lift_kinds") as enqueue,
        ):
            route, _ = upload_route(UserFactory.create(), raw)
        enqueue.assert_called_once_with(route)


class TestTourParity:
    """SNOW-1562: a tour's rides are named as its twin route's are."""

    def test_a_tour_is_named_as_its_route(self) -> None:
        """Same recording, same tiles: the same timing and the same render."""
        tiles = _Tiles(swisstopo=[_swisstopo("chair_lift", [BOTTOM, TOP])])
        route = RouteFactory.create(points=_timed_line(), timing=_waiting())
        tour = TripFactory.create(tour=True, points=_timed_line(), timing=_waiting())

        assert name_route_lifts(route.pk, tiles.lookup()) == "named"
        assert name_lifts(Trip, tour.pk, tiles.lookup()) == "named"

        route.refresh_from_db()
        tour.refresh_from_db()
        assert tour.timing == route.timing
        assert tour.track_render is not None
        assert route.track_render is not None
        assert tour.track_render["lift_ranges"] == route.track_render["lift_ranges"]

    def test_a_gone_tour_is_gone(self) -> None:
        """A tour deleted before its task ran is not an error."""
        assert name_lifts(Trip, 0, _Tiles().lookup()) == "gone"

    def test_the_enqueue_takes_the_tours_task(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The worker passed is the one queued, with the tour's pk."""
        tour = TripFactory.create(tour=True, points=_timed_line(), timing=_waiting())
        worker = MagicMock()
        with django_capture_on_commit_callbacks(execute=True):
            enqueue_lift_kinds(tour, worker)
        worker.enqueue.assert_called_once_with(tour.pk)
