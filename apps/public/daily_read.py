"""
apps/public/daily_read.py — the homepage's daily read (SNOW-1357, SNOW-1526).

"Across the Alps today": for each country with a rating today, the last 14
days of provider ratings and new snow, as a column chart, with today's
highest level and the problem named most. The card's job is to show that
Snowdesk reads the bulletins every day and keeps the history; the map shows
where the danger is (Hugo, 2026-11-17). Templated, never generated, and
never advice — every figure is a count or a name the providers' bulletins,
or the weather we store, already carry.

Two layers, so the cached part never holds a translated string:

* ``build_daily_read(day)`` reads the database and returns a frozen
  :class:`DailyRead` of keys and counts. A fixed number of queries, however
  many regions: today's ``RegionDayRating`` rows, the distinct source
  bulletins' providers and render models, the 14 days' ratings counted by day, country
  and level, the regions counted by country, the regions with new snow
  counted by day and country, and the providers' latest stored bulletin.
  ``cached_daily_read(day)`` wraps it in the default cache for
  ``CACHE_SECONDS``.
* ``present_daily_read(read)`` turns it into what the template renders, in
  the active language, with the chart's geometry as percentages.

By default the homepage shows one slim line per country: a pie for each day
(the share of regions at each level, the rest empty) and today's highest
level. A tap on a line opens that country's chart alone (Hugo, 2026-11-17:
the chart on its own was too deep for the homepage; 2026-11-27: each
country its own reveal). A "New snow in the Alps" notice sits above
it only on a day with new snow.

The rules:

* A row with ``max_rating = NO_RATING`` takes part in nothing. In the chart
  it is empty space, the same as a region with no row at all: every column
  stands for all of a country's regions, and only the rated ones are
  coloured.
* A country with no rated region today is left out; with none at all (off
  season) there is no read and the homepage renders as it always has.
* The problem named most counts REGIONS, not bulletins: one grouped
  bulletin over three regions names its problems three times. Ties go to
  the problem type's code; the stored state orders problems by type, so
  the order a bulletin listed them in is not available to break one.
* A region "recorded new snow" on a day when the stored weather at its
  centroid location shows at least ``NEW_SNOW_MIN_CM`` of snowfall. A past
  day's weather row is frozen on the day (apps/weather/models.py), so the
  count is the forecast for the day as it stood on the day.
"""

from __future__ import annotations

import datetime
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache
from django.db.models import Count, Max
from django.utils import dateformat
from django.utils.translation import gettext as _, ngettext

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.alert_wording import ALERT_TZ, problem_name
from apps.bulletins.services.day_summary import LEVEL_WORDS
from apps.ingest.public import DANGER_NUMBER, state_of
from apps.regions.models import MicroRegion
from apps.weather.models import Weather

logger = logging.getLogger(__name__)

# How long one built read is served before the next request rebuilds it. A
# morning issue reaches the homepage within this, which is soon enough for
# a daily read; ingest does not invalidate it.
CACHE_SECONDS: int = 15 * 60

# How many days the chart shows, ending today.
HISTORY_DAYS: int = 14

# Days a phone's slim line shows: 14 pies are too small to read at that
# width, 7 are not (Hugo, 2026-11-17).
PHONE_DAYS: int = 7

# The snowfall, in cm, at a region's centroid that counts as new snow.
NEW_SNOW_MIN_CM: float = 1.0

# The countries the read lists first, in this order; any other follows,
# ordered by its code.
COUNTRY_ORDER: tuple[str, ...] = ("CH", "FR", "AT", "IT")

# The rated levels, lowest first: the order a column stacks them from the
# bottom, and the order of the key.
LEVELS: tuple[str, ...] = ("low", "moderate", "considerable", "high", "very_high")

# The levels the key always names; High and Very high join it only when a
# column shows them.
KEY_LEVELS: tuple[str, ...] = ("low", "moderate", "considerable")

