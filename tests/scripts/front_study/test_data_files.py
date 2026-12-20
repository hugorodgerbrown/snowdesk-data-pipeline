"""
tests/scripts/front_study/test_data_files.py — The study's curated data files (SNOW-1675).

Checks the committed ``scripts/front_study/data/`` files themselves:
``windows.csv`` and ``passages.csv`` (the chart reference, curated by hand)
and ``grid_points.csv`` (written by ``export_points.py``). Each check skips,
saying which file it waits for, until that file is committed.
"""

from __future__ import annotations

from collections import Counter

import pytest

from apps.weather.services.climate_bands import BANDS
from scripts.front_study import fetch, score
from scripts.front_study.passages import SIDES
from scripts.front_study.rules import KINDS

DATA = fetch.DATA_DIR
WINDOWS = DATA / "windows.csv"
PASSAGES = DATA / "passages.csv"
GRID_POINTS = DATA / "grid_points.csv"

needs_reference = pytest.mark.skipif(
    not (WINDOWS.exists() and PASSAGES.exists()),
    reason="scripts/front_study/data/windows.csv and passages.csv are not committed yet",
)
needs_grid = pytest.mark.skipif(
    not GRID_POINTS.exists(),
    reason=(
        "scripts/front_study/data/grid_points.csv is not committed yet: "
        "run export_points.py against a database holding the grid"
    ),
)


def _windows() -> list[fetch.Window]:
    """Return the committed windows."""
    return fetch.read_windows(WINDOWS)


def _passages() -> list[score.Reference]:
    """Return the committed reference passages."""
    return score.read_passages(PASSAGES, _windows())


@needs_reference
def test_every_passage_sits_inside_its_window() -> None:
    windows = {window.window_id: window for window in _windows()}
    outside = [
        p.passage_id for p in _passages() if not windows[p.window_id].contains(p.time)
    ]
    assert outside == []


@needs_reference
def test_kind_side_and_foehn_values_are_valid() -> None:
    rows = fetch.read_rows(PASSAGES, score.PASSAGE_COLUMNS)
    assert {row["kind"].strip() for row in rows} <= set(KINDS)
    assert {row["side"].strip() for row in rows} <= set(SIDES)
    assert {row["foehn"].strip() for row in rows} <= set(fetch.YES_NO)


@needs_reference
def test_every_passage_has_a_chart_url() -> None:
    missing = [p.passage_id for p in _passages() if not p.chart_url.startswith("http")]
    assert missing == []


@needs_reference
def test_passage_ids_are_unique() -> None:
    counts = Counter(p.passage_id for p in _passages())
    assert [pid for pid, n in counts.items() if n > 1] == []


@needs_reference
def test_there_are_20_to_30_passages() -> None:
    assert 20 <= len(_passages()) <= 30


@needs_reference
def test_at_least_two_windows_hold_no_front() -> None:
    with_fronts = {p.window_id for p in _passages()}
    empty = [w.window_id for w in _windows() if w.window_id not in with_fronts]
    assert len(empty) >= 2


@needs_reference
def test_both_splits_hold_every_kind() -> None:
    split_of = {window.window_id: window.split for window in _windows()}
    held = {(split_of[p.window_id], p.kind) for p in _passages()}
    missing = [
        (split, kind)
        for split in fetch.SPLITS
        for kind in KINDS
        if (split, kind) not in held
    ]
    assert missing == []


@needs_grid
def test_grid_points_have_unique_ids_and_valid_bands() -> None:
    points = fetch.read_grid_points(GRID_POINTS)
    assert points
    counts = Counter(point.id for point in points)
    assert [pk for pk, n in counts.items() if n > 1] == []
    # A point in a region with no band is written blank and takes no side.
    assert {point.band for point in points} <= {*BANDS, ""}
    assert all(point.country for point in points)
