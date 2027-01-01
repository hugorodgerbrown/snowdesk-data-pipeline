"""
apps/weather/services/snow_strip.py — one place's last week of snowfall.

Every Today card ends with a snow strip (SNOW-1574): one bar per day from
seven days before today to three days after it, today marked, and two
totals — the snow in the 48 hours up to now and the snow over the last
week up to now. This module turns one place's ``Weather``
rows into that strip and knows nothing of the card. ``strip_rows`` is the one
query: ``apps.public.today_body`` makes it for every card's centroid and hands
each card its rows, and the map's place sheet (SNOW-1750) for the one point
its weather is read from.

The rules
---------
  Window       ``today - 7`` … ``today + 3``, eleven days, anchored on the
               real Alpine local date (``local_today()``, Europe/Zurich, which
               the server's UTC date can lag by a day around midnight), never
               on the day a card shows.
  7-day total  The seven completed days before today, plus today's snow up
               to now (today's hours before ``now``; the whole day's sum
               when today's row has no hourly series). Both totals end at
               now, so the week always holds the last 48 h (Hugo, 1 Jan
               2027: "+7 cm last 48 h · 3 cm last 7 days" read as a
               contradiction when the week stopped at midnight). The days
               ahead are not in it.
  48 h total   The ``hourly[].snowfall`` entries whose time falls in
               ``[now - 48 h, now)``, read from the rows of the Alpine local
               dates that window touches, so the hours of today still to come
               are left out. Yesterday's or today's row with no hourly series
               counts its whole-day ``snowfall_sum`` instead.
  Gaps         A day with no row, or whose ``snowfall_sum`` is None, is a gap:
               an empty slot, never zero snow.
  States       ``no_data`` when every past day is a gap; ``partial`` when
               some are; ``no_snow`` when all seven have a figure and they
               add up to less than ``NEW_SNOW_MIN_CM``; ``snowy`` otherwise.
  Scale        One fixed scale on every card, so two places compare at a
               glance: ``STRIP_FULL_CM`` fills a bar, and more is drawn full
               and capped. From ``NEW_SNOW_MIN_CM`` up a bar is at least
               ``MIN_BAR_PCT`` tall; below it there is no bar, only the
               baseline.

A past row is the forecast made on its day, frozen once the day passed
(SNOW-1337), so the strip calls its past days "forecast" until station
readings arrive (SNOW-1372).

Heights leave as formatted ``str`` percentages, for the reason
``hourly_chart.py``'s header gives: a float through the template would be
localised.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from django.utils.formats import date_format

from apps.weather.models import Weather

logger = logging.getLogger(__name__)

# Days before today, and after it, that the strip shows.
PAST_DAYS: int = 7
AHEAD_DAYS: int = 3

# The snowfall, in cm, that fills a bar. Any more is drawn full and capped.
STRIP_FULL_CM: float = 30.0

# The snowfall, in cm, that counts as new snow: the homepage's daily read
# uses the same figure (apps.public.daily_read.NEW_SNOW_MIN_CM; a test holds
# the two together). Below it a day draws no bar and a week reads "No new
# snow".
NEW_SNOW_MIN_CM: float = 1.0

# The shortest bar, in percent, so a day with new snow is never a sliver.
MIN_BAR_PCT: float = 8.0

# The time zone an hourly entry without an offset is read in. Open-Meteo
# writes the location's own local time, and every place we fetch is in the
# Alps, on Central European time.
LOCAL_TZ = ZoneInfo("Europe/Zurich")

DayKind = Literal["past", "today", "ahead"]
StripState = Literal["snowy", "no_snow", "partial", "no_data"]


class SnowRow(Protocol):
    """What the strip reads off a ``Weather`` row."""

    observed_on: datetime.date
    snowfall_sum: float | None
    hourly: Any


@dataclass(frozen=True)
class StripDay:
    """One day of the strip.

    Attributes:
        date: The day.
        cm: Its snowfall in cm, or None for a gap.
        kind: ``past``, ``today`` or ``ahead``.
        height: The bar's height as a CSS percentage ("50%"), or "" for no bar.
        capped: The snowfall reached ``STRIP_FULL_CM``; the bar is full.
        weekday: The day's two-letter weekday ("Mo").

    """

    date: datetime.date
    cm: float | None
    kind: DayKind
    height: str
    capped: bool
    weekday: str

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
        """Return the day's snowfall in whole cm ("5"), or "" for a gap."""
        return "" if self.cm is None else _whole_cm(self.cm)


