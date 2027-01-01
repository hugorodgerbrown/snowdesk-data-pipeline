"""
tests/locations/test_location_sheets.py.

Guards the committed location sheets themselves (SNOW-1786), rather than the
command that reads them: every link resolves, no resort has two points in one
role, the curated Swiss resorts all have a resort point, and every resort's
Mid and Top points follow the rule in
``docs/decisions/resort-weather-points-are-spaced-by-vertical.md``.

The rule is checked against the heights the rows' ``note`` cells record: the
point's own (``ele=NNNN m``) and, for each resort it serves, the resort
point's (``Name (resort NNNN m)``). Both are what the points were picked on,
from the swisstopo terrain model; the live check of a coordinate against the
height it resolves to is ``fill_location_elevations --report``.
"""

from __future__ import annotations

import csv
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from apps.locations.management.commands.import_locations import (
    DEFAULT_LINKS_PATH,
    DEFAULT_SHEET_PATH,
)
from apps.regions.management.commands.import_resorts import (
    DEFAULT_SHEET_PATH as RESORTS_SHEET_PATH,
)

# Resorts whose points predate the rule and are kept as they are.
EXEMPT_RESORTS = {"Verbier", "Mürren"}

# The points production already holds for those two, by uuid, with the role
# each resort links them in.
KEPT_LINKS = {
    ("Verbier", "0d0a2b6e-3f1f-4a9d-9f5b-1b0f6c2a7d01", "BASE"),
    ("Verbier", "e82198bc-8a47-55e9-9273-586cdf9d67fe", "TOP"),
    ("Mürren", "a97a66ee-4bca-5e4b-b792-ccaca6983572", "TOP"),
}

# The rule's numbers.
TOP_MIN_ABOVE_RESORT_M = 500
MID_BAND_M = (2000, 3000)
MID_MIN_GAP_M = 300

# Two rows closer than this are one place entered twice.
MIN_SEPARATION_M = 50

# A generous box round Switzerland: a Swiss resort's point outside it has
# its latitude and longitude swapped, or belongs to another resort.
SWITZERLAND_BOX = ((45.8, 47.9), (5.9, 10.6))

_ELE_RE = re.compile(r"ele=(\d+)\s*m")
_RESORT_RE = re.compile(r"(?:for |, )([^,:]+?) \(resort (\d+) m\)")


def _read(path: Path) -> list[dict[str, str]]:
    """Return a committed sheet's rows."""
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Return the haversine distance in metres between two points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


@pytest.fixture(scope="module")
def locations() -> dict[str, dict[str, str]]:
    """Return the locations sheet, by uuid."""
    return {row["uuid"]: row for row in _read(DEFAULT_SHEET_PATH)}


@pytest.fixture(scope="module")
def links() -> list[dict[str, str]]:
    """Return the links sheet's rows."""
    return _read(DEFAULT_LINKS_PATH)


@pytest.fixture(scope="module")
def resorts() -> dict[str, dict[str, str]]:
    """Return the resort sheet, by uuid."""
    return {row["uuid"]: row for row in _read(RESORTS_SHEET_PATH)}


def test_every_link_names_a_listed_location_and_resort(
    locations: dict[str, dict[str, str]],
    links: list[dict[str, str]],
    resorts: dict[str, dict[str, str]],
) -> None:
    """A link to a row neither sheet lists would fail the import."""
    dangling = [
        (row["resort_name"], row["location_name"])
        for row in links
        if row["location_uuid"] not in locations or row["resort_uuid"] not in resorts
    ]
    assert dangling == []


def test_no_resort_has_two_points_in_one_role(links: list[dict[str, str]]) -> None:
    """A resort reads one Mid and one Top; a second would be ignored at best."""
    roles = Counter((row["resort_uuid"], row["role"]) for row in links)
    assert [key for key, count in roles.items() if count > 1] == []


def test_no_base_links_beyond_the_kept_villages(links: list[dict[str, str]]) -> None:
    """The resort point is the resort's pin, not a BASE link (SNOW-1786).

    A BASE row beside a pin is a second fetched point at the same place;
    the four villages below predate the rule and stand in for a pin.
    """
    bases = sorted(row["resort_name"] for row in links if row["role"] == "BASE")
    assert bases == ["Sils-Maria", "Silvaplana", "Thyon", "Verbier"]


