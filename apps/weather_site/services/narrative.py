"""
apps/weather_site/services/narrative.py — a band's weather, told by fixed rules.

Tells a run's days in words: each day's heading, by fixed rules from the
run's band summaries. Every figure comes straight from the summaries; the
rules only choose which figures to say and how. The band cards this module
once wrote a lead and day lines for (SNOW-1690, SNOW-1664's warm-up) are
retired for the snowfall table (``services/snowfall.py``; Hugo, 18 Dec
2026), and their rules with them.

**Amount** — ``no data`` for a day with no records; ``rain`` when more
than half the points rain; ``dry`` when the top tenth is under 2 cm;
otherwise the middle-to-top-tenth range, ``10–25 cm``, or ``up to 4 cm``
when the middle point has none. A snowy heading names it.

The page heading (``day_title``) follows the map's day and names its
**day kind** (``day_kind``, SNOW-1692), worked out from the 700 hPa wind,
where the snow falls and the freezing level: north-west flow (Nordstau),
west flow (Westlage), south flow (Südstau), mild high pressure, dry, rain
or mixed. The headline is plain words ("Snow on the north side of the
Alps: 10–25 cm in the Northern Alps"), the meteorological name under it;
a Südstau with a dry, gusty north side adds "Föhn likely to the north". A
storm day keeps its kind as the headline and shows its storms, with their
countries and days, under a "Snow alert" badge (the word the reader
sees for a storm, Hugo, 18 Dec 2026). A storm lists every country it
covers (SNOW-1694), named by ``storm_countries`` ("Austria and
Switzerland") on the badge and in the next-storm note alike. In a run with
storms, the line under any other day names the next one, and says storms
are looked for only one to four days ahead.

A past day (SNOW-1698, ``Story.past``) is told by its own last forecast:
its heading names its kind as any day's does, but it has no badge, no
storms and no note, since the run's storms are looked for ahead of it.

SNOW-1656 will have Claude write this text from the same summaries; these
rules stay as its fallback and its number check.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from apps.weather.models import StormCandidate
from apps.weather.services import climate_bands
from apps.weather.services.storm_detection import (
    FIRST_LEAD,
    LAST_LEAD,
    label_pattern,
)
from apps.weather_site.services.story import (
    COUNTRY_NAMES,
    BandStory,
    DaySummary,
    Story,
)

# Gusts at or above this, in km/h, on a dry north side make a Südstau's
# Föhn likely.
GUSTY_KMH = 60.0

# A day is snowy when its top tenth reaches this, in cm.
SNOWY_CM = 2.0

# More than this share of points raining makes the day "rain".
RAIN_SHARE = 0.5

# A dry day is mild high pressure when every band's median highest
# freezing level reaches this, in metres.
WARM_LEVEL_M = 2500

Pattern = StormCandidate.Pattern

NO_DATA = "no data"
RAIN = "rain"
DRY = "dry"


def round_cm(cm: float) -> int:
    """Return ``cm`` rounded for reading: to 1 cm under 10, else to 5 cm."""
    if cm < 10:
        return round(cm)
    return int(5 * round(cm / 5))


def cm_range(low: float | None, high: float | None) -> str:
    """Return ``"10–25 cm"`` for a middle and top tenth.

    One figure when they round the same, and ``"up to 4 cm"`` when the
    middle rounds to nothing.
    """
    lo = round_cm(low or 0.0)
    hi = round_cm(high or 0.0)
    if lo == 0:
        return f"up to {hi} cm"
    if lo >= hi:
        return f"{hi} cm"
    return f"{lo}–{hi} cm"


def short_day(day: dt.date) -> str:
    """Return ``"Fri 11"`` for a date."""
    return f"{day:%a} {day.day}"


def amount(summary: DaySummary) -> str:
    """Return a day's amount label: no data, rain, dry or a cm range.

    A day whose snowfall is missing at every point is ``no data``, never
    dry: unknown is not zero.
    """
    if summary.points == 0:
        return NO_DATA
    if summary.rain_share > RAIN_SHARE:
        return RAIN
    if summary.snow_top is None:
        return NO_DATA
    if summary.snow_top < SNOWY_CM:
        return DRY
    return cm_range(summary.snow_mid, summary.snow_top)


def is_snowy(summary: DaySummary) -> bool:
    """Return whether a day's label is a snowfall range."""
    return amount(summary) not in (NO_DATA, RAIN, DRY)


