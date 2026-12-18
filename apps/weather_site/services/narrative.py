"""
apps/weather_site/services/narrative.py — a storm told by fixed rules (SNOW-1655).

Turns one country's ``CountryStory`` into the words on its card: a lead
paragraph and one short line per day. Every figure comes straight from the
run's summaries; the rules only choose which figures to say and how.

Day lines:

* **Amount** — ``no data`` for a day with no records; ``rain`` when more
  than half the points rain; ``dry`` when the top tenth is under 2 cm;
  otherwise the middle-to-top-tenth range, ``10–25 cm``, or ``up to 4 cm``
  when the middle point has none.
* **Sentences**, in order, each only when it applies: rain at 2,000 m;
  snow starting or the heaviest day; clearing; the freezing level (on the
  first day, and "Colder" / "Milder" when it moves ``LEVEL_STEP_M`` or
  more); the overnight low (at ``COLD_C`` or below, or the one night lower than
  every other);
  gusts at ``GUSTY_KMH`` or more, or "Wind easing" when they fall by a
  third; "Mild" on the warm-up day (below). A metric with no value drops
  its sentence.

**Warm-up** (SNOW-1664) — the first day 1 to ``WARM_DAYS`` days after the
storm's last day whose median highest freezing level reaches
``WARM_LEVEL_M`` and whose median high reaches ``WARM_C``. A day missing
either figure never qualifies, nor does a day inside any storm. Its line
gains "Mild: freezing level rises to about 2,800 m, high +3 °C.", the
level to the nearest 100 m, in place of that day's freezing level sentence.

The lead opens with the storm's pattern, says when it starts and peaks,
the total by its last night (middle to top tenth) and the most at any
point with its avalanche region, says when it turns mild after the storm
("Turns mild on Monday: freezing level rises to about 2,800 m."), and adds
one sentence per later storm in the same run. A country with no storm
says so and names its snowiest day.

The page heading (``day_title``) follows the map's day: the storms on it
with their countries and days, else "No storm" or, beyond the days the
detector reads, the date; each names the run's next storm.

SNOW-1656 will have Claude write this text from the same summaries; these
rules stay as its fallback and its number check.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from apps.weather.models import StormCandidate
from apps.weather.services.storm_detection import FIRST_LEAD, LAST_LEAD
from apps.weather_site.services.story import (
    COUNTRY_NAMES,
    CountryStory,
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

# A warm-up after a storm (SNOW-1664): within this many days of its last
# day, a median highest freezing level at or above WARM_LEVEL_M metres and
# a median high at or above WARM_C °C.
WARM_DAYS = 3
WARM_LEVEL_M = 2500
WARM_C = 0

Pattern = StormCandidate.Pattern

OPENERS: dict[str, str] = {
    Pattern.NORDSTAU: "A northwest wind is driving snow into the northern Alps.",
    Pattern.SUEDSTAU: "A south wind is driving snow into the southern Alps.",
    Pattern.WESTLAGE: "A westerly flow is bringing snow across the Alps.",
    Pattern.COLD_FRONT: "A cold front is crossing the Alps.",
    Pattern.OTHER: "Snow is falling widely.",
}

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
    return any(c.first_day <= day <= c.last_day for c in candidates)


def warm_up(story: CountryStory) -> DaySummary | None:
    """Return the day the country turns mild after its storm, or None.

    The first day 1 to ``WARM_DAYS`` days after the storm's last day,
    outside every storm, whose median highest freezing level is at least
    ``WARM_LEVEL_M`` and median high at least ``WARM_C``. A missing figure
    never qualifies.

    Args:
        story: The country's story.

    Returns:
        The day's summary, or None with no storm or no such day.

    """
    storm = story.storm
    if storm is None:
        return None
    for summary in story.days:
        after = (summary.day - storm.last_day).days
        if not 1 <= after <= WARM_DAYS or _in_storm(summary.day, story.candidates):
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


def day_text(
    days: list[DaySummary],
    index: int,
    peak: DaySummary | None,
    coldest: float | None,
    mild: DaySummary | None = None,
) -> str:
    """Return one day's sentences.

    Args:
        days: The country's days, oldest first.
        index: Which day.
        peak: The heaviest day, or None.
        coldest: The lowest overnight low across the days, or None.
        mild: The warm-up day after the storm (SNOW-1664), or None.

    Returns:
        The sentences, or "No big change." when none applies.

    """
    today = days[index]
    if today.points == 0:
        return "No forecast for this day."
    before = days[index - 1] if index else None
    warm = _mild(today, mild)
    parts = [
        _change(today, before, peak),
        # On the warm-up day its sentence replaces the lowest freezing level,
        # so the line never names two different levels.
        warm or _level(today, before),
        _low(today, coldest),
        _wind(today, before),
    ]
    return " ".join(part for part in parts if part) or "No big change."


def day_lines(story: CountryStory) -> list[DayLine]:
    """Return a country's line for each of its days."""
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
            text=day_text(story.days, index, peak, coldest, mild),
        )
        for index, summary in enumerate(story.days)
    ]


