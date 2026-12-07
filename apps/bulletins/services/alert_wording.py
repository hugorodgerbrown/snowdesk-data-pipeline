"""
apps/bulletins/services/alert_wording.py — The words of a bulletin alert.

Renders the places that fired for one account (``bulletin_change.py``)
into the title, body and link of one notification (SNOW-940). The same
message is sent as a push and in the alert email; the replay harness (A7)
renders a season of them so the copy can be read in sequence.

The rules:

- **Push names the country, the day and places (SNOW-1622, after
  SNOW-1550).** The title is "Switzerland · Monday's bulletin", by the
  message's country and the earliest day any place is for; the body names
  two places then "+N more", in :func:`place_order` (trip days first, then
  the highest danger, then A–Z), then when they were released: "Verbier,
  Val d'Hérens +3 more. Released 17:00." The provider is not named. The
  time is named only for one provider at one time, and the phone rewrites
  it in its own zone from ``body_template`` and ``issued_at`` (``sw.js``;
  ``push_service._declarative_body`` for a declarative push); the server
  writes it in the Alps' clock.
  The danger level stays out of the push's words; the payload carries it
  as ``level`` (SNOW-1576), the highest of the places and regions, which
  the phone shows as the notification's icon in that level's EAWS colour.
- **Email names each place (SNOW-1552).** The subject is the push's title
  and places ("Switzerland · Monday's bulletin: Verbier, Val d'Hérens"), by
  :func:`email_subject`; the email lists every place on a row of its own
  (:func:`email_rows`) with its level, lead problem and what changed, and
  its inbox preview leads with the first place (:func:`email_preheader`).
  The release time is written in the reader's zone by
  ``apps/accounts/services/alert_email.py``.
- **One message per country (SNOW-1622).** :func:`alert_message` takes the
  places that fired for an account in one country and makes one message of
  them; ``alerts`` calls it once per country.
- **Every alert opens the landing page.** ``/today/`` (SNOW-1497) lists every
  place the person follows with its level, problems and provider, which is
  where the detail lives.
- **Powder alerts ride the same message (SNOW-1575).** A place where 20 cm
  or more is about to fall is a :class:`SnowAlert`. Alone, the push is
  "New snow at Verbier" / "35 cm by Saturday. Danger rising to 3."
  (:func:`snow_line`, :func:`danger_phrase`); several places are one push,
  named as bulletin places are. With a bulletin alert in the same run the
  snow joins that push as one short clause ahead of the places ("35 cm at
  Verbier by Saturday · …"), and the danger stays the bulletin's to tell.
  The email gives each snow place a line of its own.
- **The full sentences live on the pages.** :func:`change_sentences` writes
  every move ("Wind slab added on N, NE, E above 2,400 m."); the since strip
  reads its level sentence as the screen-reader summary of its tiles, and
  :func:`trend` writes the level's move for the landing page. Problem names and
  level words come from ``day_summary.py`` so they read as the bulletin page
  does.

Server-side strings, so ``makemessages`` covers them.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass, field
from typing import Any, Literal
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import formats, translation
from django.utils.translation import gettext as _

from apps.bulletins.services.bulletin_change import (
    CLOCKWISE_ASPECTS,
    DANGER_NUMBER,
    NEUTRAL_PROBLEMS,
    BulletinChange,
    BulletinState,
    ProblemMove,
    ProblemState,
)
from apps.bulletins.services.day_summary import LEVEL_WORDS, PROBLEM_PHRASES
from apps.regions.countries import country_name

logger = logging.getLogger(__name__)

# The clock every alert is written in: the Alps' own.
ALERT_TZ = ZoneInfo("Europe/Zurich")

# The least forecast new snow, in cm, the landing page names (SNOW-944):
# below it a dusting would read as news.
NEW_SNOW_MIN_CM: float = 5.0

AlertKind = Literal["new", "update", "season_start"]


@dataclass(frozen=True)
class Release:
    """One bulletin behind an alert: its provider and when it was issued."""

    source: str
    issued_at: datetime.datetime | None


@dataclass(frozen=True)
class RegionAlert:
    """
    One region that fired within a place, with what moved there.

    A trip crossing several regions is one place with one of these per
    region (docs/decisions/a-route-carries-the-regions-it-crosses.md), so
    the email can give each region its own row (SNOW-1552).
    """

    name: str
    change: BulletinChange
    # The EAWS type of the bulletin's lead problem (:func:`lead_problem_type`).
    lead_problem: str = ""


@dataclass(frozen=True)
class PlaceAlert:
    """One place that fired in a run, with what moved there."""

    region_id: str
    label: str
    target_date: datetime.date
    kind: AlertKind
    change: BulletinChange
    # The bulletins behind it: one, or one per region for a trip crossing
    # several regions (SNOW-945).
    releases: tuple[Release, ...] = ()
    # When the place's bulletins stop being valid (the latest ``valid_to``
    # of them), and whether the day is a saved trip's: what the push's TTL
    # and urgency are set by (SNOW-1495, ``push_delivery.py``).
    valid_to: datetime.datetime | None = None
    on_trip: bool = False
    # The EAWS type of the lead problem of the first region's bulletin
    # (:func:`lead_problem_type`); "" when unknown (SNOW-1552).
    lead_problem: str = ""
    # Every region that fired, in the rows' order; ``change`` is the
    # first's. Empty, or one, for a place covering one region.
    regions: tuple[RegionAlert, ...] = ()


@dataclass(frozen=True)
class SnowAlert:
    """
    One place where new snow is about to fall (SNOW-1575).

    ``total_cm`` is the lower of the two forecast updates that agreed;
    ``snow_day`` the day it is skied on: the onset's day, or tomorrow when
    the snow starts today. ``snow_day_level`` and ``today_level`` are the
    main danger level (1–5) of the place's region on the snow day and
    today, 0 where no bulletin is rated. ``in_region`` is False for a
    dropped pin outside every region, which names no danger.
    """

    label: str
    total_cm: float
    snow_day: datetime.date
    onset_at: datetime.datetime
    url: str = ""
    on_trip: bool = False
    in_region: bool = True
    snow_day_level: int = 0
    today_level: int = 0

    @property
    def level(self) -> int:
        """Return the level the push's icon shows: the snow day's, else today's."""
        if not self.in_region:
            return 0
        return self.snow_day_level or self.today_level