def storm_label(candidate: StormCandidate) -> str:
    """Return a storm's name for a heading: its pattern, or "Snow alert" for other."""
    if candidate.pattern == Pattern.OTHER:
        return STORM_BADGE
    return str(Pattern(candidate.pattern).label)


def storm_dates(candidate: StormCandidate) -> str:
    """Return a storm's days, as ``"Fri 11 – Sat 12 Dec"`` or ``"Fri 11 Dec"``."""
    first, last = candidate.first_day, candidate.last_day
    if first == last:
        return f"{short_day(first)} {first:%b}"
    return f"{short_day(first)} – {short_day(last)} {last:%b}"


def storm_countries(candidate: StormCandidate) -> str:
    """Return a storm's countries by name, ``"Austria and Switzerland"`` (SNOW-1694).

    In the order the storm lists them; a code with no name is shown as it
    is, and a storm that covers no country is in ``"the Alps"``.
    """
    codes = [str(code) for code in candidate.countries or []]
    names = [COUNTRY_NAMES.get(code, code) for code in codes]
    if not names:
        return "the Alps"
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


@dataclass(frozen=True)
class StormPlace:
    """One storm under a day's heading: its countries (joined) and its days."""

    country: str
    dates: str


class Kind(StrEnum):
    """The kind of weather a day has, across the Alps (SNOW-1692)."""

    NORDSTAU = "nordstau"
    WESTLAGE = "westlage"
    SUEDSTAU = "suedstau"
    HIGH_PRESSURE = "high_pressure"
    DRY = "dry"
    RAIN = "rain"
    MIXED = "mixed"


# The name under a kind's headline; a kind missing here has none.
KIND_NAMES: dict[Kind, str] = {
    Kind.NORDSTAU: "Nordstau",
    Kind.WESTLAGE: "Westlage",
    Kind.SUEDSTAU: "Südstau",
    Kind.HIGH_PRESSURE: "High pressure",
}

# The flow sector each snowy kind needs, from ``label_pattern``.
FLOW_KINDS: dict[str, Kind] = {
    Pattern.NORDSTAU: Kind.NORDSTAU,
    Pattern.WESTLAGE: Kind.WESTLAGE,
    Pattern.SUEDSTAU: Kind.SUEDSTAU,
}

# The band a flow's snow must be heaviest in for the day to be that flow;
# a flow missing here (Westlage) needs no particular band.
FLOW_BANDS: dict[Kind, str] = {
    Kind.NORDSTAU: climate_bands.NORTH,
    Kind.SUEDSTAU: climate_bands.SOUTH,
}

# The label on a storm day's badge (SNOW-1692). The reader sees "Snow
# alert", not "storm" (Hugo, 18 Dec 2026); the code keeps its storm names.
STORM_BADGE = "Snow alert"

# Added under a Südstau whose north side is dry and gusty.
FOEHN_NOTE = "Föhn likely to the north"


@dataclass(frozen=True)
class DayKind:
    """One day's kind of weather, in plain words and by its name (SNOW-1692).

    ``kind`` is None for a day with no readings, whose ``headline`` is its
    date. ``name`` is the meteorological name shown under the headline, or
    None. ``foehn`` is set on a Südstau with a dry, gusty north side.
    """

    kind: Kind | None
    headline: str
    name: str | None = None
    foehn: bool = False


def _snowiest(
    snowy: list[tuple[BandStory, DaySummary]],
) -> tuple[BandStory, DaySummary]:
    """Return the snowiest of the snowy bands, with its summary.

    Ranked by the middle, then the top tenth, so a band
    with no middle snowfall still ranks by its top. Ties go to the first
    band, in ``BANDS`` order (``max`` keeps the first of equals).
    """
    return max(snowy, key=lambda pair: (pair[1].snow_mid or 0, pair[1].snow_top or 0))


