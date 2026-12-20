"""
tests/templates/includes/test_segmented_track.py — every segmented control's
track has the design system's shape.

The design system draws a segmented control as fully round pills in a fully
round track, 40px tall, the map roundel's shape (includes/_segmented_option.html,
"SIZE"). The radius token ``rounded-pill`` is only 4px, so a track written with
it reads as a square box round round pills. Four pages copied that from the
partial's own example before it was corrected (20 Dec 2026). This test reads
every template that includes the option and checks the track that holds it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
INCLUDE = '{% include "includes/_segmented_option.html"'
TRACK = re.compile(r'<div class="([^"]*\bborder-border\b[^"]*\bp-0\.5\b[^"]*)"')


def _templates_with_options() -> list[Path]:
    """Return every template under the repo that includes a segmented option."""
    found = []
    for base in (ROOT / "templates", ROOT / "apps"):
        for path in base.rglob("*.html"):
            if INCLUDE in path.read_text(encoding="utf-8"):
                found.append(path)
    return sorted(found)


def _track_classes(path: Path) -> list[str]:
    """Return the class list of the nearest track above each first option."""
    lines = path.read_text(encoding="utf-8").splitlines()
    tracks = []
    for index, line in enumerate(lines):
        if INCLUDE not in line or INCLUDE in lines[index - 1]:
            continue
        for back in range(index - 1, max(index - 6, -1), -1):
            match = TRACK.search(lines[back])
            if match:
                tracks.append(match.group(1))
                break
    return tracks


def test_templates_are_found() -> None:
    """The scan finds the known callers, so an empty pass cannot hide a miss."""
    names = {path.name for path in _templates_with_options()}
    assert {"weather_page.html", "today.html", "_theme_preference.html"} <= names


@pytest.mark.parametrize("path", _templates_with_options(), ids=lambda p: p.name)
def test_track_is_fully_round(path: Path) -> None:
    """Each track is rounded-full, never the 4px rounded-pill."""
    for classes in _track_classes(path):
        assert "rounded-full" in classes.split(), f"{path}: {classes}"
