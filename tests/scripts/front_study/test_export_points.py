"""
tests/scripts/front_study/test_export_points.py — Exporting the storm grid (SNOW-1675).

scripts/front_study/export_points.py writes every ``GridPoint`` with a
country to ``data/grid_points.csv`` with its micro-region and climate band,
sorted by id. The region lookup is ``point_match.regions_for_points``,
tested on its own; here it is stubbed.
"""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.regions.services import point_match
from scripts.front_study import export_points
from tests.factories import GridPointFactory


def _stub_regions(
    monkeypatch: pytest.MonkeyPatch, region_ids: list[str | None]
) -> None:
    """Make ``regions_for_points`` answer ``region_ids`` in order."""
    regions = [
        None if rid is None else SimpleNamespace(region_id=rid) for rid in region_ids
    ]
    monkeypatch.setattr(
        point_match, "regions_for_points", lambda points: regions[: len(points)]
    )


@pytest.mark.django_db
def test_rows_hold_each_point_with_a_country_sorted_by_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = GridPointFactory.create(latitude=46.1, longitude=7.5, country="CH")
    second = GridPointFactory.create(latitude=46.0, longitude=8.9, country="IT")
    third = GridPointFactory.create(latitude=46.2, longitude=9.0, country="CH")
    GridPointFactory.create(country="")  # outside every region: not exported
    _stub_regions(monkeypatch, ["CH-4115", "IT-21-VB-01", None])
    rows = export_points.grid_rows()
    assert [row["id"] for row in rows] == [first.pk, second.pk, third.pk]
    assert rows[0] == {
        "id": first.pk,
        "latitude": 46.1,
        "longitude": 7.5,
        "country": "CH",
        "region_id": "CH-4115",
        "band": "inner",
    }
    assert (rows[1]["region_id"], rows[1]["band"]) == ("IT-21-VB-01", "south")
    assert (rows[2]["region_id"], rows[2]["band"]) == ("", "")


@pytest.mark.django_db
def test_main_writes_the_csv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(export_points, "_bootstrap_django", lambda: None)
    point = GridPointFactory.create(country="CH")
    _stub_regions(monkeypatch, ["CH-1111"])
    output = tmp_path / "grid_points.csv"
    assert export_points.main(["--output", str(output)]) == 0
    with output.open(newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == export_points.COLUMNS
        (row,) = list(reader)
    assert (row["id"], row["band"]) == (str(point.pk), "north")


@pytest.mark.django_db
def test_main_fails_on_an_empty_grid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(export_points, "_bootstrap_django", lambda: None)
    output = tmp_path / "grid_points.csv"
    assert export_points.main(["--output", str(output)]) == 1
    assert not output.exists()