def _summary_on(band: BandStory, day: dt.date) -> DaySummary | None:
    """Return a band's summary for ``day``, or None when the run lacks it."""
    return next((summary for summary in band.days if summary.day == day), None)


def _is_foehn(story: Story, day: dt.date) -> bool:
    """Return whether the north side is dry, with gusts of ``GUSTY_KMH`` or more.

    Dry means exactly ``DRY``: rain or missing data never counts, nor does
    a missing gust.
    """
    north = next((b for b in story.bands if b.band == climate_bands.NORTH), None)
    summary = _summary_on(north, day) if north is not None else None
    if summary is None or amount(summary) != DRY:
        return False
    return summary.gust_kmh is not None and summary.gust_kmh >= GUSTY_KMH


def _flow(story: Story, day: dt.date) -> Kind | None:
    """Return the flow the day's 700 hPa wind is in, or None with no wind."""
    wind = story.wind.get(day)
    if wind is None:
        return None
    return FLOW_KINDS.get(label_pattern(wind.direction_deg))


def _snow_headline(kind: Kind, band: BandStory, label: str) -> str:
    """Return a snowy day's headline: where the snow falls, and how much."""
    if kind == Kind.NORDSTAU:
        return f"Snow on the north side of the Alps: {label} in the {band.name}"
    if kind == Kind.WESTLAGE:
        return f"Snow from the west: {label} in the {band.name}"
    if kind == Kind.SUEDSTAU:
        return f"Snow on the south side of the Alps: {label} in the {band.name}"
    return f"Snow in the {band.name}: {label}"


def _dry_kind(story: Story, read: list[tuple[BandStory, DaySummary]]) -> DayKind:
    """Return a day with no snow: rain, mild high pressure, else dry.

    Args:
        story: The run.
        read: Each band with a reading that day, and its summary.

    Returns:
        The day's kind. Rain names the rainy bands; the others name every
        band with a reading, or "across the Alps" when every band has one.

    """
    rainy = [band.name for band, summary in read if amount(summary) == RAIN]
    if rainy:
        return DayKind(Kind.RAIN, f"Rain in the {_band_list(rainy)}")
    where = (
        "across the Alps"
        if len(read) == len(story.bands)
        else f"in the {_band_list([band.name for band, _ in read])}"
    )
    levels = [summary.freezing_max_m for _, summary in read]
    if all(level is not None and level >= WARM_LEVEL_M for level in levels):
        return DayKind(
            Kind.HIGH_PRESSURE,
            f"Dry and mild {where}",
            KIND_NAMES[Kind.HIGH_PRESSURE],
        )
    return DayKind(Kind.DRY, f"Dry {where}")


def day_kind(story: Story, day: dt.date) -> DayKind:
    """Return the kind of weather ``day`` has, by fixed rules (SNOW-1692).

    The rules, in order:

    1. No band has a reading: the heading is the date, with no kind.
    2. No snowy band and any band rains: rain, naming the rainy bands.
    3. No snowy band and every band with a reading has its median highest
       freezing level at ``WARM_LEVEL_M`` or above: mild high pressure.
    4. No snowy band otherwise: dry, across the Alps or in the bands with
       a reading.
    5. Snowy, the 700 hPa wind in the Nordstau sector, the Northern Alps
       snowiest: Nordstau.
    6. Snowy, the wind in the Westlage sector: Westlage.
    7. Snowy, the wind in the Südstau sector, the Southern Alps snowiest:
       Südstau, with Föhn likely when the north side is dry and gusty.
    8. Otherwise mixed; a snowy day with no wind reading is mixed.

    The sectors are ``storm_detection.label_pattern``'s, so the page and
    the storm detector share one set of bounds. A snowy headline names the
    snowiest band and its amount, the range its card shows.

    Args:
        story: The run.
        day: One of the run's days.

    Returns:
        The day's kind.

    """
    read = [
        (band, summary)
        for band in story.bands
        if (summary := _summary_on(band, day)) is not None
        and amount(summary) != NO_DATA
    ]
    if not read:
        return DayKind(None, f"{short_day(day)} {day:%b}")
    snowy = [(band, summary) for band, summary in read if is_snowy(summary)]
    if not snowy:
        return _dry_kind(story, read)
    band, summary = _snowiest(snowy)
    kind = _flow(story, day) or Kind.MIXED
    needed = FLOW_BANDS.get(kind)
    if needed is not None and band.band != needed:
        kind = Kind.MIXED
    return DayKind(
        kind,
        _snow_headline(kind, band, amount(summary)),
        KIND_NAMES.get(kind),
        foehn=kind == Kind.SUEDSTAU and _is_foehn(story, day),
    )