@dataclass(frozen=True)
class AlertMessage:
    """
    The words and link of one notification, for push and for email.

    ``title`` and ``body`` are the push (SNOW-1550); ``body_template`` is
    the body with ``{time}`` where its time goes and ``issued_at`` the
    release instant, ISO 8601, both set only when the body names a time, so
    the phone can write that time in its own zone (the email writes it in
    the reader's, SNOW-1552). ``body_lead`` is the body before its time,
    kept for the powder clause's callers. ``country`` is the message's
    country (SNOW-1622), "" for snow alone.

    The email's (SNOW-1552): ``email_title`` is its heading, the push
    title ("Switzerland · Monday's bulletin"), ``email_body`` who released
    it ("SLF", empty when no provider is known), ``email_subject`` the
    subject naming the places, ``email_rows`` one JSON-safe dict per
    place (:func:`email_rows`) and ``email_day`` the weekday its button
    names.

    ``level`` is the highest danger level (1–5) of every place and region
    in the email's rows, 0 when none is rated; the push carries it so the
    phone can pick the notification icon in that level's colour (SNOW-1576).

    ``snow`` is the powder places the message carries (SNOW-1575), and
    ``email_snow_rows`` their email lines (:func:`email_snow_rows`); a
    message may carry snow alone, and then ``places`` is empty.
    """

    title: str
    body: str
    url: str
    places: tuple[PlaceAlert, ...] = field(default=())
    body_lead: str = ""
    issued_at: str = ""
    body_template: str = ""
    country: str = ""
    email_title: str = ""
    email_body: str = ""
    email_subject: str = ""
    email_rows: tuple[dict[str, str | int], ...] = ()
    email_day: str = ""
    level: int = 0
    snow: tuple[SnowAlert, ...] = field(default=())
    email_snow_rows: tuple[dict[str, str | int], ...] = ()

    def as_push(self) -> dict[str, str | int]:
        """
        Return the payload ``enqueue_push`` takes.

        Returns:
            ``title``, ``body`` and ``url``, plus ``body_template`` and
            ``issued_at`` when the body names a time, and ``level`` (an
            int, 1–5) when any place is rated. Every value is a string or
            an int, so the payload stays task-serialisable. ``body_lead``
            is no longer sent (SNOW-1622): a phone whose service worker
            predates ``body_template`` shows the server's ``body``.

        """
        payload: dict[str, str | int] = {
            "title": self.title,
            "body": self.body,
            "url": self.url,
        }
        if self.issued_at and self.body_template:
            payload["body_template"] = self.body_template
            payload["issued_at"] = self.issued_at
        if self.level > 0:
            payload["level"] = self.level
        return payload


# ---------------------------------------------------------------------------
# Small phrases
# ---------------------------------------------------------------------------


def level_word(state: BulletinState) -> str:
    """
    Return the headline level as a capitalised word ("Considerable").

    Args:
        state: A bulletin state.

    Returns:
        The word, or "No rating" for an unrated state.

    """
    word = LEVEL_WORDS.get(state.level)
    if word is None:
        return _("No rating")
    text = str(word)
    return text[:1].upper() + text[1:]


