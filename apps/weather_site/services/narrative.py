"""
apps/weather_site/services/narrative.py — a band's weather, told by fixed rules.

Turns one climate band's ``BandStory`` into the words on its card: a lead
paragraph and one short line per day. Every figure comes straight from the
run's summaries; the rules only choose which figures to say and how. The
page is about the weather and the snow, calm spells included; a storm is
named on the days it falls, not used as the card's frame (SNOW-1690).

Day lines:

* **Amount** — ``no data`` for a day with no records; ``rain`` when more
  than half the points rain; ``dry`` when the top tenth is under 2 cm;
  otherwise the middle-to-top-tenth range, ``10–25 cm``, or ``up to 4 cm``
  when the middle point has none.
* **Sentences**, in order, each only when it applies: the storm the day
  falls in, by its pattern ("Südstau."), named once however many of the
  band's storms share it; rain at 2,000 m; snow starting or the heaviest
  day; clearing; the share of points forecast ``STORM_POINT_SNOW_CM`` or
  more ("40% of points ≥10 cm."); the freezing level (on the first day,
  and "Colder" / "Milder" when it moves ``LEVEL_STEP_M`` or more); the
  overnight low (at ``COLD_C`` or below, or the one night lower than every
  other); gusts at ``GUSTY_KMH`` or more, or "Wind easing" when they fall
  by a third; "Mild" on the warm-up day (below). A metric with no value
  drops its sentence.

**Warm-up** (SNOW-1664) — the first day 1 to ``WARM_DAYS`` days after the
last day of the first storm that fell on the band whose median highest
freezing level reaches ``WARM_LEVEL_M`` and whose median high reaches
``WARM_C``. A day missing either figure never qualifies, nor does a day
inside any of the band's storms; a band no storm fell on has none. Its
line gains "Mild: freezing level rises to about 2,800 m, high +3 °C.", the
level to the nearest 100 m, in place of that day's freezing level sentence.

The lead tells the band's week: its snowiest day and amount, the week's
total (middle to top tenth) when it snows on more than one day, the
longest dry spell, how the freezing level moves, and when it turns mild
after a storm.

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

SNOW-1656 will have Claude write this text from the same summaries; these
rules stay as its fallback and its number check.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from django.conf import settings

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

# The freezing level change, in metres, that makes a day "Colder"/"Milder".
LEVEL_STEP_M = 200

# An overnight low at or below this, in °C, is always mentioned.
COLD_C = -10.0

# Gusts at or above this, in km/h, are mentioned.
GUSTY_KMH = 60.0

# A day is snowy when its top tenth reaches this, in cm.
SNOWY_CM = 2.0

# More than this share of points raining makes the day "rain".
RAIN_SHARE = 0.5

# A dry spell worth saying in the lead lasts at least this many days.
DRY_SPELL_DAYS = 2

# A warm-up after a storm (SNOW-1664): within this many days of its last
# day, a median highest freezing level at or above WARM_LEVEL_M metres and
# a median high at or above WARM_C °C.
WARM_DAYS = 3
WARM_LEVEL_M = 2500
WARM_C = 0

Pattern = StormCandidate.Pattern

NO_DATA = "no data"
RAIN = "rain"
DRY = "dry"


@dataclass(frozen=True)
class DayLine:
    """One day's line on a card."""

    day: dt.date
    amount: str
    snowy: bool
    text: str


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


def metres(level: float) -> str:
    """Return a freezing level rounded to 50 m, as ``"1,950 m"``."""
    return f"{int(50 * round(level / 50)):,} m"


def celsius(temperature: float) -> str:
    """Return a temperature as ``"−12 °C"``, with a true minus sign."""
    value = round(temperature)
    sign = "−" if value < 0 else ""
    return f"{sign}{abs(value)} °C"


def hundreds(level: float) -> str:
    """Return a freezing level rounded to 100 m, as ``"2,800 m"``."""
    return f"{int(100 * round(level / 100)):,} m"


def signed_celsius(temperature: float) -> str:
    """Return a temperature as ``"+3 °C"`` or ``"−2 °C"``, ``"0 °C"`` unsigned."""
    value = round(temperature)
    if value > 0:
        return f"+{value} °C"
    return celsius(value)


def weekday(day: dt.date) -> str:
    """Return ``"Friday"`` for a date."""
    return day.strftime("%A")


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


def heaviest(days: list[DaySummary]) -> DaySummary | None:
    """Return the snowy day with the highest middle snowfall, or None."""
    snowy = [d for d in days if is_snowy(d) and (d.snow_mid or 0) > 0]
    if not snowy:
        return None
    return max(snowy, key=lambda d: (d.snow_mid or 0, d.snow_top or 0))


