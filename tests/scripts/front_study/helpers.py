"""
tests/scripts/front_study/helpers.py — Small grids and hour series for the front study's tests.

A lattice 0.15° of latitude by 0.2° of longitude apart at 46° N puts
neighbours 16.7 km and 15.4 km apart and diagonals 22.7 km apart, so
``grid_areas.neighbours`` (20 km) links each point to the four beside it
and no other: smoothing and areas are easy to reckon by hand.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence

from apps.ingest.normalise.weather import GridHour
from scripts.front_study.rules import GridPoint

T0 = datetime.datetime(2026, 1, 15, 12, tzinfo=datetime.UTC)
LAT_STEP = 0.15
LON_STEP = 0.2


def lattice(
    rows: int,
    columns: int,
    *,
    band: str = "north",
    country: str = "CH",
    first_id: int = 1,
) -> list[GridPoint]:
    """Return a ``rows`` × ``columns`` lattice, ids row by row from ``first_id``."""
    return [
        GridPoint(
            id=first_id + row * columns + column,
            latitude=round(46.0 + row * LAT_STEP, 4),
            longitude=round(8.0 + column * LON_STEP, 4),
            country=country,
            region_id="",
            band=band,
        )
        for row in range(rows)
        for column in range(columns)
    ]


def hours_for(
    at: datetime.datetime,
    *,
    levels: Sequence[float] = (2000.0, 2000.0, 2000.0, 2000.0, 2000.0),
    wind_before: float = 270.0,
    wind_now: float = 280.0,
    speed: float = 40.0,
    precip_before: float = 0.0,
    snow_before: float = 0.0,
    precip_now: float = 0.0,
    snow_now: float = 0.0,
    t850_before: float = 0.0,
    t850_now: float = 0.0,
) -> dict[datetime.datetime, GridHour]:
    """Return one point's hourly series for the 24 hours to ``at``.

    ``levels`` is the freezing level at ``at−24h … at``, every 6 hours;
    precipitation and snowfall are spread evenly over each 6-hour block.
    """
    series: dict[datetime.datetime, GridHour] = {}
    for back in range(25):
        when = at - datetime.timedelta(hours=back)
        level = levels[4 - back // 6] if back % 6 == 0 else None
        if back < 6:
            precip, snow = precip_now / 6, snow_now / 6
        elif back < 12:
            precip, snow = precip_before / 6, snow_before / 6
        else:
            precip, snow = 0.0, 0.0
        wind = wind_now if back == 0 else wind_before
        temperature = t850_now if back == 0 else t850_before
        series[when] = GridHour(
            time=when,
            precipitation=precip,
            snowfall=snow,
            freezing_level_height=level,
            wind_direction_700hpa=wind,
            wind_speed_700hpa=speed,
            temperature_850hpa=temperature,
        )
    return series