def _when(day: dt.date, run: dt.date) -> str:
    """Return "today", "tomorrow" or "on Friday" for a day of a run."""
    if day == run:
        return "today"
    if day == run + dt.timedelta(days=1):
        return "tomorrow"
    return f"on {weekday(day)}"


def lead(story: CountryStory, run: dt.date) -> str:
    """Return a country's lead paragraph.

    Args:
        story: The country's story.
        run: The run's day, which "today" means.

    Returns:
        The paragraph.

    """
    storm = story.storm
    if storm is None:
        return _quiet_lead(story)
    sentences = [OPENERS.get(storm.pattern, OPENERS[Pattern.OTHER])]
    window = [d for d in story.days if storm.first_day <= d.day <= storm.last_day]
    peak = heaviest(window)
    starts = _when(storm.first_day, run)
    if peak is None or peak.day == storm.first_day:
        sentences.append(f"It starts {starts}.")
    else:
        sentences.append(f"It starts {starts} and peaks on {weekday(peak.day)}.")
    if story.total_mid is not None and story.total_top is not None:
        total = (
            f"{cm_range(story.total_mid, story.total_top)} by "
            f"{weekday(storm.last_day)} night at 2,000 m"
        )
        snowiest = story.snowiest
        if snowiest is not None and round_cm(snowiest.total_cm) > round_cm(
            story.total_top
        ):
            where = f" around {snowiest.region}" if snowiest.region else ""
            total += f", up to {round_cm(snowiest.total_cm)} cm{where}"
        sentences.append(total[0].upper() + total[1:] + ".")
    mild = warm_up(story)
    if mild is not None and mild.freezing_max_m is not None:
        sentences.append(
            f"Turns mild on {weekday(mild.day)}: freezing level rises to about "
            f"{hundreds(mild.freezing_max_m)}."
        )
    for later in story.candidates[1:]:
        sentences.append(f"Another round on {weekday(later.first_day)}.")
    return " ".join(sentences)


def _quiet_lead(story: CountryStory) -> str:
    """Return the lead for a country with no storm in the run."""
    peak = heaviest(story.days)
    if peak is None:
        if any(d.snow_top is None for d in story.days):
            # Some day's snowfall is unknown: claim no storm, not no snow.
            return "No storm in the next four days."
        return "No storm in the next four days, and no snow worth the name."
    return (
        f"No storm in the next four days. The most snow falls on "
        f"{weekday(peak.day)}: {amount(peak)}."
    )


def storm_label(candidate: StormCandidate) -> str:
    """Return a storm's name for a heading: its pattern, or "Storm" for other."""
    if candidate.pattern == Pattern.OTHER:
        return "Storm"
    return str(Pattern(candidate.pattern).label)


def storm_dates(candidate: StormCandidate) -> str:
    """Return a storm's days, as ``"Fri 11 – Sat 12 Dec"`` or ``"Fri 11 Dec"``."""
    first, last = candidate.first_day, candidate.last_day
    if first == last:
        return f"{short_day(first)} {first:%b}"
    return f"{short_day(first)} – {short_day(last)} {last:%b}"


@dataclass(frozen=True)
class StormPlace:
    """One storm under a day's heading: its country and its days."""

    country: str
    dates: str


@dataclass(frozen=True)
class DayTitle:
    """The heading for one day of the run, and the line under it.

    ``storms`` lists the storms on the day, one per country; ``note`` is
    the line under a day with none.
    """

    heading: str
    storms: list[StormPlace]
    note: str


def day_title(story: Story, day: dt.date) -> DayTitle:
    """Return the heading the page shows while ``day`` is the map's day.

    The heading follows the day (Hugo, 18 Dec 2026: a title fixed to the
    run's first storm read "Südstau" over a north wind on a dry day). A
    storm day names the storms on it, each with its country and days. A
    day the storm detector reads (leads ``FIRST_LEAD`` to ``LAST_LEAD``)
    with no storm says so; any other day says storms are not looked for
    then. Either names the next storm in the run, if there is one.

    Args:
        story: The run.
        day: One of the run's days.

    Returns:
        The day's title.

    """
    storms = story.storms_on(day)
    if storms:
        labels = list(dict.fromkeys(storm_label(storm) for storm in storms))
        return DayTitle(
            heading=" and ".join(labels),
            storms=[
                StormPlace(
                    country=COUNTRY_NAMES.get(storm.country, storm.country),
                    dates=storm_dates(storm),
                )
                for storm in storms
            ],
            note="",
        )
    later = [storm for storm in story.candidates if storm.first_day > day]
    after = ""
    if later:
        storm = later[0]
        country = COUNTRY_NAMES.get(storm.country, storm.country)
        after = f" Next: {storm_label(storm)} in {country}, {storm_dates(storm)}."
    ahead = (day - story.run).days if story.run else -1
    if FIRST_LEAD <= ahead <= LAST_LEAD:
        return DayTitle(
            heading="No storm", storms=[], note=f"No storm this day.{after}"
        )
    return DayTitle(
        heading=f"{short_day(day)} {day:%b}",
        storms=[],
        note=f"Storms are looked for one to four days ahead.{after}",
    )
