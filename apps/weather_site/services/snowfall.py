"""
apps/weather_site/services/snowfall.py — the weather page's snowfall table.

Under the map, one table tells the run's snow: a row per climate band,
Northern, Inner and Southern Alps in that order, a column per day of the
run (Hugo, 18 Dec 2026: the band cards are retired for it). The past days
the page shows come first (SNOW-1698), each flagged ``past`` so the
template mutes it. Each cell is
a **snow level**, never a number: none, light, moderate or heavy, drawn as
the weather symbol for it, or no data on a day the band has no reading.

The level comes from the same figure the band cards keyed their "dry" on:
the band's top tenth of new snow that day (``DaySummary.snow_top``), so a
day the cards called "up to 4 cm" is light here and a day they called
"10–25 cm" is heavy. Unknown is not zero: a day with no records, or no
snowfall reading, is ``NO_DATA``, never ``NONE``.

The thresholds are a first proposal, to be tuned with the modelling.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from enum import StrEnum

from apps.weather_site.services.map_layers import DRY_BELOW_CM
from apps.weather_site.services.story import DaySummary, Story

logger = logging.getLogger(__name__)

# The snow levels' lower bounds, in cm of the band's top tenth: light from
# LIGHT_FROM_CM (under it is none, as the map draws a dot dry), moderate
# from MODERATE_FROM_CM, heavy from HEAVY_FROM_CM. A first proposal.
LIGHT_FROM_CM = DRY_BELOW_CM
MODERATE_FROM_CM = 5.0
HEAVY_FROM_CM = 20.0


class Level(StrEnum):
    """How much new snow a band gets on a day, as the table shows it."""

    NO_DATA = "no_data"
    NONE = "none"
    LIGHT = "light"
    MODERATE = "moderate"
    HEAVY = "heavy"


# Each snowy level's symbol, a filename in the active weather icon set.
ICONS: dict[Level, str] = {
    Level.LIGHT: "light_snow.svg",
    Level.MODERATE: "moderate_snow.svg",
    Level.HEAVY: "heavy_snow.svg",
}


def level_for(cm: float | None) -> Level:
    """Return the snow level for a band's top tenth of new snow.

    Args:
        cm: The figure, in cm, or None when unknown.

    Returns:
        ``NO_DATA`` for None; else the level its threshold puts it in.

    """
    if cm is None:
        return Level.NO_DATA
    if cm >= HEAVY_FROM_CM:
        return Level.HEAVY
    if cm >= MODERATE_FROM_CM:
        return Level.MODERATE
    if cm >= LIGHT_FROM_CM:
        return Level.LIGHT
    return Level.NONE


def day_level(summary: DaySummary | None) -> Level:
    """Return a band's snow level on one day.

    Args:
        summary: The band's summary for the day, or None when the run has
            none.

    Returns:
        ``NO_DATA`` with no summary or no records; else ``level_for`` its
        top tenth.

    """
    if summary is None or summary.points == 0:
        return Level.NO_DATA
    return level_for(summary.snow_top)


@dataclass(frozen=True)
class Cell:
    """One band's level on one day; ``icon`` is its symbol's filename, or ``""``.

    ``past`` marks a day before the run (SNOW-1698).
    """

    day: dt.date
    level: Level
    icon: str
    past: bool = False


@dataclass(frozen=True)
class Row:
    """One climate band across the run's days.

    ``name`` is the band's name, ``"Northern Alps"``; ``short`` drops the
    " Alps", for the phone's narrow column heads.
    """

    band: str
    name: str
    short: str
    cells: list[Cell]


@dataclass(frozen=True)
class Day:
    """One day of the table: whether a snow alert covers it, whether it is shown.

    ``cells`` holds each band's cell that day, in row order, for the phone's
    table, which runs the days down. ``past`` marks a day before the run,
    told by its own last forecast (SNOW-1698).
    """

    day: dt.date
    alert: bool
    selected: bool
    cells: list[Cell]
    past: bool = False


@dataclass(frozen=True)
class SnowfallTable:
    """The table: its days across (or down, on a phone) and its band rows.

    The thresholds ride along so the table's key states the ones in force.
    """

    days: list[Day]
    rows: list[Row]
    light_cm: float = LIGHT_FROM_CM
    moderate_cm: float = MODERATE_FROM_CM
    heavy_cm: float = HEAVY_FROM_CM


def _cell(summary: DaySummary | None, day: dt.date, *, past: bool) -> Cell:
    """Return the cell for a band's summary on ``day``; ``past`` before the run."""
    level = day_level(summary)
    return Cell(day=day, level=level, icon=ICONS.get(level, ""), past=past)


def table(story: Story, shown: dt.date | None) -> SnowfallTable:
    """Return the run's snowfall table, the map's day marked shown.

    Args:
        story: The run.
        shown: The map's day, or None.

    Returns:
        A row per band in the story's order, a cell per shown day: the
        past days first, flagged ``past``, then the run's.

    """
    past = set(story.past)
    rows = []
    for band in story.bands:
        by_day = {summary.day: summary for summary in band.days}
        rows.append(
            Row(
                band=band.band,
                name=band.name,
                short=band.name.removesuffix(" Alps"),
                cells=[
                    _cell(by_day.get(day), day, past=day in past)
                    for day in story.shown_days
                ],
            )
        )
    days = [
        Day(
            day=day,
            alert=day not in past and bool(story.storms_on(day)),
            selected=day == shown,
            cells=[row.cells[index] for row in rows],
            past=day in past,
        )
        for index, day in enumerate(story.shown_days)
    ]
    return SnowfallTable(days=days, rows=rows)