def level_figure(state: BulletinState) -> str:
    """
    Return the level as a figure with its sub-rating ("3+", "3−", "3").

    Args:
        state: A bulletin state.

    Returns:
        The figure; the neutral sub-rating and no sub-rating both read as
        the bare digit. Empty for an unrated state.

    """
    if not state.level:
        return ""
    suffix = {"+": "+", "-": "−"}.get(state.subdivision or "", "")
    return f"{state.level}{suffix}"


def headline(state: BulletinState) -> str:
    """
    Return "Considerable (3+)".

    Args:
        state: A bulletin state.

    Returns:
        The level word and figure.

    """
    figure = level_figure(state)
    word = level_word(state)
    return f"{word} ({figure})" if figure else word


def problem_name(problem_type: str, capital: bool = False) -> str:
    """
    Return a problem's mid-sentence name, optionally capitalised.

    Args:
        problem_type: An EAWS problem type.
        capital: True to capitalise for the start of a sentence.

    Returns:
        "wind slab" / "Wind slab"; unknown types fall back to the token
        with underscores as spaces.

    """
    phrase = PROBLEM_PHRASES.get(problem_type)
    text = str(phrase) if phrase is not None else problem_type.replace("_", " ")
    return text[:1].upper() + text[1:] if capital else text


# The most aspects a phrase lists by name; past this it names the gap.
_MOST_LISTED = 4


def aspect_summary(aspects: tuple[str, ...] | list[str], capital: bool = False) -> str:
    """
    Name a problem's aspects the one way every surface writes them.

    Up to four aspects are listed clockwise from north ("N, NE, E"). Five to
    seven name the gap instead ("all but S, SW"), so the text never lists
    more than three gaps or four aspects, and never hides which side is out
    — the range form "W–NE–SE" read as three aspects and hid that N was in.
    All eight read "all aspects". Why: docs/decisions/aspects-name-the-gap.md.

    Args:
        aspects: Aspect tokens, any order; unknown tokens are dropped.
        capital: True to capitalise for the start of a line.

    Returns:
        The phrase, or an empty string for none.

    """
    present = [a for a in CLOCKWISE_ASPECTS if a in aspects]
    if not present:
        return ""
    if len(present) == len(CLOCKWISE_ASPECTS):
        text = str(_("all aspects"))
    elif len(present) > _MOST_LISTED:
        missing = [a for a in CLOCKWISE_ASPECTS if a not in present]
        text = _("all but %(aspects)s") % {"aspects": ", ".join(missing)}
    else:
        text = ", ".join(present)
    return text[:1].upper() + text[1:] if capital else text


def _names(problem_types: list[str]) -> str:
    """
    Join problem names for the start of a sentence ("Gliding snow and wet snow").

    Args:
        problem_types: EAWS problem types, at least one.

    Returns:
        The names, the first capitalised, joined with commas and "and".

    """
    names = [problem_name(t) for t in problem_types]
    if len(names) == 1:
        text = names[0]
    else:
        text = _("%(head)s and %(tail)s") % {
            "head": ", ".join(names[:-1]),
            "tail": names[-1],
        }
    return text[:1].upper() + text[1:]


def metres(value: int) -> str:
    """Return "2,400 m" in the active locale's grouping."""
    return _("%(height)s m") % {
        "height": formats.number_format(value, force_grouping=True)
    }


def elevation_phrase(problem: ProblemState) -> str:
    """
    Write a problem's band ("above 2,400 m", "between 1,800 and 2,400 m").

    Args:
        problem: A problem state.

    Returns:
        The phrase, or an empty string when the problem has no band.

    """
    lower, upper = problem.lower, problem.upper
    if lower is not None and upper is not None:
        return _("between %(lower)s and %(upper)s") % {
            "lower": formats.number_format(lower, force_grouping=True),
            "upper": metres(upper),
        }
    if lower is not None:
        return _("above %(height)s") % {"height": metres(lower)}
    if upper is not None:
        return _("below %(height)s") % {"height": metres(upper)}
    if problem.treeline == "upper":
        return _("below the treeline")
    if problem.treeline:
        return _("above the treeline")
    return ""


def where(problem: ProblemState) -> str:
    """
    Write where a problem is ("on N, NE, E above 2,400 m").

    Args:
        problem: A problem state.

    Returns:
        The phrase with a leading space, or an empty string when the
        bulletin gave neither aspects nor a band.

    """
    parts: list[str] = []
    aspects = aspect_summary(problem.aspects)
    if aspects:
        parts.append(_("on %(aspects)s") % {"aspects": aspects})
    band = elevation_phrase(problem)
    if band:
        parts.append(band)
    return (" " + " ".join(parts)) if parts else ""


def weekday(day: datetime.date) -> str:
    """Return the localised weekday name ("Friday")."""
    return formats.date_format(day, "l")


# ---------------------------------------------------------------------------
# Sentences
# ---------------------------------------------------------------------------