# The y-axis ticks, below the total, which is always the top tick.
AXIS_TICKS: tuple[int, ...] = (0, 50, 100)

NO_RATING = RegionDayRating.Rating.NO_RATING

# The providers' names as the card header gives them.
PROVIDER_NAMES: dict[str, str] = {
    Bulletin.Source.SLF: "SLF",
    Bulletin.Source.ALBINA: "ALBINA",
    Bulletin.Source.METEOFRANCE: "Météo-France",
}


@dataclass(frozen=True)
class DayColumn:
    """One day of one country's chart: rated regions by level, and new snow."""

    date: datetime.date
    levels: tuple[tuple[str, int], ...]
    new_snow: int

    @property
    def rated(self) -> int:
        """Return how many regions had a provider rating that day."""
        return sum(n for _key, n in self.levels)


@dataclass(frozen=True)
class CountryRead:
    """One country's read: counts and keys, no translated text."""

    country: str
    rated_count: int
    peak_level: str
    peak_count: int
    top_problem: str | None
    top_problem_count: int
    region_total: int
    history: tuple[DayColumn, ...]
    # The providers whose bulletins rated the country today, in
    # PROVIDER_NAMES order: the chips on the country's own panel.
    sources: tuple[str, ...] = ()

    @property
    def new_snow_today(self) -> int:
        """Return how many regions recorded new snow on the read's day."""
        return self.history[-1].new_snow if self.history else 0


@dataclass(frozen=True)
class DailyRead:
    """The whole read for one day."""

    day: datetime.date
    countries: tuple[CountryRead, ...]
    providers: tuple[tuple[str, datetime.datetime], ...] = ()


def _level(key: str) -> int:
    """
    Return a danger key as its level, 1–5, or 0 for anything else.

    Args:
        key: A ``RegionDayRating.Rating`` value.

    Returns:
        The level.

    """
    return DANGER_NUMBER.get(key, 0)


def _country_sort_key(country: str) -> tuple[int, str]:
    """
    Order countries CH, FR, AT, IT first, then the rest by code.

    Args:
        country: An ISO-3166-1 alpha-2 code.

    Returns:
        A sort key.

    """
    if country in COUNTRY_ORDER:
        return (COUNTRY_ORDER.index(country), country)
    return (len(COUNTRY_ORDER), country)


def _days(day: datetime.date) -> list[datetime.date]:
    """
    Return the chart's days, oldest first, ending on ``day``.

    Args:
        day: The read's day.

    Returns:
        ``HISTORY_DAYS`` dates.

    """
    return [
        day - datetime.timedelta(days=offset)
        for offset in range(HISTORY_DAYS - 1, -1, -1)
    ]


def _bulletin_facts(
    bulletin_ids: set[int],
) -> dict[int, tuple[str, tuple[str, ...]]]:
    """
    Return each bulletin's provider and problem types, read from its stored state.

    Args:
        bulletin_ids: The source bulletins of today's rated rows.

    Returns:
        ``{bulletin pk: (source, problem types)}``; one query.

    """
    if not bulletin_ids:
        return {}
    rows = Bulletin.objects.filter(pk__in=bulletin_ids).only(
        "id", "source", "render_model"
    )
    return {
        b.pk: (
            b.source,
            tuple(p.problem_type for p in state_of(b.render_model)[0].problems),
        )
        for b in rows
    }


def _rated_by_day(
    days: list[datetime.date],
) -> dict[tuple[str, datetime.date], dict[str, int]]:
    """
    Return the rated regions per country and day, counted by level.

    Args:
        days: The chart's days, oldest first.

    Returns:
        ``{(country, date): {level key: regions}}``; one query.

    """
    rows = (
        RegionDayRating.objects.filter(date__range=(days[0], days[-1]))
        .exclude(max_rating=NO_RATING)
        .values("date", "region__subregion__major__country", "max_rating")
        .annotate(n=Count("id"))
        .order_by()
    )
    counts: dict[tuple[str, datetime.date], dict[str, int]] = {}
    for row in rows:
        key = (row["region__subregion__major__country"], row["date"])
        counts.setdefault(key, {})[row["max_rating"]] = row["n"]
    return counts


