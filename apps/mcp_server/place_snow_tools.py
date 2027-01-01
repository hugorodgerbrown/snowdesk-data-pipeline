"""
apps/mcp_server/place_snow_tools.py — the place's snow MCP App's tool (SNOW-1796).

One model-facing tool behind the ``ui://snowdesk/place-snow.html`` view:
"How much snow is Verbier getting, and can I trust it?" as one chart.

``show_place_snow`` composes what SNOW-1794's weather tools read into one
result, so the view needs no further call:

* the forecast at each of the place's points (``get_place_forecast``'s
  points and rows: Base, Mid and Top, a borrowed Base naming its lender);
* the measured snow at the place's one station, the first
  ``get_measured_snow`` returns for it, over the 7 days before today
  (Europe/Zurich), with the latest snow depth in that window;
* per point, what its forecast said 3 days before each of those days
  (the forecast-accuracy read, at the point rather than the station), and
  the measured-against-forecast totals over the days that have both;
* per point, how a coming day's forecast changed as it got closer, at 5, 3
  and 1 days out plus the current forecast, with the one day that
  "changed a lot" (``forecast_shift``).

``get_forecast_accuracy`` reads each station's own forecast and
``get_forecast_changes`` one point only, so the per-point reads here use
the same records through ``forecast_check.read_forecasts``.

The default point is ``resolvers.lead_point`` (the point in 2,000–3,000 m,
else Top, else the highest). The result carries ``_meta.ui.resourceUri``,
so an Apps-capable host draws the card, and a text ``summary`` with the
same figures for any other client. Merged into ``PUBLIC_SERVER`` by
``apps.mcp_server.protocol``.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Sequence
from typing import Any

from django.utils import timezone

from apps.locations.models import Location
from apps.mcp_server import resolvers
from apps.mcp_server.tools import ToolSpec
from apps.mcp_server.ui_resources import PLACE_SNOW_URI
from apps.mcp_server.weather_tools import (
    _PLACE_SCHEMA,
    FORECAST_DAYS,
    LONE_ROLE,
    _forecast_day,
    _forecast_points,
    _place_json,
    _Point,
    _point_json,
    _require_place,
    _resolve,
    get_measured_snow,
)
from apps.public.templatetags.weather_tags import compass_point
from apps.weather.models import Weather
from apps.weather.services.forecast_check import read_forecasts
from apps.weather.services.snow_depth import swiss_today

logger = logging.getLogger(__name__)

# How many measured days the card shows, ending yesterday.
PAST_DAYS = 7

# The lead the card sets beside each measured day, in days before it.
CHECK_LEAD = 3

# The leads a coming day's forecast is followed at, earliest first.
SHIFT_LEADS: tuple[int, ...] = (5, 3, 1)

# A forecast "changed a lot" when its first and latest values differ by at
# least this many cm ...
SHIFT_MIN_CM = 10.0
# ... and by at least this share of the larger of the two.
SHIFT_MIN_SHARE = 0.5

# The switch labels, as the resort page's chips name the roles.
ROLE_LABELS: dict[str, str] = {"base": "Base", "mid": "Mid", "top": "Top"}

WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


# ---------------------------------------------------------------------------
# Pure rules
# ---------------------------------------------------------------------------


def whole_cm(value: float) -> int:
    """Return a snow figure in whole cm, halves rounded up, as the card shows it."""
    return math.floor(value + 0.5)


def default_point_index(points: Sequence[dict[str, Any]]) -> int:
    """Return the index of the point the card opens on.

    ``resolvers.lead_point``: the highest point in 2,000–3,000 m, else
    Top, else the highest, else the first.

    Args:
        points: The points, each with ``role`` and ``elevation_m``.

    """
    return resolvers.lead_point(
        [(str(point["role"]), point["elevation_m"]) for point in points]
    )


def paired_totals(
    measured: Sequence[float | None], forecast: Sequence[float | None]
) -> dict[str, Any]:
    """Return the measured and forecast totals over the days that have both.

    Args:
        measured: Each past day's measured new snow, None for a gap.
        forecast: Each past day's forecast made ``CHECK_LEAD`` days before.

    Returns:
        ``measured_cm`` and ``forecast_cm`` (whole cm) and ``days``, the
        number of days that had both.

    """
    pairs = [
        (m, f)
        for m, f in zip(measured, forecast, strict=True)
        if m is not None and f is not None
    ]
    return {
        "measured_cm": whole_cm(sum(m for m, _f in pairs)),
        "forecast_cm": whole_cm(sum(f for _m, f in pairs)),
        "days": len(pairs),
    }


def day_forecasts(
    by_lead: dict[int, float | None], current: tuple[int, float | None] | None
) -> list[dict[str, Any]]:
    """Return a coming day's forecasts to compare, earliest first.

    The forecasts made ``SHIFT_LEADS`` days before it that exist, plus the
    current forecast when it is not among them (its lead is not one of
    those held).

    Args:
        by_lead: The recorded forecasts by lead, in cm; a missing one absent.
        current: The current forecast's lead and value, or None.

    Returns:
        ``[{"lead_days", "snowfall_cm"}]``, the longest lead first.

    """
    held = {
        lead: by_lead[lead]
        for lead in SHIFT_LEADS
        if lead in by_lead and by_lead[lead] is not None
    }
    if current is not None and current[1] is not None and current[0] not in held:
        held[current[0]] = current[1]
    return [
        {"lead_days": lead, "snowfall_cm": round(cm, 1)}
        for lead, cm in sorted(held.items(), reverse=True)
        if cm is not None
    ]


def changed_a_lot(first: float, latest: float) -> bool:
    """Return whether a forecast moved from ``first`` to ``latest`` a lot.

    At least ``SHIFT_MIN_CM`` and at least ``SHIFT_MIN_SHARE`` of the
    larger of the two; a rise and a fall both count.
    """
    change = round(abs(latest - first), 1)
    return change >= SHIFT_MIN_CM and change >= SHIFT_MIN_SHARE * max(first, latest)


def forecast_shift(days: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the coming day whose forecast changed the most, if a lot.

    Args:
        days: Each coming day, in date order, with ``date`` (ISO) and
            ``forecasts`` as :func:`day_forecasts` returns them.

    Returns:
        The day's ``date``, ``weekday``, ``forecasts``, ``change_cm``
        (latest minus first), ``direction`` (``"rose"`` or ``"fell"``) and
        ``text``, or None when no day changed a lot. With two equal
        changes, the earlier day.

    """
    best: dict[str, Any] | None = None
    for day in days:
        forecasts = day["forecasts"]
        if len(forecasts) < 2:
            continue
        first = forecasts[0]["snowfall_cm"]
        latest = forecasts[-1]["snowfall_cm"]
        if not changed_a_lot(first, latest):
            continue
        change = round(latest - first, 1)
        if best is None or abs(change) > abs(best["change_cm"]):
            date = dt.date.fromisoformat(day["date"])
            weekday = WEEKDAYS[date.weekday()]
            best = {
                "date": day["date"],
                "weekday": weekday,
                "forecasts": forecasts,
                "change_cm": change,
                "direction": "rose" if change > 0 else "fell",
                "text": shift_text(weekday, forecasts),
            }
    return best


