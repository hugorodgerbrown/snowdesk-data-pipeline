"""
tests/explorer/test_source.py — a dropped file, turned into GPX.

Covers ``apps/explorer/services/source.py``: GPX passed on untouched, FIT
written out as a GPX that measures the same, KML and KMZ as a named track, a
zip opened for the one track file in it, and every file refused, each with an error the view can tell
apart.
"""

from __future__ import annotations

import io
import random
import struct
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.explorer.services import source
from apps.explorer.services.source import (
    SeveralFilesError,
    SourceTooLargeError,
    read_source,
)
from apps.routes.services.fit import parse_fit
from apps.routes.services.gpx import GPXParseError, parse_gpx
from tests.explorer.kml_files import LINKED_KML, MY_MAPS_KML
from tests.routes.fit_files import _crc, fit_activity

_LIMIT = 1024 * 1024
_START = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
_POINTS = [
    (7.0, 46.0 + index * 0.01, 1000.0 + index * 50, index * 1200) for index in range(4)
]
_GPX = (
    Path(__file__).resolve().parents[1] / "routes" / "fixtures" / "timed_track.gpx"
).read_bytes()


def _zip(files: dict[str, bytes]) -> bytes:
    """Return a deflated zip of ``{name: bytes}``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class TestGPX:
    """A GPX file is what the rest of the explorer already reads."""

    def test_is_passed_on_untouched(self) -> None:
        """The same bytes, and nothing for Download GPX to fetch."""
        read = read_source(_GPX, _LIMIT)

        assert read.gpx == _GPX
        assert read.converted is False

    @pytest.mark.parametrize("raw", [b"", b"PK", b"not a track"])
    def test_bytes_of_no_known_kind_are_left_for_the_gpx_parser(
        self, raw: bytes
    ) -> None:
        """This module does not judge them; parse_gpx does."""
        assert read_source(raw, _LIMIT).gpx == raw


class TestFIT:
    """A FIT file becomes a GPX of the same track."""

    def test_measures_the_same_as_the_fit(self) -> None:
        """Every figure parse_fit gives, from the GPX."""
        raw = fit_activity(_POINTS, start=_START)

        read = read_source(raw, _LIMIT)

        assert read.converted is True
        got, want = parse_gpx(read.gpx), parse_fit(raw)
        assert got.started_at == want.started_at == _START
        assert got.finished_at == want.finished_at
        assert got.timing == want.timing
        assert got.creator == want.creator == "Suunto"
        assert got.name == ""
        assert got.distance_m == pytest.approx(want.distance_m, abs=0.1)
        assert got.ascent_m == pytest.approx(want.ascent_m, abs=0.1)

    def test_a_record_with_no_height_has_none(self) -> None:
        """A gap, never a zero."""
        raw = fit_activity([(7.0, 46.0, None, 0), (7.0, 46.01, 1000.0, 60)])

        assert read_source(raw, _LIMIT).gpx.count(b"<ele>") == 1

    def test_an_indoor_session_is_refused(self) -> None:
        """A FIT with no positioned record holds nothing to draw."""
        with pytest.raises(GPXParseError):
            read_source(fit_activity([], no_position=True), _LIMIT)

    def test_a_truncated_file_is_refused(self) -> None:
        """As a broken download is."""
        with pytest.raises(GPXParseError):
            read_source(fit_activity(_POINTS)[:-20], _LIMIT)

    def test_a_file_of_endless_messages_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The work one upload may cost is bounded by messages, not bytes."""
        monkeypatch.setattr(source, "MAX_FIT_MESSAGES", 3)

        with pytest.raises(GPXParseError, match="More than 3 messages"):
            read_source(fit_activity(_POINTS), _LIMIT)

    def test_a_corrupt_file_is_never_a_crash(self) -> None:
        """Damaged bytes under a good checksum are read or refused."""
        good = fit_activity(_POINTS)
        rng = random.Random(1)  # noqa: S311 — a fixed seed for a test, not a secret
        for _ in range(500):
            body = bytearray(good[:-2])
            for _ in range(rng.randint(1, 6)):
                body[rng.randrange(14, len(body))] = rng.randrange(256)
            raw = bytes(body) + struct.pack("<H", _crc(bytes(body)))
            try:
                read_source(raw, _LIMIT)
            except GPXParseError:
                continue


