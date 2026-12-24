"""
apps/explorer/services/source.py — whatever was dropped, as one GPX document.

The explorer analyses, trims, hands over and downloads GPX. A watch records
FIT, Garmin Connect's "Export File" sends that FIT inside a zip, and Google
Earth saves KML, so a dropped file is turned into GPX here, once, before any
of those steps sees it. None of them knows what the visitor started with.

One public entry point, ``read_source``: the file's bytes in, a ``Source``
out. The format is read from the bytes, never from the file's name:

* **A zip** is opened in memory and the one track file in it read. A zip
  with more than one is refused (``SeveralFilesError``) rather than
  guessed at. The size cap holds for the file inside too
  (``SourceTooLargeError``), counted as it is unpacked, because the size a
  zip declares is the sender's word. A zip inside a zip is not opened.
* **FIT** is read at full resolution by ``apps.routes.services.fit`` and
  written out as a GPX track: position, height and time, which is all the
  analysis reads. Heart rate, laps and the rest are left behind.
* **KML**, from Google Earth or Google My Maps, holds a map of lines.
  ``apps.explorer.services.kml`` picks the one to draw. A KMZ is a zip
  around a ``doc.kml``, so it is opened as one.
* **Anything else** is passed on untouched, for ``parse_gpx`` to accept or
  refuse.

Every refusal is a ``GPXParseError``, so a caller has one thing to catch.
Nothing is written to disk.
"""

from __future__ import annotations

import io
import logging
import zipfile
import zlib
from dataclasses import dataclass
from datetime import UTC
from pathlib import PurePosixPath

from django.utils.html import escape

from apps.explorer.services.kml import Point, is_kml, read_kml
from apps.routes.services.fit import FITParseError, FITTrack, read_fit
from apps.routes.services.gpx import GPXParseError

logger = logging.getLogger(__name__)

_ZIP_MAGIC = b"PK\x03\x04"

# A FIT header holds this at byte 8, whichever of its two lengths it has.
_FIT_MAGIC = b".FIT"
_FIT_MAGIC_AT = slice(8, 12)

#: What a zip is searched for.
_TRACK_SUFFIXES = frozenset({".gpx", ".fit", ".kml"})

#: What a KMZ calls the map; any other KML in it is a part the map uses.
_KMZ_DOCUMENT = "doc.kml"

#: The most FIT messages read. A 12-hour day at one record a second is
#: 43,200, and a watch adds others beside them. The reader is pure Python
#: and takes a second for about 45,000, so this bounds what one upload to
#: this public page can cost.
MAX_FIT_MESSAGES = 200_000

# What zipfile raises, between them, for an archive that is damaged,
# encrypted, or packed with a method it does not know.
_ZIP_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    NotImplementedError,
    OSError,
    RuntimeError,
    ValueError,
)


class SeveralFilesError(GPXParseError):
    """Raised for a zip holding more than one track file."""


class SourceTooLargeError(GPXParseError):
    """Raised when the file inside a zip is over the size cap."""


@dataclass(frozen=True)
class Source:
    """A dropped file, as GPX.

    Attributes:
        gpx: The GPX document. Not yet parsed: it may still be refused.
        converted: Whether it differs from the file the browser holds, so
            Download GPX must fetch it rather than save that file.

    """

    gpx: bytes
    converted: bool


def read_source(raw: bytes, max_bytes: int) -> Source:
    """Return a dropped file as GPX.

    Args:
        raw: The file's bytes.
        max_bytes: The size cap, applied to a file inside a zip.

    Returns:
        The ``Source``.

    Raises:
        SeveralFilesError: A zip holds more than one track file.
        SourceTooLargeError: The file in a zip is over ``max_bytes``.
        LinkedMapError: A KML only links to a map online.
        GPXParseError: A zip, FIT or KML file cannot be read, or holds no
            track.

    """
    content = _unzip(raw, max_bytes) if raw.startswith(_ZIP_MAGIC) else raw
    if content[_FIT_MAGIC_AT] == _FIT_MAGIC:
        try:
            track = read_fit(content, max_messages=MAX_FIT_MESSAGES)
        except FITParseError as exc:
            raise GPXParseError(f"FIT file refused: {exc}") from exc
        content = _gpx_from_fit(track)
    elif is_kml(content):
        line = read_kml(content)
        content = _write_gpx(line.name, "", line.segments)
    return Source(content, converted=content is not raw)


def _is_track(name: str) -> bool:
    """Return whether a zip entry is a track file a person put there.

    Args:
        name: The entry's path.

    Returns:
        True for a known suffix, except macOS's ``._name`` shadow files.

    """
    path = PurePosixPath(name)
    return path.suffix.lower() in _TRACK_SUFFIXES and not path.name.startswith(".")


def _unzip(raw: bytes, max_bytes: int) -> bytes:
    """Return the one track file in a zip.

    Args:
        raw: The zip's bytes.
        max_bytes: The most the file may unpack to.

    Returns:
        The file's bytes.

    Raises:
        SeveralFilesError: There is more than one.
        SourceTooLargeError: It unpacks to more than ``max_bytes``.
        GPXParseError: The zip cannot be read, or holds no track file.

    """
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = [info for info in archive.infolist() if _is_track(info.filename)]
            if len(entries) > 1:
                named = [info for info in entries if info.filename == _KMZ_DOCUMENT]
                entries = named[:1] or entries
            if len(entries) > 1:
                raise SeveralFilesError(f"The zip holds {len(entries)} track files.")
            if not entries:
                raise GPXParseError("The zip holds no track file.")
            with archive.open(entries[0]) as member:
                content = member.read(max_bytes + 1)
    except _ZIP_ERRORS as exc:
        raise GPXParseError(f"Not a readable zip: {exc}") from exc
    if len(content) > max_bytes:
        raise SourceTooLargeError(f"The file in the zip is over {max_bytes} bytes.")
    return content


def _gpx_from_fit(track: FITTrack) -> bytes:
    """Write a FIT track as GPX: unnamed, since a FIT carries no title.

    Args:
        track: The track, as ``read_fit`` gives it.

    Returns:
        The document.

    """
    points = [
        (
            lon,
            lat,
            ele,
            None
            if when is None
            else when.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        )
        for (lon, lat, ele), when in zip(track.points, track.times, strict=True)
    ]
    return _write_gpx("", track.creator, [points])


def _write_gpx(name: str, creator: str, segments: list[list[Point]]) -> bytes:
    """Write one track as a GPX 1.1 document.

    Args:
        name: The track's name, or "".
        creator: What recorded it, or "" for the explorer itself.
        segments: Its points, segment by segment.

    Returns:
        UTF-8 bytes.

    """
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<gpx version="1.1" creator="{escape(creator or "GPX Explorer")}"'
        ' xmlns="http://www.topografix.com/GPX/1/1">',
        f"<trk>{f'<name>{escape(name)}</name>' if name else ''}",
    ]
    for segment in segments:
        lines.append("<trkseg>")
        for lon, lat, ele, time in segment:
            height = "" if ele is None else f"<ele>{ele:.2f}</ele>"
            stamp = "" if time is None else f"<time>{escape(time)}</time>"
            # Seven decimals is a centimetre, finer than FIT's own step.
            lines.append(
                f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}">{height}{stamp}</trkpt>'
            )
        lines.append("</trkseg>")
    lines.append("</trk></gpx>")
    logger.info("Explorer converted a file: points=%s", sum(map(len, segments)))
    return "\n".join(lines).encode()
