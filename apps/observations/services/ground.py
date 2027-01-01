"""
apps/observations/services/ground.py — what people found on the ground.

The one reading of "which field reports does this day show" (SNOW-1290,
SNOW-1291), shared by the map's "On the ground" layer
(``apps.map.api.community_reports_geojson``) and the region panel's
section of the same name (``apps.public.bulletin_panels.build_bulletin_body``):

* ``report_window`` turns the day on screen into the ``[start, end)``
  window read: today is live (today) plus recent (the three days before),
  any past day is that day only, and a future day reads nothing.
* ``ground_for_region`` groups a region's rows in that window into
  reports — one per ``submission`` (SNOW-1289), carrying every type it
  ticked and its most serious family — split into the panel's sections.
  Given a ``viewer``, each report also says whether it is the viewer's
  own (``GroundReport.mine``, SNOW-1480); the body then renders "You".
* ``public_point`` rounds a report's coordinate to ``PUBLIC_PLACES``
  decimal places (about 80–110 m), the only precision any public reader
  gets: the map's layer and ``reports_near`` both go through it.
* ``reports_near`` (SNOW-1794) reads the reports of the last few days
  within a radius of a point, as the public MCP server's
  ``get_observations`` tells them: grouped by report, each with its types,
  family, time, region and rounded coordinate, and nothing about who
  wrote it.

Read docs/decisions/an-observation-is-live-today-and-recent-for-three-days.md.
"""

from __future__ import annotations

import datetime
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID

from django.utils import timezone

from apps.observations.models import FieldObservation, leading_family
from track.geo import haversine_km

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from apps.regions.models import MicroRegion

logger = logging.getLogger(__name__)

# How many local days before today a report is still shown, as "recent".
# Today's reports are "live"; conditions change overnight, so the day
# boundary is the reset rather than a rolling hour count.
RECENT_DAYS = 3

# The decimal places a report's coordinate is rounded to before any public
# reader sees it: about 80–110 m.
PUBLIC_PLACES = 3

# Degrees of latitude per km, for reports_near's bounding box.
_DEGREES_PER_KM = 1 / 111.32


def local_midnight(day: datetime.date) -> datetime.datetime:
    """Return the start of ``day`` in ``settings.TIME_ZONE``, timezone-aware.

    Args:
        day: The local calendar day.

    Returns:
        Aware datetime at 00:00 local time on ``day``.

    """
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def report_window(
    day: datetime.date, today: datetime.date
) -> tuple[datetime.datetime, datetime.datetime] | None:
    """Return the ``[start, end)`` window of reports the day shows.

    * ``day`` is today — from local midnight ``RECENT_DAYS`` days back to
      the end of today. The end is tomorrow's midnight rather than ``now``
      so a report whose device clock runs a few seconds fast is not hidden
      until the server catches up.
    * ``day`` is in the past — that one local day, and nothing either side.
    * ``day`` is in the future — ``None``: nothing has been observed yet.

    Args:
        day: The day on screen.
        today: Today's local date.

    Returns:
        The aware ``(start, end)`` pair, or ``None`` for a future day.

    """
    if day > today:
        return None
    if day == today:
        start = local_midnight(today - datetime.timedelta(days=RECENT_DAYS))
    else:
        start = local_midnight(day)
    return start, local_midnight(day + datetime.timedelta(days=1))