def _change(
    today: DaySummary, before: DaySummary | None, peak: DaySummary | None
) -> str | None:
    """Return how the day's weather turns: rain, heaviest, snow starts, clearing."""
    label = amount(today)
    if label == RAIN:
        return "Rain at 2,000 m; snow only higher."
    if today is peak:
        return "Heaviest day."
    if is_snowy(today) and (before is None or not is_snowy(before)):
        return "Snow starts."
    if label == DRY and before is not None and is_snowy(before):
        return "Clearing."
    return None


def _level(today: DaySummary, before: DaySummary | None) -> str | None:
    """Return the freezing level: on the first day, and when it moves 200 m."""
    level = today.freezing_m
    if level is None:
        return None
    previous = before.freezing_m if before else None
    if previous is None:
        return f"Freezing level {metres(level)}."
    if level - previous <= -LEVEL_STEP_M:
        return f"Colder: freezing level {metres(level)}."
    if level - previous >= LEVEL_STEP_M:
        return f"Milder: freezing level {metres(level)}."
    return None


def _low(today: DaySummary, coldest: float | None) -> str | None:
    """Return the overnight low when it is cold, or the week's lowest."""
    low = today.temperature_c
    if low is None or not (low <= COLD_C or low == coldest):
        return None
    return f"{celsius(low)} overnight."


def _in_storm(day: dt.date, candidates: list[StormCandidate]) -> bool:
    """Return whether ``day`` falls inside any of the storms."""
    return any(storm_covers(c, day) for c in candidates)


def warm_up(story: BandStory) -> DaySummary | None:
    """Return the day the band turns mild after its first storm, or None.

    The first day 1 to ``WARM_DAYS`` days after the storm's last day,
    outside every storm that fell on the band, whose median highest
    freezing level is at least ``WARM_LEVEL_M`` and median high at least
    ``WARM_C``. A missing figure never qualifies.

    Args:
        story: The band's story.

    Returns:
        The day's summary, or None with no storm or no such day.

    """
    storm = story.storm
    if storm is None:
        return None
    for summary in story.days:
        after = (summary.day - storm.last_day).days
        if not 1 <= after <= WARM_DAYS or _in_storm(summary.day, story.storms):
            continue
        level, high = summary.freezing_max_m, summary.temperature_max_c
        if level is None or high is None:
            continue
        if level >= WARM_LEVEL_M and high >= WARM_C:
            return summary
    return None


def _mild(today: DaySummary, mild: DaySummary | None) -> str | None:
    """Return the warm-up sentence on the warm-up day."""
    if mild is None or today is not mild:
        return None
    level, high = today.freezing_max_m, today.temperature_max_c
    if level is None or high is None:  # warm_up never picks one; narrows the type
        return None
    return (
        f"Mild: freezing level rises to about {hundreds(level)}, "
        f"high {signed_celsius(high)}."
    )


def _wind(today: DaySummary, before: DaySummary | None) -> str | None:
    """Return the gusts when strong, or that the wind is easing."""
    gust = today.gust_kmh
    if gust is None:
        return None
    if gust >= GUSTY_KMH:
        return f"Gusts {round(gust)} km/h."
    previous = before.gust_kmh if before else None
    if previous is not None and previous >= GUSTY_KMH and gust <= previous * 2 / 3:
        return "Wind easing."
    return None


def _storm_names(day: dt.date, storms: list[StormCandidate]) -> str | None:
    """Return the storms ``day`` falls in, each pattern named once (SNOW-1690).

    Two of the band's storms on one day (two countries' storms on the same
    side of the ridge) read as one when they share a pattern, so a band
    never names the same storm twice.
    """
    labels = [storm_label(storm) for storm in storms if storm_covers(storm, day)]
    if not labels:
        return None
    return " and ".join(dict.fromkeys(labels)) + "."


def _snowing_share(today: DaySummary) -> str | None:
    """Return the share of points forecast the storm threshold, when any are."""
    share = today.snowing_share
    if share is None or share <= 0:
        return None
    percent = max(1, round(share * 100))
    return f"{percent}% of points ≥{settings.STORM_POINT_SNOW_CM:g} cm."


def day_text(
    days: list[DaySummary],
    index: int,
    peak: DaySummary | None,
    coldest: float | None,
    mild: DaySummary | None = None,
    storms: list[StormCandidate] | None = None,
) -> str:
    """Return one day's sentences.

    Args:
        days: The band's days, oldest first.
        index: Which day.
        peak: The heaviest day, or None.
        coldest: The lowest overnight low across the days, or None.
        mild: The warm-up day after the storm (SNOW-1664), or None.
        storms: The storms that fell on the band (SNOW-1690), or None.

    Returns:
        The sentences, or "No big change." when none applies.

    """
    today = days[index]
    if today.points == 0:
        return "No forecast for this day."
    before = days[index - 1] if index else None
    warm = _mild(today, mild)
    parts = [
        _storm_names(today.day, storms or []),
        _change(today, before, peak),
        _snowing_share(today),
        # On the warm-up day its sentence replaces the lowest freezing level,
        # so the line never names two different levels.
        warm or _level(today, before),
        _low(today, coldest),
        _wind(today, before),
    ]
    return " ".join(part for part in parts if part) or "No big change."


