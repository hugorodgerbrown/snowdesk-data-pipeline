"""
apps/weather/services/snow_week.py — a resort's snow this week, by height.

SNOW-1636. The resort page's "Snow this week" card, and the daily social
briefing after it (SNOW-1637), show the snow coming to each of a resort's
forecast points (Base, Mid, Top): one bar per day from yesterday to six days
ahead, each point's total, and the lead total at the top. This module turns
the points' ``Weather`` rows into that; it reads no database and knows
nothing of the card, as ``snow_strip.py`` knows nothing of the Today card.

The rules
---------
  Window     ``today - 1`` … ``today + 6``, eight days. ``today`` is the
             Alpine local date the caller anchors on.
  Kinds      Yesterday is ``fallen``: its row is the forecast made on the
             day, frozen once it passed (SNOW-1337), the nearest Snowdesk
             has to what fell. Today and after are ``forecast``.
  Total      A point's week is today to +6: yesterday is not in it. A day
             with no row, or whose ``snowfall_sum`` is None, is a gap — an
             empty slot, never zero snow — and the total sums the days held.
  Lead       A day's ``lead`` is how many days after today it is: 0 today,
             1 tomorrow, None for yesterday. From tomorrow the card draws
             a dashed outline at the forecast figure and a fill that pales
             with the lead (``LEAD_FILLS``), because a forecast several
             days out usually comes in lower (SNOW-1797).
  Rain       A day with at least ``RAIN_MIN_MM`` of precipitation but under
             ``NEW_SNOW_MIN_CM`` of snow is ``rain`` at that point.
  Lead       The highest point between ``SKI_AREA_MIN_M`` and
             ``SKI_AREA_MAX_M``, where most skiing is (Hugo, 29 Dec 2026);
             else the Top point, else the highest point with a height, else
             the first. The card leads with its total.
  State      Of the lead's week: ``no_data`` when it holds no day,
             ``partial`` when it holds some, ``no_snow`` only when every
             point holds every day and every point's week is under
             ``NEW_SNOW_MIN_CM`` (a gap anywhere is not a dry day),
             ``snowy`` otherwise: the lead's own total leads, even 0 cm.
             ``no_data`` draws no card; ``partial`` says "at least" and
             how many days it holds (Claude's recommendation, mirroring
             the snow strip; Hugo to confirm).
  Scale      One fixed scale on every point and every resort:
             ``WEEK_FULL_CM`` fills a bar, more is full and capped. From
             ``NEW_SNOW_MIN_CM`` a bar is at least ``MIN_BAR_PCT`` tall;
             below it there is only the baseline.
  48 hours   ``last_48h_cm`` and ``next_48h_cm`` are the lead's snow in the
             48 hours up to ``now`` and from ``now``, read from the hourly
             series by the snow strip's and the powder alert's own rules
             (``snow_strip.build_snow_strip`` and
             ``snow_outlook.outlook_from_rows``), so every surface agrees.
             The caller passes the day before yesterday's row too, for the
             hours the backward window reaches into it.

Heights leave as formatted ``str`` percentages, for the reason
``hourly_chart.py``'s header gives: a float through the template would be
localised.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from django.utils.formats import date_format

from apps.weather.services.snow_outlook import outlook_from_rows
from apps.weather.services.snow_strip import (
    MIN_BAR_PCT,
    NEW_SNOW_MIN_CM,
    build_snow_strip,
)

logger = logging.getLogger(__name__)

# Days ahead of today the week runs to; with today, seven days.
AHEAD_DAYS: int = 6

# Where most skiing is, in metres: the band a resort's snow is read in when
# it has a point there (Hugo, 29 Dec 2026).
SKI_AREA_MIN_M: int = 2000
SKI_AREA_MAX_M: int = 3000

# The snowfall, in cm, that fills a bar. Any more is drawn full and capped.
WEEK_FULL_CM: float = 20.0

# The precipitation, in mm, that makes a snowless day a rain day.
RAIN_MIN_MM: float = 1.0

# The fill of a forecast bar by its lead, today (0) to six days out, palest
# last (SNOW-1797, the steps Hugo chose on 2 Jan 2027). Literal class names,
# so Tailwind's scanner finds them; a lead past the end takes the last.
LEAD_FILLS: tuple[str, ...] = (
    "bg-accent/40",
    "bg-accent/35",
    "bg-accent/30",
    "bg-accent/25",
    "bg-accent/20",
    "bg-accent/15",
    "bg-accent/10",
)

DayKind = Literal["fallen", "forecast"]
WeekState = Literal["snowy", "no_snow", "partial", "no_data"]


class WeekRow(Protocol):
    """What the week reads off a ``Weather`` row."""

    observed_on: datetime.date
    snowfall_sum: float | None
    precipitation_sum: float | None
    hourly: Any


@dataclass(frozen=True)
class WeekPointInput:
    """One forecast point as the caller hands it in.

    Attributes:
        role: ``base``, ``mid`` or ``top``.
        name: The place's name ("Mont Fort").
        elevation_m: Its height in metres, or None.
        url: Its weather page, or "".
        rows: Its ``Weather`` rows; any outside the window draw nothing,
            but the day before yesterday's still counts towards
            ``last_48h_cm``.

    """

    role: str
    name: str
    elevation_m: int | None
    url: str
    rows: Sequence[WeekRow]


@dataclass(frozen=True)
class WeekDay:
    """One day of one point's week.

    Attributes:
        date: The day.
        cm: Its snowfall in cm, or None for a gap.
        kind: ``fallen`` (yesterday) or ``forecast``.
        is_today: Whether the day is today.
        rain: Whether the day is a rain day at the point.
        height: The bar's height as a CSS percentage ("50%"), or "".
        capped: The snowfall reached ``WEEK_FULL_CM``; the bar is full.
        weekday: The day's short weekday ("Mon").
        lead: Days after today (0 today), or None for yesterday.

    """

    date: datetime.date
    cm: float | None
    kind: DayKind
    is_today: bool
    rain: bool
    height: str
    capped: bool
    weekday: str
    lead: int | None = None

    @property
    def is_uncertain(self) -> bool:
        """Return whether the day is tomorrow or later: dashed and fading."""
        return self.lead is not None and self.lead >= 1

    @property
    def forecast_fill(self) -> str:
        """Return the bar's fill class for its lead, or "" for yesterday."""
        if self.lead is None:
            return ""
        return LEAD_FILLS[min(self.lead, len(LEAD_FILLS) - 1)]

    @property
    def is_gap(self) -> bool:
        """Return whether we hold no figure for the day."""
        return self.cm is None

    @property
    def has_bar(self) -> bool:
        """Return whether the day draws a bar."""
        return self.height != ""

    @property
    def cm_label(self) -> str:
        """Return the day's snow in whole cm ("5"), or "" without a bar."""
        return _whole_cm(self.cm) if self.cm is not None and self.has_bar else ""