def _grouped(pairs: list[tuple[str, str]]) -> list[tuple[list[str], str]]:
    """
    Group problems that share a phrase, keeping first-seen order.

    Args:
        pairs: ``(problem_type, phrase)`` pairs.

    Returns:
        ``(problem_types, phrase)`` per distinct phrase.

    """
    groups: dict[str, list[str]] = {}
    for problem_type, phrase in pairs:
        groups.setdefault(phrase, []).append(problem_type)
    return [(types, phrase) for phrase, types in groups.items()]


def _moved_phrases(moves: tuple[ProblemMove, ...]) -> list[str]:
    """
    Write the moved problems, those that moved to the same place together.

    Args:
        moves: The problems that moved.

    Returns:
        "Gliding snow and wet snow now on E–S–W below 2,600 m.", then
        "Wind slab now rated considerable." for rating-only moves.

    """
    placed = [
        (m.after.problem_type, where(m.after) or (" " + _("without a stated area")))
        for m in moves
        if m.band_moved or m.aspects_moved
    ]
    rated = []
    for m in moves:
        if m.band_moved or m.aspects_moved:
            continue
        level = LEVEL_WORDS.get(DANGER_NUMBER.get(m.after.rating or "", 0))
        rated.append(
            (
                m.after.problem_type,
                str(level) if level is not None else _("without a level"),
            )
        )
    out = [
        _("%(problems)s now%(where)s.") % {"problems": _names(types), "where": phrase}
        for types, phrase in _grouped(placed)
    ]
    out.extend(
        _("%(problems)s now rated %(level)s.")
        % {"problems": _names(types), "level": phrase}
        for types, phrase in _grouped(rated)
    )
    return out


def change_sentences(change: BulletinChange) -> list[str]:
    """
    Write every movement in a change, most important first.

    Problems that moved the same way share a sentence, so two problems the
    bulletin bands together ("gliding snow and wet snow below 2,600 m") are
    not read out twice.

    Args:
        change: An A1 change with a previous state.

    Returns:
        The sentences: the rating move, then problems added, moved and
        removed. Empty when nothing moved.

    """
    previous = change.previous
    if previous is None:
        return []
    out: list[str] = []
    if change.rating_direction > 0 or (
        change.subdivision_moved and change.current.rank > previous.rank
    ):
        out.append(_("Up from %(level)s.") % {"level": headline(previous)})
    elif change.rating_direction < 0 or change.subdivision_moved:
        out.append(_("Down from %(level)s.") % {"level": headline(previous)})
    out.extend(
        _("%(problems)s added%(where)s.") % {"problems": _names(types), "where": phrase}
        for types, phrase in _grouped(
            [(p.problem_type, where(p)) for p in change.added]
        )
    )
    out.extend(_moved_phrases(change.moved))
    if change.removed:
        out.append(
            _("%(problems)s no longer named.")
            % {"problems": _names([p.problem_type for p in change.removed])}
        )
    return out


# ---------------------------------------------------------------------------
# Providers, times and trends
# ---------------------------------------------------------------------------

# How each provider is named in a message, in the order a message lists them.
PROVIDER_NAMES: dict[str, str] = {
    "SLF": "SLF",
    "ALBINA": "ALBINA",
    "METEOFRANCE": "Météo-France",
}


def clock(moment: datetime.datetime) -> str:
    """
    Write a moment as "Saturday at 5 pm" in the Alps' time.

    Args:
        moment: An aware datetime.

    Returns:
        The weekday and time: "5 pm", "5:30 pm" in English, the locale's
        24-hour "17:00" otherwise.

    """
    local = moment.astimezone(ALERT_TZ)
    if (translation.get_language() or "en").startswith("en"):
        hour = local.hour % 12 or 12
        minutes = f":{local.minute:02d}" if local.minute else ""
        time = f"{hour}{minutes} {'am' if local.hour < 12 else 'pm'}"
    else:
        time = formats.time_format(local, "H:i")
    return _("%(day)s at %(time)s") % {"day": weekday(local.date()), "time": time}


def hhmm(moment: datetime.datetime) -> str:
    """Return a moment as "17:00" in the Alps' time."""
    return moment.astimezone(ALERT_TZ).strftime("%H:%M")


def provider_name(source: str) -> str:
    """
    Return how a message names a provider.

    Args:
        source: A ``Bulletin.Source`` value.

    Returns:
        "SLF", "ALBINA", "Météo-France", or the value itself when unknown.

    """
    return PROVIDER_NAMES.get(source, source)