def _region_totals() -> dict[str, int]:
    """
    Return how many regions each country has.

    Returns:
        ``{country: regions}``; one query.

    """
    rows = (
        MicroRegion.objects.values("subregion__major__country")
        .annotate(n=Count("id"))
        .order_by()
    )
    return {row["subregion__major__country"]: row["n"] for row in rows}


def _new_snow_by_day(
    days: list[datetime.date],
) -> dict[tuple[str, datetime.date], int]:
    """
    Return how many regions recorded new snow, per country and day.

    A region counts when the weather row at its centroid location shows at
    least ``NEW_SNOW_MIN_CM`` of snowfall that day. Two regions sharing one
    centroid location both count; one region counts once.

    Args:
        days: The chart's days, oldest first.

    Returns:
        ``{(country, date): regions}``; one query.

    """
    rows = (
        Weather.objects.filter(
            observed_on__range=(days[0], days[-1]),
            snowfall_sum__gte=NEW_SNOW_MIN_CM,
            location__micro_regions__isnull=False,
        )
        .values("observed_on", "location__micro_regions__subregion__major__country")
        .annotate(n=Count("location__micro_regions", distinct=True))
        .order_by()
    )
    return {
        (
            row["location__micro_regions__subregion__major__country"],
            row["observed_on"],
        ): row["n"]
        for row in rows
    }


def _providers(day: datetime.date) -> tuple[tuple[str, datetime.datetime], ...]:
    """
    Return each provider and when we last stored one of its bulletins for the day.

    Args:
        day: The read's day.

    Returns:
        ``((source, created_at), …)`` in ``PROVIDER_NAMES`` order; one query.

    """
    rows = (
        Bulletin.objects.filter(target_date=day)
        .exclude(source="")
        .values("source")
        .annotate(latest=Max("created_at"))
        .order_by()
    )
    latest = {row["source"]: row["latest"] for row in rows}
    return tuple(
        (source, latest[source]) for source in PROVIDER_NAMES if source in latest
    )


def _country_read(
    country: str,
    rows: list[RegionDayRating],
    bulletins: dict[int, tuple[str, tuple[str, ...]]],
    history: tuple[DayColumn, ...],
    region_total: int,
) -> CountryRead:
    """
    Build one country's read from its rated rows and its chart.

    Args:
        country: The country code.
        rows: The country's rated rows for the day (at least one).
        bulletins: ``{bulletin pk: (source, problem types)}``.
        history: The country's chart columns, oldest first.
        region_total: How many regions the country has.

    Returns:
        The country's read.

    """
    peak = max(rows, key=lambda r: _level(r.max_rating)).max_rating
    peak_count = sum(1 for r in rows if r.max_rating == peak)

    named: Counter[str] = Counter()
    seen: set[str] = set()
    for row in rows:
        source, problems = bulletins.get(row.source_bulletin_id or 0, ("", ()))
        named.update(set(problems))
        if source:
            seen.add(source)
    top_problem: str | None = None
    top_count = 0
    if named:
        top_problem, top_count = min(named.items(), key=lambda kv: (-kv[1], kv[0]))

    return CountryRead(
        country=country,
        rated_count=len(rows),
        peak_level=peak,
        peak_count=peak_count,
        top_problem=top_problem,
        top_problem_count=top_count,
        # A region count below today's rated rows would draw a column over
        # the top; the rows are the floor.
        region_total=max(region_total, len(rows)),
        history=history,
        sources=tuple(source for source in PROVIDER_NAMES if source in seen),
    )


