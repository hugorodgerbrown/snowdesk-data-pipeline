"""
apps/bulletins/services/alerts.py — Who is told what, and when (SNOW-942).

The send step of bulletin alerts. For each account with alerts on, for each
of its alert places (region pins and saved resorts, every day; a saved trip,
on its own day only — SNOW-947), for today and tomorrow, it compares the
authoritative bulletin's state (A1) against what the send log last recorded,
decides, bundles the places that fired into one message per country (A3;
SNOW-1622) and delivers each by push and, as the fallback, email.

**The decision** (:func:`decide`, pure, shared with the replay harness):

- The log's latest row for the day has the same fingerprint → nothing.
- No row, and the day is tomorrow → the establishing issue. Compared with
  today's bulletin: ``NEW_BULLETIN`` sends; ``CHANGES`` sends only when
  something moved and otherwise logs ``SKIPPED``. With no bulletin today
  it is the first of a run: "Bulletins are back".
- No row, and the day is today → sent like an establishing issue only if
  alerts were on before the day began; otherwise ``BASELINE``, logged
  silently so the first message is about the next change rather than a
  day the person is already in.
- A row with another fingerprint → an update. Both modes send, unless
  nothing a reader would notice moved, which logs ``SKIPPED``.
- Today and tomorrow both firing for one place → only tomorrow is in the
  message; today is logged ``SKIPPED``.
- **A trip's day always gets its establishing issue**, in ``CHANGES`` mode
  too (Hugo, 2026-10-30): the evening before a saved trip, the person is
  told the day's level and problems whether or not they moved. Updates on
  the day itself still need a change.

**A trip is one place** (SNOW-945, Hugo 2026-10-31), covering every region
its route crosses. A one-region trip folds into a pin on its region as
before. A trip crossing several regions stays its own place, named for the
trip and opening the trip page, even when one of its regions is pinned: the
two are different doors, so that region can appear twice in a bundle. The
send log stays one row per account, region and day; a multi-region trip is
decided region by region, and the trip place fires when any of them does.

**Night hold.** Nothing is evaluated 22:00–06:30 Europe/Zurich, so an
issue landing overnight is picked up by the first run of the morning.

**One message per country** (SNOW-1622). A bulletin alert is about one
country: the sending rows are grouped by their region's country
(``MajorRegion.country``), each group is one :class:`CountryMessage`, in
release order, and a trip crossing two countries is a place in each. Powder
places are not split: they ride the run's first message, so an account
still gets at most one powder message a day, or go alone when no bulletin
message sends.

**Delivery.** :func:`deliver` writes the rows ``PENDING`` and queues one
worker per message (:func:`_worker_deliver_alert`), which pushes to every
active subscription and then decides email from what actually happened:
ALWAYS emails anyway, FALLBACK emails when no push was trusted (none
active, every one failed — a 410 from an expired device included — or
every device that took one still owes a receipt for its last alert,
SNOW-1494), NEVER never does, and only ever to a verified address. The rows then
become ``SENT``, or ``FAILED`` when nothing reached the person. A FAILED
row is not "told": the next run compares against the last row that was,
and sends again. A message with no possible channel at all is logged
``SKIPPED`` so the state still advances.

A ``PENDING`` row counts as told only until it is :data:`STALE_PENDING`
old; after that its worker is presumed lost and the next run sends again
(SNOW-1362). Each run claims its rows under the send log's unique key and
one claim time: a row another run holds fresh ``PENDING`` is lost to it,
so two overlapping runs send one alert once, and the worker sends for and
settles only rows still carrying its claim. A device or the mail server
raising is that channel failing; a worker that crashes part-way still
settles its rows from what had already gone.

**The gate** (SNOW-1491). Most hourly runs find nothing new, so the
command evaluates only the accounts :func:`accounts_to_evaluate` names
since :func:`last_evaluated_at`, the start of the last run that evaluated:
those following a region whose bulletin changed, those with an alert to
retry, those who saved or changed a place, and those who turned alerts on.
With none, the run is skipped. Anyone passed by would have been evaluated
to the answer they were already given.

**Powder alerts** (SNOW-1575). The same run tells an account when a real
snowfall is about to hit one of its places: 20 cm or more in the next 48
hours (``SnowOutlook``) with the snow starting within a day, in the two
latest forecast updates both. The places are the alert places (a saved
resort at its own point, Mid then Top then Base then its pin, SNOW-1638), the dropped
pins with their switch on (``FavouriteQuerySet.powder_pins``, read at their
nearest forecast) and a saved trip's regions on today and tomorrow, each
read at a forecast point. One ``PowderAlert`` row per (account, forecast
point, event): an event is known by its onset, sends once, and sends again
only when the total grows by half or the snow is due six hours earlier.
The snow joins the run's one message; with no bulletin alert it is a
message of its own. ``PowderSendDay`` holds an account to one powder
message a day, and is claimed before any powder row, so two overlapping
runs never both send one
(``docs/decisions/powder-alerts-ride-the-bulletin-run.md``).

Rows are written only with ``commit=True``; without it the run reports what
it would send.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.urls import reverse
from django.utils import timezone
from django.utils.text import Truncator
from django.utils.translation import gettext as _
from django_tasks import task

from apps.accounts.models import Account
from apps.accounts.push_service import dispatch_push
from apps.accounts.services.alert_email import send_alert_email
from apps.bulletins.models import (
    SEASON_GAP_DAYS,
    Bulletin,
    BulletinAlert,
    PowderAlert,
    PowderSendDay,
    RegionBulletin,
    RegionDayRating,
)
from apps.bulletins.services.alert_wording import (
    ALERT_TZ,
    AlertKind,
    AlertMessage,
    PlaceAlert,
    RegionAlert,
    Release,
    SnowAlert,
    alert_message,
    lead_problem_type,
    snow_line,
    snow_title,
)
from apps.bulletins.services.bulletin_change import (
    BulletinChange,
    BulletinState,
    summarise_change,
)
from apps.bulletins.services.push_delivery import Delivery, delivery_for
from apps.core.models import CommandRun
from apps.favourites.models import Favourite
from apps.ingest.public import state_of
from apps.locations.models import Location, ResortLocation
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.track_regions import (
    resolve_track_regions,
    track_regions,
)
from apps.trips.models import Trip, TripParticipant
from apps.weather.models import SnowOutlook, Weather
from apps.weather.services.nearest import forecast_candidates, nearest_candidate
from apps.weather.services.resort_weather_request import request_resort_weather

if TYPE_CHECKING:
    from django.contrib.auth.models import User


logger = logging.getLogger(__name__)

NIGHT_STARTS = datetime.time(22, 0)
NIGHT_ENDS = datetime.time(6, 30)

# A PENDING row older than this has lost its worker (a crash, a deploy, a
# dropped task): it no longer counts as told, and the next run may claim
# it again (SNOW-1362). Far longer than any delivery takes.
STALE_PENDING = datetime.timedelta(minutes=30)

# The powder alert's rules (SNOW-1575; Hugo, 2026-11-27): the least snow
# in the 48-hour outlook, and how soon it must start.
POWDER_MIN_CM: float = 20.0
POWDER_ONSET_WITHIN = datetime.timedelta(hours=24)
# A place's newest outlook older than this (two fetch cycles) is too stale
# to alert on: the weather fetch has stopped.
POWDER_OUTLOOK_MAX_AGE = datetime.timedelta(hours=12)
# A forecast belongs to an open event whose logged onset is this close to
# its own; an event closes this long after its logged onset.
POWDER_EVENT_MATCH = datetime.timedelta(hours=24)
POWDER_EVENT_OPEN_FOR = datetime.timedelta(hours=48)
# An event sends again when its total grows to this times the last told, or
# its onset moves this much earlier.
POWDER_RESEND_GROWTH: float = 1.5
POWDER_RESEND_EARLIER = datetime.timedelta(hours=6)
# An outlook whose onset is within this of its fetch (or already past) is
# snow already falling: it continues an open event and never opens one.
POWDER_FALLING_WITHIN = datetime.timedelta(hours=1)

_KIND_TO_ROW: dict[AlertKind, str] = {
    "new": BulletinAlert.Kind.NEW,
    "update": BulletinAlert.Kind.UPDATE,
    "season_start": BulletinAlert.Kind.SEASON_START,
}


def local_now(now: datetime.datetime) -> datetime.datetime:
    """Return ``now`` in the alert time zone."""
    return now.astimezone(ALERT_TZ)


def in_night_hold(now: datetime.datetime) -> bool:
    """
    Return True when ``now`` falls in the overnight hold.

    Args:
        now: An aware datetime.

    Returns:
        True between 22:00 and 06:30 Europe/Zurich.

    """
    t = local_now(now).time()
    return t >= NIGHT_STARTS or t < NIGHT_ENDS


# ---------------------------------------------------------------------------
# Places
# ---------------------------------------------------------------------------


@dataclass
class AlertPlace:
    """One place an account follows, with the name it knows it by.

    ``trip_url`` is set when a saved trip is (one of) the reasons: the
    alert then links to the trip page rather than the map.

    ``region`` is the place's region — the first in route order for a trip.
    ``regions`` is set only for a trip crossing several regions (SNOW-945):
    every one, in route order, and the place covers them all.
    """

    region: MicroRegion
    labels: list[str] = field(default_factory=list)
    trip_url: str = ""
    regions: list[MicroRegion] = field(default_factory=list)
    # Each trip name's own page, so a page listing names one by one opens
    # the right trip for each (two trips in one region are one place).
    label_urls: dict[str, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """Return the place's name ("Verbier" or "Verbier, Bruson")."""
        return ", ".join(self.labels) or self.region.name

    @property
    def covered(self) -> list[MicroRegion]:
        """Return every region the place covers, in route order."""
        return self.regions or [self.region]

    @property
    def key(self) -> str:
        """Return what identifies the place within one run.

        A region's pk for a one-region place, and the trip page for a trip
        crossing several, which is its own place even beside a pin.
        """
        if len(self.covered) > 1:
            return f"trip:{self.trip_url}"
        return f"region:{self.region.pk}"


def account_places(user: User, *, alerts_only: bool = True) -> list[AlertPlace]:
    """
    Return the regions a user's alert places cover, one entry per region.

    A saved resort is known by the resort's name and alerts for its region;
    a region pin by its own name or the region's. Two places in one region
    are one entry with both names, so the region is reported once.

    Args:
        user: The account's user.
        alerts_only: Only the places whose alert switch is on, which is who
            gets alerted. The Today page (SNOW-1497) passes False: it lists
            every place the person follows, switch on or off.

    Returns:
        The places, ordered by label.

    """
    followed = Favourite.objects.for_user(user)
    followed = followed.alert_places() if alerts_only else followed.alertable()
    # The region's major region too: each place's country groups the run's
    # messages (SNOW-1622, country_of).
    favourites = followed.select_related(
        "region__subregion__major", "resort__region__subregion__major"
    ).order_by("created_at")
    return favourite_places(favourites)


def favourite_places(favourites: Iterable[Favourite]) -> list[AlertPlace]:
    """
    Return the regions some favourites cover, one entry per region.

    Args:
        favourites: Region pins and saved resorts, oldest first, with their
            regions joined; nothing else has a region to report.

    Returns:
        The places, ordered by label.

    """
    by_region: dict[int, AlertPlace] = {}
    for fav in favourites:
        if fav.resort is not None and fav.resort.region is not None:
            region, label = fav.resort.region, fav.resort.name
        elif fav.region is not None:
            region, label = fav.region, fav.name or fav.region.name
        else:  # pragma: no cover — alert_places() excludes this
            continue
        place = by_region.setdefault(region.pk, AlertPlace(region=region))
        if label not in place.labels:
            place.labels.append(label)
    return sorted(by_region.values(), key=lambda p: p.label)


