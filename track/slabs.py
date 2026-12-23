"""
track/slabs.py — the SLABS avalanche-risk model, reconstructed (SNOW-1720).

SLABS rates one slope on one day from four things: how steep it is, the
region's danger level as a continuous number, how far the point lies inside
or outside the bulletin's critical height, and whether it faces a critical
direction. It answers with a risk relative to the average ski-touring
point (1.0) and one of three classes: slight, elevated, high.

Source: Degraeuwe, Schmudlach, Winkler and Köhler, "SLABS", Cold Regions
Science and Technology 221, 2024,
https://doi.org/10.1016/j.coldregions.2024.104169. The paper does not publish
its coefficients. This is a RECONSTRUCTION from its published risk ratios
(Table 1) and class boundaries (Fig. 3)::

    ln risk = S(slope) - S(28) + H(dce) - H(960)
              + ln(4.3) * (level - 3) + ln(3.4) * (in_aspect - 1)

``S`` and ``H`` are cumulative sums of ``ln(multiplier)`` at the knots,
linear between them and flat past both ends. ``S`` below 20° and ``H`` below
-500 m are our extrapolation.

``static/js/slabs_core.js`` is this module's twin on the device. Both are
held to ``tests/fixtures/slabs_cases.json``, which
``scripts/slabs_reference.py`` writes from its own arithmetic. Every surface
calls ``ground_class``, so the map, the location sheet and a route cannot
disagree about one slope. The slope it rates is the steepest ground within
40 m where that figure is known (``track/terrain_msa.py``, SNOW-1728), and
the slope under the point where it is not. A class is a planning starting point, not a
verdict (``docs/decisions/swiss-problem-terrain-is-the-slabs-model.md``).

Pure: no Django, no ``apps.*``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Literal

RiskClass = Literal["slight", "elevated", "high"]

ELEVATED_FROM = 2.52
HIGH_FROM = 6.73

# Above this level the model is not used: SLF 4- (3.667) and up.
MAX_LEVEL = 3.5

# Rated by the slope under the point, only ground of 30° and over can be above
# slight: band 6 is 30-35°. A 40 m figure needs no such floor.
STEEP_BAND = 6
_BAND_DEG = 5
_BANDS = 18
_MAX_DEG = 90.0

_SLOPE_STEPS = (
    (0.0, 1.0),
    (5.0, 1.5),
    (10.0, 1.5),
    (15.0, 2.0),
    (20.0, 2.5),
    (25.0, 2.9),
    (30.0, 3.3),
    (35.0, 4.9),
    (40.0, 3.2),
    (45.0, 1.4),
)
_HEIGHT_STEPS = (
    (-1500.0, 1.0),
    (-1000.0, 2.5),
    (-500.0, 3.0),
    (0.0, 5.3),
    (500.0, 2.7),
    (960.0, 1.1),
)
_LN_LEVEL = math.log(4.3)
_LN_ASPECT = math.log(3.4)


@dataclass(frozen=True)
class GroundRisk:
    """One slope's risk: the multiple of average, and its class."""

    risk: float
    cls: RiskClass


def _curve(steps: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Return ``(knot, cumulative ln multiplier)`` for a list of steps."""
    total = 0.0
    curve = []
    for knot, multiplier in steps:
        total += math.log(multiplier)
        curve.append((knot, total))
    return curve


_SLOPE_CURVE = _curve(_SLOPE_STEPS)
_HEIGHT_CURVE = _curve(_HEIGHT_STEPS)


def _at(curve: Sequence[tuple[float, float]], x: float) -> float:
    """Read a curve at ``x``: linear between knots, flat past the ends."""
    if x <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in pairwise(curve):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return curve[-1][1]


_BASE = _at(_SLOPE_CURVE, 28.0) + _at(_HEIGHT_CURVE, 960.0)


def _number(value: object) -> float | None:
    """Return a finite number as a float, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _index(value: object, size: int) -> int | None:
    """Return a whole number from 0 up to ``size``, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value < size else None


def risk_class(risk: float) -> RiskClass:
    """Return the class of a risk; each lower bound is inclusive.

    Args:
        risk: The multiple of average.

    Returns:
        ``"high"``, ``"elevated"`` or ``"slight"``.

    """
    if risk >= HIGH_FROM:
        return "high"
    return "elevated" if risk >= ELEVATED_FROM else "slight"


def classify(
    slope: float | None, level: float | None, dce: float | None, in_aspect: bool | None
) -> GroundRisk | None:
    """Rate one point with the model.

    Args:
        slope: Steepness in degrees.
        level: The danger level as a continuous number (2+ is 2.333).
        dce: Metres inside the critical height; negative is outside it.
        in_aspect: Whether the slope faces a critical direction.

    Returns:
        The risk and its class, or None when any input is missing.

    """
    angle, danger, inside = _number(slope), _number(level), _number(dce)
    if angle is None or danger is None or inside is None or in_aspect is None:
        return None
    risk = math.exp(
        _at(_SLOPE_CURVE, angle)
        + _at(_HEIGHT_CURVE, inside)
        - _BASE
        + _LN_LEVEL * (danger - 3)
        + (0.0 if in_aspect else -_LN_ASPECT)
    )
    return GroundRisk(risk, risk_class(risk))


def model_applies(zone: Mapping[str, Any] | None) -> bool:
    """Return whether a core zone is one the model rates ground with.

    Args:
        zone: ``{level, aspects, elevation, above, …}`` (SNOW-1719), or None.

    Returns:
        False with no zone, a malformed one, or at danger level 4 and above,
        where the map keeps the bulletin's own rules.

    """
    if not zone:
        return False
    level = _number(zone.get("level"))
    aspects = zone.get("aspects")
    return (
        level is not None
        and level <= MAX_LEVEL
        and _number(zone.get("elevation")) is not None
        and isinstance(zone.get("above"), bool)
        and isinstance(aspects, (list, tuple))
        and all(_index(aspect, 8) is not None for aspect in aspects)
    )


def ground_class(
    zone: Mapping[str, Any] | None,
    height: float | None,
    octant: int | None,
    band: int | None,
    steepest: float | None = None,
) -> GroundRisk | None:
    """Rate one piece of ground on one day — the rule every surface shares.

    The slope is ``steepest`` where it is known, as the published model has
    it. Without it, the slope is the band's midpoint, the only steepness the
    class tiles hold, and ground under 30° is always slight.

    Args:
        zone: The bulletin's core zone (SNOW-1719), or None.
        height: The ground's height in metres.
        octant: The direction it faces, N=0 … NW=7; None on level ground.
        band: Its 5° slope band, 0-17.
        steepest: The steepest ground within 40 m, in degrees (MSA40), or
            None where there is no such figure.

    Returns:
        The risk and its class, or None where the model gives no answer:
        ``model_applies`` is False, or the ground's height, direction or
        slope is unknown.

    """
    metres = _number(height)
    if (
        zone is None
        or not model_applies(zone)
        or metres is None
        or octant is None
        or _index(octant, 8) is None
        or band is None
        or _index(band, _BANDS) is None
    ):
        return None
    inside = metres - zone["elevation"] if zone["above"] else zone["elevation"] - metres
    within = _number(steepest)
    if within is not None and not 0 <= within <= _MAX_DEG:
        within = None
    rated = classify(
        band * _BAND_DEG + _BAND_DEG / 2 if within is None else within,
        zone["level"],
        inside,
        not zone["aspects"] or octant in zone["aspects"],
    )
    if rated is None or within is not None or band >= STEEP_BAND:
        return rated
    return GroundRisk(rated.risk, "slight")
