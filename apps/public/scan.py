"""
apps/public/scan.py — the sticker's scan page: one place's conditions, on one screen.

SNOW-1773. The promo QR sticker says "Scan for today's conditions" and
encodes ``/scan`` (SNOW-1710). The page it opens shows one place: Verbier on
load, or, after "Show me local conditions", the resort nearest the phone or,
past ``SCAN_NEAR_KM``, the avalanche region the phone is in. For that place
it shows the day's danger tile with one line from the bulletin, then either
the week's snow at the resort's top (``SCAN_SNOW_MIN_CM`` or more) or the
week's weather, and a link into the map.

Two builders return one shape, ``ScanBody``, which
``public/partials/_scan_body.html`` renders without knowing which built it:
``build_resort_scan`` for a resort and ``build_region_scan`` for a region.
They read what the resort page and the Android widget read
(``_resort_bulletin_context``, ``_resort_forecast_points``,
``widget_api.danger_summary`` / ``build_week``), so the three never disagree.

The day is the place's region's: tomorrow once tomorrow's bulletin is out
(the evening release, the rule the Today page and the widget's day-to-day
cells use), today until then. Everything on the page follows that day,
the weather included (Hugo, 29 Dec 2026: "consistency").

The danger level is the region's, never the resort's
(``docs/decisions/a-resort-has-no-avalanche-danger.md``): the region's name
rides with it, for the tile's accessible label.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass
from typing import Any, Literal

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.bulletins.models import RegionDayRating
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.point_match import region_for_point
from apps.weather.models import Weather
from apps.weather.services.nearest import NearestForecast, nearest_forecast
from apps.weather.services.snow_week import SnowWeek, lead_index
from apps.weather.services.weather_display import following_rows
from track.geo import haversine_km

from .bulletin_panels import (
    _resort_bulletin_context,
    _resort_forecast_points,
    _resort_snow_week,
)
from .templatetags.weather_tags import compass_point
from .widget_api import build_week, danger_summary, resort_freezing_level

logger = logging.getLogger(__name__)

# The resort the page shows on load: the stickers go up in Verbier first.
SCAN_DEFAULT_RESORT = "verbier"

# The week's snow at the resort's top that earns the snow card; below it the
# page shows the week's weather instead (Hugo, 29 Dec 2026).
SCAN_SNOW_MIN_CM = 5

# How far the nearest resort may be and still stand for the phone's place;
# past it the page shows the avalanche region the phone is in.
SCAN_NEAR_KM = 30.0

# The sticker's fivebar campaign (SNOW-1710), on the page's own address and
# on every link into the map, so a map opened from the page counts as the
# sticker's.
SCAN_TAGS = "utm_source=sticker&utm_medium=print&utm_campaign=stickers-2026"


@dataclass(frozen=True)
class ScanBody:
    """What the scan page shows for one place on one day.

    Attributes:
        title: The place's name, the page's heading.
        eyebrow: The line above it: "Today · Tue 29 Dec", "Tomorrow · …"
            or "Near you · …".
        day: The day shown.
        danger: ``day_rating``, ``label``, ``summary`` and ``region_name``,
            or None when the region has no rating that day.
        snow: The snow card's week (the lead point alone), or None.
        weather: The weather card's ``days`` (``build_week`` dicts with a
            ``weekday``),
            ``freezing_level_m`` and ``wind_kmh`` / ``wind_from``, or None.
        map_url: Where "Open the map" goes.

    """

    title: str
    eyebrow: str
    day: datetime.date
    danger: dict[str, Any] | None
    snow: SnowWeek | None
    weather: dict[str, Any] | None
    map_url: str

    def to_string(self) -> str:
        """Return the body in one line, for logs and test failures."""
        card = "snow" if self.snow else "weather" if self.weather else "none"
        return f"scan {self.title} {self.day} ({card})"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def shown_day(region: MicroRegion, today: datetime.date) -> datetime.date:
    """Return the day the page shows for a region: tomorrow once it is out.

    Args:
        region: The place's avalanche region.
        today: The server's local date.

    Returns:
        Tomorrow when the region has a rated bulletin for it, else today.

    """
    tomorrow = today + datetime.timedelta(days=1)
    released = (
        RegionDayRating.objects.filter(
            region=region, date=tomorrow, source_bulletin__isnull=False
        )
        .exclude(max_rating=RegionDayRating.Rating.NO_RATING)
        .exists()
    )
    return tomorrow if released else today


def _eyebrow(day: datetime.date, today: datetime.date, *, near: bool) -> str:
    """Return the line above the title.

    Args:
        day: The day shown.
        today: The server's local date.
        near: Whether the place was found from the phone's location.

    Returns:
        "Today · Tue 29 Dec", "Tomorrow · Wed 30 Dec", "Near you · Tue 29
        Dec" or "Near you · Tomorrow · Wed 30 Dec".

    """
    date_text = date_format(day, "D j M")
    if near:
        if day == today:
            return _("Near you · %(date)s") % {"date": date_text}
        return _("Near you · Tomorrow · %(date)s") % {"date": date_text}
    if day == today:
        return _("Today · %(date)s") % {"date": date_text}
    return _("Tomorrow · %(date)s") % {"date": date_text}


def _danger(region: MicroRegion, day: datetime.date) -> dict[str, Any] | None:
    """Return the region's danger for the day, with its one line.

    Args:
        region: The avalanche region.
        day: The day shown.

    Returns:
        ``day_rating``, ``label``, ``summary`` and ``region_name``, or None
        when no bulletin rated the region that day.

    """
    bulletin = _resort_bulletin_context(region, day)
    day_rating = bulletin["day_rating"]
    if day_rating is None:
        return None
    source = day_rating.source_bulletin
    return {
        "day_rating": day_rating,
        "label": str(bulletin["level_label"]),
        "summary": danger_summary((source.render_model or {}) if source else {}),
        "region_name": region.name,
    }


def _week_snow_cm(row: Weather) -> int | None:
    """Return a point's week of snow, in whole centimetres, or None if unknown.

    The daily figures are summed unrounded and only the week is rounded, so
    seven days of 0.4 cm read 3 cm, not none.

    Args:
        row: The point's row for the day shown; the six after it are read.

    Returns:
        The rounded sum, or None when the week is short or a day has no
        figure, so the card never says "no snow" about a week it cannot see
        whole.

    """
    figures = [r.snowfall_sum for r in (row, *following_rows(row))]
    known = [cm for cm in figures if cm is not None]
    if len(figures) < 7 or len(known) < len(figures):
        return None
    return round(sum(known))


def _stated_snow_cm(week: SnowWeek | None) -> int | None:
    """Return the top point's week as the weather card states it.

    Args:
        week: The lead point's snow week, or None.

    Returns:
        0 for a whole week under the snow week's bar, the whole centimetres
        for a whole week with some, or None when any day is missing (the
        card then states no figure at all).

    """
    if week is None or week.lead.total is None:
        return None
    if week.state == "no_snow":
        return 0
    if week.state == "snowy":
        return round(week.lead.total)
    return None


def _weather(
    row: Weather | None,
    freezing_level_m: int | None,
    *,
    snow_cm: int | None | Literal[False] = False,
    source: NearestForecast | None = None,
) -> dict[str, Any] | None:
    """Return the weather card for one point's row of the day shown.

    Args:
        row: The point's ``Weather`` row for the day, or None.
        freezing_level_m: The day's 0° level, or None.
        snow_cm: The week's snow as the card should state it (a resort's
            top point), None when unknown, or False (the default) to sum
            this row's own week.
        source: The borrowed point, when the row is not the place's own
            (the region fallback), so the card can say where it is from.

    Returns:
        ``days`` (the week from the day, ``build_week``'s dicts),
        ``snow_cm`` (the heading's figure, or None for no heading),
        ``source`` (the borrowed point, or None),
        ``freezing_level_m``, ``wind_kmh`` and ``wind_from``, or None
        without a row.

    """
    if row is None:
        return None
    days = build_week(row)
    return {
        "days": [
            {
                **day,
                "weekday": date_format(datetime.date.fromisoformat(day["date"]), "D"),
            }
            for day in days
        ],
        "snow_cm": _week_snow_cm(row) if snow_cm is False else snow_cm,
        "source": source,
        "freezing_level_m": freezing_level_m,
        "wind_kmh": (
            round(row.wind_speed_10m_max)
            if row.wind_speed_10m_max is not None
            else None
        ),
        "wind_from": compass_point(row.wind_direction_10m_dominant),
    }


def _map_url(*, resort_slug: str = "", region_id: str = "") -> str:
    """Return "Open the map"'s address, tagged for the sticker.

    Args:
        resort_slug: The resort to fly to (``?resort=``), or "".
        region_id: The region to open (``#<region_id>``), or "".

    Returns:
        ``/map/?resort=<slug>&<tags>`` or ``/map/?<tags>#<region_id>``.

    """
    if resort_slug:
        return f"/map/?resort={resort_slug}&{SCAN_TAGS}"
    return f"/map/?{SCAN_TAGS}#{region_id}"


def build_resort_scan(
    resort: Resort, now: datetime.datetime, *, near: bool = False
) -> ScanBody:
    """Build the scan page for one resort.

    Args:
        resort: The resort, with ``region`` and ``location`` loaded.
        now: The current time.
        near: Whether it was found from the phone's location.

    Returns:
        The resort's ``ScanBody``: the snow card when its top point's week
        holds ``SCAN_SNOW_MIN_CM`` or more, else the weather card read at
        its Base (the village).

    """
    today = timezone.localdate(now)
    region = resort.region
    day = shown_day(region, today)
    points = _resort_forecast_points(resort, day, now)
    snow: SnowWeek | None = None
    weather: dict[str, Any] | None = None
    if points:
        lead = points[lead_index([(p["role"], p["elevation_m"]) for p in points])]
        # The chart is anchored on the real date, so after the evening
        # release today is still "today" and yesterday's snow "fallen".
        week = _resort_snow_week(resort, [lead], today, now)
        if (
            week is not None
            and week.lead.total is not None
            and week.lead.total >= SCAN_SNOW_MIN_CM
        ):
            snow = week
        else:
            base = next((p for p in points if p["role"] == "base"), points[0])
            weather = _weather(
                base["weather"],
                resort_freezing_level(
                    [
                        p["weather"].freezing_level_height
                        for p in points
                        if p["weather"] is not None
                        and p["weather"].freezing_level_height is not None
                    ]
                ),
                snow_cm=_stated_snow_cm(week),
            )
    return ScanBody(
        title=resort.name,
        eyebrow=_eyebrow(day, today, near=near),
        day=day,
        danger=_danger(region, day),
        snow=snow,
        weather=weather,
        map_url=_map_url(resort_slug=resort.slug),
    )


def build_region_scan(
    region: MicroRegion, latitude: float, longitude: float, now: datetime.datetime
) -> ScanBody:
    """Build the scan page for the avalanche region the phone is in.

    A region has no Top point, so there is no snow card: the weather card is
    the nearest forecast point's.

    Args:
        region: The region holding the phone's position.
        latitude: The phone's latitude, rounded.
        longitude: Its longitude, rounded.
        now: The current time.

    Returns:
        The region's ``ScanBody``.

    """
    today = timezone.localdate(now)
    day = shown_day(region, today)
    nearest = nearest_forecast(latitude, longitude, day)
    row = nearest.row if nearest is not None else None
    freezing = (
        resort_freezing_level([row.freezing_level_height])
        if row is not None and row.freezing_level_height is not None
        else None
    )
    return ScanBody(
        title=region.name,
        eyebrow=_eyebrow(day, today, near=True),
        day=day,
        danger=_danger(region, day),
        snow=None,
        weather=_weather(row, freezing, source=nearest),
        map_url=_map_url(region_id=region.region_id),
    )


def default_resort() -> Resort | None:
    """Return the resort the page shows on load, or None if it is missing.

    Returns:
        ``SCAN_DEFAULT_RESORT`` with its region and pin loaded.

    """
    return (
        Resort.objects.select_related("region", "location")
        .filter(slug=SCAN_DEFAULT_RESORT)
        .first()
    )


def nearest_resort(latitude: float, longitude: float) -> Resort | None:
    """Return the live ski resort nearest a point, within ``SCAN_NEAR_KM``.

    One query: every live resort (not touring terrain) with its pin and
    region loaded, then the distance in Python, as ``trip_naming`` does.

    Args:
        latitude: The point's latitude.
        longitude: Its longitude.

    Returns:
        The nearest resort, or None when none is within ``SCAN_NEAR_KM``.

    """
    best: Resort | None = None
    best_km = SCAN_NEAR_KM
    for resort in Resort.objects.live().resorts().select_related("region", "location"):
        pin = resort.pin_coordinates
        if pin is None:
            continue
        distance = haversine_km(latitude, longitude, pin[0], pin[1])
        if distance <= best_km:
            best, best_km = resort, distance
    return best


def nearest_scan_place(
    latitude: float, longitude: float, now: datetime.datetime
) -> ScanBody | None:
    """Return the scan page for the phone's place, or None off the map.

    Args:
        latitude: The phone's latitude, rounded.
        longitude: Its longitude, rounded.
        now: The current time.

    Returns:
        The nearest resort's body within ``SCAN_NEAR_KM``; else the body of
        the region holding the point; else None, outside every region.

    """
    resort = nearest_resort(latitude, longitude)
    if resort is not None:
        return build_resort_scan(resort, now, near=True)
    region = region_for_point(latitude, longitude)
    if region is not None:
        return build_region_scan(region, latitude, longitude, now)
    return None