def trip_places(user: User, day: datetime.date) -> list[AlertPlace]:
    """
    Return the places a user's saved trips on one day make (SNOW-947, SNOW-945).

    The regions are every one the route crosses (``track_regions``), the
    rule the trip page and the Plan page use, so the alert covers what the
    trip page shows. A trip crossing one region is a place in that region,
    and two such trips in one region are one place with both names. A trip
    crossing several is one place of its own, covering all of them in
    route order. A track outside every region adds nothing. Every account
    that saved the trip counts, organiser or not; nobody is told who else
    holds it.

    Args:
        user: The account's user.
        day: The day the trips are dated.

    Returns:
        The places, labelled by trip name, ordered by label.

    """
    by_key: dict[str, AlertPlace] = {}
    trips = Trip.objects.for_user(user).filter(date=day).order_by("start_time")
    for trip in trips.only("uuid", "name", "route_name", "points", "crossed_regions"):
        regions = track_regions(trip.crossed_regions, trip.points)
        if not regions:
            continue
        url = reverse("trips:detail", kwargs={"uuid": trip.uuid})
        candidate = AlertPlace(
            region=regions[0], regions=regions if len(regions) > 1 else []
        )
        candidate.trip_url = url
        place = by_key.setdefault(candidate.key, candidate)
        if trip.display_name and trip.display_name not in place.labels:
            place.labels.append(trip.display_name)
            place.label_urls[trip.display_name] = url
        place.trip_url = place.trip_url or url
    return sorted(by_key.values(), key=lambda p: p.label)


def places_on(pins: list[AlertPlace], trips: list[AlertPlace]) -> list[AlertPlace]:
    """
    Return one day's places: every pin, with that day's trips folded in.

    A one-region trip in a region the person already pins is one place
    with both names, so the send log (one row per account, region and day)
    and the message carry it once. A trip crossing several regions is
    never folded: its door is the trip page (SNOW-945).

    Args:
        pins: ``account_places`` — the every-day places.
        trips: ``trip_places`` for the day.

    Returns:
        The day's places, ordered by label.

    """
    by_key = {
        p.key: replace(p, labels=list(p.labels), label_urls=dict(p.label_urls))
        for p in pins
    }
    for trip in trips:
        place = by_key.get(trip.key)
        if place is None:
            by_key[trip.key] = trip
            continue
        place.labels.extend(lbl for lbl in trip.labels if lbl not in place.labels)
        place.label_urls.update(trip.label_urls)
        place.trip_url = trip.trip_url
    return sorted(by_key.values(), key=lambda p: p.label)


def today_target(places: list[AlertPlace], as_of: datetime.date) -> datetime.date:
    """
    Return the day the Today page opens on (SNOW-1497).

    The next day once any place covers a region with a bulletin for it,
    which is after its evening release, and ``as_of`` until then. One
    region is enough: the places still waiting keep their cards and say so.

    Args:
        places: The places for the next day (pins and that day's trips).
        as_of: The day taken as today.

    Returns:
        ``as_of`` or the day after it.

    """
    next_day = as_of + datetime.timedelta(days=1)
    for place in places:
        for region in place.covered:
            if authoritative_bulletin(region, next_day) is not None:
                return next_day
    return as_of


# ---------------------------------------------------------------------------
# Bulletin state for a region and day
# ---------------------------------------------------------------------------


def authoritative_bulletin(region: MicroRegion, day: datetime.date) -> Bulletin | None:
    """
    Return the bulletin authoritative for a region on a day, or None.

    Args:
        region: The micro-region.
        day: The day forecast.

    Returns:
        ``RegionDayRating.source_bulletin`` for that pair.

    """
    rating = (
        RegionDayRating.objects.filter(region=region, date=day)
        .select_related("source_bulletin")
        .first()
    )
    return rating.source_bulletin if rating is not None else None


def had_bulletin_in_season(region: MicroRegion, day: datetime.date) -> bool:
    """
    Return whether a region had a bulletin in the season gap before a day.

    Args:
        region: The micro-region.
        day: The first day after the gap being judged (the day before the
            bulletin's own).

    Returns:
        True when any day in the ``SEASON_GAP_DAYS`` before ``day`` has a
        rated row (``RegionDayRatingQuerySet.rated``): a provider's
        ``no_rating`` bulletin is no bulletin here, as it is to the map's
        and calendar's date windows (SNOW-1431).

    """
    return (
        RegionDayRating.objects.rated()
        .filter(
            region=region,
            date__gte=day - datetime.timedelta(days=SEASON_GAP_DAYS),
            date__lt=day,
        )
        .exists()
    )


def day_state(region: MicroRegion, day: datetime.date) -> BulletinState | None:
    """
    Return the alert state of a region's authoritative bulletin on a day.

    Args:
        region: The micro-region.
        day: The day forecast.

    Returns:
        The state, or None when there is no bulletin with a render model.

    """
    bulletin = authoritative_bulletin(region, day)
    if bulletin is None or not bulletin.render_model:
        return None
    # The state the service stored with the model (SNOW-1341).
    return state_of(bulletin.render_model)[0]


# ---------------------------------------------------------------------------
# The decision
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """What to do about one region and day for one account."""

    outcome: str
    kind: AlertKind
    change: BulletinChange
    compared_to: datetime.date | None

    @property
    def sends(self) -> bool:
        """Return True when the decision is to tell the account."""
        return self.outcome == BulletinAlert.Outcome.SENT


def decide(
    *,
    mode: str,
    day: datetime.date,
    today: datetime.date,
    current: BulletinState,
    logged: BulletinState | None,
    has_row: bool,
    previous_day: BulletinState | None,
    enabled_before_day: bool,
    trip_day: bool = False,
    rated_in_season: bool = False,
) -> Decision:
    """
    Decide what one new state for one region and day means for one account.

    Call only when the state's fingerprint differs from the log's latest
    for the day (or there is no row).

    Args:
        mode: ``Account.NotifyWhen`` value (not OFF).
        day: The day the bulletin forecasts.
        today: The local date of the run.
        current: The state now authoritative.
        logged: The state the log's latest row recorded, if readable.
        has_row: Whether the log holds any row for this day.
        previous_day: The state authoritative for the day before ``day``.
        enabled_before_day: Whether alerts were on before ``day`` began.
        trip_day: Whether the person has a saved trip on ``day``; its
            establishing issue then sends in ``CHANGES`` mode too.
        rated_in_season: Whether the region had a bulletin in the
            ``SEASON_GAP_DAYS`` before ``previous_day``. With no bulletin
            yesterday, it tells a resumption ("Bulletins are back.") from
            the first bulletin of the winter (SNOW-1356).

    Returns:
        The decision.

    """
    sent, skipped = BulletinAlert.Outcome.SENT, BulletinAlert.Outcome.SKIPPED
    if has_row:
        change = summarise_change(logged, current)
        # Every new bulletin tells any reissue that reads differently from
        # what was last told (Hugo, 2026-11-16: SLF's unscheduled morning
        # update went untold). Only when something changes tells a moved
        # level or a problem added or removed; a shifted aspect or band is
        # logged and not told. An unreadable logged state is never told, so
        # a state-version bump cannot alert everyone.
        reads_differently = (
            logged is not None and logged.fingerprint() != current.fingerprint()
        )
        if mode == Account.NotifyWhen.NEW_BULLETIN:
            outcome = sent if reads_differently else skipped
        else:
            outcome = sent if change.is_notable else skipped
        return Decision(outcome, "update", change, day)

    compared_to = day - datetime.timedelta(days=1)
    if day <= today and not enabled_before_day:
        return Decision(
            BulletinAlert.Outcome.BASELINE,
            "new",
            summarise_change(previous_day, current),
            compared_to,
        )
    if previous_day is None:
        # A gap within the season is a resumption, sent as a new bulletin
        # with nothing to compare against; only the first is a season start.
        kind: AlertKind = "new" if rated_in_season else "season_start"
        return Decision(sent, kind, summarise_change(None, current), None)
    change = summarise_change(previous_day, current)
    if mode == Account.NotifyWhen.CHANGES and not change.is_notable and not trip_day:
        return Decision(skipped, "new", change, compared_to)
    return Decision(sent, "new", change, compared_to)


# ---------------------------------------------------------------------------
# One account
# ---------------------------------------------------------------------------


@dataclass
class PendingRow:
    """A send-log row waiting for its message."""

    place: AlertPlace
    day: datetime.date
    bulletin: Bulletin
    state: BulletinState
    decision: Decision
    # The state's fingerprint as the service stored it (SNOW-1341); the
    # send log's key, so the row is written under the value it was
    # compared on.
    fingerprint: str = ""
    # The region this row decides: the place's own, or one of a
    # multi-region trip's (SNOW-945). The send log is keyed on it.
    region: MicroRegion | None = None

    @property
    def log_region(self) -> MicroRegion:
        """Return the region the row is logged under."""
        return self.region if self.region is not None else self.place.region


@dataclass(frozen=True)
class CountryMessage:
    """One message of a run: the alert for one country (SNOW-1622).

    Attributes:
        country: The ISO 3166-1 alpha-2 code ("CH"), or "" for a message of
            powder alone, which no country owns.
        message: Its words.

    """

    country: str
    message: AlertMessage

    def to_string(self) -> str:
        """Return the message in one line, its title only (no places)."""
        return f"{self.country or '-'}: {self.message.title}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass
class AccountRun:
    """What one run did for one account."""

    account: Account
    rows: list[PendingRow] = field(default_factory=list)
    # One per country, in release order (SNOW-1622); after deliver, the
    # ones actually queued.
    messages: list[CountryMessage] = field(default_factory=list)
    # The local send date the message was worded for; deliver re-words a
    # partly claimed bundle on the same day (SNOW-1362).
    today: datetime.date | None = None
    # When the run read the send log, by the wall clock updated_at is
    # stamped with: a row written after it is another run's (SNOW-1362).
    evaluated_at: datetime.datetime | None = None
    push_count: int = 0
    emailed: bool = False
    # The powder places that send (SNOW-1575).
    powder: list[PowderRow] = field(default_factory=list)

    @property
    def sending(self) -> list[PendingRow]:
        """Return the rows that become the messages."""
        return [r for r in self.rows if r.decision.sends]

    @property
    def message(self) -> AlertMessage | None:
        """Return the run's first message, or None when nothing sends."""
        return self.messages[0].message if self.messages else None


def _one_day_per_place(rows: list[PendingRow]) -> None:
    """
    Keep only the latest sending day for each place, in place.

    When today and tomorrow both fire for one place (alerts just turned on,
    or a same-day update landing with the evening issue), the message names
    tomorrow; today is logged SKIPPED so it is not announced later either.

    Args:
        rows: The run's rows.

    """
    latest: dict[str, datetime.date] = {}
    for row in rows:
        if row.decision.sends:
            key = row.place.key
            latest[key] = max(latest.get(key, row.day), row.day)
    for row in rows:
        if row.decision.sends and row.day < latest[row.place.key]:
            row.decision = replace(row.decision, outcome=BulletinAlert.Outcome.SKIPPED)