def test_no_two_locations_are_the_same_place(
    locations: dict[str, dict[str, str]],
) -> None:
    """Two rows within 50 m are one place entered twice: share the row."""
    points = [
        (row["name"], (float(row["latitude"]), float(row["longitude"])))
        for row in locations.values()
    ]
    close = [
        (a_name, b_name)
        for index, (a_name, a) in enumerate(points)
        for b_name, b in points[index + 1 :]
        if _distance_m(a, b) < MIN_SEPARATION_M
    ]
    assert close == []


def test_swiss_points_sit_in_switzerland(
    locations: dict[str, dict[str, str]],
    links: list[dict[str, str]],
    resorts: dict[str, dict[str, str]],
) -> None:
    """A Swiss resort's point outside the country is a mistyped coordinate."""
    (lat_lo, lat_hi), (lon_lo, lon_hi) = SWITZERLAND_BOX
    outside = []
    for row in links:
        if resorts[row["resort_uuid"]]["region"].startswith("CH-"):
            point = locations[row["location_uuid"]]
            lat, lon = float(point["latitude"]), float(point["longitude"])
            if not (lat_lo <= lat <= lat_hi and lon_lo <= lon <= lon_hi):
                outside.append(point["name"])
    assert outside == []


def test_every_live_swiss_resort_has_a_resort_point(
    links: list[dict[str, str]],
    resorts: dict[str, dict[str, str]],
) -> None:
    """Each live Swiss ski resort has a pin, or a kept BASE village for one."""
    with_base = {row["resort_uuid"] for row in links if row["role"] == "BASE"}
    missing = sorted(
        row["name"]
        for uuid, row in resorts.items()
        if row["kind"] == "RESORT"
        and not row["status"]
        and row["region"].startswith("CH-")
        and not row["latitude"]
        and uuid not in with_base
    )
    assert missing == []


def test_verbier_and_murren_keep_their_points(links: list[dict[str, str]]) -> None:
    """The two resorts that had Mid and Top points before the rule keep them."""
    present = {
        (row["resort_name"], row["location_uuid"], row["role"])
        for row in links
        if row["resort_name"] in EXEMPT_RESORTS
    }
    assert present == KEPT_LINKS


def _recorded_heights(
    locations: dict[str, dict[str, str]],
) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    """Return each row's own height and, per row, each resort point's height."""
    heights: dict[str, float] = {}
    resort_heights: dict[str, dict[str, float]] = {}
    for uuid, row in locations.items():
        match = _ELE_RE.search(row["note"])
        if match:
            heights[uuid] = float(match.group(1))
        resort_heights[uuid] = {
            name.strip(): float(metres)
            for name, metres in _RESORT_RE.findall(row["note"])
        }
    return heights, resort_heights


def _rule_breaks(
    resort: str,
    roles: dict[str, str],
    heights: dict[str, float],
    resort_heights: dict[str, dict[str, float]],
) -> list[str]:
    """Return how one resort's Mid and Top break the rule, if they do."""
    top = roles.get("TOP")
    if top is None:
        # A Mid is only ever kept 300 m below a Top.
        return [f"{resort}: a Mid and no Top"]
    base = resort_heights[top].get(resort)
    if base is None or top not in heights:
        return [f"{resort}: the Top's note records no heights"]
    breaks = []
    if heights[top] - base < TOP_MIN_ABOVE_RESORT_M:
        breaks.append(f"{resort}: Top only {heights[top] - base:.0f} m above")
    mid = roles.get("MID")
    if mid is not None:
        low, high = MID_BAND_M
        if not low <= heights[mid] <= high:
            breaks.append(f"{resort}: Mid at {heights[mid]:.0f} m")
        if min(heights[mid] - base, heights[top] - heights[mid]) < MID_MIN_GAP_M:
            breaks.append(f"{resort}: Mid within 300 m of the resort or the Top")
    return breaks


def test_points_follow_the_spacing_rule(
    locations: dict[str, dict[str, str]],
    links: list[dict[str, str]],
) -> None:
    """Top is 500 m+ above the resort; Mid is in 2,000–3,000 m, 300 m+ from both."""
    heights, resort_heights = _recorded_heights(locations)
    by_resort: dict[str, dict[str, str]] = defaultdict(dict)
    for row in links:
        if row["resort_name"] not in EXEMPT_RESORTS and row["role"] in {"MID", "TOP"}:
            by_resort[row["resort_name"]][row["role"]] = row["location_uuid"]

    broken = [
        line
        for resort, roles in sorted(by_resort.items())
        for line in _rule_breaks(resort, roles, heights, resort_heights)
    ]
    assert broken == []
