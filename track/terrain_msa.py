"""
track/terrain_msa.py — the steepest ground within 40 m of a point (SNOW-1728).

Contains one result type and one function:

  Steepest
      A figure in degrees, or the reason there is none.

  sample_steepest(template, latitude, longitude)
      The figure at one coordinate, read from the published tiles.

The figure is MSA40, the slope input of the SLABS model
(``track/slabs.py``): the 85th percentile of the slope within a 40 m disc,
published by snowdesk-tiles as a Swiss tileset
(docs/decisions/msa40-is-a-separate-swiss-tileset.md). The server reads z14,
the finest level, so it reads the same values the map paints
(``static/js/terrain_msa_core.js``).

THE CONTRACT. A 256 px, 8-bit greyscale PNG. Grey 0-180 is degrees x 2. 255 is
no data. A tile with no Swiss value answers HTTP 204. 181-254 is never
published, so a tile holding one is broken.

An unknown is a reason, never a null, as in ``track/terrain.py``: 255 and 204
are answers about the ground and permanent, a failed request and a broken tile
are ``UNAVAILABLE`` and worth asking again. None of them is gentle ground.

The PNG is decoded with the standard library: Pillow is a test dependency.

Pure: no Django, no ``apps.*``.
"""

from __future__ import annotations

import functools
import logging
import math
import struct
import zlib
from collections.abc import Callable
from dataclasses import dataclass

import requests

from track.terrain import TerrainUnknown

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10  # seconds, as track/terrain.py's

ZOOM = 14
TILE_SIZE = 256
MAX_GREY = 180
NODATA_GREY = 255
STEPS_PER_DEGREE = 2

# The tileset's own bounds (its tiles.json): west, south, east, north. A point
# outside them is outside coverage without a request.
BOUNDS = (5.955902, 45.817958, 10.492171, 47.808454)

# One tile is 64 KB decoded and spans 1.7 km here: a long route and to spare.
TILE_CACHE_SIZE = 128

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IHDR = struct.pack(">IIBBBBB", TILE_SIZE, TILE_SIZE, 8, 0, 0, 0, 0)
_VALID_GREYS = bytes([*range(MAX_GREY + 1), NODATA_GREY])


@dataclass(frozen=True)
class Steepest:
    """The steepest ground within 40 m, or the reason it is not known.

    Exactly one of the two is set.

    Attributes:
        degrees: The figure, in half-degree steps, or None when unknown.
        unknown: Why there is no figure, or None when there is one.

    """

    degrees: float | None
    unknown: TerrainUnknown | None

    def __post_init__(self) -> None:
        """Reject a result that is neither an answer nor a reason."""
        if (self.degrees is None) == (self.unknown is None):
            raise ValueError("a Steepest carries exactly one of degrees and unknown")


class _MsaUnavailable(Exception):
    """The origin could not be read, or sent a broken tile.

    An exception, so ``lru_cache`` never remembers an outage.
    """


def sample_steepest(template: str, latitude: float, longitude: float) -> Steepest:
    """Return the steepest ground within 40 m of one coordinate.

    Never raises for a data problem: every failure is a named reason.

    Args:
        template: The tileset's XYZ template.
        latitude: Latitude in degrees.
        longitude: Longitude in degrees.

    Returns:
        The figure in degrees, or why there is none.

    """
    west, south, east, north = BOUNDS
    if not (west <= longitude <= east and south <= latitude <= north):
        return Steepest(None, TerrainUnknown.OUTSIDE_COVERAGE)
    tile_x, tile_y, column, row = pixel_address(latitude, longitude)
    url = (
        template.replace("{z}", str(ZOOM))
        .replace("{x}", str(tile_x))
        .replace("{y}", str(tile_y))
    )
    try:
        greys = _fetch_greys(url)
    except _MsaUnavailable:
        return Steepest(None, TerrainUnknown.UNAVAILABLE)
    if greys is None:
        return Steepest(None, TerrainUnknown.OUTSIDE_COVERAGE)
    grey = greys[row * TILE_SIZE + column]
    if grey == NODATA_GREY:
        return Steepest(None, TerrainUnknown.NO_DATA)
    return Steepest(grey / STEPS_PER_DEGREE, None)