def forecast_new_snow(
    region: MicroRegion, day: datetime.date, today: datetime.date
) -> float | None:
    """
    Return the new snow forecast for a region's day, as known today (SNOW-944).

    Read from the row for that day at the region's centroid location: one
    row per day, refined by every fetch until the day passes (SNOW-1337), so
    a later day's row holds what the weather sheet says about it now. A past
    day is never read.

    Args:
        region: The micro-region.
        day: The bulletin's day.
        today: The local send date.

    Returns:
        The snowfall in cm, or None with no centroid, no row or a past day.

    """
    if region.centroid_location_id is None or day < today:
        return None
    row = (
        Weather.objects.filter(location_id=region.centroid_location_id, observed_on=day)
        .only("snowfall_sum")
        .first()
    )
    return row.snowfall_sum if row is not None else None


# ---------------------------------------------------------------------------
# Powder: new snow about to fall at a place (SNOW-1575)
# ---------------------------------------------------------------------------


@dataclass
class PowderPlace:
    """
    One forecast point an account's places are read at, for new snow.

    ``region`` names the danger (the first place's region; None for a
    dropped pin outside every region). ``url`` is where the alert links:
    the trip page for a trip, the forecast point's page otherwise.
    """

    location_id: int
    labels: list[str] = field(default_factory=list)
    region: MicroRegion | None = None
    url: str = ""
    on_trip: bool = False

    @property
    def label(self) -> str:
        """Return the place's name ("Verbier" or "Verbier, Bruson")."""
        return ", ".join(self.labels)


@dataclass
class PowderRow:
    """A powder place that sends this run, and the event it belongs to."""

    place: PowderPlace
    total_cm: float
    onset_at: datetime.datetime
    snow: SnowAlert
    # The open event the forecast matched, or None for a new one.
    event: PowderAlert | None = None


def _pin_locations(
    pins: list[tuple[int, float, float]], day: datetime.date
) -> dict[int, int]:
    """
    Return the forecast point each dropped pin borrows (``nearest_forecast``).

    One scan of the day's candidates and one query for their locations,
    however many pins.

    Args:
        pins: ``(key, latitude, longitude)`` per pin.
        day: The day whose rows count.

    Returns:
        ``{key: location pk}``; a pin with no candidate is absent.

    """
    if not pins:
        return {}
    candidates = forecast_candidates(day)
    chosen: dict[int, int] = {}
    for key, lat, lon in pins:
        best = nearest_candidate(lat, lon, candidates)
        if best is not None:
            chosen[key] = best[0].pk
    locations = dict(
        Weather.objects.filter(pk__in=set(chosen.values())).values_list(
            "pk", "location_id"
        )
    )
    return {key: locations[pk] for key, pk in chosen.items() if pk in locations}


def _add_powder_place(
    by_location: dict[int, PowderPlace],
    location_id: int | None,
    labels: list[str],
    region: MicroRegion | None,
    url: str = "",
    on_trip: bool = False,
) -> None:
    """Add a place read at ``location_id``, merging into one already there."""
    if location_id is None:
        return
    place = by_location.setdefault(location_id, PowderPlace(location_id))
    place.labels.extend(lbl for lbl in labels if lbl not in place.labels)
    place.region = place.region or region
    place.url = place.url or url
    place.on_trip = place.on_trip or on_trip


def _add_dropped_pins(
    by_location: dict[int, PowderPlace], user: User, today: datetime.date
) -> None:
    """Add the user's powder pins, each at the forecast point it borrows."""
    dropped = list(
        Favourite.objects.for_user(user)
        .powder_pins()
        .select_related("location", "region")
        .order_by("created_at")
    )
    borrowed = _pin_locations(
        [
            (fav.pk, fav.location.latitude, fav.location.longitude)
            for fav in dropped
            if fav.location is not None
        ],
        today,
    )
    for fav in dropped:
        _add_powder_place(
            by_location,
            borrowed.get(fav.pk),
            [fav.name or _("Unnamed pin")],
            fav.region,
        )


def _link_powder_places(by_location: dict[int, PowderPlace]) -> None:
    """Link each place without a trip page to its forecast point's page."""
    short_ids = dict(
        Location.objects.filter(pk__in=by_location).values_list("pk", "short_id")
    )
    for place in by_location.values():
        short_id = short_ids.get(place.location_id)
        if not place.url and short_id:
            place.url = reverse(
                "public:location_weather", kwargs={"short_id": short_id}
            )


# The roles a saved resort's powder alert reads, in the order tried
# (SNOW-1638): the skiable mountain, then the village. Any point of the
# resort's own beats its region's centroid, which may be nowhere near it
# (Hugo, 2026-12-08: "Base or not, it's the right place at least"). After
# the links comes the resort's pin (``Resort.location``), then the centroid.
POWDER_RESORT_ROLES: tuple[str, ...] = (
    ResortLocation.ROLE.MID,
    ResortLocation.ROLE.TOP,
    ResortLocation.ROLE.BASE,
)


def _resort_powder_points(resort_ids: set[int]) -> dict[int, int]:
    """
    Return the forecast point each resort's powder alert is read at (SNOW-1638).

    The resort's Mid-mountain link, else its Top, else its Base; within a
    role the primary link first, then by name (the resort page's order).
    A resort with none of those is read at its pin (``Resort.location``).
    Only a fetched (``active()``) location counts, since only a fetched
    point has a ``SnowOutlook``. Two queries, however many resorts.

    Args:
        resort_ids: ``regions.Resort`` primary keys.

    Returns:
        ``{resort pk: location pk}``; a resort with no fetched point of its
        own is absent, and is read at its region's centroid instead.

    """
    if not resort_ids:
        return {}
    rank = {role: i for i, role in enumerate(POWDER_RESORT_ROLES)}
    links = (
        ResortLocation.objects.filter(
            resort_id__in=resort_ids,
            role__in=POWDER_RESORT_ROLES,
            location__in=Location.objects.active(),
        )
        .order_by("-is_primary", "location__name")
        .values_list("resort_id", "role", "location_id")
    )
    best: dict[int, tuple[int, int]] = {}
    for resort_id, role, location_id in links:
        chosen = best.get(resort_id)
        if chosen is None or rank[role] < chosen[0]:
            best[resort_id] = (rank[role], location_id)
    points = {resort_id: location_id for resort_id, (_r, location_id) in best.items()}
    pins = Resort.objects.filter(
        pk__in=resort_ids - points.keys(), location__in=Location.objects.active()
    ).values_list("pk", "location_id")
    points.update({resort_id: location_id for resort_id, location_id in pins})
    return points


def request_saved_resort_weather(*, commit: bool) -> int:
    """
    Fetch weather at every saved resort's own points, once (SNOW-1638).

    A listed resort (``curated`` False) gets weather of its own only when a
    reader opens it (SNOW-1628), so a resort saved without being opened
    would be read at its region's centroid. Each listed, unretired resort
    someone gets alerts for has its Mid, Top and Base links and its pin
    requested through ``request_resort_weather``, which stamps a point once
    and enqueues its fetch. The cost stays bounded by what people save.

    Args:
        commit: Stamp and enqueue when True; otherwise only count.

    Returns:
        The points stamped, or that would be.

    """
    resorts = Resort.objects.filter(
        curated=False,
        retired_at__isnull=True,
        pk__in=Favourite.objects.alert_places().values("resort_id"),
    )
    points = Location.objects.filter(weather_requested_at__isnull=True).filter(
        Q(pinned_resorts__in=resorts)
        | Q(
            resort_locations__resort__in=resorts,
            resort_locations__role__in=POWDER_RESORT_ROLES,
        )
    )
    pending = set(points.values_list("pk", flat=True))
    if not commit or not pending:
        return len(pending)
    owners: dict[int, set[int]] = {}
    for resort_id, location_id in Resort.objects.filter(
        pk__in=resorts, location__in=pending
    ).values_list("pk", "location_id"):
        owners.setdefault(resort_id, set()).add(location_id)
    for resort_id, location_id in ResortLocation.objects.filter(
        resort__in=resorts, role__in=POWDER_RESORT_ROLES, location__in=pending
    ).values_list("resort_id", "location_id"):
        owners.setdefault(resort_id, set()).add(location_id)
    stamped = 0
    locations = Location.objects.in_bulk({pk for pks in owners.values() for pk in pks})
    for resort in Resort.objects.filter(pk__in=owners).order_by("pk"):
        stamped += request_resort_weather(
            resort, [locations[pk] for pk in sorted(owners[resort.pk])]
        )
    return stamped


@dataclass
class SavedPoints:
    """A user's alert places split by where powder reads them (SNOW-1638).

    ``moved`` holds the saved resorts read at a point of their own;
    ``stays`` the names of every other place, read at its region's
    centroid. Both are keyed on the region's pk, in save order. Built from
    each favourite, not from merged labels, so a region pin that shares a
    resort's name still keeps its centroid.
    """

    moved: dict[int, list[tuple[str, int]]] = field(default_factory=dict)
    stays: dict[int, list[str]] = field(default_factory=dict)


def _saved_resort_points(user: User) -> SavedPoints:
    """
    Return the user's alert places, split by where powder reads them.

    Args:
        user: The account's user.

    Returns:
        The :class:`SavedPoints`.

    """
    saved = list(
        Favourite.objects.for_user(user)
        .alert_places()
        .select_related("resort", "region")
        .order_by("created_at")
    )
    points = _resort_powder_points(
        {fav.resort.pk for fav in saved if fav.resort is not None}
    )
    out = SavedPoints()
    for fav in saved:
        resort = fav.resort
        if resort is not None and resort.region_id is not None:
            location_id = points.get(resort.pk)
            if location_id is not None:
                out.moved.setdefault(resort.region_id, []).append(
                    (resort.name, location_id)
                )
            else:
                names = out.stays.setdefault(resort.region_id, [])
                if resort.name not in names:
                    names.append(resort.name)
        elif fav.region is not None:
            names = out.stays.setdefault(fav.region.pk, [])
            label = fav.name or fav.region.name
            if label not in names:
                names.append(label)
    return out


def _add_alert_pins(
    by_location: dict[int, PowderPlace], pins: list[AlertPlace], own: SavedPoints
) -> None:
    """
    Add the account's resorts and region pins (SNOW-1638).

    A saved resort with a point of its own is read there; the region's other
    places stay at its centroid, and a region all of whose places moved
    adds no centroid place.

    Args:
        by_location: The places so far, extended here.
        pins: ``account_places(user)``.
        own: The places split by where they are read.

    """
    for pin in pins:
        region_pk = pin.region.pk
        for name, location_id in own.moved.get(region_pk, []):
            _add_powder_place(by_location, location_id, [name], pin.region)
        labels = pin.labels
        if region_pk in own.moved:
            labels = own.stays.get(region_pk, [])
            if not labels:
                continue
        _add_powder_place(
            by_location,
            pin.region.centroid_location_id,
            labels or [pin.region.name],
            pin.region,
        )