@dataclass(frozen=True)
class GroundReport:
    """One report: the rows one submission wrote, as one thing to read.

    ``labels`` are the translated type labels, most serious family first
    (``OBSERVATION_TYPE`` declaration order). ``family`` is the most
    serious family among them, which colours the row as it does the pin.
    ``mine`` is whether the viewer the report was read for wrote it
    (SNOW-1480); always ``False`` when it was read for nobody.
    """

    submission: UUID
    observed_at: datetime.datetime
    family: str
    labels: tuple[str, ...]
    mine: bool = False

    def to_string(self) -> str:
        """Return a short human-readable description, for logs and tests."""
        when = f"{self.observed_at:%Y-%m-%d %H:%M}"
        return f"{self.family}: {', '.join(self.labels)} @ {when}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class Ground:
    """A region's reports for the day on screen, split into sections.

    ``is_today`` picks the shape: today has ``live`` and ``recent``; any
    other day has ``day`` alone. Each list is newest first.
    """

    page_date: datetime.date
    is_today: bool
    live: list[GroundReport] = field(default_factory=list)
    recent: list[GroundReport] = field(default_factory=list)
    day: list[GroundReport] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Return how many reports the day shows, across every section."""
        return len(self.live) + len(self.recent) + len(self.day)


def group_reports(
    rows: list[FieldObservation], viewer_id: int | None = None
) -> list[GroundReport]:
    """Group rows into reports, one per submission, newest first.

    The rows of one submission share an ``observed_at`` (SNOW-1289), so
    the first row seen stands for the report's time.

    Args:
        rows: FieldObservation rows, in any order.
        viewer_id: The primary key of the user the reports are read for, or
            ``None``. A report is ``mine`` when any of its rows is theirs.

    Returns:
        One ``GroundReport`` per distinct submission, newest first.

    """
    type_rank = {v: i for i, v in enumerate(FieldObservation.OBSERVATION_TYPE.values)}
    labels = dict(FieldObservation.OBSERVATION_TYPE.choices)
    grouped: dict[UUID, list[FieldObservation]] = {}
    for row in rows:
        grouped.setdefault(row.submission, []).append(row)
    reports: list[GroundReport] = []
    for submission, members in grouped.items():
        types = sorted(
            {m.observation_type for m in members},
            key=lambda t: type_rank.get(t, len(type_rank)),
        )
        reports.append(
            GroundReport(
                submission=submission,
                observed_at=members[0].observed_at,
                family=leading_family(types),
                labels=tuple(str(labels.get(t, t)) for t in types),
                mine=viewer_id is not None
                and any(m.user_id == viewer_id for m in members),
            )
        )
    reports.sort(key=lambda r: r.observed_at, reverse=True)
    return reports


def ground_for_region(
    region: MicroRegion,
    page_date: datetime.date,
    today: datetime.date | None = None,
    viewer: AbstractBaseUser | AnonymousUser | None = None,
) -> Ground:
    """Return the region's reports for ``page_date``, split into sections.

    One query over the window ``report_window`` gives, then grouping in
    Python: a region holds a handful of reports a day, not thousands.

    Args:
        region: The region the panel describes.
        page_date: The day on screen.
        today: Today's local date; defaults to ``timezone.localdate()``.
        viewer: The user the reports are read for (SNOW-1480): each of
            theirs is marked ``mine``. ``None`` or an anonymous user marks
            none — what a page every reader shares must pass.

    Returns:
        A ``Ground`` — empty for a future day.

    """
    today = today or timezone.localdate()
    viewer_id = viewer.pk if viewer is not None and viewer.is_authenticated else None
    is_today = page_date == today
    ground = Ground(page_date=page_date, is_today=is_today)
    window = report_window(page_date, today)
    if window is None:
        return ground
    rows = list(
        FieldObservation.objects.in_window(*window)
        .filter(region=region)
        .only("submission", "observed_at", "observation_type", "user_id")
    )
    for report in group_reports(rows, viewer_id):
        if not is_today:
            ground.day.append(report)
        elif timezone.localdate(report.observed_at) == today:
            ground.live.append(report)
        else:
            ground.recent.append(report)
    return ground


def public_point(latitude: float, longitude: float) -> tuple[float, float]:
    """Return a report's coordinate as a public reader may see it.

    Rounded to ``PUBLIC_PLACES`` decimal places (about 80–110 m), never the
    raw point.

    Args:
        latitude: The report's latitude.
        longitude: The report's longitude.

    Returns:
        ``(latitude, longitude)``, rounded.

    """
    return round(latitude, PUBLIC_PLACES), round(longitude, PUBLIC_PLACES)


@dataclass(frozen=True)
class NearReport:
    """One report near a point, as a public reader may see it (SNOW-1794).

    ``report`` is the grouped report (read for nobody, so never ``mine``);
    ``types`` its types' codes in the same order as its labels. The
    coordinate is ``public_point``'s, and ``distance_km`` is measured from
    it, so the distance gives away no more than the coordinate.
    """

    report: GroundReport
    types: tuple[str, ...]
    latitude: float
    longitude: float
    distance_km: float
    region_id: str | None
    region_name: str | None


def reports_near(
    latitude: float,
    longitude: float,
    *,
    days: int,
    radius_km: float,
    limit: int,
    today: datetime.date | None = None,
) -> list[NearReport]:
    """Return the reports of the last ``days`` days within ``radius_km`` of a point.

    The window is local days, today and the ``days - 1`` before it, each
    one the map already shows. One query over a bounding box, then each
    report's distance from its rounded coordinate, nearest reports kept
    within the radius, newest first.

    Args:
        latitude: The point's latitude.
        longitude: The point's longitude.
        days: How many local days, today included.
        radius_km: How far from the point a report may be.
        limit: The most reports returned.
        today: Today's local date; defaults to ``timezone.localdate()``.

    Returns:
        Up to ``limit`` reports, newest first.

    """
    today = today or timezone.localdate()
    start = local_midnight(today - datetime.timedelta(days=days - 1))
    end = local_midnight(today + datetime.timedelta(days=1))
    lat_span = radius_km * _DEGREES_PER_KM
    lon_span = lat_span / max(0.1, math.cos(math.radians(latitude)))
    rows = list(
        FieldObservation.objects.in_window(start, end)
        .filter(
            location__latitude__gte=latitude - lat_span,
            location__latitude__lte=latitude + lat_span,
            location__longitude__gte=longitude - lon_span,
            location__longitude__lte=longitude + lon_span,
        )
        .select_related("location", "region")
        .only(
            "submission",
            "observed_at",
            "observation_type",
            "location__latitude",
            "location__longitude",
            "region__region_id",
            "region__name",
        )
    )
    type_rank = {v: i for i, v in enumerate(FieldObservation.OBSERVATION_TYPE.values)}
    first_row: dict[UUID, FieldObservation] = {}
    types: dict[UUID, set[str]] = {}
    for row in rows:
        first_row.setdefault(row.submission, row)
        types.setdefault(row.submission, set()).add(row.observation_type)
    near: list[NearReport] = []
    for report in group_reports(rows):
        row = first_row[report.submission]
        point = public_point(row.location.latitude, row.location.longitude)
        distance = haversine_km(latitude, longitude, *point)
        if distance > radius_km:
            continue
        near.append(
            NearReport(
                report=report,
                types=tuple(
                    sorted(
                        types[report.submission],
                        key=lambda t: type_rank.get(t, len(type_rank)),
                    )
                ),
                latitude=point[0],
                longitude=point[1],
                distance_km=round(distance, 1),
                region_id=row.region.region_id if row.region else None,
                region_name=row.region.name if row.region else None,
            )
        )
    return near[:limit]
