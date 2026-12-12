"""
tests/routes/fit_files.py — build small FIT activity files for tests (SNOW-1652).

``fitdecode`` reads FIT and does not write it, so the tests that need a
FIT file build one here, in memory, from the FIT SDK's own layout: a
14-byte header, a ``file_id`` message, one definition and N data messages
for ``record`` (timestamp, position in semicircles, enhanced altitude),
then the file's CRC. Nothing binary is committed; every fixture is these
few bytes, made when the test runs.

``fit_activity(points)`` takes ``(lon, lat, ele, seconds)`` tuples, as a
timed ``ParsedRoute`` stores them, and a start instant. ``no_position``
writes a leading record with no GPS fix, as a watch does before the first
fix. Truncate the result to test a broken download.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from datetime import UTC, datetime

# Seconds between the Unix epoch and FIT's, 1989-12-31T00:00:00Z.
_FIT_EPOCH_OFFSET = 631065600

# The FIT SDK's CRC-16 nibble table.
_CRC_TABLE = (
    0x0000,
    0xCC01,
    0xD801,
    0x1400,
    0xF001,
    0x3C00,
    0x2800,
    0xE401,
    0xA001,
    0x6C00,
    0x7800,
    0xB401,
    0x5000,
    0x9C01,
    0x8801,
    0x4400,
)

# Base types, from the FIT profile.
_ENUM = 0x00
_UINT16 = 0x84
_SINT32 = 0x85
_UINT32 = 0x86

# "Invalid" markers: a field holding one is absent.
_SINT32_INVALID = 0x7FFFFFFF
_UINT32_INVALID = 0xFFFFFFFF


def _crc(data: bytes, crc: int = 0) -> int:
    """Return the FIT CRC-16 of ``data``, continuing from ``crc``."""
    for byte in data:
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[byte & 0xF]
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[(byte >> 4) & 0xF]
    return crc


def _definition(
    local: int, global_number: int, fields: Sequence[tuple[int, int, int]]
) -> bytes:
    """Return a little-endian definition message.

    Args:
        local: The local message type, 0-15.
        global_number: The profile's message number.
        fields: ``(field number, size, base type)`` triples.

    Returns:
        The bytes.

    """
    body = struct.pack("<BBBHB", 0x40 | local, 0, 0, global_number, len(fields))
    for number, size, base in fields:
        body += struct.pack("<BBB", number, size, base)
    return body


def _semicircles(degrees: float) -> int:
    """Return ``degrees`` in FIT semicircles."""
    return round(degrees * 2**31 / 180.0)


def fit_activity(
    points: Sequence[tuple[float, float, float | None, int]],
    *,
    start: datetime = datetime(2026, 12, 12, 9, 0, tzinfo=UTC),
    no_position: bool = False,
) -> bytes:
    """Return a FIT activity holding one record per point.

    Args:
        points: ``(lon, lat, ele, seconds since start)`` each; ``ele`` may
            be None.
        start: The instant ``seconds`` count from.
        no_position: Lead with a record that has a time and no position.

    Returns:
        The file's bytes, CRC included.

    """
    base = int(start.timestamp()) - _FIT_EPOCH_OFFSET
    data = _definition(0, 0, [(0, 1, _ENUM), (1, 2, _UINT16)])
    # file_id: type 4 (activity), manufacturer 23 (Suunto).
    data += struct.pack("<BBH", 0, 4, 23)
    data += _definition(
        1,
        20,
        [(253, 4, _UINT32), (0, 4, _SINT32), (1, 4, _SINT32), (78, 4, _UINT32)],
    )
    rows: list[tuple[int, int, int, int]] = []
    if no_position:
        rows.append((base, _SINT32_INVALID, _SINT32_INVALID, _UINT32_INVALID))
    for lon, lat, ele, seconds in points:
        altitude = _UINT32_INVALID if ele is None else round((ele + 500) * 5)
        rows.append((base + seconds, _semicircles(lat), _semicircles(lon), altitude))
    for stamp, lat, lon, altitude in rows:
        data += struct.pack("<BIiiI", 1, stamp, lat, lon, altitude)
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(data), b".FIT")
    header += struct.pack("<H", _crc(header))
    return header + data + struct.pack("<H", _crc(header + data))
