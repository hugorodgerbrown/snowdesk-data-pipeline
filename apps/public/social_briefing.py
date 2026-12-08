"""
apps/public/social_briefing.py — The daily social briefing for one resort (SNOW-1630).

Snowdesk posts a five-slide carousel each day briefing one resort: a cover,
the snow this week (SNOW-1637), the avalanche problems, the weather by
height and the snowpack. This module
assembles everything those slides and their caption say into one frozen
``Briefing``, from what the site already holds:

- the region's bulletin for the day (``select_bulletin_for_date``) and its
  render model's traits and prose;
- the region's ``RegionDayRating`` for the level and its streak
  (``current_streak``);
- the resort's Base / Mid / Top forecast points and their ``Weather`` rows
  (``_resort_forecast_points``), and the snow week the resort page builds
  from them (``_resort_snow_week``, SNOW-1636).

New snow leads the cover when it matters most to a skier (SNOW-1637; Hugo,
8 Dec 2026: "the best day of the year is a bluebird day after snowfall"):
``SNOW_LEAD_MIN_CM`` or more in the 48 hours up to now at the lead point
leads, as a bluebird day when the Base is sunny; otherwise as much due in
the next 48 hours. Neither, and the week's total is the cover's last chip.

Every sentence is a ``gettext`` template filled from those fields; provider
prose is quoted as it was published, through ``plain_text``, and a field the
data lacks drops its sentence or shows "–" rather than inventing text. The
level is always the region's, named beside it
(docs/decisions/a-resort-has-no-avalanche-danger.md). Why it is templated:
docs/decisions/the-social-briefing-is-templated.md.

``build_briefing`` returns ``None`` when the region has no bulletin for the
day; ``build_caption`` writes the post's caption from a ``Briefing``. The
views are ``apps/public/briefing_views.py``.
"""

from __future__ import annotations

import datetime
import logging
import re
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.staticfiles import finders
from django.utils import dateformat, timezone
from django.utils.translation import gettext as _

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.alert_wording import aspect_summary, metres
from apps.bulletins.services.day_rating import current_streak
from apps.bulletins.services.selection import select_bulletin_for_date
from apps.locations.models import ResortLocation
from apps.public.bulletin_panels import (
    BULLETIN_SOURCE_LINKS,
    DANGER_PANEL_META,
    PROBLEM_LABELS,
    _resort_forecast_points,
    _resort_snow_week,
    get_render_model,
    plain_text,
    rm_elevation_bounds,
)
from apps.public.templatetags.hazard_icons import hazard_icon
from apps.public.templatetags.snowdesk_time import danger_level_digit
from apps.public.templatetags.weather_tags import compass_point
from apps.regions.models import Resort
from apps.weather.services.snow_strip import NEW_SNOW_MIN_CM
from apps.weather.services.snow_week import SnowWeek

logger = logging.getLogger(__name__)

# The briefing's clock: the Alps' own, whatever the server's zone.
BRIEFING_TZ = ZoneInfo("Europe/Zurich")

# The instant a dated briefing's snow windows are measured from (SNOW-1637):
# the morning post's time on that day, Zurich. Today's briefing uses the
# live instant instead, as the resort page does.
SNOW_REFERENCE_TIME = datetime.time(8, 15)

# The number of slides in the carousel. bin/render-social-briefing keeps its
# own copy (it imports no Django); a test holds the two equal.
SLIDE_COUNT = 5

# The new snow, in cm, at the lead point in the last or next 48 hours, from
# which snow leads the cover (Hugo approved 10 cm, 8 Dec 2026).
SNOW_LEAD_MIN_CM = 10.0

# Shown in place of a value the forecast does not carry.
MISSING = "–"

# Problem types that name no problem. The cover leaves them out: its chip
# and its bold sentence are for a problem worth naming (Hugo, 8 Dec 2026).
QUIET_PROBLEM_TYPES = frozenset(
    {"no_distinct_avalanche_problem", "favourable_situation"}
)