def powder_places(
    user: User,
    today: datetime.date,
    pins: list[AlertPlace] | None = None,
    trips: list[AlertPlace] | None = None,
) -> list[PowderPlace]:
    """
    Return the forecast points an account's places are read at for new snow.

    A saved resort at its own point (:func:`_resort_powder_points`, SNOW-1638),
    or its region's centroid when it has none; region pins at their region's
    centroid; dropped pins with
    their switch on (``powder_pins``) at their nearest forecast, region or
    none; a saved trip of today or tomorrow at the centroid of each region
    its route crosses. Places read at one point are one, with every name.

    Args:
        user: The account's user.
        today: The local send date.
        pins: ``account_places(user)``, when the caller has it.
        trips: ``trip_places`` for today and tomorrow, when the caller has
            them.

    Returns:
        The places, in the order first met.

    """
    if pins is None:
        pins = account_places(user)
    if trips is None:
        trips = [
            p
            for day in (today, today + datetime.timedelta(days=1))
            for p in trip_places(user, day)
        ]
    by_location: dict[int, PowderPlace] = {}
    _add_alert_pins(by_location, pins, _saved_resort_points(user))
    for trip in trips:
        for region in trip.covered:
            _add_powder_place(
                by_location,
                region.centroid_location_id,
                trip.labels,
                region,
                trip.trip_url,
                on_trip=True,
            )
    _add_dropped_pins(by_location, user, today)
    _link_powder_places(by_location)
    return list(by_location.values())


def _qualifies(outlook: SnowOutlook, now: datetime.datetime) -> bool:
    """Return whether one outlook is a real snowfall about to start."""
    return (
        outlook.total_48h_cm is not None
        and outlook.total_48h_cm >= POWDER_MIN_CM
        and outlook.onset_at is not None
        and abs(outlook.onset_at - now) <= POWDER_ONSET_WITHIN
    )


def _main_levels(
    region_ids: set[int], days: set[datetime.date]
) -> dict[tuple[int, datetime.date], int]:
    """
    Return each region's main danger level on each day, in one query.

    Read from the authoritative bulletin's stored state, as
    :func:`day_state` reads it.

    Args:
        region_ids: ``MicroRegion`` primary keys.
        days: The days.

    Returns:
        ``{(region pk, day): level}``; a pair with no rated bulletin is
        absent.

    """
    if not region_ids or not days:
        return {}
    ratings = RegionDayRating.objects.filter(
        region_id__in=region_ids, date__in=days
    ).select_related("source_bulletin")
    levels: dict[tuple[int, datetime.date], int] = {}
    for rating in ratings:
        bulletin = rating.source_bulletin
        if bulletin is None or not bulletin.render_model:
            continue
        level = state_of(bulletin.render_model)[0].level
        if level:
            levels[(rating.region_id, rating.date)] = level
    return levels


def _snow_day(onset_at: datetime.datetime, today: datetime.date) -> datetime.date:
    """Return the day the snow is skied on: the onset's, or tomorrow at the earliest."""
    return max(onset_at.astimezone(ALERT_TZ).date(), today + datetime.timedelta(days=1))


def _snow_alert(
    place: PowderPlace,
    total_cm: float,
    onset_at: datetime.datetime,
    today: datetime.date,
    levels: dict[tuple[int, datetime.date], int],
) -> SnowAlert:
    """
    Return the wording's view of one powder place.

    The snow day is the onset's day, or tomorrow when the snow starts
    today: the first day it can be skied, whose bulletin the danger phrase
    compares with today's.

    Args:
        place: The place.
        total_cm: The total to tell.
        onset_at: When the snow starts.
        today: The local send date.
        levels: :func:`_main_levels` for the places' regions.

    Returns:
        The place's snow alert.

    """
    snow_day = _snow_day(onset_at, today)
    region = place.region
    return SnowAlert(
        label=place.label,
        total_cm=total_cm,
        snow_day=snow_day,
        onset_at=onset_at,
        url=place.url,
        on_trip=place.on_trip,
        in_region=region is not None,
        snow_day_level=levels.get((region.pk, snow_day), 0) if region else 0,
        today_level=levels.get((region.pk, today), 0) if region else 0,
    )


def _falling(outlook: SnowOutlook, now: datetime.datetime) -> bool:
    """Return whether an outlook's snow is already falling at ``now``."""
    onset = outlook.onset_at
    return onset is not None and (
        onset <= now or onset < outlook.fetched_at + POWDER_FALLING_WITHIN
    )


def _match_event(
    events: list[PowderAlert], onset_at: datetime.datetime, falling: bool
) -> PowderAlert | None:
    """
    Return the open event a qualifying forecast belongs to, or None.

    A forecast belongs to the open event whose logged onset is nearest its
    own, within ``POWDER_EVENT_MATCH``, whether or not its snow is falling,
    so an event whose snow came early still matches and can re-send. Snow
    already falling with no near event belongs to the latest open event
    that has already begun, however long ago: while a storm falls, each
    fetch's onset is its own first hour, so the onset slides forward and
    would drift out of the match window.

    Args:
        events: The location's open events for the account.
        onset_at: The forecast's onset.
        falling: Whether the snow is already falling (:func:`_falling`).

    Returns:
        The event.

    """
    near = [e for e in events if abs(e.onset_at - onset_at) <= POWDER_EVENT_MATCH]
    if near:
        return min(near, key=lambda e: abs(e.onset_at - onset_at))
    if falling:
        begun = [e for e in events if e.onset_at <= onset_at]
        return max(begun, key=lambda e: e.onset_at, default=None)
    return None


def _resends(
    event: PowderAlert,
    total: float,
    onset: datetime.datetime,
    stale_before: datetime.datetime,
) -> bool:
    """Return whether a matched event sends: never told, or grown or earlier."""
    told = event.outcome == PowderAlert.Outcome.SENT or (
        event.outcome == PowderAlert.Outcome.PENDING
        and event.updated_at >= stale_before
    )
    grew = total >= event.total_cm * POWDER_RESEND_GROWTH
    earlier = onset <= event.onset_at - POWDER_RESEND_EARLIER
    return not told or grew or earlier


def evaluate_powder(
    account: Account,
    now: datetime.datetime,
    places: list[PowderPlace],
    stale_before: datetime.datetime,
) -> list[PowderRow]:
    """
    Return the powder places that send for an account this run.

    A place qualifies when its two latest outlooks both forecast at least
    ``POWDER_MIN_CM`` with the snow starting within ``POWDER_ONSET_WITHIN``
    of the run; the total told is the lower of the two. It then belongs to
    an open event (:func:`_match_event`). Snow still to come with no event
    opens a new one, which sends; snow already falling with no event to
    continue sends nothing, because it is no longer about to fall, so a
    storm longer than an event stays open is never told twice. An event
    already told (``SENT``, or ``PENDING`` and fresh) sends again only when
    the total reached ``POWDER_RESEND_GROWTH`` times the last told, or the
    onset came ``POWDER_RESEND_EARLIER`` or more earlier; one never told
    (``FAILED``, or a stale ``PENDING``) sends again. A shrinking or
    collapsed forecast does not qualify, so it sends nothing and opens
    nothing. Nothing sends once the day's powder message has gone.

    Reads the outlooks, the events and the danger levels in one query each,
    however many places.

    Args:
        account: The account.
        now: The run's time.
        places: :func:`powder_places`.
        stale_before: A ``PENDING`` row last written before this is stale.

    Returns:
        The sending places.

    """
    today = local_now(now).date()
    if not places or (
        PowderSendDay.objects.filter(
            account=account, day=today, delivered=True
        ).exists()
    ):
        return []
    outlooks = SnowOutlook.objects.latest_two_by_location(p.location_id for p in places)
    qualifying = [
        (place, latest)
        for place in places
        if len(latest := outlooks.get(place.location_id, [])) == 2
        and all(_qualifies(o, now) for o in latest)
        and now - max(o.fetched_at for o in latest) <= POWDER_OUTLOOK_MAX_AGE
    ]
    if not qualifying:
        return []
    events: dict[int, list[PowderAlert]] = {}
    for open_event in PowderAlert.objects.filter(
        account=account, location_id__in=[p.location_id for p, _latest in qualifying]
    ).open_at(now, POWDER_EVENT_OPEN_FOR):
        events.setdefault(open_event.location_id, []).append(open_event)
    sending: list[tuple[PowderPlace, float, datetime.datetime, PowderAlert | None]] = []
    for place, latest in qualifying:
        total = min(o.total_48h_cm or 0.0 for o in latest)
        onset = latest[0].onset_at
        if onset is None:  # pragma: no cover — _qualifies needs an onset
            continue
        falling = _falling(latest[0], now)
        event = _match_event(events.get(place.location_id, []), onset, falling)
        if event is None and falling:
            continue
        if event is not None and not _resends(event, total, onset, stale_before):
            continue
        sending.append((place, total, onset, event))
    levels = _main_levels(
        {p.region.pk for p, *_ in sending if p.region is not None},
        {today} | {_snow_day(row[2], today) for row in sending},
    )
    return [
        PowderRow(
            place,
            total,
            onset,
            _snow_alert(place, total, onset, today, levels),
            event,
        )
        for place, total, onset, event in sending
    ]


def evaluate_account(account: Account, now: datetime.datetime) -> AccountRun:
    """
    Work out every row and the one message for an account, writing nothing.

    Args:
        account: An account with alerts on.
        now: The run's time.

    Returns:
        The account's run, with ``message`` set when anything sends.

    """
    run = AccountRun(account=account)
    local = local_now(now)
    today = local.date()
    run.today = today
    # timezone.now(), not ``now``: it is compared with rows' updated_at.
    run.evaluated_at = timezone.now()
    # ``now``, not timezone.now(): the command passes timezone.now(), so the
    # two agree in production, and tests can pin the stale window.
    stale_before = now - STALE_PENDING
    day_start = datetime.datetime.combine(today, datetime.time(0), tzinfo=ALERT_TZ)
    pins = account_places(account.user)
    trips = {
        day: trip_places(account.user, day)
        for day in (today, today + datetime.timedelta(days=1))
    }
    for day, day_trips in trips.items():
        for place, region in (
            (place, region)
            for place in places_on(pins, day_trips)
            for region in place.covered
        ):
            bulletin = authoritative_bulletin(region, day)
            if bulletin is None or not bulletin.render_model:
                continue
            # The state and fingerprint the service stored with the model
            # (SNOW-1341); computed only for a model older than version 10.
            current, fingerprint = state_of(bulletin.render_model)
            # A FAILED row reached nobody, so it is not what the person was
            # last told: compare against the row before it, and send again.
            # So with a PENDING row gone stale: its worker never settled it.
            untold = [BulletinAlert.Outcome.FAILED]
            if place.trip_url and day > today:
                # A trip's evening alert always sends, so a quiet day logged
                # SKIPPED for the pin before the trip was saved was not the
                # trip's alert: look past it to what was actually sent.
                untold.append(BulletinAlert.Outcome.SKIPPED)
            last = (
                BulletinAlert.objects.for_day(account.pk, region.pk, day)
                .exclude(
                    Q(outcome__in=untold)
                    | Q(
                        outcome=BulletinAlert.Outcome.PENDING,
                        updated_at__lt=stale_before,
                    )
                )
                .first()
            )
            if last is not None and last.fingerprint == fingerprint:
                continue
            enabled_at = account.alerts_enabled_at
            day_began = (
                day_start if day == today else day_start + datetime.timedelta(days=1)
            )
            yesterday = day - datetime.timedelta(days=1)
            previous = None if last is not None else day_state(region, yesterday)
            decision = decide(
                mode=account.notify_when,
                day=day,
                today=today,
                current=current,
                logged=BulletinState.from_json(last.state) if last else None,
                has_row=last is not None,
                previous_day=previous,
                enabled_before_day=enabled_at is not None and enabled_at < day_began,
                trip_day=bool(place.trip_url),
                rated_in_season=(
                    last is None
                    and previous is None
                    and had_bulletin_in_season(region, yesterday)
                ),
            )
            run.rows.append(
                PendingRow(place, day, bulletin, current, decision, fingerprint, region)
            )
    _one_day_per_place(run.rows)
    run.powder = evaluate_powder(
        account,
        now,
        powder_places(
            account.user, today, pins, [p for t in trips.values() for p in t]
        ),
        stale_before,
    )
    run.messages = _country_messages(run.sending, today, run.powder)
    return run


