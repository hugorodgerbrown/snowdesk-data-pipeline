"""
tests/regions/services/test_geometry.py — ring winding (SNOW-1375) and rounding (SNOW-1788).

The map draws each region's edge band with a positive ``line-offset`` (an
inset for a polygon), which follows ring direction, so every served ring is
RFC 7946 wound: outer rings counter-clockwise, holes clockwise. The stored fixtures are mixed, so ``rfc7946_rewind`` orients
every served geometry.
"""

from __future__ import annotations

import copy

from apps.regions.services.geometry import rfc7946_rewind, ring_area, round_geometry

# A unit square, both ways round, and a smaller square inside it.
CCW = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
CW = list(reversed(CCW))
HOLE_CCW = [[0.25, 0.25], [0.75, 0.25], [0.75, 0.75], [0.25, 0.75], [0.25, 0.25]]
HOLE_CW = list(reversed(HOLE_CCW))


def test_ring_area_sign() -> None:
    """Counter-clockwise is positive, clockwise negative."""
    assert ring_area(CCW) == 1.0
    assert ring_area(CW) == -1.0


def test_an_open_ring_far_from_the_origin_has_the_same_area() -> None:
    """The closing edge is counted, so an unclosed ring's sign holds anywhere."""
    shifted = [[x + 7.0, y + 46.0] for x, y in CCW[:-1]]
    assert ring_area(shifted) == ring_area(CCW) == 1.0
    assert ring_area(list(reversed(shifted))) == -1.0


def test_a_clockwise_outer_ring_is_reversed() -> None:
    """The common case in the fixtures."""
    out = rfc7946_rewind({"type": "Polygon", "coordinates": [CW]})
    assert out is not None
    assert ring_area(out["coordinates"][0]) > 0


def test_a_counter_clockwise_outer_ring_is_kept() -> None:
    """Already right: unchanged."""
    out = rfc7946_rewind({"type": "Polygon", "coordinates": [CCW]})
    assert out is not None
    assert out["coordinates"][0] == CCW


def test_holes_come_out_clockwise() -> None:
    """A hole wound either way ends clockwise."""
    for hole in (HOLE_CCW, HOLE_CW):
        out = rfc7946_rewind({"type": "Polygon", "coordinates": [CW, hole]})
        assert out is not None
        assert ring_area(out["coordinates"][0]) > 0
        assert ring_area(out["coordinates"][1]) < 0


def test_every_part_of_a_multipolygon() -> None:
    """Each polygon of a MultiPolygon is oriented on its own."""
    geometry = {"type": "MultiPolygon", "coordinates": [[CW], [CCW, HOLE_CCW]]}
    out = rfc7946_rewind(geometry)
    assert out is not None
    for polygon in out["coordinates"]:
        assert ring_area(polygon[0]) > 0
        for hole in polygon[1:]:
            assert ring_area(hole) < 0


def test_idempotent_and_does_not_mutate() -> None:
    """Twice is once, and the stored boundary is left as it was."""
    geometry = {"type": "Polygon", "coordinates": [CW, HOLE_CCW]}
    before = copy.deepcopy(geometry)
    once = rfc7946_rewind(geometry)
    assert rfc7946_rewind(once) == once
    assert geometry == before


def test_other_geometries_pass_through() -> None:
    """None and non-polygons come back as given."""
    point = {"type": "Point", "coordinates": [7.0, 46.0]}
    assert rfc7946_rewind(None) is None
    assert rfc7946_rewind(point) is point


# A ring with long decimals and a height, and the same ring rounded.
LONG = [
    [7.123456789, 46.1, 1500.0],
    [7.2, 46.100000499, 1510.0],
    [7.2, 46.2, 1520.0],
    [7.123456789, 46.1, 1500.0],
]
SHORT = [[7.123457, 46.1], [7.2, 46.1], [7.2, 46.2], [7.123457, 46.1]]


def test_round_a_polygon_with_a_hole() -> None:
    """Every ring is rounded, loses its height and stays closed."""
    out = round_geometry({"type": "Polygon", "coordinates": [LONG, LONG]})
    assert out == {"type": "Polygon", "coordinates": [SHORT, SHORT]}
    assert all(ring[0] == ring[-1] for ring in out["coordinates"])


def test_round_every_part_of_a_multipolygon() -> None:
    """Each polygon and its holes are rounded."""
    out = round_geometry(
        {"type": "MultiPolygon", "coordinates": [[LONG], [LONG, LONG]]}
    )
    assert out == {"type": "MultiPolygon", "coordinates": [[SHORT], [SHORT, SHORT]]}


def test_round_does_not_mutate_and_passes_others_through() -> None:
    """The stored boundary is left as it was; None and points come back."""
    geometry = {"type": "Polygon", "coordinates": [LONG]}
    before = copy.deepcopy(geometry)
    once = round_geometry(geometry)
    assert geometry == before
    assert round_geometry(once) == once
    point = {"type": "Point", "coordinates": [7.123456789, 46.0]}
    assert round_geometry(None) is None
    assert round_geometry(point) is point