@dataclass(frozen=True)
class WeekPoint:
    """One forecast point's week.

    Attributes:
        role: ``base``, ``mid`` or ``top``.
        name: The place's name.
        elevation_m: Its height in metres, or None.
        url: Its weather page, or "".
        days: The eight days, yesterday first.
        total: The snow from today to +6 over the days held, or None.
        known_days: How many of those seven days hold a figure.

    """

    role: str
    name: str
    elevation_m: int | None
    url: str
    days: tuple[WeekDay, ...]
    total: float | None
    known_days: int

    @property
    def total_label(self) -> str:
        """Return the week's total in whole cm ("52"), or ""."""
        return "" if self.total is None else _whole_cm(self.total)


@dataclass(frozen=True)
class SnowWeek:
    """A resort's snow this week.

    Attributes:
        points: The points, in the order given (Base, Mid, Top on the page:
            the card draws them highest first through ``rows``).
        lead: The point the card leads with.
        state: ``snowy``, ``no_snow``, ``partial`` or ``no_data``.
        last_48h_cm: The lead's snow in the 48 hours up to now, or None.
        next_48h_cm: The lead's snow in the 48 hours from now, or None.
        last_day: The week's last day (today + 6).
        fetched_at: The latest fetch time of the rows read, or None.

    """

    points: tuple[WeekPoint, ...]
    lead: WeekPoint
    state: WeekState
    last_48h_cm: float | None
    next_48h_cm: float | None
    last_day: datetime.date
    fetched_at: datetime.datetime | None

    @property
    def rows(self) -> tuple[WeekPoint, ...]:
        """Return the points highest first, as the card draws them."""
        return tuple(
            sorted(
                self.points,
                key=lambda p: -(p.elevation_m if p.elevation_m is not None else -1),
            )
        )

    @property
    def days(self) -> tuple[WeekDay, ...]:
        """Return the lead's days, for the card's day axis."""
        return self.lead.days

    @property
    def ahead_days(self) -> int:
        """Return how many days the week's total covers (seven)."""
        return AHEAD_DAYS + 1

    @property
    def shows(self) -> bool:
        """Return whether the card draws at all (any figure for the lead)."""
        return self.state != "no_data"

    def to_string(self) -> str:
        """Return the week in one line, for logs and test failures."""
        return (
            f"snow week to {self.last_day} {self.state}: "
            f"{self.lead.name}={self.lead.total}"
        )

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def build_snow_week(
    points: Sequence[WeekPointInput],
    today: datetime.date,
    now: datetime.datetime,
) -> SnowWeek | None:
    """
    Build a resort's snow week from its forecast points' rows.

    Args:
        points: The resort's points; empty for a resort with none.
        today: The Alpine local date the window is anchored on.
        now: The current time (aware), for the 48-hour totals.

    Returns:
        The week, or None when there are no points.

    """
    if not points:
        return None
    built = tuple(_point(point, today) for point in points)
    index = lead_index([(point.role, point.elevation_m) for point in points])
    lead = built[index]
    lead_rows = points[index].rows
    if lead.known_days == 0:
        state: WeekState = "no_data"
    elif lead.known_days < AHEAD_DAYS + 1:
        state = "partial"
    elif all(
        p.known_days == AHEAD_DAYS + 1 and (p.total or 0.0) < NEW_SNOW_MIN_CM
        for p in built
    ):
        state = "no_snow"
    else:
        state = "snowy"
    fetched = [
        at
        for point in points
        for row in point.rows
        if (at := getattr(row, "fetched_at", None)) is not None
    ]
    return SnowWeek(
        points=built,
        lead=lead,
        state=state,
        last_48h_cm=build_snow_strip(lead_rows, today, now).total_48h,
        next_48h_cm=outlook_from_rows(lead_rows, now).total_48h_cm,
        last_day=today + datetime.timedelta(days=AHEAD_DAYS),
        fetched_at=max(fetched, default=None),
    )