@dataclass(frozen=True)
class DayTitle:
    """The heading for one day of the run, and the lines under it.

    ``heading`` is the day's kind in plain words; ``name`` its
    meteorological name, or ``""``; ``foehn`` the Föhn note, or ``""``.
    ``badge`` is ``STORM_BADGE`` on a day with storms, else ``""``;
    ``storms`` lists those storms, one each, its countries joined
    (SNOW-1694); ``note`` is the line
    under a day with none.
    """

    heading: str
    storms: list[StormPlace]
    note: str
    name: str = ""
    foehn: str = ""
    badge: str = ""


def _band_list(names: list[str]) -> str:
    """Return ``"Northern and Inner Alps"`` for band names, in their order."""
    short = [name.removesuffix(" Alps") for name in names]
    if len(short) == 1:
        return names[0]
    return f"{', '.join(short[:-1])} and {short[-1]} Alps"


def _is_past(story: Story, day: dt.date) -> bool:
    """Return whether ``day`` is before the run, a past day (SNOW-1698)."""
    return story.run is not None and day < story.run


def _storm_note(story: Story, day: dt.date) -> str:
    """Return the line under a day with no storm, in a run with storms.

    It names the next storm, and on a day beyond the storm detector's reach
    (leads ``FIRST_LEAD`` to ``LAST_LEAD``) says storms are not looked for
    then; a run with none, or a past day (SNOW-1698), says nothing of
    storms.
    """
    if not story.storms or _is_past(story, day):
        return ""
    later = [storm for storm in story.storms if storm.first_day > day]
    after = ""
    if later:
        storm = later[0]
        after = (
            f" Next: {storm_label(storm)} in {storm_countries(storm)}, "
            f"{storm_dates(storm)}."
        )
    ahead = (day - story.run).days if story.run else -1
    if FIRST_LEAD <= ahead <= LAST_LEAD:
        return f"No snow alert this day.{after}"
    return f"Snow alerts are looked for one to four days ahead.{after}"


def day_title(story: Story, day: dt.date) -> DayTitle:
    """Return the heading the page shows while ``day`` is the map's day.

    The heading follows the day (Hugo, 18 Dec 2026) and is its kind of
    weather (SNOW-1692, ``day_kind``), with its meteorological name under
    it, on a storm day too. A storm day lists its storms, each with its
    country and days, under a ``STORM_BADGE`` badge. On any other day in a
    run with storms the line under it names the next one (``_storm_note``).
    A past day (SNOW-1698) has no badge, no storms and no note.

    Args:
        story: The run.
        day: One of the days the page shows, past or the run's.

    Returns:
        The day's title.

    """
    kind = day_kind(story, day)
    storms = [] if _is_past(story, day) else story.storms_on(day)
    return DayTitle(
        heading=kind.headline,
        name=kind.name or "",
        foehn=FOEHN_NOTE if kind.foehn else "",
        badge=STORM_BADGE if storms else "",
        storms=[
            StormPlace(country=storm_countries(storm), dates=storm_dates(storm))
            for storm in storms
        ],
        note="" if storms else _storm_note(story, day),
    )