def pixel_address(latitude: float, longitude: float) -> tuple[int, int, int, int]:
    """Return the Web Mercator tile and pixel a coordinate falls in, at z14.

    Args:
        latitude: Latitude in degrees.
        longitude: Longitude in degrees.

    Returns:
        ``(tile_x, tile_y, column, row)``.

    """
    size = TILE_SIZE << ZOOM
    x = math.floor((longitude + 180) / 360 * size)
    y = math.floor(
        (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * size
    )
    return x // TILE_SIZE, y // TILE_SIZE, x % TILE_SIZE, y % TILE_SIZE


@functools.lru_cache(maxsize=TILE_CACHE_SIZE)
def _fetch_greys(url: str) -> bytes | None:
    """Fetch one tile's grey values, or None where it has no Swiss value.

    Remembered for the life of the process: the URL carries the tileset's
    version. Tests call ``_fetch_greys.cache_clear()``.

    Args:
        url: The tile's URL.

    Returns:
        65,536 greys, row-major from the north-west, or None on a 204.

    Raises:
        _MsaUnavailable: On a failed request or a broken tile.

    """
    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as error:
        logger.warning("terrain_msa: tile request failed (url=%s): %s", url, error)
        raise _MsaUnavailable(url) from error
    if response.status_code == 204:
        return None
    if response.status_code != 200:
        logger.warning(
            "terrain_msa: %s fetching a tile (url=%s)", response.status_code, url
        )
        raise _MsaUnavailable(url)
    try:
        return decode_greys(response.content)
    except (ValueError, struct.error, zlib.error) as error:
        logger.warning("terrain_msa: broken tile (url=%s): %s", url, error)
        raise _MsaUnavailable(url) from error


def decode_greys(png: bytes) -> bytes:
    """Decode one tile's PNG into its grey values.

    Args:
        png: The file's bytes.

    Returns:
        65,536 greys, row-major from the north-west.

    Raises:
        ValueError: If it is not a 256 px 8-bit greyscale PNG holding only
            published values.
        struct.error: If a chunk is cut short.
        zlib.error: If the image data does not inflate.

    """
    header, packed = _read_chunks(png)
    if header != _IHDR:
        raise ValueError("not a 256 px 8-bit greyscale image")
    # Never inflate past one tile: a byte over is already the wrong size.
    expected = TILE_SIZE * (TILE_SIZE + 1)
    raw = zlib.decompressobj().decompress(packed, expected + 1)
    if len(raw) != expected:
        raise ValueError(f"{len(raw)} bytes of image data")
    greys = _unfilter(raw)
    if greys.translate(None, _VALID_GREYS):
        raise ValueError("holds a grey the tileset never publishes")
    return greys


def _read_chunks(png: bytes) -> tuple[bytes, bytes]:
    """Return a PNG's header and its joined, still compressed, image data.

    Args:
        png: The file's bytes.

    Returns:
        ``(IHDR body, IDAT bodies joined)``.

    Raises:
        ValueError: If the bytes are not a PNG.
        struct.error: If a chunk's own header is cut short.

    """
    if not png.startswith(_PNG_SIGNATURE):
        raise ValueError("not a PNG")
    header, packed, at = b"", b"", len(_PNG_SIGNATURE)
    while at < len(png):
        length, kind = struct.unpack_from(">I4s", png, at)
        body = png[at + 8 : at + 8 + length]
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            packed += body
        at += length + 12  # length, kind and checksum
    return header, packed


def _paeth(left: int, up: int, corner: int) -> int:
    """Return whichever neighbour is nearest ``left + up - corner``.

    Ties go left, then up, as PNG has it, which is ``min``'s first wins.
    """
    estimate = left + up - corner
    return min((left, up, corner), key=lambda near: abs(estimate - near))


# What each of PNG's five row filters predicts a byte from: the one to its
# left, the one above, and the one above that to the left.
_PREDICTORS: tuple[Callable[[int, int, int], int], ...] = (
    lambda left, up, corner: 0,
    lambda left, up, corner: left,
    lambda left, up, corner: up,
    lambda left, up, corner: (left + up) // 2,
    _paeth,
)


def _unfilter(raw: bytes) -> bytes:
    """Undo a PNG's per-row filters, for one byte a pixel.

    Args:
        raw: The inflated rows, each led by its filter type.

    Returns:
        The rows' pixels, joined.

    Raises:
        ValueError: On a filter type PNG does not define.

    """
    above = bytes(TILE_SIZE)
    out = bytearray()
    for start in range(0, len(raw), TILE_SIZE + 1):
        kind = raw[start]
        if kind >= len(_PREDICTORS):
            raise ValueError(f"unknown PNG filter {kind}")
        predict = _PREDICTORS[kind]
        row = bytearray()
        left = corner = 0
        for stored, up in zip(
            raw[start + 1 : start + 1 + TILE_SIZE], above, strict=True
        ):
            left = (stored + predict(left, up, corner)) & 0xFF
            corner = up
            row.append(left)
        out += row
        above = bytes(row)
    return bytes(out)
