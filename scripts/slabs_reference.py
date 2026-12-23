"""
scripts/slabs_reference.py — write the SLABS model's shared test cases (SNOW-1720).

Writes ``tests/fixtures/slabs_cases.json``, the numbers both twins of the
model (``track/slabs.py`` and ``static/js/slabs_core.js``) are held to. It
does its own arithmetic — it multiplies risk ratios where the twins add
logarithms — and imports neither, so a slip in one of them cannot write
itself into the fixture.

The ratios are the published ones of Degraeuwe et al., "SLABS", Cold Regions
Science and Technology 221, 2024, doi:10.1016/j.coldregions.2024.104169.

Run from the repository root: ``uv run python scripts/slabs_reference.py``
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from typing import Any

FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "slabs_cases.json"
)

SLOPE = {5: 1.5, 10: 1.5, 15: 2.0, 20: 2.5, 25: 2.9, 30: 3.3, 35: 4.9, 40: 3.2, 45: 1.4}
HEIGHT = {-1000: 2.5, -500: 3.0, 0: 5.3, 500: 2.7, 960: 1.1}


def ratio(steps: dict[int, float], start: int, x: float) -> float:
    """Return how many times the first knot's risk the risk at ``x`` is."""
    product, low = 1.0, start
    for high, multiplier in steps.items():
        share = min(max((x - low) / (high - low), 0.0), 1.0)
        product *= multiplier**share
        low = high
    return product


def risk(slope: float, level: float, dce: float, in_aspect: bool) -> float:
    """Return the risk as a multiple of the average point's."""
    return (
        ratio(SLOPE, 0, slope)
        / ratio(SLOPE, 0, 28)
        * ratio(HEIGHT, -1500, dce)
        / ratio(HEIGHT, -1500, 960)
        * 4.3 ** (level - 3)
        * (1.0 if in_aspect else 1 / 3.4)
    )


def result(value: float) -> dict[str, Any]:
    """Return the expected fields for one risk."""
    cls = "high" if value >= 6.73 else "elevated" if value >= 2.52 else "slight"
    return {"ln_risk": round(math.log(value), 9), "cls": cls}


def zone(
    level: float, aspects: list[int], elevation: int, above: bool
) -> dict[str, Any]:
    """Return a core zone in the wire shape SNOW-1719 sends."""
    return {
        "level": level,
        "aspects": aspects,
        "elevation": elevation,
        "above": above,
        "source": "bulletin",
    }


def main() -> None:
    """Write the fixture."""
    slopes = [0, 12.5, 28, 30, 32.5, 37.5, 42.5, 60]
    levels = [1.0, 2.333, 3.0, 3.333]
    heights = [-2000, -750, -500, -100, 0, 250, 960, 2000]
    cases = [
        {"slope": s, "level": lv, "dce": h, "in_aspect": a, **result(risk(s, lv, h, a))}
        for s, lv, h, a in itertools.product(slopes, levels, heights, [True, False])
    ]

    north = zone(3.0, [7, 0, 1], 2200, True)
    below = zone(3.0, [], 2400, False)
    level_1 = {**zone(1.0, [0, 1, 2, 3, 6, 7], 2000, True), "source": "default_level_1"}
    ground = []
    for z, height, octant, band in itertools.product(
        [north, below, level_1, zone(3.333, [7, 0, 1], 2200, True)],
        [1700, 2100, 2400, 3160],
        [0, 4],
        [5, 6, 7, 8, 9],
    ):
        dce = height - z["elevation"] if z["above"] else z["elevation"] - height
        inside = not z["aspects"] or octant in z["aspects"]
        expected = result(risk(band * 5 + 2.5, z["level"], dce, inside))
        ground.append(
            {"zone": z, "height": height, "octant": octant, "band": band, **expected}
        )
    # The steepest ground within 40 m (SNOW-1728) wins over the band, with no
    # floor at 30°; null, or a figure that is no angle, falls back to it.
    top = zone(3.333, [7, 0, 1], 2200, True)
    for z, band, steepest in itertools.product(
        [north, top], [0, 3, 5, 6, 8], [12.0, 29.5, 30.0, 34.5, 41.0, 60.0]
    ):
        dce = 3160 - z["elevation"]
        ground.append(
            {
                "zone": z,
                "height": 3160,
                "octant": 0,
                "band": band,
                "steepest": steepest,
                **result(risk(steepest, z["level"], dce, True)),
            }
        )
    for steepest, band in itertools.product([None, -1, 90.5, "40"], [6, 8]):
        ground.append(
            {
                "zone": top,
                "height": 3160,
                "octant": 0,
                "band": band,
                "steepest": steepest,
                **result(risk(band * 5 + 2.5, 3.333, 960, True)),
            }
        )
    # The highest level the model is used at: the bound is inclusive.
    ground.append(
        {
            "zone": zone(3.5, [], 2200, True),
            "height": 2500,
            "octant": 0,
            "band": 7,
            **result(risk(37.5, 3.5, 300, True)),
        }
    )
    for z in (
        None,
        {},
        zone(3.5001, [], 2200, True),
        zone(3.667, [7, 0, 1], 2200, True),
        zone(4.0, [], 2200, True),
        zone(3.0, [9], 2200, True),
        {**north, "aspects": ["N"]},
        {**north, "aspects": None},
        {**north, "level": "3"},
        {**north, "elevation": None},
        {**north, "above": 1},
    ):
        ground.append(
            {
                "zone": z,
                "height": 2500,
                "octant": 0,
                "band": 7,
                "ln_risk": None,
                "cls": None,
            }
        )
    blocks = (
        f'"{name}": [\n' + ",\n".join(json.dumps(row) for row in rows) + "\n]"
        for name, rows in (("cases", cases), ("ground", ground))
    )
    FIXTURE.write_text("{\n" + ",\n".join(blocks) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
