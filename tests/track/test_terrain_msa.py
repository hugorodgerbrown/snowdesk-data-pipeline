"""
tests/track/test_terrain_msa.py — the steepest ground within 40 m (SNOW-1728).

``tests/js/test_terrain_msa_core.js`` holds the browser's twin to the same
``tests/fixtures/terrain_msa/cases.json``. ``tile.png`` beside it is the
published z14 tile 8511/5829, on the French border above Trient, cut from
swisstopo's swissALTI3D (© swisstopo).
"""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import requests

from track.slabs import ground_class
from track.terrain import TerrainUnknown
from track.terrain_msa import (
    Steepest,
    _fetch_greys,
    decode_greys,
    pixel_address,
    sample_steepest,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "terrain_msa"
TILE = (FIXTURES / "tile.png").read_bytes()
FIXTURE = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
TEMPLATE = "https://tiles.example.test/msa/{z}/{x}/{y}.png"
SWISS = (46.02, 7.75)


@pytest.fixture(autouse=True)
def _cold_cache() -> Iterator[None]:
    """Forget every tile, before and after."""
    _fetch_greys.cache_clear()
    yield
    _fetch_greys.cache_clear()


def _response(status: int, content: bytes = b"") -> mock.Mock:
    """Return a stand-in for a ``requests`` response."""
    return mock.Mock(status_code=status, content=content)


def _png(rows: list[bytes], *, size: int = 256, colour: int = 0) -> bytes:
    """Return a PNG of rows that already carry their filter byte."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + body))
        return struct.pack(">I", len(body)) + kind + body + crc

    header = struct.pack(">IIBBBBB", size, size, 8, colour, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["why"])
def test_the_published_tile_reads_as_the_browser_reads_it(case: dict[str, Any]) -> None:
    """Pixel, degrees and class, for each cell the two twins share."""
    greys = decode_greys(TILE)
    assert greys[case["row"] * 256 + case["column"]] == case["grey"]

    with mock.patch(
        "track.terrain_msa.requests.get", return_value=_response(200, TILE)
    ) as get:
        sample = sample_steepest(TEMPLATE, case["latitude"], case["longitude"])
    tile = FIXTURE["tile"]
    assert get.call_args.args == (
        f"https://tiles.example.test/msa/{tile['z']}/{tile['x']}/{tile['y']}.png",
    )
    assert sample.degrees == case["degrees"]
    if case["degrees"] is None:
        assert sample.unknown is TerrainUnknown.NO_DATA

    rated = ground_class(
        case["zone"], case["height"], case["octant"], case["band"], sample.degrees
    )
    assert rated is not None
    assert rated.cls == case["cls"]


def test_pixel_address_is_web_mercator() -> None:
    """The null island corner, and a point one pixel in."""
    assert pixel_address(0, 0) == (8192, 8192, 0, 0)
    step = 360 / (256 << 14)
    assert pixel_address(-1.5 * step, 1.5 * step) == (8192, 8192, 1, 1)


def test_every_png_row_filter() -> None:
    """A flat 7 written through each of PNG's five filters."""
    rest = 251
    rows = [
        b"\x00" + bytes([7]) * 256,
        b"\x01" + bytes([7]) + bytes(255),
        b"\x02" + bytes(256),
        # Average: 7 - (0 + 7) // 2 at the edge, then 7 - (7 + 7) // 2.
        b"\x03" + bytes([4]) + bytes(255),
        b"\x04" + bytes(256),
        *[b"\x00" + bytes([7]) * 256] * rest,
    ]
    assert decode_greys(_png(rows)) == bytes([7]) * 65536


def test_a_204_is_outside_coverage_and_is_remembered() -> None:
    """No Swiss value in the tile: an answer about the ground."""
    with mock.patch(
        "track.terrain_msa.requests.get", return_value=_response(204)
    ) as get:
        for _ in range(2):
            assert sample_steepest(TEMPLATE, *SWISS) == Steepest(
                None, TerrainUnknown.OUTSIDE_COVERAGE
            )
    assert get.call_count == 1


def test_a_point_outside_the_tileset_asks_for_nothing() -> None:
    """Paris: the bounds answer before a request does."""
    with mock.patch("track.terrain_msa.requests.get") as get:
        sample = sample_steepest(TEMPLATE, 48.85, 2.35)
    assert sample.unknown is TerrainUnknown.OUTSIDE_COVERAGE
    get.assert_not_called()


@pytest.mark.parametrize(
    "answer",
    [
        requests.ConnectionError("down"),
        _response(500),
        _response(404),
        _response(200, b"<html>"),
        _response(200, TILE[:4000]),
        _response(200, _png([b"\x00" + bytes(256)] * 256, colour=3)),
        _response(200, _png([b"\x00" + bytes(256)] * 255)),
        _response(200, _png([b"\x00" + bytes(256)] * 257)),
        _response(200, _png([b"\x09" + bytes(256)] * 256)),
        _response(200, _png([b"\x00" + bytes([181]) * 256] * 256)),
    ],
    ids=[
        "outage",
        "500",
        "404",
        "not a png",
        "cut short",
        "palette",
        "a row short",
        "a row over",
        "bad filter",
        "a grey never published",
    ],
)
def test_an_outage_or_a_broken_tile_is_unavailable_and_asked_again(
    answer: Any,
) -> None:
    """Never remembered, and never gentle ground."""
    with mock.patch(
        "track.terrain_msa.requests.get", side_effect=[answer, _response(200, TILE)]
    ):
        first = sample_steepest(TEMPLATE, *SWISS)
        second = sample_steepest(TEMPLATE, *SWISS)
    assert first == Steepest(None, TerrainUnknown.UNAVAILABLE)
    assert second.unknown is not TerrainUnknown.UNAVAILABLE


def test_a_result_is_a_figure_or_a_reason() -> None:
    """Neither, or both, is a mistake in the caller."""
    with pytest.raises(ValueError, match="exactly one"):
        Steepest(None, None)
    with pytest.raises(ValueError, match="exactly one"):
        Steepest(30.0, TerrainUnknown.NO_DATA)