def country_of(region: MicroRegion) -> str:
    """
    Return a region's country, upper case, from its EAWS major region.

    Args:
        region: The region.

    Returns:
        The ISO 3166-1 alpha-2 code ("CH").

    """
    return region.subregion.major.country.upper()


def _by_country(rows: list[PendingRow]) -> dict[str, list[PendingRow]]:
    """
    Group rows by their log region's country, in release order (SNOW-1622).

    Args:
        rows: Sending rows.

    Returns:
        The rows of each country, the countries ordered by their earliest
        release, then by code.

    """
    grouped: dict[str, list[PendingRow]] = {}
    for row in rows:
        grouped.setdefault(country_of(row.log_region), []).append(row)

    def released(item: tuple[str, list[PendingRow]]) -> tuple[datetime.datetime, str]:
        """Return a country's earliest release, then its code."""
        country, group = item
        return min(r.bulletin.issued_at for r in group), country

    return dict(sorted(grouped.items(), key=released))


def _country_messages(
    sending: list[PendingRow],
    today: datetime.date,
    powder: list[PowderRow] | None = None,
) -> list[CountryMessage]:
    """
    Return a run's messages: one per country, powder riding the first.

    Args:
        sending: The sending rows.
        today: The local send date.
        powder: The powder places that send (SNOW-1575).

    Returns:
        One message per country with sending rows, in release order, the
        first carrying ``powder``; a lone powder message when no row sends;
        none when nothing does.

    """
    groups = _by_country(sending)
    if not groups:
        if not powder:
            return []
        return [CountryMessage("", _bundle_message([], today, powder))]
    return [
        CountryMessage(
            country,
            _bundle_message(rows, today, powder if i == 0 else None, country),
        )
        for i, (country, rows) in enumerate(groups.items())
    ]


def _bundle_message(
    sending: list[PendingRow],
    today: datetime.date,
    powder: list[PowderRow] | None = None,
    country: str = "",
) -> AlertMessage:
    """
    Return the message for one country's sending rows and powder places.

    Used by :func:`_country_messages`, and by :func:`deliver` to re-word a
    message of which only some rows were claimed (SNOW-1362).

    Args:
        sending: The sending rows, all in ``country``.
        today: The local send date.
        powder: The powder places that send (SNOW-1575); with ``sending``,
            at least one between them.
        country: The rows' country (SNOW-1622), named in the title.

    Returns:
        The message.

    """
    return alert_message(
        _place_alerts(sending) if sending else [],
        today,
        snow=[row.snow for row in powder or []],
        country=country,
    )


def _place_alerts(sending: list[PendingRow]) -> list[PlaceAlert]:
    """
    Return one ``PlaceAlert`` per place that fired, in the rows' order.

    A one-region place is its row. A trip crossing several regions has a
    row per region that fired and is one alert covering them all, carrying
    each of their bulletins (SNOW-945) and each region's change and lead
    problem (SNOW-1552); it is an update only when every one of its rows is.

    Args:
        sending: The run's sending rows.

    Returns:
        The places, at least one.

    """
    grouped: dict[str, list[PendingRow]] = {}
    for row in sending:
        grouped.setdefault(row.place.key, []).append(row)
    alerts: list[PlaceAlert] = []
    for rows in grouped.values():
        first = rows[0]
        kind: AlertKind = (
            "update"
            if all(r.decision.kind == "update" for r in rows)
            else next(r.decision.kind for r in rows if r.decision.kind != "update")
        )
        regions = tuple(
            RegionAlert(
                name=r.log_region.name,
                change=r.decision.change,
                lead_problem=lead_problem_type(r.bulletin.render_model),
            )
            for r in rows
        )
        alerts.append(
            PlaceAlert(
                region_id=first.log_region.region_id,
                label=first.place.label,
                target_date=first.day,
                kind=kind,
                change=first.decision.change,
                releases=tuple(
                    Release(source=r.bulletin.source, issued_at=r.bulletin.issued_at)
                    for r in rows
                ),
                valid_to=max(r.bulletin.valid_to for r in rows),
                on_trip=bool(first.place.trip_url),
                lead_problem=regions[0].lead_problem,
                regions=regions,
            )
        )
    return alerts


def deliver(run: AccountRun) -> AccountRun:
    """
    Write an account's rows and queue its message, in one transaction.

    The rows and the queued task commit together, so a failed enqueue
    leaves no PENDING row behind to count as told.

    The rows that send are claimed ``PENDING`` (:func:`_claim_row`); the
    worker settles them as ``SENT`` or ``FAILED`` once it knows what reached
    the person. A row another run holds fresh ``PENDING`` is lost to it,
    so two overlapping runs never both send one alert (SNOW-1362). With no
    possible channel (no active push, and email off or unverified) the rows
    are written ``SKIPPED`` and nothing is queued.

    Powder places (SNOW-1575) are claimed after the bulletin rows: first
    the account's day (:func:`_claim_send_day`), then each place's event
    (:func:`_claim_powder`). A run that loses the day claims no powder
    row, and its message is re-worded without the snow. With no possible
    channel nothing is written for them, so the snow is still untold.

    Args:
        run: An evaluated run.

    Returns:
        The run, with ``push_count`` (devices tried) and ``emailed`` (email
        planned before any push result) filled in, and ``message`` the one
        actually queued: re-worded when only some rows were claimed, None
        when none were.

    """
    account = run.account
    messages = run.messages
    subscriptions = list(account.push_subscriptions.active()) if messages else []
    can_email = _can_email(account)
    reachable = bool(messages) and (bool(subscriptions) or can_email)
    if reachable:
        run.push_count = len(subscriptions)
        run.emailed = can_email and (
            account.alert_email == Account.AlertEmail.ALWAYS or not subscriptions
        )
    # One claim time for every row this run wins: the worker sends for, and
    # settles, only rows still carrying it.
    claimed_at = timezone.now()
    # What this run claimed, by country (SNOW-1622): each country's message
    # queues its own worker for its own rows.
    pending: dict[str, list[int]] = {}
    won: dict[str, set[tuple[int, datetime.date, str]]] = {}
    lost: set[str] = set()
    with transaction.atomic():
        for row in _one_row_per_log_key(run.rows):
            fingerprint = row.fingerprint or row.state.fingerprint()
            sends = row.decision.sends and reachable
            defaults = {
                "bulletin": row.bulletin,
                "state": row.state.to_json(),
                "kind": _KIND_TO_ROW[row.decision.kind],
                "sent_push": False,
                "sent_email": False,
                "title": "",
                "body": "",
                "url": "",
            }
            if sends:
                alert = _claim_row(
                    account,
                    row,
                    fingerprint,
                    defaults,
                    claimed_at - STALE_PENDING,
                    run.evaluated_at,
                )
                country = country_of(row.log_region)
                if alert is None:
                    lost.add(country)
                    continue
                pending.setdefault(country, []).append(alert.pk)
                won.setdefault(country, set()).add(
                    (row.log_region.pk, row.day, fingerprint)
                )
                continue
            outcome = row.decision.outcome
            if row.decision.sends:
                outcome = BulletinAlert.Outcome.SKIPPED
            # update_or_create, not get_or_create: a state that recurs on
            # the same day rewrites its row, which bumps updated_at and so
            # makes it the latest again (BulletinAlertQuerySet.for_day).
            BulletinAlert.objects.update_or_create(
                account=account,
                region=row.log_region,
                target_date=row.day,
                fingerprint=fingerprint,
                defaults={**defaults, "outcome": outcome},
            )
        powder_pending, powder_won = (
            _claim_powder_rows(run, claimed_at) if reachable else ([], set())
        )
        if len(powder_won) < len(run.powder if reachable else []):
            # The powder rides the first message, so its loss re-words that one.
            lost.add(messages[0].country)
        queued = (
            _queue_messages(
                run, pending, won, lost, claimed_at, (powder_pending, powder_won)
            )
            if reachable
            else []
        )
        run.messages = queued
        if not queued:
            run.push_count = 0
            run.emailed = False
    return run


def _claim_powder_rows(
    run: AccountRun, claimed_at: datetime.datetime
) -> tuple[list[int], set[int]]:
    """
    Claim the account's day, then each powder place's row (SNOW-1575).

    Args:
        run: The run being delivered, with a channel.
        claimed_at: The run's claim time.

    Returns:
        The claimed rows' pks and their forecast points' location pks;
        both empty when the run has no powder or lost the day.

    """
    pending: list[int] = []
    won: set[int] = set()
    if not run.powder:
        return pending, won
    stale_before = claimed_at - STALE_PENDING
    claim = _claim_send_day(
        run.account,
        run.today or local_now(claimed_at).date(),
        stale_before,
        run.evaluated_at,
    )
    if claim is None:
        return pending, won
    send_day, previous = claim
    for prow in run.powder:
        alert = _claim_powder(
            run.account, prow, send_day, stale_before, run.evaluated_at
        )
        if alert is not None:
            pending.append(alert.pk)
            won.add(prow.place.location_id)
    if not pending:
        # Every place lost: nothing goes under this claim, so it must not
        # hold the day from the next run. A reclaimed row keeps its history
        # (earlier attempts' rows point at it) and gets its old time back.
        if previous is None:
            send_day.delete()
        else:
            PowderSendDay.objects.filter(pk=send_day.pk).update(updated_at=previous)
    return pending, won


def _claim_send_day(
    account: Account,
    day: datetime.date,
    stale_before: datetime.datetime,
    evaluated_at: datetime.datetime | None,
) -> tuple[PowderSendDay, datetime.datetime | None] | None:
    """
    Claim the account's one powder message for a day, or lose it (SNOW-1575).

    The row is unique on account and day, so of two overlapping runs one
    creates it and the other's create fails: that run claims no powder row,
    whichever places it found. An existing row is lost when its message was
    delivered, when another run claimed it within ``STALE_PENDING`` and a
    row it holds is still ``PENDING``, or when it was written since this
    run was evaluated; otherwise (a failed or lost
    delivery) it is claimed again. Must run inside a transaction.

    Args:
        account: The account.
        day: The local send date.
        stale_before: A claim last written before this is stale.
        evaluated_at: When the run was evaluated; None skips that check.

    Returns:
        The claimed day and, for an existing row claimed again, its
        ``updated_at`` before the claim; None when the run lost it.

    """
    existing = (
        PowderSendDay.objects.select_for_update()
        .filter(account=account, day=day)
        .first()
    )
    if existing is not None:
        # A fresh claim is lost only while one of its rows is still
        # PENDING: a claim whose delivery already settled FAILED holds
        # nothing, and the next run may retry it at once.
        held = (
            existing.updated_at >= stale_before
            and existing.alerts.filter(outcome=PowderAlert.Outcome.PENDING).exists()
        )
        if (
            existing.delivered
            or held
            or (evaluated_at is not None and existing.updated_at > evaluated_at)
        ):
            return None
        # Returned so a run that then loses every place can hand the row
        # back as it was rather than delete its history.
        previous = existing.updated_at
        existing.save()
        return existing, previous
    try:
        with transaction.atomic():
            return PowderSendDay.objects.create(account=account, day=day), None
    except IntegrityError:
        logger.info(
            "Powder send day for account %s, %s claimed by another run",
            account.pk,
            day,
        )
        return None