class TestKML:
    """A KML's line becomes a GPX track."""

    def test_is_written_as_a_named_track(self) -> None:
        """Its name escaped on the way through."""
        read = read_source(MY_MAPS_KML, _LIMIT)

        parsed = parse_gpx(read.gpx)
        assert read.converted is True
        assert parsed.name == "Haute Route & back"
        assert parsed.source_point_count == 3
        assert parsed.timing is None

    def test_a_kmz_is_opened(self) -> None:
        """Google Earth's KMZ: doc.kml, beside its images."""
        raw = _zip({"files/icon.png": b"x", "doc.kml": MY_MAPS_KML})

        assert parse_gpx(read_source(raw, _LIMIT).gpx).source_point_count == 3

    def test_a_kmz_draws_its_document_not_its_parts(self) -> None:
        """doc.kml is the map; other KML files are pieces it links to."""
        raw = _zip({"files/part.kml": LINKED_KML, "doc.kml": MY_MAPS_KML})

        assert parse_gpx(read_source(raw, _LIMIT).gpx).source_point_count == 3


class TestZip:
    """A zip is opened for the one track in it."""

    @pytest.mark.parametrize("name", ["1_ACTIVITY.fit", "day/1_ACTIVITY.FIT"])
    def test_a_garmin_export_is_read(self, name: str) -> None:
        """Garmin Connect's Export File: one FIT, zipped."""
        read = read_source(_zip({name: fit_activity(_POINTS)}), _LIMIT)

        assert read.converted is True
        assert parse_gpx(read.gpx).timing is not None

    def test_a_zipped_gpx_is_unpacked(self) -> None:
        """The GPX inside, which the browser does not hold."""
        read = read_source(_zip({"a.gpx": _GPX}), _LIMIT)

        assert read.gpx == _GPX
        assert read.converted is True

    def test_other_files_and_mac_shadows_are_passed_over(self) -> None:
        """What macOS and a tidy exporter add is not a second track."""
        raw = _zip({"__MACOSX/._a.gpx": b"x", "readme.txt": b"x", "a.gpx": _GPX})

        assert read_source(raw, _LIMIT).gpx == _GPX

    def test_two_tracks_are_refused_not_guessed_at(self) -> None:
        """Strava's bulk export holds hundreds."""
        with pytest.raises(SeveralFilesError):
            read_source(_zip({"a.gpx": _GPX, "b.gpx": _GPX}), _LIMIT)

    def test_a_zip_with_no_track_is_refused(self) -> None:
        """Nothing to draw, and a zip in a zip is not opened."""
        with pytest.raises(GPXParseError):
            read_source(_zip({"a.zip": _zip({"a.gpx": _GPX})}), _LIMIT)

    def test_a_file_that_unpacks_past_the_cap_is_refused(self) -> None:
        """A small zip can hold a very large file."""
        raw = _zip({"a.gpx": b"0" * (_LIMIT + 1)})
        assert len(raw) < _LIMIT

        with pytest.raises(SourceTooLargeError):
            read_source(raw, _LIMIT)

    def test_a_damaged_zip_is_refused(self) -> None:
        """Cut short, it has no directory."""
        with pytest.raises(GPXParseError):
            read_source(_zip({"a.gpx": _GPX})[:-30], _LIMIT)

    def test_an_encrypted_zip_is_refused(self) -> None:
        """zipfile raises RuntimeError for a member that needs a password."""
        raw = bytearray(_zip({"a.gpx": _GPX}))
        raw[6] |= 1
        raw[raw.index(b"PK\x01\x02") + 8] |= 1

        with pytest.raises(GPXParseError):
            read_source(bytes(raw), _LIMIT)