# The levels at which the cover's problem chip takes two of the stat row's
# columns. Below them it is one stat among the others.
WIDE_PROBLEM_RATINGS = frozenset({"considerable", "high", "very_high"})

# Sunshine share of the daylight at or above which the sky is "Sunny", and
# "Sunny spells"; below the second it is "Cloudy". Precipitation does not
# change the word.
SUNNY_SHARE = 0.75
SPELLS_SHARE = 0.4

# The sky word's weather icon, under static/icons/weather/snowdesk/.
_SKY_ICONS = {
    "sunny": "clear-day.svg",
    "spells": "partly_cloudy-day.svg",
    "cloudy": "cloudy.svg",
}

# Where the cover photographs live, by resort slug, under STATIC_ROOT.
HERO_DIR = "social/briefing"
HERO_FALLBACK = f"{HERO_DIR}/_fallback.jpg"

# The hashtags every post carries after the resort's own.
HASHTAGS = ("skitouring", "backcountryskiing", "freeride", "avalanche", "snowdesk")

# A heading inside provider prose ("<h1>Snowpack</h1>") names the section the
# slide already titles; it is not part of the quote.
_HEADING_RE = re.compile(r"<h[1-6][^>]*>.*?</h[1-6]>", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Sky:
    """The day's sky in one word, from the sunshine share of the daylight.

    Attributes:
        key: ``sunny``, ``spells`` or ``cloudy``.
        word: The word, capitalised ("Sunny", "Sunny spells", "Cloudy").
        icon: The weather icon's static path.

    """

    key: str
    word: str
    icon: str


@dataclass(frozen=True)
class SnowLead:
    """New snow that leads the cover (SNOW-1637).

    Attributes:
        kind: ``fallen`` (in the last 48 hours), ``bluebird`` (fallen, and
            the Base is sunny today) or ``due`` (in the next 48 hours).
        cm: The snow in whole cm.
        place: The lead point's name ("Mont Fort").

    """

    kind: str
    cm: int
    place: str

    @property
    def sentence(self) -> str:
        """Return the cover's bold sentence for the snow."""
        values = {"cm": self.cm, "place": self.place}
        if self.kind == "bluebird":
            return _("A bluebird day after %(cm)s cm of new snow on %(place)s.") % (
                values
            )
        if self.kind == "fallen":
            return _("%(cm)s cm of new snow on %(place)s in the last 48 hours.") % (
                values
            )
        return _("%(cm)s cm of snow due on %(place)s today and tomorrow.") % values

    @property
    def chip_value(self) -> str:
        """Return the snow chip's figure ("31 cm")."""
        return _("%(cm)s cm") % {"cm": self.cm}

    @property
    def chip_label(self) -> str:
        """Return the snow chip's label: which 48 hours the figure covers."""
        return _("Next 48 h") if self.kind == "due" else _("Last 48 h")


@dataclass(frozen=True)
class BriefingLevel:
    """The region's danger level for the day, in the danger tile's shape.

    Attributes:
        max_rating: The EAWS key (``"moderate"``), or ``"no_rating"``.
        max_subdivision: SLF's sub-rating (``"+"``, ``"-"``) or ``""``.
        label: The level's name ("Moderate"), or ``""`` with no rating.
        figure: The digit with its sub-rating ("2", "3+"), or ``""``.

    """

    max_rating: str
    max_subdivision: str
    label: str
    figure: str

    def __bool__(self) -> bool:
        """Return False for no rating, so the danger tile draws its dash."""
        return bool(self.label)


@dataclass(frozen=True)
class BriefingProblem:
    """One avalanche problem as the slides show it.

    Attributes:
        problem_type: The EAWS problem type.
        name: Its label ("Gliding snow").
        icon: The EAWS problem icon's static path, or ``""``.
        aspects: Its aspect tokens.
        aspect_text: ``aspect_summary`` capitalised ("All but N, NE, NW").
        elevation: Its ``ElevationBounds`` (falsy with no band).
        note: The provider's comment as plain text, or ``""``.
        sentence: The one-line summary ("Gliding snow on all but N, NE,
            NW, below 2,600 m.").

    """

    problem_type: str
    name: str
    icon: str
    aspects: tuple[str, ...]
    aspect_text: str
    elevation: Any
    note: str
    sentence: str


@dataclass(frozen=True)
class BriefingPoint:
    """One forecast point's day, every missing value shown as "–".

    Attributes:
        role: ``base``, ``mid`` or ``top``.
        name: The place's name, else the resort's (Base) or the role's word.
        elevation: "3,292 m", or ``""`` with no height.
        high: The day's maximum ("−5°"), or "–".
        low: The day's minimum, or "–".
        wind: "Gusts to 26 km/h, from the E", "–" filling a missing half.
        sky: The point's ``Sky``, or ``None`` without sun data.
        has_weather: Whether the point has a ``Weather`` row for the day.

    """

    role: str
    name: str
    elevation: str
    high: str
    low: str
    wind: str
    sky: Sky | None
    has_weather: bool


@dataclass(frozen=True)
class Briefing:
    """Everything one day's briefing for one resort says.

    Attributes:
        resort_name: The resort's name.
        resort_slug: Its slug.
        region_name: The region whose level it is.
        day: The day briefed.
        day_label: The day as "Mon 7 Dec".
        provider: The provider's short name ("SLF").
        issued_at: The bulletin's issue time.
        issued_label: Its Europe/Zurich wall-clock time ("Sun 6 Dec 17:00").
        valid_to_label: The bulletin's end of validity, the same way.
        level: The region's ``BriefingLevel``.
        streak_days: How many days running the level has held, or ``None``.
        problems: The bulletin's problems, in the provider's order.
        headline: The main problem's sentence, or the no-problem one.
        snowpack: The provider's snowpack text as plain text, or ``""``.
        points: The forecast points, highest first.
        sky: The Base point's ``Sky``, or ``None``.
        weather_sentence: The cover's weather line, or ``""``.
        sunshine: The Base point's sunshine ("8 h"), or "–".
        freezing_level: The Base point's freezing level ("2,900 m"), or "–".
        new_snow: The highest point's new snow ("0 cm"), or "–".
        snow_week: The resort's snow this week (SNOW-1636), or ``None``
            for a resort with no forecast points.
        snow_lead: The new snow that leads the cover, or ``None``.
        hero: The cover photograph's static path.
        site_link: The resort page's address without its scheme.

    """

    resort_name: str
    resort_slug: str
    region_name: str
    day: datetime.date
    day_label: str
    provider: str
    issued_at: datetime.datetime
    issued_label: str
    valid_to_label: str
    level: BriefingLevel
    streak_days: int | None
    problems: tuple[BriefingProblem, ...]
    headline: str
    snowpack: str
    points: tuple[BriefingPoint, ...]
    sky: Sky | None
    weather_sentence: str
    sunshine: str
    freezing_level: str
    new_snow: str
    snow_week: SnowWeek | None
    snow_lead: SnowLead | None
    hero: str
    site_link: str

    @property
    def slide_count(self) -> int:
        """Return how many slides the carousel has, for "2/5"."""
        return SLIDE_COUNT

    @property
    def week_total(self) -> str:
        """Return the week's total at the lead point ("52 cm"), or ``""``.

        The cover's last chip when snow does not lead, and the caption's
        snow line: empty for a week under ``NEW_SNOW_MIN_CM`` or with no
        figure, so a dry week says nothing rather than "0 cm".
        """
        week = self.snow_week
        if week is None or not week.shows or week.lead.total is None:
            return ""
        if week.lead.total < NEW_SNOW_MIN_CM:
            return ""
        return _("%(cm)s cm") % {"cm": week.lead.total_label}

    @property
    def main_problem(self) -> BriefingProblem | None:
        """Return the first problem the bulletin names, or ``None``."""
        return self.problems[0] if self.problems else None

    @property
    def cover_problem(self) -> BriefingProblem | None:
        """Return the first problem that names one, for the cover, or ``None``.

        ``QUIET_PROBLEM_TYPES`` are skipped, so a day whose only problem is
        "No distinct problem" shows no problem chip and no problem sentence.
        """
        return next(
            (p for p in self.problems if p.problem_type not in QUIET_PROBLEM_TYPES),
            None,
        )

    @property
    def cover_problem_is_wide(self) -> bool:
        """Return whether the cover's problem chip spans two columns (level 3 up)."""
        return self.level.max_rating in WIDE_PROBLEM_RATINGS

    @property
    def eyebrow(self) -> str:
        """Return the cover's eyebrow over the resort's name, naming the region."""
        return _("Daily update • %(region)s") % {"region": self.region_name}

    @property
    def top(self) -> BriefingPoint | None:
        """Return the highest forecast point, or ``None`` with none."""
        return self.points[0] if self.points else None

    @property
    def base(self) -> BriefingPoint | None:
        """Return the Base point, or ``None`` when the resort has none."""
        return next((p for p in self.points if p.role == "base"), None)

    @property
    def region_line(self) -> str:
        """Return the region's name as the line under the level."""
        return _("%(region)s region") % {"region": self.region_name}

    @property
    def streak_line(self) -> str:
        """Return "unchanged for N days", or ``""`` for a run of one day or none."""
        if self.streak_days is None or self.streak_days <= 1:
            return ""
        return _("unchanged for %(days)s days") % {"days": self.streak_days}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _day_label(day: datetime.date) -> str:
    """Return a day as "Mon 7 Dec", in the active language."""
    return dateformat.format(day, "D j M")


def _time_label(moment: datetime.datetime) -> str:
    """Return an instant as Europe/Zurich wall-clock time, "Sun 6 Dec 17:00"."""
    return dateformat.format(moment.astimezone(BRIEFING_TZ), "D j M H:i")


def _degrees(value: float | None) -> str:
    """Return a temperature as whole degrees with a true minus, or "–"."""
    if value is None:
        return MISSING
    rounded = round(value)
    return f"{'−' if rounded < 0 else ''}{abs(rounded)}°"


def _quote(html: str | None) -> str:
    """Return provider prose as the visible text to quote.

    Headings inside the prose are dropped (they name the section the slide
    already titles); the rest goes through ``plain_text``, which strips the
    tags and collapses the whitespace.
    """
    return plain_text(_HEADING_RE.sub(" ", html or ""))


def sky_word(
    sunshine_s: float | None,
    sunrise: datetime.datetime | None,
    sunset: datetime.datetime | None,
) -> Sky | None:
    """Name the sky from the share of the daylight the sun shone.

    ``sunshine / (sunset − sunrise)``: at or above 0.75 "Sunny", at or
    above 0.4 "Sunny spells", otherwise "Cloudy". There are only these
    three words, and precipitation does not change them.

    Args:
        sunshine_s: The day's sunshine duration in seconds.
        sunrise: The day's sunrise.
        sunset: The day's sunset.

    Returns:
        The ``Sky``, or ``None`` when any input is missing or the day has
        no daylight.

    """
    if sunshine_s is None or sunrise is None or sunset is None:
        return None
    daylight = (sunset - sunrise).total_seconds()
    if daylight <= 0:
        return None
    share = sunshine_s / daylight
    if share >= SUNNY_SHARE:
        key, word = "sunny", _("Sunny")
    elif share >= SPELLS_SHARE:
        key, word = "spells", _("Sunny spells")
    else:
        key, word = "cloudy", _("Cloudy")
    return Sky(key=key, word=word, icon=f"icons/weather/snowdesk/{_SKY_ICONS[key]}")


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def _level(
    region: Any, day: datetime.date, render_model: dict[str, Any]
) -> BriefingLevel:
    """Return the region's level for the day.

    The day's ``RegionDayRating`` peak when a bulletin rated it, as every
    other surface shows the region's day; the render model's headline key
    only when the rating row has not been written yet.
    """
    rating = (
        RegionDayRating.objects.filter(
            region=region, date=day, source_bulletin__isnull=False
        )
        .exclude(max_rating=RegionDayRating.Rating.NO_RATING)
        .only("max_rating", "max_subdivision")
        .first()
    )
    if rating is not None:
        key, subdivision = rating.max_rating, rating.max_subdivision or ""
    else:
        danger = render_model.get("danger") or {}
        key = danger.get("key") or RegionDayRating.Rating.NO_RATING
        subdivision = danger.get("subdivision") or ""
    meta = DANGER_PANEL_META.get(key)
    if meta is None or key == RegionDayRating.Rating.NO_RATING:
        return BriefingLevel(key, "", "", "")
    digit = danger_level_digit(key)
    suffix = {"+": "+", "-": "−"}.get(subdivision, "")
    return BriefingLevel(key, subdivision, str(meta["label"]), f"{digit}{suffix}")


def _problem_sentence(name: str, aspects: tuple[str, ...], band: str) -> str:
    """Write a problem as one sentence.

    "Gliding snow on all but N, NE, NW, below 2,600 m.", each half left out
    when the problem lacks it.
    """
    where = aspect_summary(aspects)
    if where and band:
        return _("%(problem)s on %(aspects)s, %(band)s.") % {
            "problem": name,
            "aspects": where,
            "band": band,
        }
    if where:
        return _("%(problem)s on %(aspects)s.") % {"problem": name, "aspects": where}
    if band:
        return _("%(problem)s, %(band)s.") % {"problem": name, "band": band}
    return _("%(problem)s.") % {"problem": name}


def _problems(render_model: dict[str, Any]) -> tuple[BriefingProblem, ...]:
    """Return every problem in the render model's traits, in trait order.

    The same reading as the MCP server's ``get_avalanche_problems``:
    ``render_model.traits[].problems[]``, each with its own elevation and
    aspects; the note is the problem's ``comment_html`` as plain text.
    """
    problems: list[BriefingProblem] = []
    for trait in render_model.get("traits") or []:
        for problem in trait.get("problems") or []:
            problem_type = problem.get("problem_type") or ""
            name = str(
                PROBLEM_LABELS.get(problem_type)
                or problem_type.replace("_", " ").capitalize()
            )
            aspects = tuple(problem.get("aspects") or [])
            elevation = rm_elevation_bounds(problem.get("elevation"))
            problems.append(
                BriefingProblem(
                    problem_type=problem_type,
                    name=name,
                    icon=hazard_icon(problem_type),
                    aspects=aspects,
                    aspect_text=aspect_summary(aspects, capital=True),
                    elevation=elevation,
                    note=_quote(problem.get("comment_html")),
                    sentence=_problem_sentence(name, aspects, elevation.display),
                )
            )
    return tuple(problems)


def _point_name(point: dict[str, Any], location: Any, resort: Resort) -> str:
    """Return a forecast point's name for the slides.

    The place's own name; for a Base with none (the resort's anonymous pin)
    the resort's; otherwise the role's word ("Top").
    """
    source = point.get("source")
    named = source.location if source is not None else location
    name = getattr(named, "name", "") or ""
    if name:
        return str(name)
    if point["role"] == "base":
        return resort.name
    return str(point["label"])


def _wind(row: Any) -> str:
    """Return "Gusts to 26 km/h, from the E", with "–" for a missing half."""
    gust = getattr(row, "wind_gusts_10m_max", None)
    direction = compass_point(getattr(row, "wind_direction_10m_dominant", None))
    return _("Gusts to %(gust)s km/h, from the %(direction)s") % {
        "gust": round(gust) if gust is not None else MISSING,
        "direction": direction or MISSING,
    }


def _points(
    resort: Resort, raw: list[dict[str, Any]]
) -> list[tuple[BriefingPoint, Any]]:
    """Return the resort's forecast points, highest first, with their rows.

    ``raw`` is ``_resort_forecast_points``'s, as the resort page reads
    them; the names come from the points' locations.
    """
    if not raw:
        return []
    # The same choice _resort_points_by_role makes: primary first, then by
    # name, the pin standing in for a Base with no link.
    locations: dict[str, Any] = {}
    links = resort.resort_locations.select_related("location")
    for link in links.order_by("-is_primary", "location__name"):
        locations.setdefault(link.role, link.location)
    if resort.location is not None:
        locations.setdefault(ResortLocation.ROLE.BASE, resort.location)
    points: list[tuple[BriefingPoint, Any]] = []
    for point in reversed(raw):
        row = point["weather"]
        location = locations.get(point["role"].upper())
        elevation = point["elevation_m"]
        points.append(
            (
                BriefingPoint(
                    role=point["role"],
                    name=_point_name(point, location, resort),
                    elevation=metres(elevation) if elevation is not None else "",
                    high=_degrees(getattr(row, "temperature_2m_max", None)),
                    low=_degrees(getattr(row, "temperature_2m_min", None)),
                    wind=_wind(row),
                    sky=(
                        sky_word(row.sunshine_duration, row.sunrise, row.sunset)
                        if row is not None
                        else None
                    ),
                    has_weather=row is not None,
                ),
                row,
            )
        )
    return points


def _weather_sentence(
    base: BriefingPoint | None, top: BriefingPoint | None, sky: Sky | None
) -> str:
    """Write the cover's weather line: "Sunny, 4° in Verbier and −5° on Mont Fort.".

    Empty when the Base has no row for the day; a Top with no row is left
    out of it.
    """
    if base is None or not base.has_weather:
        return ""
    if top is not None and top is not base and top.has_weather:
        temps = _("%(base_temp)s in %(base)s and %(top_temp)s on %(top)s") % {
            "base_temp": base.high,
            "base": base.name,
            "top_temp": top.high,
            "top": top.name,
        }
    else:
        temps = _("%(base_temp)s in %(base)s") % {
            "base_temp": base.high,
            "base": base.name,
        }
    if sky is not None:
        return _("%(sky)s, %(temps)s.") % {"sky": sky.word, "temps": temps}
    return _("%(temps)s.") % {"temps": temps[:1].upper() + temps[1:]}


def _snow_lead(snow_week: SnowWeek | None, sky: Sky | None) -> SnowLead | None:
    """Return the new snow that leads the cover, or ``None`` (SNOW-1637).

    In order: ``SNOW_LEAD_MIN_CM`` or more at the lead point in the 48
    hours up to now leads, as ``bluebird`` when the Base's sky is sunny
    and ``fallen`` otherwise; else as much in the next 48 hours leads as
    ``due``; else nothing does. Snow that has fallen comes first: the day
    after a storm is the one skiers wait for.

    Args:
        snow_week: The resort's snow week, or ``None``.
        sky: The Base point's sky today, or ``None``.

    Returns:
        The lead, or ``None``.

    """
    if snow_week is None:
        return None
    place = snow_week.lead.name
    last, ahead = snow_week.last_48h_cm, snow_week.next_48h_cm
    if last is not None and last >= SNOW_LEAD_MIN_CM:
        kind = "bluebird" if sky is not None and sky.key == "sunny" else "fallen"
        return SnowLead(kind=kind, cm=round(last), place=place)
    if ahead is not None and ahead >= SNOW_LEAD_MIN_CM:
        return SnowLead(kind="due", cm=round(ahead), place=place)
    return None


def _snow_instant(day: datetime.date, now: datetime.datetime) -> datetime.datetime:
    """Return the instant the briefing's 48-hour snow windows run from.

    ``now`` for today's briefing; for any other day, ``SNOW_REFERENCE_TIME``
    in Zurich on that day, so a past day's cover is not led by snow that fell
    after it, and does not lose its lead as the days pass.

    Args:
        day: The briefing's day.
        now: The live instant.

    Returns:
        The reference instant.

    """
    if day == timezone.localdate(now):
        return now
    return datetime.datetime.combine(day, SNOW_REFERENCE_TIME, tzinfo=BRIEFING_TZ)


def hero_path(slug: str) -> str:
    """Return the cover photograph's static path for a resort.

    ``social/briefing/<slug>.jpg`` when that static file exists (found by
    the staticfiles finders), else the shared ``_fallback.jpg``.
    """
    candidate = f"{HERO_DIR}/{slug}.jpg"
    return candidate if finders.find(candidate) else HERO_FALLBACK


def _site_link(resort: Resort) -> str:
    """Return the resort page's address without its scheme.

    "snowdesk.info/resorts/verbier", from ``SITE_BASE_URL``.
    """
    base = re.sub(r"^https?://", "", settings.SITE_BASE_URL.rstrip("/"))
    return f"{base}{resort.get_absolute_url()}".rstrip("/")


def build_briefing(resort: Resort, day: datetime.date) -> Briefing | None:
    """Assemble one day's briefing for one resort.

    Args:
        resort: The resort, with ``region`` and ``location`` loaded.
        day: The day briefed (the bulletin's target day).

    Returns:
        The ``Briefing``, or ``None`` when the resort's region has no
        bulletin for the day, or the day's bulletin has no readable render
        model (a failed or stale build's version-0 error sentinel). An
        unreadable bulletin is not a bulletin with no problems, so it is
        never briefed as one.

    """
    region = resort.region
    bulletin: Bulletin | None = select_bulletin_for_date(region, day)
    if bulletin is None:
        return None
    render_model = get_render_model(bulletin)
    if not render_model.get("version") or render_model.get("error"):
        logger.warning(
            "Social briefing skipped for %s on %s: bulletin %s has no readable"
            " render model",
            resort.slug,
            day.isoformat(),
            bulletin.bulletin_id,
        )
        return None
    problems = _problems(render_model)
    main = problems[0] if problems else None
    headline = main.sentence if main else _("The bulletin names no avalanche problem.")

    now = timezone.now()
    raw = _resort_forecast_points(resort, day, now)
    pairs = _points(resort, raw)
    points = tuple(point for point, _row in pairs)
    base_pair = next(((p, r) for p, r in pairs if p.role == "base"), None)
    base, base_row = base_pair if base_pair else (None, None)
    top = points[0] if points else None
    sky = base.sky if base else None
    sunshine = getattr(base_row, "sunshine_duration", None)
    freezing = getattr(base_row, "freezing_level_height", None)
    snow_row = next((row for _point, row in pairs if row is not None), None)
    snowfall = getattr(snow_row, "snowfall_sum", None)
    snow_week = (
        _resort_snow_week(resort, raw, day, _snow_instant(day, now)) if raw else None
    )

    return Briefing(
        resort_name=resort.name,
        resort_slug=resort.slug,
        region_name=region.name,
        day=day,
        day_label=_day_label(day),
        provider=BULLETIN_SOURCE_LINKS.get(bulletin.source, (bulletin.source, ""))[0],
        issued_at=bulletin.issued_at,
        issued_label=_time_label(bulletin.issued_at),
        valid_to_label=_time_label(bulletin.valid_to),
        level=_level(region, day, render_model),
        streak_days=current_streak(region, day),
        problems=problems,
        headline=headline,
        snowpack=_quote((render_model.get("prose") or {}).get("snowpack_structure")),
        points=points,
        sky=sky,
        weather_sentence=_weather_sentence(base, top, sky),
        sunshine=(
            _("%(hours)s h") % {"hours": round(sunshine / 3600)}
            if sunshine is not None
            else MISSING
        ),
        freezing_level=(
            metres(int(round(freezing, -2))) if freezing is not None else MISSING
        ),
        new_snow=(
            _("%(cm)s cm") % {"cm": round(snowfall)}
            if snowfall is not None
            else MISSING
        ),
        snow_week=snow_week,
        snow_lead=_snow_lead(snow_week, sky),
        hero=hero_path(resort.slug),
        site_link=_site_link(resort),
    )


# ---------------------------------------------------------------------------
# Caption
# ---------------------------------------------------------------------------


def _lower_first(text: str) -> str:
    """Return ``text`` with its first letter in lower case, for mid-sentence use."""
    return text[:1].lower() + text[1:]


def build_caption(briefing: Briefing) -> str:
    """Write the post's caption from a briefing.

    The shape of the approved caption: a title line; the region's level,
    with its streak when it has held more than a day; the main problem; the
    weather; the swipe line; the sources with the issue time and the
    disclaimer; the hashtags, the resort's first.

    Args:
        briefing: The day's briefing.

    Returns:
        The caption, lines separated by newlines.

    """
    title = _("%(resort)s · %(day)s") % {
        "resort": briefing.resort_name,
        "day": briefing.day_label,
    }
    level = briefing.level
    if level.label:
        danger = _(
            "Avalanche danger in the %(region)s region: %(level)s (%(figure)s)"
        ) % {
            "region": briefing.region_name,
            "level": level.label,
            "figure": level.figure,
        }
    else:
        danger = _("Avalanche danger in the %(region)s region: no rating") % {
            "region": briefing.region_name
        }
    if briefing.streak_line:
        danger = _("%(danger)s, %(streak)s.") % {
            "danger": danger,
            "streak": briefing.streak_line,
        }
    else:
        danger = _("%(danger)s.") % {"danger": danger}

    main = briefing.main_problem
    problem = (
        _("Main problem: %(sentence)s") % {"sentence": _lower_first(main.sentence)}
        if main
        else briefing.headline
    )
    lines = [title, "", danger]
    # SNOW-1637: the snow line, after the danger: the cover's lead, else
    # the week's total; nothing for a dry week.
    if briefing.snow_lead is not None:
        lines.append(briefing.snow_lead.sentence)
    elif briefing.week_total and briefing.snow_week is not None:
        lines.append(
            _("Snow forecast this week: %(total)s on %(place)s.")
            % {"total": briefing.week_total, "place": briefing.snow_week.lead.name}
        )
    lines.append(problem)

    if briefing.weather_sentence:
        weather = _("Weather: %(sentence)s") % {
            "sentence": _lower_first(briefing.weather_sentence)
            if briefing.sky
            else briefing.weather_sentence
        }
        if briefing.freezing_level != MISSING:
            weather = _("%(weather)s Freezing level %(height)s.") % {
                "weather": weather,
                "height": briefing.freezing_level,
            }
        lines.append(weather)

    lines += [
        "",
        _(
            "Swipe for the snow this week, the avalanche problems, the weather "
            "by height and the snowpack. Plan your line on the live map: link "
            "in bio."
        ),
        "",
        _(
            "Source: %(provider)s avalanche bulletin, issued %(issued)s. "
            "Weather: Open-Meteo. Not a substitute for the full bulletin or "
            "your own judgement."
        )
        % {"provider": briefing.provider, "issued": briefing.issued_label},
        "",
        " ".join(
            f"#{tag}" for tag in (briefing.resort_slug.replace("-", ""), *HASHTAGS)
        ),
    ]
    return "\n".join(lines)