@dataclass(frozen=True)
class SnowStrip:
    """One place's strip.

    Attributes:
        days: The eleven days, oldest first.
        total_48h: Snow in the 48 hours up to now, in cm, or None.
        total_7d: Snow over the seven days before today, over the days we
            hold, plus today's up to now, in cm; None when we hold no past day.
        past_known: How many of the seven past days hold a figure.
        state: ``snowy``, ``no_snow``, ``partial`` or ``no_data``.

    """

    days: tuple[StripDay, ...]
    total_48h: float | None
    total_7d: float | None
    past_known: int
    state: StripState

    @property
    def total_48h_label(self) -> str:
        """Return the 48 h total in whole cm ("22"), or ""."""
        return "" if self.total_48h is None else _whole_cm(self.total_48h)

    @property
    def has_recent_snow(self) -> bool:
        """Return whether the last 48 h hold new snow, whatever the week's state.

        Snow that started today after a dry or unrecorded week still shows
        its 48 h total, rather than "No new snow this week".
        """
        return self.total_48h is not None and self.total_48h >= NEW_SNOW_MIN_CM

    @property
    def total_7d_label(self) -> str:
        """Return the 7-day total in whole cm ("35"), or ""."""
        return "" if self.total_7d is None else _whole_cm(self.total_7d)

    @property
    def past_days(self) -> int:
        """Return how many past days the strip shows."""
        return PAST_DAYS

    def to_string(self) -> str:
        """Return the strip in one line, for logs and test failures."""
        return (
            f"snow strip {self.days[0].date}..{self.days[-1].date} {self.state}: "
            f"48h={self.total_48h} 7d={self.total_7d}"
        )

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def local_today(now: datetime.datetime) -> datetime.date:
    """Return the Alpine local date at ``now``, the date ``Weather`` rows use."""
    return now.astimezone(LOCAL_TZ).date()


def strip_rows(
    location_ids: Collection[int], today: datetime.date
) -> dict[int, list[SnowRow]]:
    """Read the strip's rows for some locations, in one query.

    Args:
        location_ids: The locations' primary keys.
        today: The Alpine local date the window is anchored on.

    Returns:
        Each location's rows over the window, by location id; a location with
        none is absent. No query for no locations.

    """
    out: dict[int, list[SnowRow]] = {}
    if not location_ids:
        return out
    first = today - datetime.timedelta(days=PAST_DAYS)
    for row in (
        Weather.objects.filter(location_id__in=location_ids)
        .window(first, PAST_DAYS + 1 + AHEAD_DAYS)
        .only("location_id", "observed_on", "snowfall_sum", "hourly")
    ):
        out.setdefault(row.location_id, []).append(row)
    return out


def build_snow_strip(
    rows: Iterable[SnowRow], today: datetime.date, now: datetime.datetime
) -> SnowStrip:
    """
    Build one place's snow strip from its ``Weather`` rows.

    Args:
        rows: The place's rows; any outside the window are ignored. Empty
            for a place with no centroid.
        today: The real local date the window is anchored on.
        now: The current time (aware), the end of the 48 h window.

    Returns:
        The strip.

    """
    by_day = {row.observed_on: row for row in rows}
    days = tuple(
        _day(today + datetime.timedelta(days=offset), today, by_day)
        for offset in range(-PAST_DAYS, AHEAD_DAYS + 1)
    )
    past = [day.cm for day in days if day.kind == "past"]
    known = [cm for cm in past if cm is not None]
    total_7d = sum(known) + _today_so_far(by_day, now) if known else None
    if not known:
        state: StripState = "no_data"
    elif len(known) < len(past):
        state = "partial"
    elif sum(known) < NEW_SNOW_MIN_CM:
        state = "no_snow"
    else:
        state = "snowy"
    return SnowStrip(
        days=days,
        total_48h=_total_48h(by_day, now),
        total_7d=total_7d,
        past_known=len(known),
        state=state,
    )


