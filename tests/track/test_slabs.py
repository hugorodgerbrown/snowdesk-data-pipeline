"""
tests/track/test_slabs.py — the SLABS model's server twin (SNOW-1720).

``static/js/slabs_core.js`` has the same cases in ``tests/js/test_slabs_core.js``.
Both read ``tests/fixtures/slabs_cases.json``, which
``scripts/slabs_reference.py`` writes from arithmetic of its own, so a twin
that drifts fails here or there.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from track.slabs import (
    ELEVATED_FROM,
    HIGH_FROM,
    classify,
    ground_class,
    model_applies,
    risk_class,
)

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "slabs_cases.json").read_text(
        encoding="utf-8"
    )
)
ZONE: dict[str, Any] = {
    "level": 3.0,
    "aspects": [7, 0, 1],
    "elevation": 2200,
    "above": True,
    "source": "bulletin",
}


def test_classify_matches_the_reference() -> None:
    """Every case of the shared fixture, risk and class."""
    for case in FIXTURE["cases"]:
        rated = classify(case["slope"], case["level"], case["dce"], case["in_aspect"])
        assert rated is not None, case
        assert math.log(rated.risk) == pytest.approx(case["ln_risk"], abs=1e-6), case
        assert rated.cls == case["cls"], case


def test_ground_class_matches_the_reference() -> None:
    """Every ground case, those the model gives no answer for included."""
    for case in FIXTURE["ground"]:
        rated = ground_class(
            case["zone"],
            case["height"],
            case["octant"],
            case["band"],
            case.get("steepest"),
        )
        if case["cls"] is None:
            assert rated is None, case
            continue
        assert rated is not None, case
        assert rated.cls == case["cls"], case
        assert math.log(rated.risk) == pytest.approx(case["ln_risk"], abs=1e-6), case


@pytest.mark.parametrize(
    ("slope", "dce", "in_aspect", "risk", "cls"),
    [
        (28, 960, True, 1.0, "slight"),
        (37.5, -100, True, 3.41, "elevated"),
        (37.5, 960, False, 4.16, "elevated"),
        (42.5, 960, False, 8.80, "high"),
    ],
)
def test_worked_cases(
    slope: float, dce: float, in_aspect: bool, risk: float, cls: str
) -> None:
    """The scope's worked cases, all at level 3."""
    rated = classify(slope, 3, dce, in_aspect)
    assert rated is not None
    assert rated.risk == pytest.approx(risk, abs=0.005)
    assert rated.cls == cls


def test_class_bounds_are_inclusive() -> None:
    """A risk exactly on a boundary takes the higher class."""
    assert risk_class(ELEVATED_FROM) == "elevated"
    assert risk_class(math.nextafter(ELEVATED_FROM, 0)) == "slight"
    assert risk_class(HIGH_FROM) == "high"
    assert risk_class(math.nextafter(HIGH_FROM, 0)) == "elevated"


def test_the_curves_are_flat_past_their_ends() -> None:
    """45° and 960 m are the last knots; -1,500 m the first."""
    assert classify(45, 3, 0, True) == classify(70, 3, 0, True)
    assert classify(35, 3, 960, True) == classify(35, 3, 3000, True)
    assert classify(35, 3, -1500, True) == classify(35, 3, -3000, True)


@pytest.mark.parametrize(
    "args",
    [
        (None, 3, 0, True),
        (35, None, 0, True),
        (35, 3, None, True),
        (35, 3, 0, None),
        (math.nan, 3, 0, True),
        (35, math.inf, 0, True),
    ],
)
def test_a_missing_input_gives_no_class(args: tuple[Any, ...]) -> None:
    """Never a class from a number that is not there."""
    assert classify(*args) is None


def test_the_band_midpoint_is_the_slope() -> None:
    """Band 7 is 35-40°, rated as 37.5°."""
    assert ground_class(ZONE, 3160, 0, 7) == classify(37.5, 3, 960, True)


def test_the_steepest_ground_wins_over_the_band() -> None:
    """SNOW-1728: a bench in a steep face is rated by the face."""
    assert ground_class(ZONE, 3160, 0, 2, 37.5) == classify(37.5, 3, 960, True)
    assert ground_class(ZONE, 3160, 0, 8, 20.0) == classify(20.0, 3, 960, True)


def test_the_first_step_above_slight_is_30_degrees() -> None:
    """At the highest rated level, so the 40 m figure needs no floor."""
    top = {**ZONE, "level": 3.333}
    below, at = (ground_class(top, 4000, 0, 5, deg) for deg in (29.5, 30.0))
    assert below is not None
    assert at is not None
    assert (below.cls, at.cls) == ("slight", "elevated")


@pytest.mark.parametrize("steepest", [None, math.nan, -0.5, 90.5, True])
def test_no_40_m_figure_falls_back_to_the_band(steepest: Any) -> None:
    """The floor at 30° comes back with it."""
    assert ground_class(ZONE, 3160, 0, 7, steepest) == ground_class(ZONE, 3160, 0, 7)
    gentle = ground_class({**ZONE, "level": 3.333}, 4000, 0, 5, steepest)
    assert gentle is not None
    assert gentle.cls == "slight"


def test_a_zone_below_its_height() -> None:
    """``above`` False turns the distance round: lower is further inside."""
    below = {**ZONE, "above": False}
    assert ground_class(below, 1240, 0, 7) == classify(37.5, 3, 960, True)
    assert ground_class(below, 2300, 0, 7) == classify(37.5, 3, -100, True)


def test_no_aspects_is_every_aspect() -> None:
    """An empty list is every direction, not none."""
    every = {**ZONE, "aspects": []}
    assert ground_class(every, 2500, 4, 7) == ground_class(ZONE, 2500, 0, 7)
    assert ground_class(every, 2500, 4, 7) != ground_class(ZONE, 2500, 4, 7)


def test_the_level_1_default_zone() -> None:
    """The paper's own zone at level 1: west through north to south-east."""
    default = {
        "level": 1.0,
        "aspects": [0, 1, 2, 3, 6, 7],
        "elevation": 2000,
        "above": True,
    }
    rated = ground_class(default, 3000, 0, 8)
    assert rated is not None
    assert rated.cls == "slight"


def test_under_30_degrees_is_slight() -> None:
    """At 3+, the highest level the model is used at, on every aspect."""
    steepest = {**ZONE, "level": 3.333, "aspects": []}
    for band in range(6):
        rated = ground_class(steepest, 4000, 0, band)
        assert rated is not None
        assert rated.cls == "slight"
        assert rated.risk < ELEVATED_FROM


@pytest.mark.parametrize(
    "zone",
    [
        None,
        {},
        {**ZONE, "level": 3.667},
        {**ZONE, "level": 4.0},
        {**ZONE, "level": None},
        {**ZONE, "elevation": None},
        {**ZONE, "above": None},
        {**ZONE, "aspects": None},
    ],
)
def test_zones_the_model_is_not_used_with(zone: dict[str, Any] | None) -> None:
    """No zone, a malformed one, and SLF 4- up."""
    assert model_applies(zone) is False
    assert ground_class(zone, 2500, 0, 8) is None


@pytest.mark.parametrize(
    ("height", "octant", "band"),
    [
        (None, 0, 7),
        (2500, None, 7),
        (2500, 0, None),
        (2500, 8, 7),
        (2500, 0, 18),
        (2500, 0, -1),
    ],
)
def test_unknown_ground_gives_no_class(
    height: float | None, octant: int | None, band: int | None
) -> None:
    """Level ground has no octant; a hole in the terrain has no height."""
    assert ground_class(ZONE, height, octant, band) is None
