"""
tests/explorer/test_kml.py — the one track in a KML document.

Covers ``apps/explorer/services/kml.py``: a recording's points and times,
a drawn line's, which of several lines is read, which heights are believed,
and every document refused.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from apps.explorer.services import kml as kml_module
from apps.explorer.services.kml import LinkedMapError, is_kml, read_kml
from apps.routes.services.gpx import GPXParseError
from tests.explorer.kml_files import LINKED_KML, MY_MAPS_KML, kml

_TRACK = """<gx:Track><altitudeMode>absolute</altitudeMode>
  <when>2026-03-13T09:00:00Z</when><when>2026-03-13T09:01:00Z</when>
  <gx:coord>7.0 46.0 1500</gx:coord><gx:coord>7.0 46.001 1510</gx:coord>
</gx:Track>"""


def _line(coordinates: str, name: str = "", extra: str = "") -> str:
    """Return a placemark holding one drawn line."""
    return (
        f"<Placemark><name>{name}</name><LineString>{extra}"
        f"<coordinates>{coordinates}</coordinates></LineString></Placemark>"
    )


class TestIsKML:
    """Told by its root element, never by its name."""

    @pytest.mark.parametrize(
        "raw", [MY_MAPS_KML, b"<kml>", b'<?xml version="1.0"?><k:kml xmlns:k="x"/>']
    )
    def test_a_kml_root_is_kml(self, raw: bytes) -> None:
        """With or without a declaration or a prefix."""
        assert is_kml(raw)

    @pytest.mark.parametrize("raw", [b"", b"<gpx/>", b"kml", b"<kmlish/>"])
    def test_anything_else_is_not(self, raw: bytes) -> None:
        """A GPX is left for its own parser."""
        assert not is_kml(raw)


class TestRecording:
    """A gx:Track carries times."""

    def test_reads_points_heights_and_times(self) -> None:
        """Each coordinate with the moment beside it."""
        track = read_kml(kml(f"<Placemark><name>Day</name>{_TRACK}</Placemark>"))

        assert track.name == "Day"
        assert track.timed
        assert track.segments == [
            [
                (7.0, 46.0, 1500.0, "2026-03-13T09:00:00Z"),
                (7.0, 46.001, 1510.0, "2026-03-13T09:01:00Z"),
            ]
        ]

    def test_a_multitrack_is_one_track_of_segments(self) -> None:
        """A recording paused and resumed."""
        body = f"<Placemark><gx:MultiTrack>{_TRACK}{_TRACK}</gx:MultiTrack></Placemark>"

        assert len(read_kml(kml(body)).segments) == 2

    def test_a_moment_with_no_fix_is_skipped(self) -> None:
        """KML writes an empty coordinate for it."""
        body = _TRACK.replace(
            "<gx:coord>7.0 46.0 1500", "<when>x</when><gx:coord/><gx:coord>7.0 46.0 1"
        )
        # Three whens to three coords, the first when now paired with no fix.
        track = read_kml(kml(f"<Placemark>{body}</Placemark>"))

        assert len(track.segments[0]) == 2

    def test_unpaired_times_are_dropped(self) -> None:
        """No knowing which moment is which point's."""
        body = _TRACK.replace("<when>2026-03-13T09:00:00Z</when>", "")

        track = read_kml(kml(f"<Placemark>{body}</Placemark>"))

        assert not track.timed
        assert len(track.segments[0]) == 2


class TestChoice:
    """A map of many lines gives one."""

    def test_the_longest_line(self) -> None:
        """Not the first, which may be a stub."""
        body = _line("7,46 7,46.01", "Stub") + _line("7,46 7,46.5", "Tour")

        assert read_kml(kml(body)).name == "Tour"

    def test_a_recording_before_a_longer_drawn_line(self) -> None:
        """The day itself, over the plan for it."""
        body = _line("7,46 7,47", "Plan") + (
            f"<Placemark><name>Day</name>{_TRACK}</Placemark>"
        )

        assert read_kml(kml(body)).name == "Day"

    def test_a_multigeometry_is_one_track(self) -> None:
        """Its lines are the segments."""
        line = "<LineString><coordinates>7,46 7,46.1</coordinates></LineString>"
        body = f"<Placemark><MultiGeometry>{line}{line}</MultiGeometry></Placemark>"

        assert len(read_kml(kml(body)).segments) == 2


class TestHeights:
    """Only an altitude is a height."""

    def test_an_altitude_is_kept(self) -> None:
        """Exporters write real ones without naming a mode."""
        track = read_kml(kml(_line("7,46,1500 7,46.1,1600")))

        assert [point[2] for point in track.segments[0]] == [1500.0, 1600.0]

    @pytest.mark.parametrize(
        ("coordinates", "extra"),
        [
            ("7,46,0 7,46.1,0", ""),
            ("7,46 7,46.1", ""),
            ("7,46,5 7,46.1,5", "<altitudeMode>relativeToGround</altitudeMode>"),
        ],
    )
    def test_a_ground_line_has_none(self, coordinates: str, extra: str) -> None:
        """Zeroes would draw a tour at sea level."""
        track = read_kml(kml(_line(coordinates, extra=extra)))

        assert [point[2] for point in track.segments[0]] == [None, None]


class TestRefusals:
    """Everything that cannot be drawn is a GPXParseError."""

    def test_a_linked_map(self) -> None:
        """Its link is not followed."""
        with pytest.raises(LinkedMapError):
            read_kml(LINKED_KML)

    @pytest.mark.parametrize(
        "raw",
        [
            kml(""),
            kml(
                "<Placemark><Point><coordinates>7,46</coordinates></Point></Placemark>"
            ),
            kml(_line("7,46")),
            kml(_line("7,46 x,y")),
            kml(_line("7,46 7")),
            kml(_line("7,46 7,inf")),
            kml(_line("7,46 7,91")),
            kml("")[:-3],
            b'<!DOCTYPE k [<!ENTITY a "b">]><kml>&a;</kml>',
        ],
    )
    def test_no_usable_line(self, raw: bytes) -> None:
        """No line, one point, no numbers, off the Earth, cut short, unsafe."""
        with pytest.raises(GPXParseError):
            read_kml(raw)

    def test_too_many_points(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The size cap alone lets a million through."""
        monkeypatch.setattr(kml_module, "MAX_KML_POINTS", 2)

        with pytest.raises(GPXParseError, match="More than 2 points"):
            read_kml(MY_MAPS_KML)

    @pytest.mark.parametrize(
        "body",
        [
            _line(" ".join(["7,46"] * 50)),
            f"<Placemark><gx:Track>{'<gx:coord>7 46</gx:coord>' * 50}</gx:Track>"
            "</Placemark>",
        ],
    )
    def test_one_long_line_is_refused_before_it_is_read(
        self, monkeypatch: pytest.MonkeyPatch, body: str
    ) -> None:
        """The cap bounds the work, not only the answer."""
        monkeypatch.setattr(kml_module, "MAX_KML_POINTS", 10)
        with patch.object(kml_module, "_point") as point:
            with pytest.raises(GPXParseError, match="More than 10 points"):
                read_kml(kml(body))

        point.assert_not_called()