def build_daily_read(day: datetime.date) -> DailyRead | None:
    """
    Build the day's read from the database.

    Args:
        day: The day the read describes (today, on the homepage).

    Returns:
        The read, or None when no region has a provider rating that day.

    """
    today = list(
        RegionDayRating.objects.filter(date=day)
        .exclude(max_rating=NO_RATING)
        .select_related("region__subregion__major")
        .only(
            "region",
            "max_rating",
            "source_bulletin",
            "region__subregion",
            "region__subregion__major",
            "region__subregion__major__country",
        )
    )
    if not today:
        return None
    bulletins = _bulletin_facts(
        {r.source_bulletin_id for r in today if r.source_bulletin_id}
    )
    days = _days(day)
    rated = _rated_by_day(days)
    snow = _new_snow_by_day(days)
    totals = _region_totals()

    by_country: dict[str, list[RegionDayRating]] = {}
    for row in today:
        by_country.setdefault(row.region.subregion.major.country, []).append(row)

    countries = []
    for code in sorted(by_country, key=_country_sort_key):
        history = tuple(
            DayColumn(
                date=d,
                levels=tuple(
                    (level, rated[(code, d)][level])
                    for level in LEVELS
                    if rated.get((code, d), {}).get(level)
                ),
                new_snow=snow.get((code, d), 0),
            )
            for d in days
        )
        countries.append(
            _country_read(
                code, by_country[code], bulletins, history, totals.get(code, 0)
            )
        )
    return DailyRead(day=day, countries=tuple(countries), providers=_providers(day))


def cached_daily_read(day: datetime.date) -> DailyRead | None:
    """
    Return the day's read, built at most once per ``CACHE_SECONDS``.

    An off-season day (no read) is cached too, so a quiet homepage costs
    no query either.

    Args:
        day: The day.

    Returns:
        The read, or None.

    """
    key = f"daily-read:v3:{day.isoformat()}"
    hit = cache.get(key)
    if hit is not None:
        return hit or None
    read = build_daily_read(day)
    # False marks "built, nothing to say", so a miss and an empty day differ.
    cache.set(key, read or False, CACHE_SECONDS)
    return read


def _country_label(country: str) -> str:
    """
    Return a country's name in the active language.

    Args:
        country: An ISO-3166-1 alpha-2 code.

    Returns:
        The name, or the code for a country the read does not name.

    """
    labels = {
        "CH": _("Switzerland"),
        "FR": _("France"),
        "AT": _("Austria"),
        "IT": _("Italy"),
        "DE": _("Germany"),
        "SI": _("Slovenia"),
    }
    return labels.get(country, country)


def level_word(key: str) -> str:
    """
    Return a danger key as a capitalised word ("Considerable").

    Args:
        key: A ``RegionDayRating.Rating`` value.

    Returns:
        The word, or "No rating".

    """
    word = LEVEL_WORDS.get(_level(key))
    if word is None:
        return _("No rating")
    text = str(word)
    return text[:1].upper() + text[1:]


def _pct(part: int, whole: int) -> float:
    """
    Return ``part`` as a percentage of ``whole``, to one decimal place.

    Args:
        part: The count.
        whole: The total; zero gives zero.

    Returns:
        The percentage.

    """
    if whole <= 0:
        return 0.0
    return round(100.0 * part / whole, 1)


def new_snow_chip(regions: int) -> str:
    """
    Return the new-snow chip's text for today.

    Args:
        regions: How many regions recorded new snow today.

    Returns:
        The text, in the active language.

    """
    if not regions:
        return _("No new snow today")
    return ngettext(
        "New snow in %(n)d region", "New snow in %(n)d regions", regions
    ) % {"n": regions}


def new_snow_notice(regions: int) -> str | None:
    """
    Return the notice above the line on a day with new snow, else None.

    Args:
        regions: How many regions, across every country, recorded new snow
            today.

    Returns:
        The text, in the active language, or None with no new snow.

    """
    if not regions:
        return None
    return ngettext(
        "New snow in the Alps · %(n)d region",
        "New snow in the Alps · %(n)d regions",
        regions,
    ) % {"n": regions}