def _claim_powder(
    account: Account,
    prow: PowderRow,
    send_day: PowderSendDay,
    stale_before: datetime.datetime,
    evaluated_at: datetime.datetime | None,
) -> PowderAlert | None:
    """
    Claim one powder place's event row ``PENDING``, or lose it (SNOW-1575).

    A new event is created. A matched event is locked and rewritten with
    the total and onset now told, unless another run holds it fresh
    ``PENDING`` or wrote it since this run was evaluated. The account's day
    is already this run's, so no other run claims powder rows for it.
    Must run inside a transaction.

    Args:
        account: The account.
        prow: The sending powder place.
        send_day: The day this run claimed.
        stale_before: A PENDING row last written before this is stale.
        evaluated_at: When the run was evaluated; None skips that check.

    Returns:
        The claimed row, or None when another run holds it.

    """
    # An event keeps its first onset, moved only earlier: its identity, and
    # what POWDER_EVENT_OPEN_FOR closes it by.
    onset = (
        prow.onset_at if prow.event is None else min(prow.onset_at, prow.event.onset_at)
    )
    fields = {
        "onset_at": onset,
        "total_cm": prow.total_cm,
        "outcome": PowderAlert.Outcome.PENDING,
        "send_day": send_day,
        "sent_push": False,
        "sent_email": False,
        # A place's label joins every name read at its forecast point, with
        # no cap, so the title is cut to the column rather than failing the
        # whole account's delivery on a DataError.
        "title": Truncator(snow_title([prow.snow])).chars(
            PowderAlert._meta.get_field("title").max_length or 255
        ),
        "body": snow_line(prow.snow),
        "url": prow.place.url,
    }
    if prow.event is None:
        return PowderAlert.objects.create(
            account=account, location_id=prow.place.location_id, **fields
        )
    existing = PowderAlert.objects.select_for_update().filter(pk=prow.event.pk).first()
    if existing is None or (
        (
            existing.outcome == PowderAlert.Outcome.PENDING
            and existing.updated_at >= stale_before
        )
        or (evaluated_at is not None and existing.updated_at > evaluated_at)
    ):
        return None
    for name, value in fields.items():
        setattr(existing, name, value)
    existing.save()
    return existing


def _queue_messages(
    run: AccountRun,
    pending: dict[str, list[int]],
    won: dict[str, set[tuple[int, datetime.date, str]]],
    lost: set[str],
    claimed_at: datetime.datetime,
    powder: tuple[list[int], set[int]],
) -> list[CountryMessage]:
    """
    Queue each country's message for the rows this run claimed (SNOW-1622).

    Args:
        run: The run being delivered, with a channel.
        pending: The claimed rows' pks, by country.
        won: Their send-log keys, by country.
        lost: The countries that lost a row (or the first message's powder).
        claimed_at: The claim time stamped on every claimed row.
        powder: The claimed powder rows' pks and location pks, which ride
            the run's first message only.

    Returns:
        The messages queued, in the run's order.

    """
    queued = []
    for i, country_message in enumerate(run.messages):
        country = country_message.country
        first = i == 0
        sent = _queue_claimed(
            run,
            country_message,
            pending.get(country, []),
            won.get(country, set()),
            country in lost,
            claimed_at,
            powder[0] if first else [],
            powder[1] if first else set(),
        )
        if sent is not None:
            queued.append(sent)
    return queued


def _queue_claimed(
    run: AccountRun,
    country_message: CountryMessage,
    pending: list[int],
    won: set[tuple[int, datetime.date, str]],
    lost: bool,
    claimed_at: datetime.datetime,
    powder_pending: list[int] | None = None,
    powder_won: set[int] | None = None,
) -> CountryMessage | None:
    """
    Queue one message's worker for the rows this run claimed, in a transaction.

    Nothing claimed: another run holds every row and sends the message, so
    this run queues nothing for it. Some rows lost: a partly lost message
    sends only the rows this run won; the others are another run's to send,
    so the message is re-worded without them rather than announce them
    twice. Each country's message is queued on its own (SNOW-1622).

    Args:
        run: The run being delivered, with a channel.
        country_message: The message, as evaluated, and its country.
        pending: The claimed rows' pks, all in its country.
        won: Their (region pk, day, fingerprint) keys.
        lost: Whether any of its rows, or its powder, was lost to another run.
        claimed_at: The claim time stamped on every claimed row.
        powder_pending: The claimed ``PowderAlert`` rows' pks (SNOW-1575),
            for the run's first message only.
        powder_won: Their forecast points' location pks.

    Returns:
        The message queued, re-worded when only some rows were claimed, or
        None when nothing was.

    """
    powder_pending = powder_pending or []
    if not pending and not powder_pending:
        return None
    country = country_message.country
    message = country_message.message
    if lost:
        message = _winners_message(run, won, claimed_at, powder_won or set(), country)
        country_message = CountryMessage(country, message)
    # How urgently and for how long the message goes (SNOW-1495), from the
    # places it actually names; stored on every row so a resend goes the
    # same way.
    delivery = delivery_for(
        message.places,
        run.today or local_now(claimed_at).date(),
        claimed_at,
        snow=message.snow,
        country=country,
    )
    # Every claimed powder row carries the claim time too (its own words
    # were written when it was claimed).
    PowderAlert.objects.filter(pk__in=powder_pending).update(updated_at=claimed_at)
    PowderSendDay.objects.filter(alerts__pk__in=powder_pending).update(
        updated_at=claimed_at
    )
    # A queryset update, which auto_now does not touch: every claimed row
    # carries exactly the claim time the worker checks.
    BulletinAlert.objects.filter(pk__in=pending).update(
        title=message.title,
        body=message.body,
        url=message.url,
        push_urgency=delivery.urgency,
        push_expires_at=delivery.expires_at,
        updated_at=claimed_at,
    )
    # Inside the transaction: the DatabaseBackend writes its task row on
    # this connection, so the PENDING rows and the work that settles them
    # commit together. An enqueue that raises rolls the rows back, and the
    # next run sees the day as untold and tries again.
    _worker_deliver_alert.enqueue(
        run.account.pk,
        pending,
        claimed_at.isoformat(),
        # The tag is the topic, so the phone keeps one notification per
        # country and day rather than one for every alert (SNOW-1622).
        {**message.as_push(), "tag": delivery.topic},
        # The email's heading and who released it; the rows store the push
        # copy above, which resend_bulletin_alert matches a message on.
        message.email_title,
        message.email_body,
        message.url,
        **delivery.to_task(),
        # SNOW-1552: the email's rows, subject, release instant and day.
        email_rows=list(message.email_rows),
        email_subject=message.email_subject,
        released_at=message.issued_at,
        email_day=message.email_day,
        # SNOW-1575: the snow lines and the powder rows the worker settles.
        email_snow_rows=list(message.email_snow_rows),
        powder_ids=powder_pending,
    )
    return country_message


def _winners_message(
    run: AccountRun,
    won: set[tuple[int, datetime.date, str]],
    claimed_at: datetime.datetime,
    powder_won: set[int] | None = None,
    country: str = "",
) -> AlertMessage:
    """
    Return the message re-worded for only the send-log keys this run won.

    Args:
        run: The run being delivered.
        won: The (region pk, day, fingerprint) keys it claimed.
        claimed_at: The claim time, whose local date stands in for a run
            evaluated without one.
        powder_won: The powder places' location pks it claimed; with
            ``won``, at least one between them.
        country: The message's country (SNOW-1622): only its rows are
            winners.

    Returns:
        The message naming only the winning places.

    """
    winners = [
        r
        for r in run.sending
        if (r.log_region.pk, r.day, r.fingerprint or r.state.fingerprint()) in won
        and (not country or country_of(r.log_region) == country)
    ]
    powder = [p for p in run.powder if p.place.location_id in (powder_won or set())]
    today = run.today or local_now(claimed_at).date()
    return _bundle_message(winners, today, powder, country)


def _claim_row(
    account: Account,
    row: PendingRow,
    fingerprint: str,
    defaults: dict[str, object],
    stale_before: datetime.datetime,
    evaluated_at: datetime.datetime | None,
) -> BulletinAlert | None:
    """
    Claim one sending row of the send log for this run, or lose it.

    Locks the row by its unique key (``bulletin_alert_unique_state``). A
    row another run holds fresh ``PENDING`` is lost: that run sends it. So
    is a row written since this run was evaluated, whatever its outcome:
    an overlapping run claimed it and may already have sent it. Any other
    existing row (FAILED, a stale PENDING, or a state that recurs on the
    same day, all last written before this run looked) is rewritten
    ``PENDING``, which bumps ``updated_at`` and
    so makes it the latest again (BulletinAlertQuerySet.for_day). A missing
    row is created in a savepoint, and a concurrent create winning the
    unique key means this run lost it. Must run inside a transaction.

    Args:
        account: The account.
        row: The sending row.
        fingerprint: The send-log key's fingerprint.
        defaults: The row's fields, bar ``outcome``.
        stale_before: A PENDING row last written before this is stale.
        evaluated_at: When the run read the send log; None skips the check.

    Returns:
        The claimed row, or None when another run holds it.

    """
    key = {
        "account": account,
        "region": row.log_region,
        "target_date": row.day,
        "fingerprint": fingerprint,
    }
    fields = {**defaults, "outcome": BulletinAlert.Outcome.PENDING}
    existing = BulletinAlert.objects.select_for_update().filter(**key).first()
    if existing is not None:
        if (
            existing.outcome == BulletinAlert.Outcome.PENDING
            and existing.updated_at >= stale_before
        ) or (evaluated_at is not None and existing.updated_at > evaluated_at):
            return None
        for name, value in fields.items():
            setattr(existing, name, value)
        existing.save()
        return existing
    try:
        with transaction.atomic():
            return BulletinAlert.objects.create(**key, **fields)
    except IntegrityError:
        logger.info(
            "Bulletin alert row for account %s, region %s, %s claimed by another run",
            account.pk,
            row.log_region.pk,
            row.day,
        )
        return None


def _one_row_per_log_key(rows: list[PendingRow]) -> list[PendingRow]:
    """
    Return the rows to write, one per send-log key, a sending one winning.

    A trip crossing several regions is its own place even where a pin
    shares one of them (SNOW-945), so two rows can address one
    (region, day, fingerprint) row of the log. Written in turn, a pin's
    SKIPPED would overwrite the trip's PENDING and leave a delivered day
    recorded as untold. The row that sends is kept; otherwise the first.

    Args:
        rows: The run's rows, in evaluation order.

    Returns:
        The rows, in first-seen order, at most one per key.

    """
    chosen: dict[tuple[int, datetime.date, str], PendingRow] = {}
    for row in rows:
        key = (row.log_region.pk, row.day, row.fingerprint or row.state.fingerprint())
        held = chosen.get(key)
        if held is None or (row.decision.sends and not held.decision.sends):
            chosen[key] = row
    return list(chosen.values())


