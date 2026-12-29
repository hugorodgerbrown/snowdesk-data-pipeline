"""
apps/public/widget_api.py — The home screen widget's one JSON endpoint.

``GET /api/widget/resorts/<slug>/`` answers what the Android widget
(``android/``) draws for one resort today: the region's danger level with a
one-sentence summary, and the resort's Base / Mid / Top weather. It reads
the same services the resort page does (``_resort_forecast_points`` and
``_resort_bulletin_context`` in ``bulletin_panels``), so the widget and the
page can never disagree.

The level is the REGION's, named beside it, never the resort's
(``docs/decisions/a-resort-has-no-avalanche-danger.md``): the payload
carries ``danger.region_name`` so a client can say so.

Public and cacheable like ``resorts.geojson``: nothing here reads
``request.user`` or the session, which would add ``Vary: Cookie``.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers

from apps.bulletins.models import RegionDayRating
from apps.regions.models import MicroRegion, Resort
from apps.weather.models import Weather
from apps.weather.services.weather_display import (
    following_rows,
    weather_code_icon_bucket,
    weather_icon_filename,
)

from .bulletin_panels import (
    DANGER_PANEL_META,
    _resort_bulletin_context,
    _resort_forecast_points,
    plain_text,
)

logger = logging.getLogger(__name__)

# The widget refreshes hourly; five minutes matches the map's feeds.
_WIDGET_CACHE_MAX_AGE = 300

# How far back the day-to-day danger widget reaches: its widest size is five
# cells, one day each, ending at the newest bulletin (SNOW-1687). Tomorrow
# makes the sixth day, sent so the widget can end on it once it is out.
DANGER_DAYS_BACK = 4

# The summary's ceiling. The widget ellipsises at two lines anyway; this
# only keeps a long snowpack paragraph off the wire.
_SUMMARY_MAX_CHARS = 280


def _round(value: float | None) -> int | None:
    """Round a weather figure to a whole number, keeping a gap a gap.

    Args:
        value: The figure, or None when the row has none.

    Returns:
        The rounded integer, or None.

    """
    return round(value) if value is not None else None


def danger_summary(
    render_model: dict[str, Any], *, max_chars: int | None = _SUMMARY_MAX_CHARS
) -> str:
    """Return the one-line danger summary the widget shows under the level.

    The first avalanche problem's comment, in the provider's editorial order
    (``traits[].problems[]``), is the forecaster's own one-line reason for
    the level. A bulletin naming no problem falls back to the snowpack
    paragraph. Either is plain text, trimmed to ``max_chars``.

    Args:
        render_model: The source bulletin's stored render model.
        max_chars: The widget's length limit; None returns the text whole,
            for a caller that cuts it at a sentence instead (the sticker page).

    Returns:
        The summary, or ``""`` when the bulletin has neither.

    """
    text = ""
    for trait in render_model.get("traits") or []:
        for problem in trait.get("problems") or []:
            text = plain_text(problem.get("comment_html"))
            if text:
                break
        if text:
            break
    if not text:
        prose = render_model.get("prose") or {}
        text = plain_text(prose.get("snowpack_structure"))
    text = " ".join(text.split())
    if max_chars is not None and len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def resort_freezing_level(levels: list[float]) -> int | None:
    """Return the resort's one 0° level from its points' figures.

    The 0° level is a property of the air mass, not of the point, so the
    points' figures differ only by the model's grid cells. The widget shows
    it once (SNOW-1682); this is their mean, rounded to the nearest 10 m.

    Args:
        levels: The points' freezing level heights, in metres.

    Returns:
        The rounded mean, or None with no figures.

    """
    if not levels:
        return None
    return int(round(sum(levels) / len(levels), -1))


def build_week(weather: Weather | None) -> list[dict[str, Any]]:
    """Build one point's week: its lead day, then the days after it.

    The same rows, in the same order, as the weather point page's 7-day
    strip (``build_point_forecast_panel``), so the widget's tall size and the
    site agree. The icon is always the day variant, as the map's is: a day's
    tile summarises the whole day.

    Args:
        weather: The point's row for today, or None when it has none.

    Returns:
        Up to ``FORECAST_DAYS`` dicts of ``date``, ``icon`` (an SVG basename
        such as ``"light_snow.svg"``), ``temp_max_c``, ``temp_min_c`` and
        ``snow_cm``, oldest first. Empty when ``weather`` is None.

    """
    if weather is None:
        return []
    return [
        {
            "date": row.observed_on.isoformat(),
            "icon": weather_icon_filename(
                weather_code_icon_bucket(row.weather_code), "day"
            ),
            "temp_max_c": _round(row.temperature_2m_max),
            "temp_min_c": _round(row.temperature_2m_min),
            "snow_cm": _round(row.snowfall_sum),
        }
        for row in (weather, *following_rows(weather))
    ]


def build_danger_days(
    region: MicroRegion, today: datetime.date
) -> list[dict[str, Any]]:
    """Return the region's danger from four days ago to tomorrow.

    The day-to-day danger widget draws one day per cell, one to five cells
    wide, ending at the newest bulletin (SNOW-1683, SNOW-1687). Tomorrow has
    a level only once its bulletin has arrived (SLF's evening issue, usually
    at 5 pm), so a null level for tomorrow means "not out yet"; the widget
    ends on today until then. A day with no rated bulletin is null too.

    Args:
        region: The resort's MicroRegion.
        today: The day shown.

    Returns:
        ``DANGER_DAYS_BACK + 2`` dicts of ``date``, ``level`` (1–5 or
        None) and ``key`` (the rating, or None), oldest first.

    """
    days = [
        today + datetime.timedelta(days=offset)
        for offset in range(-DANGER_DAYS_BACK, 2)
    ]
    ratings = {
        rating.date: rating.max_rating
        for rating in RegionDayRating.objects.filter(
            region=region, date__in=days, source_bulletin__isnull=False
        )
        .exclude(max_rating=RegionDayRating.Rating.NO_RATING)
        .only("date", "max_rating")
    }
    result = []
    for day in days:
        key = ratings.get(day)
        number = (DANGER_PANEL_META.get(key) or {}).get("number") if key else None
        result.append(
            {
                "date": day.isoformat(),
                "level": int(number) if number else None,
                "key": key,
            }
        )
    return result


def _hour_slot(row: dict[str, Any]) -> int | None:
    """Return the hour of day (0–23) an hourly row is for, from its ``time``.

    Args:
        row: One ``HourlyRow`` dict, ``time`` being ``YYYY-MM-DDTHH:MM``.

    Returns:
        The hour, or None when ``time`` is unreadable.

    """
    raw = row.get("time")
    if not isinstance(raw, str) or len(raw) < 13 or not raw[11:13].isdigit():
        return None
    hour = int(raw[11:13])
    return hour if 0 <= hour < 24 else None


def _hourly_slots(weather: Weather | None, key: str) -> list[float | None]:
    """Project one hourly variable of a point's day onto 24 hour slots.

    Args:
        weather: The point's row for today, or None.
        key: The ``HourlyRow`` key to read.

    Returns:
        Twenty-four values, None where the hour is missing or null.

    """
    slots: list[float | None] = [None] * 24
    for row in (weather.hourly or []) if weather else []:
        hour = _hour_slot(row)
        value = row.get(key)
        if hour is not None and isinstance(value, (int, float)):
            slots[hour] = float(value)
    return slots


def build_freezing_day(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the resort's 0° level hour by hour today, for the freezing widget.

    The freezing level widget (SNOW-1684) draws the day's curve against
    the resort's highest point, so the freeze-thaw cycle shows: where the
    0° level sits overnight, how high it climbs and where it falls back to.
    Each hour is the mean of the points' figures, as ``resort_freezing_level``
    takes for the day, rounded to 10 m.

    ``warm_aloft`` is true when, in some hour, the 0° level is above the top
    point while the top point's own temperature is below zero. Both are
    right: the freezing level is the model's free-air figure, while the
    point's temperature is 2 m air brought down to the point's height, and
    under an inversion they part. The widget says so rather than leaving the
    reader to take it for a bug.

    Args:
        points: ``_resort_forecast_points``' dicts, with ``weather`` and
            ``elevation_m``.

    Returns:
        ``{"hours": [24 ints or None], "top_m": int | None,
        "warm_aloft": bool}``, or None when no point has an hourly
        freezing level today.

    """
    per_point = [_hourly_slots(p["weather"], "freezing_level_height") for p in points]
    hours: list[int | None] = []
    for hour in range(24):
        values = [v for slots in per_point if (v := slots[hour]) is not None]
        hours.append(int(round(sum(values) / len(values), -1)) if values else None)
    if all(value is None for value in hours):
        return None
    with_height = [p for p in points if p["elevation_m"] is not None]
    top = max(with_height, key=lambda p: p["elevation_m"], default=None)
    top_m = _round(top["elevation_m"]) if top else None
    warm_aloft = False
    if top is not None and top_m is not None:
        temps = _hourly_slots(top["weather"], "temperature_2m")
        warm_aloft = any(
            level is not None and temp is not None and level > top_m and temp < 0
            for level, temp in zip(hours, temps, strict=True)
        )
    return {"hours": hours, "top_m": top_m, "warm_aloft": warm_aloft}