def lead_index(points: Sequence[tuple[str, int | None]]) -> int:
    """Return the index of the point a resort's snow is read at.

    The highest point in the ski area's band (``SKI_AREA_MIN_M`` to
    ``SKI_AREA_MAX_M``: "that's generally where the ski area is", Hugo,
    29 Dec 2026); with none there, the Top point, else the highest, else
    the first. The map's place sheet and the sticker page draw from the
    same point (SNOW-1750), so no two surfaces give two figures for one day.

    Args:
        points: Each point's role and height in metres, in order.

    """
    in_band = [
        (height, index)
        for index, (_role, height) in enumerate(points)
        if height is not None and SKI_AREA_MIN_M <= height <= SKI_AREA_MAX_M
    ]
    if in_band:
        return max(in_band)[1]
    for index, (role, _height) in enumerate(points):
        if role == "top":
            return index
    heights = [
        (height, index)
        for index, (_role, height) in enumerate(points)
        if height is not None
    ]
    return max(heights)[1] if heights else 0


def _point(point: WeekPointInput, today: datetime.date) -> WeekPoint:
    """Return one point's week."""
    by_day = {row.observed_on: row for row in point.rows}
    dates = [today + datetime.timedelta(days=n) for n in range(-1, AHEAD_DAYS + 1)]
    days = tuple(_day(day, today, by_day.get(day)) for day in dates)
    ahead = [day.cm for day in days if day.kind == "forecast"]
    known = [cm for cm in ahead if cm is not None]
    return WeekPoint(
        role=point.role,
        name=point.name,
        elevation_m=point.elevation_m,
        url=point.url,
        days=days,
        total=sum(known) if known else None,
        known_days=len(known),
    )


def _day(day: datetime.date, today: datetime.date, row: WeekRow | None) -> WeekDay:
    """Return one day, with its bar on the fixed scale."""
    cm = row.snowfall_sum if row is not None else None
    precipitation = row.precipitation_sum if row is not None else None
    height = ""
    capped = False
    if cm is not None and cm >= NEW_SNOW_MIN_CM:
        capped = cm >= WEEK_FULL_CM
        pct = max(min(cm / WEEK_FULL_CM, 1.0) * 100, MIN_BAR_PCT)
        height = f"{round(pct, 1):g}%"
    rain = (
        cm is not None
        and cm < NEW_SNOW_MIN_CM
        and precipitation is not None
        and precipitation >= RAIN_MIN_MM
    )
    return WeekDay(
        date=day,
        cm=cm,
        kind="fallen" if day < today else "forecast",
        is_today=day == today,
        rain=rain,
        height=height,
        capped=capped,
        weekday=date_format(day, "D"),
        lead=(day - today).days if day >= today else None,
    )


def _whole_cm(cm: float) -> str:
    """Return a snowfall rounded to whole cm, as text."""
    return str(round(cm))