def _pie(levels: tuple[tuple[str, int], ...], total: int) -> str:
    """
    Return a day's pie as a CSS ``conic-gradient``, clockwise from the top.

    Each level is a slice the size of its share of the country's regions,
    lowest level first, in its ``--color-eaws-*`` token; the rest is the
    empty (unrated) part. No hex: every colour is a token.

    Args:
        levels: The day's ``(level, regions)`` pairs, lowest first.
        total: The country's region count.

    Returns:
        The ``background`` value, or "" for a day with no rated region.

    """
    if not levels or not total:
        return ""
    stops = []
    start = 0.0
    for key, n in levels:
        end = start + n / total * 360
        token = key.replace("_", "-")
        stops.append(f"var(--color-eaws-{token}) {start:.1f}deg {end:.1f}deg")
        start = end
    stops.append(f"var(--color-border-strong) {start:.1f}deg 360deg")
    return f"conic-gradient({', '.join(stops)})"


def problem_chip(read: CountryRead) -> str | None:
    """
    Return the problem chip's text ("Persistent weak layers · 99 of 109").

    Args:
        read: One country's read.

    Returns:
        The text, in the active language, or None with no problem named.

    """
    if not read.top_problem:
        return None
    return _("%(problem)s · %(count)d of %(total)d") % {
        "problem": problem_name(read.top_problem, capital=True),
        "count": read.top_problem_count,
        # The chart's top is every region, so the chip counts out of the same
        # total (Hugo, 18 Nov 2026), not out of the regions rated today.
        "total": read.region_total,
    }


def _chart_label(read: CountryRead, label: str) -> str:
    """
    Return the chart's accessible name: the range and today's counts.

    Args:
        read: One country's read.
        label: The country's name.

    Returns:
        One sentence, in the active language.

    """
    today = read.history[-1]
    parts = ", ".join(
        _("%(n)d %(level)s") % {"n": n, "level": level_word(key)}
        for key, n in reversed(today.levels)
    )
    return _(
        "Avalanche danger in %(country)s over the last %(days)d days. "
        "Today: %(parts)s, of %(total)d regions; new snow in %(snow)d."
    ) % {
        "country": label,
        "days": HISTORY_DAYS,
        "parts": parts,
        "total": read.region_total,
        "snow": today.new_snow,
    }


def _date_label(day: datetime.date, with_month: bool) -> str:
    """
    Return a column's date label: ``dd``, or ``dd/mm`` where a month starts.

    Args:
        day: The column's date.
        with_month: Whether this column carries the month.

    Returns:
        "04/11" or "05".

    """
    return f"{day.day:02d}/{day.month:02d}" if with_month else f"{day.day:02d}"


def _present_columns(read: CountryRead) -> list[dict[str, Any]]:
    """
    Return the chart's columns with their geometry, oldest first.

    Args:
        read: One country's read.

    Returns:
        ``[{date, day_label, phone_day_label, is_today, recent, pie,
        segments, snow, snow_pct}]``. ``recent`` marks the last seven days,
        the ones a phone shows in both the slim line and the chart, and
        ``phone_day_label`` is the label a phone puts on each, with the month
        on the first of them; ``pie`` is the day's ``conic-gradient``.
        ``segments`` run lowest level first, each ``{level, count, pct}`` of
        the column's height; the rest of the column is empty.

    """
    columns = []
    phone_start = len(read.history) - PHONE_DAYS
    for index, column in enumerate(read.history):
        first = index == 0 or column.date.day == 1
        # A phone shows only the last PHONE_DAYS columns, so its month label
        # goes on the first of those rather than on the chart's first day.
        phone_first = index == phone_start or (
            index > phone_start and column.date.day == 1
        )
        columns.append(
            {
                "date": column.date,
                # dd/mm on the chart's first day and on a 1st, dd elsewhere, so
                # the date axis stays one line (Hugo, 18 Nov 2026).
                "day_label": _date_label(column.date, first),
                "phone_day_label": _date_label(column.date, phone_first),
                "is_today": index == len(read.history) - 1,
                "recent": index >= len(read.history) - PHONE_DAYS,
                "pie": _pie(column.levels, read.region_total),
                "segments": [
                    {
                        "level": key,
                        "count": n,
                        "pct": _pct(n, read.region_total),
                    }
                    for key, n in column.levels
                ],
                "snow": column.new_snow,
                "snow_pct": _pct(column.new_snow, read.region_total),
            }
        )
    return columns