def build_widget_snapshot(resort: Resort, today: datetime.date) -> dict[str, Any]:
    """Build the widget's payload for one resort on one day.

    Args:
        resort: The resort, with ``region`` and ``location`` loaded.
        today: The day shown — the server's local date.

    Returns:
        The payload described in ``widget_resort``'s docstring.

    """
    region = resort.region
    bulletin = _resort_bulletin_context(region, today)
    day_rating = bulletin["day_rating"]
    danger: dict[str, Any] | None = None
    if day_rating is not None:
        meta = DANGER_PANEL_META.get(day_rating.max_rating) or {}
        source_bulletin = day_rating.source_bulletin
        danger = {
            "level": int(meta["number"]) if meta.get("number") else None,
            "key": day_rating.max_rating,
            "label": str(bulletin["level_label"]),
            "region_id": region.region_id,
            "region_name": region.name,
            "source": str(bulletin["bulletin_source_label"]),
            "summary": danger_summary(
                (source_bulletin.render_model or {}) if source_bulletin else {}
            ),
        }

    forecast_points = _resort_forecast_points(resort, today, timezone.now())
    points = []
    for point in forecast_points:
        weather = point["weather"]
        lender = point["source"]
        points.append(
            {
                "role": point["role"],
                "label": point["label"],
                "elevation_m": point["elevation_m"],
                "temp_min_c": _round(weather.temperature_2m_min) if weather else None,
                "temp_max_c": _round(weather.temperature_2m_max) if weather else None,
                "snow_cm": _round(weather.snowfall_sum) if weather else None,
                "wind_kmh": _round(weather.wind_speed_10m_max) if weather else None,
                # Where the wind comes from, in degrees: the widget draws an
                # arrow for it beside the speed (SNOW-1682).
                "wind_direction_deg": (
                    _round(weather.wind_direction_10m_dominant) if weather else None
                ),
                "freezing_level_m": (
                    _round(weather.freezing_level_height) if weather else None
                ),
                # An uncurated resort's Base may be another point's forecast
                # (docs/decisions/a-resort-is-listed-before-it-is-curated.md);
                # the widget names it, as the resort page does.
                "borrowed_from": (
                    {
                        "name": str(lender.label),
                        "distance_km": round(lender.distance_km, 1),
                    }
                    if lender is not None
                    else None
                ),
                # The widget's tall size shows one point's week (SNOW-1681).
                "week": build_week(weather),
            }
        )

    fetched = [p["weather"].fetched_at for p in forecast_points if p["weather"]]
    freezing_levels = [
        p["weather"].freezing_level_height
        for p in forecast_points
        if p["weather"] and p["weather"].freezing_level_height is not None
    ]
    base_url = settings.SITE_BASE_URL.rstrip("/")
    return {
        "version": 1,
        "resort": {
            "slug": resort.slug,
            "name": resort.name,
            "url": f"{base_url}{resort.get_absolute_url()}",
        },
        "date": today.isoformat(),
        "danger": danger,
        # One 0° level for the resort: the widget draws it once, as a line
        # between the points at its height (SNOW-1682).
        "freezing_level_m": resort_freezing_level(freezing_levels),
        # The 0° level hour by hour, for the freezing level widget (SNOW-1684).
        "freezing_day": build_freezing_day(forecast_points),
        # Yesterday, today and tomorrow, for the day-to-day widget (SNOW-1683).
        "danger_days": build_danger_days(region, today),
        "points": points,
        "generated_at": min(fetched).isoformat() if fetched else None,
    }