def trend(change: BulletinChange) -> str:
    """
    Write how the level moved, for the landing page beside the level.

    Args:
        change: The change between the day before and this day.

    Returns:
        "up from Moderate", "up from 2−" for a move within a level,
        "down from …", or "" when it held or there is nothing to compare
        against: "no change" read as unclear beside a level (Hugo,
        2026-12-06), so a held level says nothing.

    """
    current, previous = change.current, change.previous
    if previous is None:
        return ""
    if change.rating_direction:
        values = {"level": level_word(previous)}
    elif change.subdivision_moved:
        values = {"level": level_figure(previous) or level_word(previous)}
    else:
        return ""
    if change.rating_direction > 0 or (
        not change.rating_direction and current.rank > previous.rank
    ):
        return _("up from %(level)s") % values
    return _("down from %(level)s") % values


def new_snow(cm: float | None) -> str:
    """
    Write the forecast new snow ("20 cm new snow forecast.").

    Args:
        cm: The day's forecast snowfall in cm, or None.

    Returns:
        The sentence, or an empty string below ``NEW_SNOW_MIN_CM``.

    """
    if cm is None or cm < NEW_SNOW_MIN_CM:
        return ""
    return _("%(cm)d cm new snow forecast.") % {"cm": round(cm)}


# ---------------------------------------------------------------------------
# The push: the day and the places (Hugo, 2026-11-22, SNOW-1550)
# ---------------------------------------------------------------------------

# The most places a push names before "+N more".
PUSH_NAMED_PLACES = 2


def place_order(place: PlaceAlert) -> tuple[bool, int, int, str]:
    """
    Sort key for the places a message names (Hugo, 2026-11-22).

    Places on a saved trip that day come first, then the highest danger
    (level, then sub-rating), then A–Z. A place crossing several regions
    ranks by its most dangerous region (SNOW-1552).

    Args:
        place: A place that fired.

    Returns:
        The key: ascending order puts the place to name first first.

    """
    level, sub = max(
        (r.change.current.rank for r in place.regions),
        default=place.change.current.rank,
    )
    return (not place.on_trip, -level, -sub, place.label.casefold())


def place_phrase(places: list[PlaceAlert]) -> str:
    """
    Name the places a push is for ("Verbier, Val d'Hérens +3 more").

    Args:
        places: The places, at least one, in any order.

    Returns:
        Up to ``PUSH_NAMED_PLACES`` labels in :func:`place_order`, then
        "+N more" for the rest.

    """
    ordered = sorted(places, key=place_order)
    named = ", ".join(p.label for p in ordered[:PUSH_NAMED_PLACES])
    rest = len(ordered) - PUSH_NAMED_PLACES
    if rest <= 0:
        return named
    return _("%(places)s +%(count)d more") % {"places": named, "count": rest}


def _provider_names(releases: list[Release]) -> list[str]:
    """Return the providers behind an alert, in ``PROVIDER_NAMES`` order."""
    sources = {r.source for r in releases if r.source}
    names = [provider_name(s) for s in PROVIDER_NAMES if s in sources]
    return names + sorted(provider_name(s) for s in sources if s not in PROVIDER_NAMES)


def release_instant(releases: list[Release]) -> datetime.datetime | None:
    """
    Return the one release time a push names, or None.

    A time is named only for one provider whose bulletins all share it
    (SNOW-1550): with several providers, or one at several times, the push
    names who released them and not when.

    Args:
        releases: Every bulletin behind the alert.

    Returns:
        The earliest ``issued_at`` when one provider released at one
        minute, otherwise None.

    """
    if len(_provider_names(releases)) != 1:
        return None
    moments = [r.issued_at for r in releases if r.issued_at is not None]
    if not moments or len({hhmm(m) for m in moments}) != 1:
        return None
    return min(moments)


def provider_phrase(releases: list[Release]) -> str:
    """
    Name who released an alert's bulletins ("SLF", "SLF and Météo-France").

    Args:
        releases: Every bulletin behind the alert.

    Returns:
        The providers joined with commas and "and", or "New bulletin" when
        none is known.

    """
    names = _provider_names(releases)
    if not names:
        return _("New bulletin")
    if len(names) == 1:
        return names[0]
    return _("%(head)s and %(tail)s") % {
        "head": ", ".join(names[:-1]),
        "tail": names[-1],
    }


def push_title(places: list[PlaceAlert], country: str = "") -> str:
    """
    Return "Switzerland · Monday's bulletin", by the earliest day a place is for.

    Args:
        places: The places, at least one.
        country: The message's ISO 3166-1 alpha-2 country (SNOW-1622); ""
            gives the title without one, "Monday's avalanche bulletin".

    Returns:
        The title.

    """
    day = weekday(min(p.target_date for p in places))
    if not country:
        return _("%(day)s's avalanche bulletin") % {"day": day}
    return _("%(country)s · %(day)s's bulletin") % {
        "country": country_name(country),
        "day": day,
    }


# Where the phone writes the release time in ``body_template``.
TIME_SLOT = "{time}"