def _present_key(read: CountryRead) -> list[dict[str, str]]:
    """
    Return the chart's key: Low to Considerable, and any higher level shown.

    Args:
        read: One country's read.

    Returns:
        ``[{level, word}]``, lowest first.

    """
    shown = {key for column in read.history for key, _n in column.levels}
    return [
        {"level": key, "word": level_word(key)}
        for key in LEVELS
        if key in KEY_LEVELS or key in shown
    ]


def _present_ticks(total: int) -> list[dict[str, Any]]:
    """
    Return the y-axis ticks, top first: the total, then 100, 50 and 0.

    Args:
        total: The country's regions.

    Returns:
        ``[{value, pct}]``; a tick at or above the total is left out.

    """
    ticks = [{"value": total, "pct": 100.0}]
    ticks += [
        {"value": v, "pct": _pct(v, total)}
        for v in sorted(AXIS_TICKS, reverse=True)
        if v < total
    ]
    return ticks


def _provider_label(source: str, stored: datetime.datetime, day: datetime.date) -> str:
    """
    Return a provider's header chip ("SLF · updated 06:12 today").

    Args:
        source: A ``Bulletin.Source`` value.
        stored: When we last stored one of its bulletins for the day.
        day: The read's day.

    Returns:
        The text, in the active language.

    """
    # The Alps' own clock, as the bulletin pages give issue times, not the
    # server's UTC. A bulletin for the day stored the evening before says so.
    local = stored.astimezone(ALERT_TZ)
    name = PROVIDER_NAMES.get(source, source)
    if local.date() == day:
        return _("%(provider)s · updated %(time)s today") % {
            "provider": name,
            "time": local.strftime("%H:%M"),
        }
    return _("%(provider)s · updated %(time)s, %(date)s") % {
        "provider": name,
        "time": local.strftime("%H:%M"),
        "date": dateformat.format(local, "j M"),
    }


def present_daily_read(read: DailyRead | None) -> dict[str, Any] | None:
    """
    Return the read as the homepage partial renders it.

    Args:
        read: The day's read, or None.

    Returns:
        ``{"day", "snow_notice": str | None,
        "countries": [{country, label, providers,
        peak_level, peak_word, total, ticks, columns, key, snow_chip,
        problem_type, problem_chip, chart_label}]}``, or None when there is
        no read. Each country carries only its own providers' chips, since
        each country opens on its own (Hugo, 27 Nov 2026).

    """
    if read is None:
        return None
    stored = dict(read.providers)
    countries = []
    for c in read.countries:
        label = _country_label(c.country)
        countries.append(
            {
                "country": c.country,
                "label": label,
                "providers": [
                    _provider_label(source, stored[source], read.day)
                    for source in c.sources
                    if source in stored
                ],
                "peak_level": c.peak_level,
                "peak_word": level_word(c.peak_level),
                "total": c.region_total,
                "ticks": _present_ticks(c.region_total),
                "columns": _present_columns(c),
                "key": _present_key(c),
                "snow_chip": new_snow_chip(c.new_snow_today),
                "problem_type": c.top_problem,
                "problem_chip": problem_chip(c),
                "chart_label": _chart_label(c, label),
            }
        )
    return {
        "day": read.day,
        "snow_notice": new_snow_notice(sum(c.new_snow_today for c in read.countries)),
        "countries": countries,
    }
