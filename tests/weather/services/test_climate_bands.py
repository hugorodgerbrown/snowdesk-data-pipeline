"""
tests/weather/services/test_climate_bands.py — every avalanche region has a climate band (SNOW-1690).

Every major, sub- and micro-region in the region fixtures resolves to a
band, with no exemption list; the Swiss majors fall as agreed; the longest
prefix wins; a French massif, whose code does not nest under its major
region's, lands in its sub-region's band; an unknown code has none.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from apps.weather.services import climate_bands
from apps.weather.services.climate_bands import INNER, NORTH, SOUTH, band_for

FIXTURES = Path(__file__).resolve().parents[3] / "apps" / "regions" / "fixtures"


def _rows() -> list[dict[str, Any]]:
    """Return every row of every country's region fixture."""
    rows: list[dict[str, Any]] = []
    for path in sorted(FIXTURES.glob("eaws_*.json")):
        rows.extend(json.loads(path.read_text(encoding="utf-8")))
    return rows


def _codes(model: str, key: str) -> list[str]:
    """Return the codes of one region tier across the fixtures."""
    return [row["fields"][key] for row in _rows() if row["model"] == model]


def _parent(value: Any) -> str:
    """Return a natural-key foreign key's code."""
    return str(value[0] if isinstance(value, list) else value)


def test_the_fixtures_are_read() -> None:
    """The four countries' fixtures are found, so the sweeps below are real."""
    countries = {code.split("-")[0] for code in _codes("regions.majorregion", "prefix")}
    assert countries == {"AT", "CH", "FR", "IT"}


@pytest.mark.parametrize(
    ("model", "key"),
    [
        ("regions.majorregion", "prefix"),
        ("regions.subregion", "prefix"),
        ("regions.microregion", "region_id"),
    ],
)
def test_every_fixture_region_has_a_band(model: str, key: str) -> None:
    """No region in any fixture is left without a band."""
    codes = _codes(model, key)
    assert codes
    missing = [code for code in codes if band_for(code) is None]
    assert missing == []


def test_french_massifs_follow_their_sub_region() -> None:
    """A French code does not nest, so each massif is checked against its parent."""
    rows = [
        row
        for row in _rows()
        if row["model"] == "regions.microregion"
        and row["fields"]["region_id"].startswith("FR-")
    ]
    assert rows
    for row in rows:
        fields = row["fields"]
        assert band_for(fields["region_id"]) == band_for(
            _parent(fields["subregion"])
        ), fields["region_id"]


@pytest.mark.parametrize(
    ("major", "band"),
    [
        ("CH-1", NORTH),
        ("CH-2", NORTH),
        ("CH-3", NORTH),
        ("CH-4", INNER),
        ("CH-5", INNER),
        ("CH-6", SOUTH),
        ("CH-7", INNER),
        ("CH-8", NORTH),
        ("CH-9", NORTH),
    ],
)
def test_the_agreed_swiss_bands(major: str, band: str) -> None:
    """The Swiss majors, their sub-regions and micro-regions fall as agreed."""
    assert band_for(major) == band
    assert band_for(f"{major}1") == band  # a sub-region
    assert band_for(f"{major}115") == band  # a micro-region


@pytest.mark.parametrize(
    ("code", "band"),
    [
        ("AT-07-14-01", INNER),  # Kaunergrat, under its sub-region's entry
        ("AT-07-04-01", NORTH),  # Karwendel west: sub-region over Tyrol's fallback
        ("AT-07-29-01", SOUTH),  # East Tyrol
        ("AT-02-01-02-01", SOUTH),  # nested Carinthian codes fall back to AT-02
        ("IT-32-BZ-01-01", INNER),  # upper Vinschgau
        ("IT-32-BZ-05-01", SOUTH),  # South Tyrol's fallback
        ("FR-13", SOUTH),  # Thabor: its own entry over FR-1's
        ("FR-10", NORTH),
        ("FR-66", SOUTH),
    ],
)
def test_the_longest_prefix_wins(code: str, band: str) -> None:
    """A sub-region's entry overrides its major region's."""
    assert band_for(code) == band


@pytest.mark.parametrize("code", ["DE-BY-11", "SI-1", "XX", ""])
def test_an_unknown_code_has_no_band(code: str) -> None:
    """A code no entry starts has no band."""
    assert band_for(code) is None


def test_the_bands_and_their_names() -> None:
    """Three bands, north to south, each with a name."""
    assert climate_bands.BANDS == (NORTH, INNER, SOUTH)
    assert [climate_bands.BAND_NAMES[band] for band in climate_bands.BANDS] == [
        "Northern Alps",
        "Inner Alps",
        "Southern Alps",
    ]


def test_every_entry_is_a_band() -> None:
    """The table holds only the three bands."""
    assert set(climate_bands.PREFIXES.values()) == set(climate_bands.BANDS)