def push_copy(
    places: list[PlaceAlert], country: str = ""
) -> tuple[str, str, str, str, str]:
    """
    Write the push's title and body (SNOW-1622, after SNOW-1550).

    Args:
        places: The places, at least one.
        country: The message's country, named in the title.

    Returns:
        ``(title, body, body_lead, issued_at, body_template)``: the body is
        "Verbier, Val d'Hérens. Released 17:00." in the Alps' clock when a
        time is named, else "Verbier, Val d'Hérens."; ``body_lead`` is the
        places; ``issued_at`` is the release, ISO 8601, and
        ``body_template`` the body with ``{time}`` for its time, both ""
        when the body names no time.

    """
    releases = [r for p in places for r in p.releases]
    lead = place_phrase(places)
    title = push_title(places, country)
    instant = release_instant(releases)
    if instant is None:
        return title, _("%(places)s.") % {"places": lead}, lead, "", ""
    released = _("%(places)s. Released %(time)s.")
    return (
        title,
        released % {"places": lead, "time": hhmm(instant)},
        lead,
        instant.isoformat(),
        released % {"places": lead, "time": TIME_SLOT},
    )


# ---------------------------------------------------------------------------
# New snow: the powder alert (SNOW-1575)
# ---------------------------------------------------------------------------


def danger_phrase(snow: SnowAlert) -> str:
    """
    Write the danger in a few words ("Danger rising to 3").

    The snow day's main level against today's: the digit of
    :func:`level_figure` only, so 2− to 2+ "stays at 2" (Hugo,
    2026-11-27). With no rated bulletin for the snow day yet, today's
    level ("Danger today: 2").

    Args:
        snow: The place.

    Returns:
        The phrase without a full stop, or "" outside every region or with
        no rated bulletin today.

    """
    if not snow.in_region or not snow.today_level:
        return ""
    values = {"level": snow.snow_day_level}
    if not snow.snow_day_level:
        return _("Danger today: %(level)d") % {"level": snow.today_level}
    if snow.snow_day_level > snow.today_level:
        return _("Danger rising to %(level)d") % values
    if snow.snow_day_level < snow.today_level:
        return _("Danger easing to %(level)d") % values
    return _("Danger stays at %(level)d") % values


def snow_sentence(snow: SnowAlert) -> str:
    """Return "35 cm by Saturday."."""
    return _("%(cm)d cm by %(day)s.") % {
        "cm": round(snow.total_cm),
        "day": weekday(snow.snow_day),
    }


def snow_line(snow: SnowAlert) -> str:
    """
    Write one place's snow and danger ("35 cm by Saturday. Danger rising to 3.").

    Args:
        snow: The place.

    Returns:
        The sentence, then the danger phrase when there is one.

    """
    danger = danger_phrase(snow)
    sentence = snow_sentence(snow)
    return f"{sentence} {danger}." if danger else sentence


def snow_order(snow: SnowAlert) -> tuple[bool, float, str]:
    """
    Sort key for the snow places a message names.

    A saved trip's place first, then the most snow, then A–Z.

    Args:
        snow: A place.

    Returns:
        The key: ascending order puts the place to name first first.

    """
    return (not snow.on_trip, -snow.total_cm, snow.label.casefold())


def snow_place_phrase(snows: list[SnowAlert]) -> str:
    """
    Name the snow places ("Verbier, Zermatt +1 more").

    A name two forecast points share (a trip crossing two regions) is
    named once.

    Args:
        snows: The places, at least one.

    Returns:
        Up to ``PUSH_NAMED_PLACES`` names in :func:`snow_order`, then
        "+N more".

    """
    labels: list[str] = []
    for snow in sorted(snows, key=snow_order):
        if snow.label not in labels:
            labels.append(snow.label)
    named = ", ".join(labels[:PUSH_NAMED_PLACES])
    rest = len(labels) - PUSH_NAMED_PLACES
    if rest <= 0:
        return named
    return _("%(places)s +%(count)d more") % {"places": named, "count": rest}


def snow_title(snows: list[SnowAlert]) -> str:
    """Return "New snow at Verbier", naming the places."""
    return _("New snow at %(places)s") % {"places": snow_place_phrase(snows)}


def _snow_lead(snows: list[SnowAlert]) -> SnowAlert:
    """Return the place a bundle's body describes: the most snow, then order."""
    return min(snows, key=lambda s: (-s.total_cm, snow_order(s)))


def snow_body(snows: list[SnowAlert]) -> str:
    """
    Write a powder-only push's body.

    Args:
        snows: The places, at least one.

    Returns:
        One place's :func:`snow_line`; for several, the most snow and its
        danger: "Up to 35 cm by Saturday. Danger rising to 3."

    """
    lead = _snow_lead(snows)
    if len(snows) == 1:
        return snow_line(lead)
    sentence = _("Up to %(cm)d cm by %(day)s.") % {
        "cm": round(lead.total_cm),
        "day": weekday(lead.snow_day),
    }
    danger = danger_phrase(lead)
    return f"{sentence} {danger}." if danger else sentence