def _can_email(account: Account) -> bool:
    """Return True when alert email may go to this account at all."""
    return (
        account.alert_email != Account.AlertEmail.NEVER
        and account.is_verified
        and bool(account.user.email)
    )


def _claim_still_whole(
    claimed: QuerySet[BulletinAlert],
    alert_ids: list[int],
    account_id: int,
    powder: QuerySet[PowderAlert] | None = None,
    powder_ids: list[int] | None = None,
) -> bool:
    """
    Return whether a delivery worker still holds every row of its bundle.

    None held: another run settled or re-claimed them, so nothing is sent.
    Some held: a newer run claimed the others and may already have told the
    person about those places. The payload was rendered for the whole bundle
    and cannot be re-worded here, so nothing is sent and the held rows
    become ``FAILED``, which the next run re-evaluates and re-words
    (SNOW-1362).

    The powder rows (SNOW-1575) are held the same way, and count with the
    bulletin rows: the message is whole only when every row of both is.

    Args:
        claimed: The rows still ``PENDING`` under this worker's claim.
        alert_ids: Every row the bundle was queued with.
        account_id: The account's pk, for the log.
        powder: The ``PowderAlert`` rows still held, likewise.
        powder_ids: Every powder row the bundle was queued with.

    Returns:
        True when the worker should send.

    """
    held = claimed.count()
    powder_held = powder.count() if powder is not None else 0
    if held == len(set(alert_ids)) and powder_held == len(set(powder_ids or [])):
        return True
    if held or powder_held:
        claimed.update(outcome=BulletinAlert.Outcome.FAILED, updated_at=timezone.now())
        if powder is not None:
            powder.update(outcome=PowderAlert.Outcome.FAILED, updated_at=timezone.now())
        logger.info(
            "Bulletin alert for account %s: part of the bundle claimed again; "
            "not sent, the rest left to the next run",
            account_id,
        )
    else:
        logger.info(
            "Bulletin alert for account %s: rows settled or claimed again; not sent",
            account_id,
        )
    return False


def _settle(
    claimed: QuerySet[BulletinAlert],
    powder_pks: list[int],
    send_days: set[int],
    *,
    pushed: bool,
    emailed: bool,
) -> None:
    """
    Settle a delivery's rows from what reached the person.

    One ``updated_at`` for every row of the message, bulletin and powder: it
    is when it went, and what tells one delivery's rows from another's in
    :func:`recent_alerts`. A delivered message marks its powder rows' day
    delivered, which is the one-a-day cap (SNOW-1575).

    Args:
        claimed: The bulletin rows still held under the worker's claim.
        powder_pks: The powder rows held, read before this settle.
        send_days: Their ``PowderSendDay`` pks.
        pushed: Whether any push was accepted.
        emailed: Whether the email went.

    """
    reached = pushed or emailed
    settled_at = timezone.now()
    claimed.update(
        outcome=(
            BulletinAlert.Outcome.SENT if reached else BulletinAlert.Outcome.FAILED
        ),
        sent_push=pushed,
        sent_email=emailed,
        updated_at=settled_at,
    )
    PowderAlert.objects.filter(pk__in=powder_pks).update(
        outcome=(PowderAlert.Outcome.SENT if reached else PowderAlert.Outcome.FAILED),
        sent_push=pushed,
        sent_email=emailed,
        updated_at=settled_at,
    )
    if reached and send_days:
        PowderSendDay.objects.filter(pk__in=send_days).update(delivered=True)


@task()
def _worker_deliver_alert(
    account_id: int,
    alert_ids: list[int],
    claimed_at: str,
    push: dict[str, str | int],
    title: str,
    body: str,
    url: str,
    urgency: str = "",
    expires_at: str = "",
    topic: str = "",
    email_rows: list[dict[str, Any]] | None = None,
    email_subject: str = "",
    released_at: str = "",
    email_day: str = "",
    email_snow_rows: list[dict[str, Any]] | None = None,
    powder_ids: list[int] | None = None,
) -> None:
    """
    Background worker: push, fall back to email, and settle the rows.

    Push is tried on every active device first, synchronously, so email can
    follow what actually happened rather than what was queued: FALLBACK
    emails when no push was trusted, that is accepted for a device that
    confirmed its last alert (SNOW-1494). ``sent_push`` and the settle still
    follow any accepted push. The rows become ``SENT`` when either
    channel reached the person and ``FAILED`` when neither did, which the
    next run retries.

    Only rows still ``PENDING`` under this claim (``updated_at`` equal to
    ``claimed_at``) are sent for or touched, so a replayed task never undoes
    a later run's rows, and a worker whose rows went stale and were claimed
    again by a newer run sends nothing (SNOW-1362). If only some of them
    were claimed again, it sends nothing either and marks the rest
    ``FAILED``, so the next run re-words the message for them. A device or the mail
    server raising counts as that channel not reaching the person; anything
    else raising still settles the rows from what had already gone, then
    re-raises.

    Args:
        account_id: The account's pk.
        alert_ids: The ``BulletinAlert`` rows this message carries.
        claimed_at: The rows' claim time, ISO 8601, as :func:`deliver`
            stamped it.
        push: The push payload (``AlertMessage.as_push``).
        title: The email's heading; the subject of a task queued before
            SNOW-1552.
        body: Who released it; the body of a task queued before SNOW-1552.
        url: Where the alert lands.
        urgency: The push's RFC 8030 urgency (``Delivery.to_task``).
        expires_at: When the message's bulletins end, ISO 8601.
        topic: The push's RFC 8030 topic. All three default to "" so a
            task queued before SNOW-1495 still runs, as ``Delivery.from_task``
            describes.
        email_rows: One ``alert_wording.email_rows`` dict per place.
        email_subject: The email subject naming the places.
        released_at: The one release instant, ISO 8601, or "".
        email_day: The weekday the email's button names. These four
            default so a task queued before SNOW-1552 still runs and sends
            the email it was queued with: ``title`` as subject, ``body``.
        email_snow_rows: One ``alert_wording.email_snow_rows`` dict per
            powder place (SNOW-1575).
        powder_ids: The ``PowderAlert`` rows this message carries, settled
            with the bulletin rows; a delivered message marks their
            ``PowderSendDay`` delivered. Both default so a task queued
            before SNOW-1575 still runs.

    """
    delivery = Delivery.from_task(urgency, expires_at, topic, timezone.now())
    claim = datetime.datetime.fromisoformat(claimed_at)
    claimed = BulletinAlert.objects.filter(
        pk__in=alert_ids,
        outcome=BulletinAlert.Outcome.PENDING,
        updated_at=claim,
    )
    powder = PowderAlert.objects.filter(
        pk__in=powder_ids or [],
        outcome=PowderAlert.Outcome.PENDING,
        updated_at=claim,
    )
    if not _claim_still_whole(claimed, alert_ids, account_id, powder, powder_ids):
        return
    # Read before the settle rewrites them: the update moves updated_at off
    # the claim, so ``powder`` matches nothing afterwards.
    powder_pks = list(powder.values_list("pk", flat=True))
    send_days = set(powder.values_list("send_day_id", flat=True)) - {None}
    pushed = False
    reached_by_push = False
    emailed = False
    try:
        account = Account.objects.select_related("user").filter(pk=account_id).first()
        if account is None:
            logger.info("Bulletin alert for account %s: account gone", account_id)
            return
        for sub in account.push_subscriptions.active():
            try:
                result = dispatch_push(
                    sub, push, delivery=delivery, count_unconfirmed=True
                )
            except Exception:
                logger.exception(
                    "Bulletin alert push to subscription %s raised", sub.pk
                )
                continue
            pushed = result["ok"] or pushed
            reached_by_push = result["trusted"] or reached_by_push
        # SNOW-1494: FALLBACK keys off a trusted push, one to a device that
        # confirmed its last alert. A push service accepting a push for a
        # device that never shows it is not the person reached.
        wants_email = account.alert_email == Account.AlertEmail.ALWAYS or (
            account.alert_email == Account.AlertEmail.FALLBACK and not reached_by_push
        )
        if wants_email and _can_email(account):
            try:
                emailed = send_alert_email(
                    account,
                    title,
                    body,
                    url,
                    rows=email_rows,
                    subject=email_subject,
                    released_at=released_at,
                    day=email_day,
                    snow_rows=email_snow_rows,
                )
            except Exception:
                logger.exception(
                    "Bulletin alert email for account %s raised", account_id
                )
        if not (pushed or emailed):
            logger.warning(
                "Bulletin alert for account %s reached no channel; retrying next run",
                account_id,
            )
    finally:
        # Settled whatever happened, so a crash after a push went out does
        # not leave the alert to be sent again once its row goes stale.
        # One updated_at for every row of the message: it is when it went,
        # and what tells one delivery's rows from another's in recent_alerts.
        # If this update itself fails (database gone), the rows stay PENDING
        # and the next run after STALE_PENDING claims them again.
        _settle(claimed, powder_pks, send_days, pushed=pushed, emailed=emailed)


# ---------------------------------------------------------------------------
# Since the last bulletin (the region panel strip and the landing page)
# ---------------------------------------------------------------------------


def since_previous_day(
    region: MicroRegion, day: datetime.date
) -> tuple[BulletinChange, datetime.date] | None:
    """
    Return what moved in a region's bulletin since the day before.

    Args:
        region: The micro-region.
        day: The day being read.

    Returns:
        ``(change, previous day)``, or None when either day has no bulletin.

    """
    current = day_state(region, day)
    previous_date = day - datetime.timedelta(days=1)
    previous = day_state(region, previous_date)
    if current is None or previous is None:
        return None
    return summarise_change(previous, current), previous_date


# ---------------------------------------------------------------------------
# The gate: who needs evaluating since the last run that did (SNOW-1491)
# ---------------------------------------------------------------------------

# How many recent successful runs ``last_evaluated_at`` reads to find one
# that evaluated. Held and gated runs are filtered out in the query, so only
# the legacy night-time runs (before SNOW-1491 tallied ``held``) are skipped
# in Python, and a night has at most nine of them.
WATERMARK_CANDIDATES = 50

# How far before the watermark the gate looks. A row written in a
# transaction that began before the previous run started, and committed
# after that run had read, carries an ``updated_at`` before the watermark;
# looking back this far catches it at the next run. The cost is one extra
# evaluation of an account whose change has already been told.
GATE_OVERLAP = datetime.timedelta(minutes=15)


def last_evaluated_at(
    command: str = "send_bulletin_alerts",
) -> datetime.datetime | None:
    """
    Return when the most recent run that evaluated accounts started.

    The watermark of the gate (SNOW-1491): a committed, successful run that
    was neither held for the night nor gated. A run recorded before the
    ``held`` tally existed is judged by its start time instead: inside the
    night hold it evaluated nothing, unless it was told to ignore the hold.
    A dry run, a failed or partial run, and the run in progress (still
    ``RUNNING``) never count, so a run that did not tell everyone leaves
    the next one to look as far back as the last one that did.

    Args:
        command: The command whose runs are read.

    Returns:
        The run's ``started_at``, or None when no run has evaluated yet.

    """
    skipped = Q(counts__has_key="held", counts__held__gt=0) | Q(
        counts__has_key="gated", counts__gated__gt=0
    )
    runs = (
        CommandRun.objects.filter(
            command=command,
            mode=CommandRun.MODE.COMMIT,
            status=CommandRun.STATUS.SUCCEEDED,
        )
        .exclude(skipped)
        .order_by("-started_at", "-id")
        .only("started_at", "arguments", "counts")[:WATERMARK_CANDIDATES]
    )
    for run in runs:
        legacy_hold = (
            "held" not in run.counts
            and in_night_hold(run.started_at)
            and not run.arguments.get("ignore_night_hold")
        )
        if not legacy_hold:
            return run.started_at
    return None