def day_lines(story: BandStory) -> list[DayLine]:
    """Return a band's line for each of its days."""
    peak = heaviest(story.days)
    lows = [d.temperature_c for d in story.days if d.temperature_c is not None]
    # The week's lowest is worth saying only when one night stands out.
    coldest = min(lows) if lows and lows.count(min(lows)) == 1 else None
    mild = warm_up(story)
    return [
        DayLine(
            day=summary.day,
            amount=amount(summary),
            snowy=is_snowy(summary),
            text=day_text(story.days, index, peak, coldest, mild, story.storms),
        )
        for index, summary in enumerate(story.days)
    ]


def _capitalised(text: str) -> str:
    """Return ``text`` with its first letter in upper case."""
    return text[:1].upper() + text[1:]


def _dry_spell(days: list[DaySummary]) -> list[DaySummary]:
    """Return the longest run of dry days, the earliest on a tie."""
    best: list[DaySummary] = []
    current: list[DaySummary] = []
    for summary in days:
        if amount(summary) == DRY:
            current.append(summary)
            if len(current) > len(best):
                best = list(current)
        else:
            current = []
    return best


def _spell_sentence(days: list[DaySummary]) -> str | None:
    """Return the week's longest dry spell, when it lasts ``DRY_SPELL_DAYS``."""
    spell = _dry_spell(days)
    if len(spell) < DRY_SPELL_DAYS:
        return None
    first, last = spell[0].day, spell[-1].day
    if last == days[-1].day:
        return f"Dry from {weekday(first)} on."
    return f"Dry from {weekday(first)} to {weekday(last)}."


def _level_sentence(days: list[DaySummary]) -> str | None:
    """Return how the freezing level moves over the week, or None unknown."""
    levels = [d for d in days if d.freezing_m is not None]
    if not levels:
        return None
    values = [d.freezing_m or 0.0 for d in levels]
    first, last = values[0], values[-1]
    low = min(levels, key=lambda d: d.freezing_m or 0.0)
    if max(values) - min(values) < LEVEL_STEP_M:
        return f"Freezing level near {metres(first)} all week."
    if last - first <= -LEVEL_STEP_M and low is levels[-1]:
        return f"Freezing level falls from {metres(first)} to {metres(last)}."
    if last - first >= LEVEL_STEP_M and low is levels[0]:
        return f"Freezing level rises from {metres(first)} to {metres(last)}."
    return (
        f"Freezing level down to {metres(low.freezing_m or 0.0)} on {weekday(low.day)}."
    )


def lead(story: BandStory) -> str:
    """Return a band's lead paragraph: its week's weather.

    Args:
        story: The band's story.

    Returns:
        The paragraph.

    """
    days = story.days
    known = [d for d in days if amount(d) != NO_DATA]
    if not known:
        return "No forecast for these days."
    sentences: list[str | None] = []
    # Localised snow can leave every day's middle at zero while the top
    # tenth gets plenty: the snowiest by top tenth still counts.
    peak = heaviest(days) or max(
        (d for d in days if is_snowy(d)),
        key=lambda d: d.snow_top or 0.0,
        default=None,
    )
    if peak is None:
        sentences.append(
            "No snow worth the name this week."
            if len(known) == len(days)
            # Some day is unknown: claim no snow on the days forecast only.
            else "No snow worth the name on the days forecast."
        )
    else:
        sentences.append(f"Snowiest on {weekday(peak.day)}: {amount(peak)}.")
        snowy_days = sum(is_snowy(d) for d in days)
        if snowy_days > 1 and story.total_mid is not None:
            total = cm_range(story.total_mid, story.total_top)
            sentences.append(_capitalised(f"{total} over the week."))
        sentences.append(_spell_sentence(days))
    sentences.append(_level_sentence(days))
    mild = warm_up(story)
    if mild is not None and mild.freezing_max_m is not None:
        sentences.append(
            f"Turns mild on {weekday(mild.day)}: freezing level rises to about "
            f"{hundreds(mild.freezing_max_m)}."
        )
    return " ".join(sentence for sentence in sentences if sentence)


def storm_covers(candidate: StormCandidate, day: dt.date) -> bool:
    """Return whether ``day`` is one of a storm's days."""
    return candidate.first_day <= day <= candidate.last_day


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

    The same key as ``heaviest``: the middle, then the top tenth, so a band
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


def _storm_note(story: Story, day: dt.date) -> str:
    """Return the line under a day with no storm, in a run with storms.

    It names the next storm, and on a day beyond the storm detector's reach
    (leads ``FIRST_LEAD`` to ``LAST_LEAD``) says storms are not looked for
    then; a run with none says nothing of storms.
    """
    if not story.storms:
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

    Args:
        story: The run.
        day: One of the run's days.

    Returns:
        The day's title.

    """
    kind = day_kind(story, day)
    storms = story.storms_on(day)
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