def snow_clause(snows: list[SnowAlert]) -> str:
    """
    Write the snow as it joins a bulletin alert's push ("35 cm at Verbier by Saturday").

    Short, with no danger phrase: the bulletin alert is about the danger.

    Args:
        snows: The places, at least one.

    Returns:
        One place named with its total, or "Up to 35 cm by Saturday" for
        several.

    """
    lead = _snow_lead(snows)
    values = {
        "cm": round(lead.total_cm),
        "day": weekday(lead.snow_day),
        "place": lead.label,
    }
    if len({s.label for s in snows}) == 1:
        return _("%(cm)d cm at %(place)s by %(day)s") % values
    return _("Up to %(cm)d cm by %(day)s") % values


def email_snow_rows(snows: list[SnowAlert]) -> list[dict[str, str | int]]:
    """
    Return the email's snow lines, the places in :func:`snow_order`.

    Args:
        snows: The places.

    Returns:
        Per place: ``label``, ``line`` (:func:`snow_line`) and ``level``
        (:attr:`SnowAlert.level`, 0 for none). JSON-safe, so they travel
        through the delivery task's arguments as they are.

    """
    return [
        {"label": s.label, "line": snow_line(s), "level": s.level}
        for s in sorted(snows, key=snow_order)
    ]


def snow_message(snows: list[SnowAlert]) -> AlertMessage:
    """
    Render a powder-only message (SNOW-1575).

    Args:
        snows: The places, at least one.

    Returns:
        The message: "New snow at Verbier" / "35 cm by Saturday. Danger
        rising to 3.", opening the place's forecast (or the trip page) for
        one place and the Today page for several.

    """
    title = snow_title(snows)
    lead = _snow_lead(snows)
    one_place = len({s.label for s in snows}) == 1
    return AlertMessage(
        title=title,
        body=snow_body(snows),
        url=(lead.url if one_place and lead.url else landing_url()),
        email_title=title,
        email_subject=title,
        email_day=weekday(lead.snow_day),
        level=max(s.level for s in snows),
        snow=tuple(snows),
        email_snow_rows=tuple(email_snow_rows(snows)),
    )


# ---------------------------------------------------------------------------
# The email: the day, and a row per place (SNOW-1552)
# ---------------------------------------------------------------------------


def email_subject(places: list[PlaceAlert], country: str = "") -> str:
    """
    Return "Switzerland · Monday's bulletin: Verbier, Val d'Hérens".

    The title is the push's (:func:`push_title`), and the places are named
    as the push names them (:func:`place_phrase`): two, then "+N more".
    The day in the subject keeps one issue from threading into another, and
    the country one country's from another's (SNOW-1622).

    Args:
        places: The places, at least one.
        country: The message's country.

    Returns:
        The subject.

    """
    return _("%(title)s: %(places)s") % {
        "title": push_title(places, country),
        "places": place_phrase(places),
    }


def lead_problem_type(render_model: dict[str, Any] | None) -> str:
    """
    Return the EAWS type of a bulletin's lead problem.

    The lead problem is the first one the bulletin lists, in its own
    trait and problem order, the rule ``apps/public/bulletin_panels.py``
    uses for its lead problem card. ``BulletinState`` sorts its problems by
    type, so the order has to come from the render model.

    Args:
        render_model: A stored ``Bulletin.render_model``, or None.

    Returns:
        The first problem type that names a hazard, or "" for none.

    """
    for trait in (render_model or {}).get("traits") or []:
        for problem in trait.get("problems") or []:
            problem_type = problem.get("problem_type") or ""
            if problem_type and problem_type not in NEUTRAL_PROBLEMS:
                return str(problem_type)
    return ""


def lead_problem(state: BulletinState, lead_type: str = "") -> str:
    """
    Write a state's lead problem and where it is ("Wind slab on N above 2,400 m").

    Args:
        state: A bulletin state.
        lead_type: The bulletin's lead problem type (:func:`lead_problem_type`).
            When empty, or not among the state's problems, the state's
            first problem stands in.

    Returns:
        The capitalised problem name and :func:`where` it is, or "" when the
        state names no problem.

    """
    if not state.problems:
        return ""
    first = state.problem(lead_type) if lead_type else None
    first = first or state.problems[0]
    return problem_name(first.problem_type, capital=True) + where(first)


def _email_row(
    label: str, change: BulletinChange, lead_type: str
) -> dict[str, str | int]:
    """Return one email row: a place, or one region of a place crossing several."""
    current = change.current
    return {
        "label": label,
        "level": current.level,
        "figure": level_figure(current),
        "word": level_word(current),
        "problem": lead_problem(current, lead_type),
        "trend": trend(change),
        "level_class": current.rating if current.level else "",
    }