def _changed_regions(
    since: datetime.datetime, window: datetime.datetime, days: list[datetime.date]
) -> set[int]:
    """
    Return the regions whose bulletin for today or tomorrow may have moved.

    A region linked to a bulletin written after ``window``: the bulletin's
    own ``updated_at`` is the durable marker, because a failed recompute
    deletes the region's ``RegionDayRating`` rather than updating it. Then
    a region whose rating for one of ``days`` was written after ``window``,
    and every rated region on a day the previous run (at ``since``) did not
    look at, as today and tomorrow move on.

    Args:
        since: The watermark, the previous evaluating run's start.
        window: The watermark less :data:`GATE_OVERLAP`.
        days: Today and tomorrow, local dates.

    Returns:
        The regions' primary keys.

    """
    first = local_now(since).date()
    covered = {first, first + datetime.timedelta(days=1)}
    uncovered = [day for day in days if day not in covered]
    linked = RegionBulletin.objects.filter(bulletin__updated_at__gt=window).values_list(
        "region_id", flat=True
    )
    rated = (
        RegionDayRating.objects.filter(date__in=days)
        .filter(Q(updated_at__gt=window) | Q(date__in=uncovered))
        .values_list("region_id", flat=True)
    )
    return set(linked) | set(rated)


def _trips_crossing(regions: set[int], days: list[datetime.date]) -> list[int]:
    """
    Return the trips on ``days`` whose route crosses any of ``regions``.

    The regions are read as ``trip_places`` reads them: a trip's stored
    ``crossed_regions``, or for one not yet resolved, the regions worked
    out live from its track (``resolve_track_regions``). The changed
    regions' region ids are loaded once, so a stored trip costs no
    query of its own (Codex, PR #1567).

    Args:
        regions: Region primary keys.
        days: Today and tomorrow, local dates.

    Returns:
        The trips' primary keys.

    """
    wanted = set(
        MicroRegion.objects.filter(pk__in=regions).values_list("region_id", flat=True)
    )
    trips = Trip.objects.filter(date__in=days).only("pk", "points", "crossed_regions")
    crossing: list[int] = []
    for trip in trips:
        ids = (
            resolve_track_regions(trip.points)
            if trip.crossed_regions is None
            else trip.crossed_regions
        )
        if wanted.intersection(ids):
            crossing.append(trip.pk)
    return crossing


def _powder_accounts(
    window: datetime.datetime, today: datetime.date, days: list[datetime.date]
) -> set[int]:
    """
    Return the users with a powder place read at a point with a new outlook.

    The points with an outlook over ``POWDER_MIN_CM`` fetched after
    ``window`` (no other outlook can make a place qualify); then whoever reads
    one: a region pin or saved resort whose region's centroid it is, a saved
    resort one of whose own points it is (SNOW-1638), a
    dropped pin (switch on) that borrows its forecast, and everyone on a
    trip of ``days`` crossing a region whose centroid it is. The queries do
    not grow with the number of accounts; the dropped pins are matched to
    their points in one scan, as :func:`powder_places` matches them.

    Args:
        window: The watermark less :data:`GATE_OVERLAP`.
        today: The local date of the run.
        days: Today and tomorrow, local dates.

    Returns:
        The users' primary keys.

    """
    # Only an outlook over the bar can make a place qualify; a fetch writes
    # an outlook every time, so the rest must not open the gate.
    fresh = set(
        SnowOutlook.objects.filter(
            fetched_at__gt=window, total_48h_cm__gte=POWDER_MIN_CM
        ).values_list("location_id", flat=True)
    )
    if not fresh:
        return set()
    users = set(
        Favourite.objects.alert_places()
        .filter(
            Q(region__centroid_location_id__in=fresh)
            | Q(resort__region__centroid_location_id__in=fresh)
            # SNOW-1638: a saved resort is read at one of its own points.
            | Q(
                resort__resort_locations__location_id__in=fresh,
                resort__resort_locations__role__in=POWDER_RESORT_ROLES,
            )
            | Q(resort__location_id__in=fresh)
        )
        .values_list("user_id", flat=True)
    )
    pins = list(
        Favourite.objects.powder_pins()
        .filter(user_id__in=Account.objects.alerting().values("user_id"))
        .values_list("pk", "user_id", "location__latitude", "location__longitude")
    )
    borrowed = _pin_locations([(pk, lat, lon) for pk, _, lat, lon in pins], today)
    users |= {user for pk, user, _, _ in pins if borrowed.get(pk) in fresh}
    regions = set(
        MicroRegion.objects.filter(centroid_location_id__in=fresh).values_list(
            "pk", flat=True
        )
    )
    trips = _trips_crossing(regions, days) if regions else []
    if trips:
        users |= set(
            TripParticipant.objects.filter(trip_id__in=trips).values_list(
                "user_id", flat=True
            )
        )
    return users


def accounts_to_evaluate(since: datetime.datetime, now: datetime.datetime) -> set[int]:
    """
    Return the alerting accounts something may have changed for (SNOW-1491).

    Anything not returned would be evaluated to the same answer as at the
    run that started at ``since``, so the run may pass it by. An account is
    returned for any of four reasons, everything compared with ``since``
    less :data:`GATE_OVERLAP`:

    - **A bulletin changed** in a region it follows: a pinned region, a
      saved resort's region, or a region a trip of today or tomorrow
      crosses (every participant of that trip).
    - **An alert is undelivered**: a send-log row for today or tomorrow
      that is ``FAILED``, or ``PENDING`` and older than
      :data:`STALE_PENDING`, which ``evaluate_account`` sends again.
    - **A place was saved or changed**: a favourite, a trip joined, or a
      trip the account is on edited.
    - **Alerts were turned on**: ``alerts_enabled_at``, which only turning
      them on moves, and not ``Account.updated_at``, which any profile
      save does.
    - **A new snow outlook** (SNOW-1575) at a forecast point one of its
      powder places is read at (:func:`_powder_accounts`), or a powder
      alert still undelivered (``FAILED``, or a stale ``PENDING``) for an
      open event. The data feed writes no outlooks, so on an instance fed
      by it this never opens the gate.

    Over-selecting is safe: an account evaluated with nothing new is
    told nothing. The queries do not grow with the number of accounts.

    Args:
        since: The watermark (:func:`last_evaluated_at`).
        now: The run's time.

    Returns:
        The accounts' primary keys.

    """
    today = local_now(now).date()
    days = [today, today + datetime.timedelta(days=1)]
    window = since - GATE_OVERLAP
    wanted = (
        Q(
            pk__in=BulletinAlert.objects.filter(target_date__in=days)
            .filter(
                Q(outcome=BulletinAlert.Outcome.FAILED)
                | Q(
                    outcome=BulletinAlert.Outcome.PENDING,
                    updated_at__lt=now - STALE_PENDING,
                )
            )
            # A failure a later row has superseded is not undelivered:
            # evaluate_account reads that later row and has nothing to
            # retry (Codex, PR #1567).
            .exclude(
                Exists(
                    BulletinAlert.objects.filter(
                        account_id=OuterRef("account_id"),
                        region_id=OuterRef("region_id"),
                        target_date=OuterRef("target_date"),
                        updated_at__gt=OuterRef("updated_at"),
                    ).exclude(outcome=BulletinAlert.Outcome.FAILED)
                )
            )
            .values("account_id")
        )
        | Q(
            user_id__in=Favourite.objects.filter(updated_at__gt=window).values(
                "user_id"
            )
        )
        | Q(
            user_id__in=TripParticipant.objects.filter(
                Q(updated_at__gt=window) | Q(trip__updated_at__gt=window)
            ).values("user_id")
        )
        | Q(alerts_enabled_at__gt=window)
        | Q(
            pk__in=PowderAlert.objects.open_at(now, POWDER_EVENT_OPEN_FOR)
            .filter(
                Q(outcome=PowderAlert.Outcome.FAILED)
                | Q(
                    outcome=PowderAlert.Outcome.PENDING,
                    updated_at__lt=now - STALE_PENDING,
                )
            )
            .values("account_id")
        )
    )
    powder_users = _powder_accounts(window, today, days)
    if powder_users:
        wanted |= Q(user_id__in=powder_users)
    regions = _changed_regions(since, window, days)
    if regions:
        wanted |= Q(
            user_id__in=Favourite.objects.alert_places()
            .filter(Q(region_id__in=regions) | Q(resort__region_id__in=regions))
            .values("user_id")
        )
        trips = _trips_crossing(regions, days)
        if trips:
            wanted |= Q(
                user_id__in=TripParticipant.objects.filter(trip_id__in=trips).values(
                    "user_id"
                )
            )
    return set(Account.objects.alerting().filter(wanted).values_list("pk", flat=True))


# ---------------------------------------------------------------------------
# The bell: what an account was sent (SNOW-1333)
# ---------------------------------------------------------------------------

# How far back the map's bell lists alerts (Hugo, 2026-10-30: one week).
RECENT_ALERT_DAYS: int = 7


@dataclass(frozen=True)
class SentAlert:
    """One message an account was sent, as the map's bell lists it."""

    title: str
    body: str
    url: str
    sent_at: datetime.datetime


def recent_alerts(account: Account, now: datetime.datetime) -> list[SentAlert]:
    """
    Return the messages an account was sent in the past week, newest first.

    A powder alert (SNOW-1575) is listed per place, with its own words and
    link, beside the bulletin messages.

    A bundle writes one row per place, each carrying the whole message, and
    ``_worker_deliver_alert`` stamps them all with one ``updated_at``, so
    rows with the same words and the same send time are one message. Two
    sends with the same words (a second update in one validity window) stay
    two entries.

    Args:
        account: The account.
        now: The current time.

    Returns:
        One entry per message.

    """
    rows = (
        BulletinAlert.objects.filter(
            account=account,
            updated_at__gte=now - datetime.timedelta(days=RECENT_ALERT_DAYS),
        )
        .sent()
        .exclude(title="")
        .order_by("-updated_at", "-id")
        .only("title", "body", "url", "updated_at")
    )
    out: list[SentAlert] = []
    for row in rows:
        if out and (
            out[-1].title,
            out[-1].body,
            out[-1].url,
            out[-1].sent_at,
        ) == (row.title, row.body, row.url, row.updated_at):
            continue
        out.append(SentAlert(row.title, row.body, row.url, row.updated_at))
    # SNOW-1575: each powder place sent is an entry of its own, with its
    # snow sentence and a link to the place.
    out.extend(
        SentAlert(row.title, row.body, row.url, row.updated_at)
        for row in PowderAlert.objects.filter(
            account=account,
            updated_at__gte=now - datetime.timedelta(days=RECENT_ALERT_DAYS),
        )
        .sent()
        .exclude(title="")
        .order_by("-updated_at", "-id")
        .only("title", "body", "url", "updated_at")
    )
    out.sort(key=lambda a: a.sent_at, reverse=True)
    return out