def shift_text(weekday: str, forecasts: Sequence[dict[str, Any]]) -> str:
    """Return ``"Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out"``."""
    amounts = [str(whole_cm(f["snowfall_cm"])) for f in forecasts]
    leads = [str(f["lead_days"]) for f in forecasts]
    return (
        f"{weekday}: {', '.join(amounts[:-1])}, then {amounts[-1]} cm at "
        f"{', '.join(leads[:-1])} and {leads[-1]} days out"
    )


def forecast_title(days: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Return the headline forecast total over the coming days that have one.

    Returns:
        ``cm`` (whole, None with no value at all), ``days`` (how many had a
        value) and ``text``: "52 cm forecast over the next 7 days", or "over
        5 of the next 7 days" when some have none.

    """
    known = [d["snowfall_cm"] for d in days if d["snowfall_cm"] is not None]
    if not known:
        return {
            "cm": None,
            "days": 0,
            "text": f"No forecast held for the next {len(days)} days",
        }
    cm = whole_cm(sum(known))
    span = (
        f"the next {len(days)} days"
        if len(known) == len(days)
        else f"{len(known)} of the next {len(days)} days"
    )
    return {"cm": cm, "days": len(known), "text": f"{cm} cm forecast over {span}"}


def _short_date(day: dt.date) -> str:
    """Return ``"31 Dec"``."""
    return f"{day.day} {day:%b}"


# ---------------------------------------------------------------------------
# show_place_snow
# ---------------------------------------------------------------------------


def _gust(day: dict[str, Any]) -> dict[str, Any] | None:
    """Return today's strongest gust, with the day's prevailing wind direction.

    The forecast holds the day's prevailing direction, not the gust's own,
    so the figure names the wind, never "gusts from".
    """
    if day["gust_max_kmh"] is None:
        return None
    direction = day["wind_direction_deg"]
    compass = compass_point(direction) if direction is not None else None
    kmh = round(day["gust_max_kmh"])
    wind = f", {compass} wind" if compass else ""
    return {
        "kmh": kmh,
        "wind_direction_deg": direction,
        "compass": compass,
        "text": f"{kmh} km/h gusts{wind}",
    }


def _point_result(
    point: _Point,
    place: resolvers.Place,
    rows: list[Weather],
    today: dt.date,
    past: list[dt.date],
    measured: list[float | None],
    forecasts: dict[tuple[str, int, dt.date, int], float | None],
) -> dict[str, Any]:
    """Return one point's part of the card: everything a switch redraws."""
    coming = [today + dt.timedelta(days=n) for n in range(FORECAST_DAYS)]
    by_day = {row.observed_on: row for row in rows}
    days = [_forecast_day(day, by_day.get(day)) for day in coming]
    key = ("location", point.read_from.pk)
    then = [forecasts.get((*key, day, CHECK_LEAD)) for day in past]
    changes = []
    for day in coming[1:]:
        by_lead = {
            lead: forecasts[(*key, day, lead)]
            for lead in SHIFT_LEADS
            if (*key, day, lead) in forecasts
        }
        row = by_day.get(day)
        current = (
            ((day - row.forecast_on).days, row.snowfall_sum)
            if row is not None
            else None
        )
        changes.append(
            {"date": day.isoformat(), "forecasts": day_forecasts(by_lead, current)}
        )
    info = _point_json(point, place)
    return {
        **info,
        "label": ROLE_LABELS.get(info["role"], str(info["role"]).capitalize()),
        "title": forecast_title(days),
        "forecast": [
            {"date": d["date"], "snowfall_cm": d["snowfall_cm"]} for d in days
        ],
        "forecast_3_days_before": [
            {"date": day.isoformat(), "snowfall_cm": None if f is None else round(f, 1)}
            for day, f in zip(past, then, strict=True)
        ],
        "paired": paired_totals(measured, then),
        "gust": _gust(days[0]),
        "shift": forecast_shift(changes),
    }


def _measured_part(
    place: str, today: dt.date, now: dt.datetime | None
) -> dict[str, Any]:
    """Return the station's part of the card: fixed across point switches."""
    yesterday = today - dt.timedelta(days=1)
    result = get_measured_snow(place, PAST_DAYS, today=yesterday, now=now)
    past = [today - dt.timedelta(days=n) for n in range(PAST_DAYS, 0, -1)]
    if not result["stations"]:
        return {
            "station": None,
            "reason": result["reason"],
            "message": result["summary"],
            "days": [],
            "total": None,
            "depth": None,
        }
    station = result["stations"][0]
    held = {d["date"]: d for d in station.pop("days")}
    days = [
        {
            "date": day.isoformat(),
            "new_snow_cm": held.get(day.isoformat(), {}).get("new_snow_cm"),
            "snow_depth_cm": held.get(day.isoformat(), {}).get("snow_depth_cm"),
        }
        for day in past
    ]
    known = [d["new_snow_cm"] for d in days if d["new_snow_cm"] is not None]
    deep = [d for d in days if d["snow_depth_cm"] is not None]
    return {
        "station": station,
        "reason": None,
        "message": None,
        "days": days,
        "total": {"cm": whole_cm(sum(known)), "days": len(known)} if known else None,
        "depth": (
            {"cm": whole_cm(deep[-1]["snow_depth_cm"]), "date": deep[-1]["date"]}
            if deep
            else None
        ),
    }


def show_place_snow(
    place: str, *, today: dt.date | None = None, now: dt.datetime | None = None
) -> dict[str, Any]:
    """Return a place's snow, measured and forecast, for the place's snow card.

    Args:
        place: A ``short_id`` or a resort's name.
        today: Today in Europe/Zurich when None. A test seam.
        now: When "reported recently" is measured from. A test seam.

    Returns:
        ``place``, ``today``, ``past_dates``, ``measured`` (the station's
        part), ``points`` (each with its own part), ``default_point`` and
        ``summary``.

    Raises:
        ToolError: The words name no resort or public point.

    """
    resolved = _resolve(place)
    today = today or swiss_today()
    past = [today - dt.timedelta(days=n) for n in range(PAST_DAYS, 0, -1)]
    measured = _measured_part(place, today, now or timezone.now())
    points, week = _forecast_points(resolved, today, whole_resort=True)
    coming = [today + dt.timedelta(days=n) for n in range(1, FORECAST_DAYS)]
    locations: list[Location] = [point.read_from for point in points]
    forecasts = read_forecasts(
        [*past, *coming],
        {("location", location.pk) for location in locations},
        sorted({CHECK_LEAD, *SHIFT_LEADS}),
    )
    measured_cm = [d["new_snow_cm"] for d in measured["days"]] or [None] * PAST_DAYS
    answered = [
        _point_result(
            point,
            resolved,
            week.get(point.read_from.pk, []),
            today,
            past,
            measured_cm,
            forecasts,
        )
        for point in points
    ]
    default = default_point_index(answered) if answered else None
    result = {
        "place": _place_json(resolved),
        "today": today.isoformat(),
        "past_dates": [day.isoformat() for day in past],
        "measured": measured,
        "points": answered,
        "default_point": default,
    }
    result["summary"] = place_snow_summary(result)
    return result


# ---------------------------------------------------------------------------
# The text summary: the card's figures, for a client without Apps
# ---------------------------------------------------------------------------


def _point_name(point: dict[str, Any], place_name: str) -> str:
    """Return ``"Mid: Les Ruinettes, 2,177 m"``.

    A point that is not a resort's has no role to name: ``"2,540 m"``, or
    its own name when it differs from the place's.
    """
    name = point["name"] if point["name"] != place_name else ""
    if point["role"] == LONE_ROLE:
        where = name
    else:
        where = f"{point['label']}: {name}" if name else point["label"]
    height = point["elevation_m"]
    parts = [where, f"{height:,} m" if height is not None else ""]
    return ", ".join(part for part in parts if part)


def _forecast_at(point: dict[str, Any], place_name: str) -> str:
    """Return where a point's forecast was read, for the summary: ``"at Mid"``."""
    if point["role"] != LONE_ROLE:
        return f"at {point['label']}"
    return f"at {point['name'] or place_name}"


def _paired_text(
    point: dict[str, Any], measured: dict[str, Any], place_name: str
) -> str | None:
    """Return the measured-against-forecast line, or None without a measurement.

    The forecast is the shown point's, not the station's own (as
    ``get_forecast_accuracy`` reads it), so the line names the point.
    """
    total = measured["total"]
    if total is None:
        return None
    paired = point["paired"]
    days = (
        "last week"
        if total["days"] == PAST_DAYS
        else f"on {total['days']} of the last {PAST_DAYS} days"
    )
    head = f"{total['cm']} cm measured {days}"
    at = _forecast_at(point, place_name)
    if not paired["days"]:
        return f"{head}; no 3-day-out forecast {at} was kept for those days"
    if paired["days"] == total["days"]:
        return f"{head}; {paired['forecast_cm']} forecast {at} 3 days out"
    return (
        f"{head}; on the {paired['days']} day(s) with a 3-day-out forecast "
        f"{at}, {paired['measured_cm']} measured against "
        f"{paired['forecast_cm']} forecast"
    )


def _borrowed_text(lender: dict[str, Any]) -> str:
    """Return the line naming a borrowed forecast's lender, its height and distance."""
    height = (
        f", {round(lender['elevation_m']):,} m"
        if lender.get("elevation_m") is not None
        else ""
    )
    distance = (
        f", {lender['distance_km']:g} km away"
        if lender.get("distance_km") is not None
        else ""
    )
    return f"The forecast is borrowed from {lender['label']}{height}{distance}."


def _head_lines(point: dict[str, Any], place_name: str) -> list[str]:
    """Return the default point's forecast line, and its lender when it borrows."""
    where = _point_name(point, place_name)
    head = f"{place_name}, {where}" if where else place_name
    lines = [f"{head}: {point['title']['text']}."]
    lender = point.get("borrowed_from")
    if lender:
        lines.append(_borrowed_text(lender))
    return lines


def place_snow_summary(result: dict[str, Any]) -> str:
    """Return the card's figures as text Claude can quote.

    The default point's forecast total and its day count, measured against
    its 3-day-out forecast, the depth with its date, today's gust with the
    day's wind, the change line when there is one, the no-measurement
    message, and the other points' totals.
    """
    place = result["place"]
    measured = result["measured"]
    points = result["points"]
    lines = (
        _head_lines(points[result["default_point"]], place["name"])
        if points
        else [f"{place['name']} has no weather point."]
    )
    station = measured["station"]
    if station is None:
        lines.append(measured["message"])
    else:
        kind = (
            "modelled from the measured depth"
            if station["new_snow"] == "modelled"
            else station["new_snow"]
        )
        lines.append(
            f"Measured at SLF {station['name']} ({station['elevation_m']:,} m, "
            f"{station['distance_km']:g} km away; new snow {kind})."
        )
        if points:
            paired = _paired_text(
                points[result["default_point"]], measured, place["name"]
            )
            lines.append(
                f"{paired}." if paired else "No new snow measurement last week."
            )
        depth = measured["depth"]
        lines.append(
            f"Snow depth: {depth['cm']} cm, "
            f"{_short_date(dt.date.fromisoformat(depth['date']))}."
            if depth
            else "Snow depth: no recent depth."
        )
    if points:
        point = points[result["default_point"]]
        gust = point["gust"]
        if gust:
            lines.append(
                f"Today's strongest gust: {gust['text']} "
                "(the day's prevailing wind; the gust's own direction is not held)."
            )
        if point["shift"]:
            lines.append(f"The forecast changed a lot: {point['shift']['text']}.")
        others = [
            f"{_point_name(other, place['name'])}: {other['title']['text']}"
            for index, other in enumerate(points)
            if index != result["default_point"]
        ]
        if others:
            lines.append("Other points: " + "; ".join(others) + ".")
    lines.append(f"Place page: {place['url']}")
    return "\n".join(lines)


def _handle_show_place_snow(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``show_place_snow`` JSON-RPC arguments to the tool function."""
    return show_place_snow(_require_place(arguments))


PLACE_SNOW_TOOLS: dict[str, ToolSpec] = {
    "show_place_snow": ToolSpec(
        name="show_place_snow",
        description=(
            "Show a place's snow, past and coming, as one chart: the measured "
            "new snow at the nearest SLF station over the last 7 days beside "
            "what was forecast 3 days before (the forecast accuracy), the "
            "forecast new snow for the next 7 days, today's snow depth and "
            "strongest gust, and a coming day whose forecast changed a lot as "
            "it got closer (how the forecast changes). Use when the user asks "
            "how much snow a place has had or is getting, or whether its "
            "forecast can be trusted. Covers each of the place's points (Base, "
            "Mid, Top). Measured snow is Switzerland only. The 3-day-out "
            "forecast is read at the point shown, not at the station's own "
            "forecast point as get_forecast_accuracy reads it, so the two can "
            "differ."
        ),
        input_schema={
            "type": "object",
            "properties": {"place": _PLACE_SCHEMA},
            "required": ["place"],
        },
        handler=_handle_show_place_snow,
        meta={"ui": {"resourceUri": PLACE_SNOW_URI}},
    ),
}