def email_rows(places: list[PlaceAlert]) -> list[dict[str, str | int]]:
    """
    Return the alert email's rows, the places in :func:`place_order`.

    A place is one row; a place crossing several regions is a row per
    region, labelled "<place> · <region>", in its own order, as the
    landing page gives it a card per region. Every value is a string or an
    int, so the rows travel through the delivery task's JSON arguments as
    they are.

    Args:
        places: The places, at least one.

    Returns:
        Per row: ``label``; ``level`` (1–5, 0 unrated); ``figure``
        ("3+", "" unrated); ``word`` ("Considerable", "No rating");
        ``problem`` (:func:`lead_problem`); ``trend`` (:func:`trend`);
        and ``level_class``, the EAWS key the chip's colour is looked up by
        ("considerable", "" unrated).

    """
    rows: list[dict[str, str | int]] = []
    for place in sorted(places, key=place_order):
        if len(place.regions) > 1:
            rows.extend(
                _email_row(f"{place.label} · {r.name}", r.change, r.lead_problem)
                for r in place.regions
            )
        else:
            rows.append(_email_row(place.label, place.change, place.lead_problem))
    return rows


def email_preheader(rows: list[dict[str, str | int]], release_line: str) -> str:
    """
    Write the inbox preview line, led by the first place in order.

    "Considerable (3) in Verbier, up from Moderate. SLF released it at 16:00."
    The level's move is named only when it went up or down; a row from a
    task queued before 2026-12-06 may still carry "no change", left out.

    Args:
        rows: The email's rows (:func:`email_rows`), at least one.
        release_line: Who released it and when, as a sentence, or "".

    Returns:
        The preview line.

    """
    first = rows[0]
    word, figure = str(first["word"]), str(first["figure"])
    values = {
        "level": f"{word} ({figure})" if figure else word,
        "place": first["label"],
        "trend": first["trend"],
    }
    moved = bool(first["trend"]) and first["trend"] != _("no change")
    lead = (
        _("%(level)s in %(place)s, %(trend)s.") % values
        if moved
        else _("%(level)s in %(place)s.") % values
    )
    return f"{lead} {release_line}".strip()


def landing_url() -> str:
    """
    Return the page every alert opens: the Today page (SNOW-1497).

    Undated, because the page applies the alert's own rule: it opens on the
    next day once any place the person follows has that day's bulletin, so
    an alert opened that evening shows the day it was about, and one opened
    later shows the day it is opened on.

    Returns:
        ``/today/``.

    """
    return reverse("public:today")


def alert_message(
    places: list[PlaceAlert],
    today: datetime.date,
    snow: list[SnowAlert] | None = None,
    country: str = "",
) -> AlertMessage:
    """
    Render the places that fired for one account in one country into one message.

    The push names the country, the day and the places, then when they
    were released (SNOW-1622, after SNOW-1550); the email names the same in
    its subject and gives every place a row (SNOW-1552). The rest of the
    detail lives on the page it opens. A reissue says the same, with its
    own time.

    New snow (SNOW-1575) joins the same message: with bulletin places, as
    a short clause leading the body ("35 cm at Verbier by Saturday · …",
    before the places, so the phone's rewrite of the time keeps it) and a
    line per place in the email; alone, as :func:`snow_message`.

    Args:
        places: The bulletin places.
        today: The local date the message is sent on (unused; kept so
            callers pass the same pair as before).
        snow: The powder places, if any.
        country: The places' ISO 3166-1 alpha-2 country (SNOW-1622); ""
            words the message without one.

    Returns:
        The message.

    Raises:
        ValueError: When there are neither places nor snow.

    """
    snows = list(snow or [])
    if not places:
        if snows:
            return snow_message(snows)
        raise ValueError("alert_message needs at least one place")
    title, body, lead, issued_at, template = push_copy(places, country)
    if snows:
        clause = snow_clause(snows)
        body, lead = f"{clause} · {body}", f"{clause} · {lead}"
        if template:
            template = f"{clause} · {template}"
    releases = [r for p in places for r in p.releases]
    rows = email_rows(places)
    return AlertMessage(
        title=title,
        body=body,
        url=landing_url(),
        places=tuple(places),
        body_lead=lead,
        issued_at=issued_at,
        body_template=template,
        country=country,
        email_title=title,
        email_body=provider_phrase(releases) if _provider_names(releases) else "",
        email_subject=email_subject(places, country),
        email_rows=tuple(rows),
        email_day=weekday(min(p.target_date for p in places)),
        level=max(
            [int(row["level"]) for row in rows] + [s.level for s in snows],
        ),
        snow=tuple(snows),
        email_snow_rows=tuple(email_snow_rows(snows)),
    )