@require_GET
@vary_on_headers("Accept-Encoding")
@cache_control(public=True, max_age=_WIDGET_CACHE_MAX_AGE)
def widget_resort(request: HttpRequest, slug: str) -> JsonResponse:
    """Return the home screen widget's snapshot of one resort today.

    Response shape::

        {
          "version": 1,
          "resort": {"slug": "verbier", "name": "Verbier",
                     "url": "https://snowdesk.info/resorts/verbier/"},
          "date": "2026-12-16",
          "danger": {"level": 2, "key": "moderate", "label": "Moderate",
                     "region_id": "CH-4115", "region_name": "Martigny-Verbier",
                     "source": "SLF", "summary": "With new snow and …"},
          "freezing_level_m": 3460,
          "freezing_day": {"hours": [3480, 3450, …, 2950], "top_m": 3292,
                           "warm_aloft": true},
          "danger_days": [
            {"date": "2026-12-12", "level": 3, "key": "considerable"}, …
            {"date": "2026-12-15", "level": 1, "key": "low"},
            {"date": "2026-12-16", "level": 2, "key": "moderate"},
            {"date": "2026-12-17", "level": null, "key": null}
          ],
          "points": [
            {"role": "base", "label": "Base", "elevation_m": 1500,
             "temp_min_c": 8, "temp_max_c": 10, "snow_cm": 0,
             "wind_kmh": 6, "wind_direction_deg": 270,
             "freezing_level_m": 3460, "borrowed_from": null,
             "week": [{"date": "2026-12-16", "icon": "cloudy.svg",
                       "temp_max_c": 10, "temp_min_c": 8, "snow_cm": 0}, …]},
            …
          ],
          "generated_at": "2026-12-16T06:01:00+00:00"
        }

    ``danger`` is null with no rated bulletin today. ``borrowed_from`` names
    the point an uncurated resort's Base forecast is read from, else null.
    A point with no row today keeps its role and height with null figures
    and an empty ``week``. ``week`` is today and the days after it, as the
    weather point page's strip shows them (SNOW-1681).
    ``danger_days`` is the region's level from four days ago to tomorrow,
    oldest first; tomorrow's is null until its bulletin arrives.
    ``freezing_level_m`` is the resort's one 0° level, the mean of its
    points' figures; null with none.
    ``freezing_day`` is today's 0° level hour by hour (24 slots, null where
    missing), the highest point's height, and whether the 0° level is above
    that point in an hour its own temperature is below zero; null with no
    hourly freezing level.
    ``generated_at`` is the oldest fetch among the points, as a payload is
    only as fresh as its stalest part; null with no rows.

    Args:
        request: The incoming HTTP request.
        slug: The resort's slug.

    Returns:
        The JSON payload; 404 for an unknown or retired resort.

    """
    resort = get_object_or_404(
        Resort.all_objects.select_related("region", "location"), slug=slug
    )
    if resort.is_retired:
        raise Http404("Retired resort")
    payload = build_widget_snapshot(resort, timezone.localdate())
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})