def _day(
    day: datetime.date, today: datetime.date, by_day: Mapping[datetime.date, SnowRow]
) -> StripDay:
    """Return one day of the strip, with its bar on the fixed scale."""
    row = by_day.get(day)
    cm = row.snowfall_sum if row is not None else None
    kind: DayKind = "past" if day < today else "today" if day == today else "ahead"
    height = ""
    capped = False
    if cm is not None and cm >= NEW_SNOW_MIN_CM:
        capped = cm >= STRIP_FULL_CM
        pct = max(min(cm / STRIP_FULL_CM, 1.0) * 100, MIN_BAR_PCT)
        height = f"{round(pct, 1):g}%"
    return StripDay(
        date=day,
        cm=cm,
        kind=kind,
        height=height,
        capped=capped,
        weekday=date_format(day, "D")[:2],
    )


def _total_48h(
    by_day: Mapping[datetime.date, SnowRow],
    now: datetime.datetime,
) -> float | None:
    """
    Return the snow in the 48 hours ending at ``now``.

    The rows read are those of the Alpine local dates the window touches,
    taken from ``now`` in ``LOCAL_TZ`` rather than from the caller's date:
    rows are dated in Alpine local time, and the server's date can lag it
    by a day around midnight. Hourly entries are summed where a row has
    them; the rows of ``now``'s local date and the day before it count
    their whole-day sum when they have none. The window's first local date
    is read only hourly: its whole day would mostly fall before the window.

    Args:
        by_day: The place's rows by day.
        now: The current time (aware).

    Returns:
        The total in cm, or None when no hour or day in the window has one.

    """
    start = now - datetime.timedelta(hours=48)
    today = local_today(now)
    first = start.astimezone(LOCAL_TZ).date()
    total = 0.0
    found = False
    for offset in range((today - first).days, -1, -1):
        row = by_day.get(today - datetime.timedelta(days=offset))
        if row is None:
            continue
        hourly = row.hourly if isinstance(row.hourly, Sequence) else None
        if hourly:
            for entry in hourly:
                cm = _hourly_snow(entry, start, now)
                if cm is not None:
                    total += cm
                    found = True
        elif offset < 2 and row.snowfall_sum is not None:
            total += row.snowfall_sum
            found = True
    return total if found else None


def _today_so_far(
    by_day: Mapping[datetime.date, SnowRow], now: datetime.datetime
) -> float:
    """
    Return the snow on ``now``'s Alpine local date up to ``now``.

    The row's hourly entries before ``now`` are summed; a row with no hourly
    series counts its whole-day ``snowfall_sum``, as the 48 h total does.

    Args:
        by_day: The place's rows by day.
        now: The current time (aware).

    Returns:
        The snow in cm; 0 when today has no row or no figure.

    """
    row = by_day.get(local_today(now))
    if row is None:
        return 0.0
    hourly = row.hourly if isinstance(row.hourly, Sequence) else None
    if not hourly:
        return row.snowfall_sum or 0.0
    midnight = datetime.datetime.combine(local_today(now), datetime.time(), LOCAL_TZ)
    return sum(
        cm for entry in hourly if (cm := _hourly_snow(entry, midnight, now)) is not None
    )


def _hourly_snow(
    entry: Any, start: datetime.datetime, end: datetime.datetime
) -> float | None:
    """Return an hourly entry's snowfall if its time is in ``[start, end)``."""
    if not isinstance(entry, Mapping):
        return None
    snowfall = entry.get("snowfall")
    if not isinstance(snowfall, int | float):
        return None
    try:
        at = datetime.datetime.fromisoformat(str(entry.get("time", "")))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=LOCAL_TZ)
    return float(snowfall) if start <= at < end else None


def _whole_cm(cm: float) -> str:
    """Return a snowfall rounded to whole cm, as text."""
    return str(round(cm))
