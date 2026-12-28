"""
tests/routes/test_device_tracks.py — a parsed track held on a guest's device.

SNOW-1762, apps/routes/services/device_tracks.py: the signed text there and
back, what is refused, and that a track signed today can still be read by a
later version of the app.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from django.core import signing

from apps.routes.services import device_tracks
from apps.routes.services.device_tracks import BadTrack, decode_track, encode_track
from apps.routes.services.gpx import ParsedRoute, parse_gpx

FIXTURES = Path(__file__).parent / "fixtures"
SALT = "apps.routes.device_track"

# The fields a version 1 track was written with. Devices hold these: a field
# added to ParsedRoute needs a default, and none of these may go.
VERSION_1: dict[str, Any] = {
    "name": "Rosablanche",
    "points": [[7.0, 46.0, 2000.0, 0], [7.0, 46.01, 2100.0, 600]],
    "distance_m": 1112.0,
    "ascent_m": 100.0,
    "descent_m": 0.0,
    "started_at": "2026-03-13T08:00:00+00:00",
    "finished_at": "2026-03-13T08:10:00+00:00",
    "point_count": 2,
    "bounds": [7.0, 46.0, 7.0, 46.01],
    "track_count": 1,
    "source_point_count": 2,
    "track_position": 1,
    "timing": None,
    "element": "trk",
    "creator": "Suunto",
    "breaks": [],
}


def _track(name: str) -> ParsedRoute:
    """Parse one fixture file."""
    return parse_gpx((FIXTURES / name).read_bytes())


def _signed(value: Any, salt: str = SALT) -> str:
    """Sign a value as the server would."""
    return signing.Signer(salt=salt).sign_object(value, compress=True)


@pytest.mark.parametrize("name", ["single_track.gpx", "timed_track.gpx"])
def test_there_and_back(name: str) -> None:
    """Every field, the times and the pauses among them."""
    parsed = _track(name)
    assert decode_track(encode_track(parsed)) == parsed


def test_one_track_one_text() -> None:
    """The device tells by it that it holds the file already."""
    parsed = _track("timed_track.gpx")
    assert encode_track(parsed) == encode_track(parsed)


def test_a_version_1_track_still_reads() -> None:
    """A guest may hold one for months before they sign in."""
    parsed = decode_track(_signed({"v": 1, "track": VERSION_1}))
    assert parsed.name == "Rosablanche"
    assert parsed.started_at is not None and parsed.finished_at is not None
    assert (parsed.finished_at - parsed.started_at).total_seconds() == 600
    fields = {field.name: field for field in dataclasses.fields(ParsedRoute)}
    for added in fields.keys() - VERSION_1.keys():
        has_default = (
            fields[added].default is not dataclasses.MISSING
            or fields[added].default_factory is not dataclasses.MISSING
        )
        assert has_default, f"{added} needs a default"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        7,
        "",
        "nonsense",
        encode_track(_track("single_track.gpx"))[:-1] + "!",
        "x" + encode_track(_track("single_track.gpx")),
        _signed({"v": 1, "track": VERSION_1}, salt="another.use"),
        _signed({"v": 2, "track": VERSION_1}),
        _signed([1]),
        _signed({"v": 1, "track": {}}),
        _signed({"v": 1, "track": {**VERSION_1, "surprise": 1}}),
        _signed({"v": 1, "track": {**VERSION_1, "started_at": "2026-03-13T08:00"}}),
    ],
    ids=str,
)
def test_what_is_refused(raw: Any) -> None:
    """Not text, changed, signed for another use, or not this shape."""
    with pytest.raises(BadTrack):
        decode_track(raw)


def test_a_refusal_quotes_nothing() -> None:
    """Its message is logged, and a track is where somebody went."""
    with pytest.raises(BadTrack) as refused:
        decode_track("secret-place:signature")
    assert "secret" not in str(refused.value)


def test_the_draft_is_not_a_row() -> None:
    """The same fields a saved route has, and nothing written."""
    parsed = _track("timed_track.gpx")
    draft = device_tracks.draft_track_route(parsed, "morning.gpx")
    assert draft._state.adding
    assert draft.points == parsed.points
    assert draft.source_filename == "morning.gpx"
