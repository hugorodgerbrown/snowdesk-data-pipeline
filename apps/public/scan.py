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

Every place gets a map card under its title: the plain winter map (no
conditions: "very complex for a new user who hasn't seen the full map",
Hugo, 29 Dec 2026), drawn in the phone by ``static/js/scan_map.js`` once
the page has loaded, with the day's sky and high at each of the place's
points. The card holds its shape while the map loads, so nothing below it
moves (Hugo, 30 Dec 2026).

The danger level is the region's, never the resort's
(``docs/decisions/a-resort-has-no-avalanche-danger.md``): the region's name
rides with it, for the tile's accessible label.
"""

from __future__ import annotations

import datetime
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from django.conf import settings
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_noop

from apps.bulletins.models import RegionDayRating
from apps.locations.models import Location
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.point_match import region_for_point
from apps.weather.models import Weather
from apps.weather.services.nearest import NearestForecast, nearest_forecast
from apps.weather.services.snow_week import SnowWeek, lead_index
from apps.weather.services.weather_display import (
    following_rows,
    weather_code_icon_bucket,
    weather_icon_filename,
)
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


# How far in the map card is drawn: about 12 km across on a phone, the
# span of a ski area and its village.
SCAN_MAP_ZOOM = 10.6


def _map_point(
    row: Weather | None, place: Location | None, elevation_m: int | None
) -> dict[str, Any] | None:
    """Return one weather label for the map card, or None.

    Args:
        row: The point's ``Weather`` row for the day.
        place: The point's ``Location``.
        elevation_m: The height the label names.

    Returns:
        ``icon``, ``temp_max_c``, ``elevation_m``, ``latitude`` and
        ``longitude``, drawn the way the map's weather layer draws a point
        (``installWeatherLayer`` in map.js); None with no row, no high or no
        place.

    """
    if row is None or row.temperature_2m_max is None or place is None:
        return None
    return {
        "icon": weather_icon_filename(
            weather_code_icon_bucket(row.weather_code), "day"
        ),
        "temp_max_c": round(row.temperature_2m_max),
        "elevation_m": elevation_m,
        "latitude": place.latitude,
        "longitude": place.longitude,
    }


def _map_card(
    centre: tuple[float, float] | None,
    points: list[dict[str, Any]],
    region_id: str = "",
) -> dict[str, Any] | None:
    """Return the map card's context, or None for a place with no centre.

    Args:
        centre: ``(latitude, longitude)`` of the place; the map centres on
            the middle of it and its points.
        points: ``_map_point`` labels; the script leaves out any that fall
            off the card.
        region_id: The place's avalanche region, whose country says whose
            map data the card shows.

    Returns:
        ``latitude``, ``longitude``, ``zoom``, ``style_url``, the
        beyond-Switzerland URLs (``osm_style_url``, ``dem_tile_url``) and
        ``points``.

    """
    if centre is None:
        return None
    # Centre on the place and its points together, so a resort's top station
    # a few kilometres off its village still makes the card (Verbier's Mont
    # Fort).
    latitudes = [centre[0], *(point["latitude"] for point in points)]
    longitudes = [centre[1], *(point["longitude"] for point in points)]
    return {
        "latitude": (min(latitudes) + max(latitudes)) / 2,
        "longitude": (min(longitudes) + max(longitudes)) / 2,
        "zoom": SCAN_MAP_ZOOM,
        "style_url": settings.BASEMAP_STYLES["swisstopo_winter"],
        # The winter style past the Swiss border, as on /map/ and the resort
        # page's map (``beyond_switzerland_context``); without it a place in
        # France, Austria or Italy sits on a blank card. No contour lines:
        # their switch is per request and the body is cached for everyone.
        "osm_style_url": settings.OPENFREEMAP_STYLE_URL,
        # Past the border the ground is OpenStreetMap's, which asks for
        # credit wherever it is shown.
        "credit": "© swisstopo"
        if region_id.startswith("CH-")
        else "© swisstopo © OpenStreetMap",
        "dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
        "points": points,
    }


def _resort_map_card(
    resort: Resort, points: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Return a resort's map card: its pin, a label at each forecast point.

    Args:
        resort: The resort, with ``location`` loaded.
        points: ``_resort_forecast_points``'s points.

    Returns:
        ``_map_card``'s context, or None for a resort with no pin.

    """
    rows = [point["weather"] for point in points if point["weather"] is not None]
    # One query for the points' places: the rows come without them.
    places = Location.objects.only("latitude", "longitude").in_bulk(
        {row.location_id for row in rows}
    )
    labels = [
        _map_point(
            point["weather"],
            places.get(point["weather"].location_id),
            point["elevation_m"],
        )
        for point in points
        if point["weather"] is not None
    ]
    return _map_card(
        resort.pin_coordinates,
        [label for label in labels if label is not None],
        resort.region.region_id if resort.region is not None else "",
    )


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
        weather: The week's weather at the village: ``days`` (``build_week``
            dicts with a ``weekday``), ``place`` and ``elevation_m``,
            ``snow_cm``, ``freezing_level_m``, ``wind_kmh`` / ``wind_from``
            and ``source``, or None. Under a snow card it is drawn as one
            row (SNOW-1773, Hugo 29 Dec); alone it is the weather card.
        map_url: Where "Open the map" goes.
        map_card: The map card (``_map_card``), or None for a place with
            nowhere to centre it.

    """

    title: str
    eyebrow: str
    day: datetime.date
    danger: dict[str, Any] | None
    snow: SnowWeek | None
    weather: dict[str, Any] | None
    map_url: str
    map_card: dict[str, Any] | None = None

    @property
    def snow_hide_key(self) -> bool:
        """Return whether the snow card leaves out its colour key.

        The key's "yesterday" names the solid bar for snow that has fallen;
        with no such bar every bar is a forecast and the key says nothing.
        """
        if self.snow is None:
            return True
        return not any(
            day.kind == "fallen" and day.has_bar for day in self.snow.lead.days
        )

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


def _first_sentence(text: str) -> str:
    """Return the first sentence of the bulletin's line, whole.

    The card shows one sentence in full rather than two lines cut off
    mid-sentence (Hugo, 29 Dec 2026).

    Args:
        text: ``danger_summary``'s line, untrimmed.

    Returns:
        Up to and including the first full stop, question or exclamation
        mark followed by a space; the whole text when there is none.

    """
    match = re.search(r"[.!?](?=\s)", text)
    return text[: match.end()] if match else text


# The danger line's names for each CAAML problem type, plural where a skier
# meets many (Hugo chose "Wind slabs, all aspects above 2,000 m.", 29 Dec 2026).
_PROBLEM_NAMES: dict[str, str] = {
    "new_snow": gettext_noop("New snow"),
    "wind_slab": gettext_noop("Wind slabs"),
    "persistent_weak_layers": gettext_noop("Weak layers"),
    "wet_snow": gettext_noop("Wet snow"),
    "gliding_snow": gettext_noop("Gliding snow"),
    "cornices": gettext_noop("Cornices"),
}

# The eight aspects, clockwise from north, for naming the ones left out.
_ASPECTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _aspect_run(aspects: list[str]) -> str:
    """Return a clockwise run of aspects in words: "S", "S and SW", "SE to SW".

    Args:
        aspects: Aspects in ``_ASPECTS`` order (wrapping past north allowed).

    Returns:
        The run named by its ends.

    """
    if len(aspects) == 1:
        return aspects[0]
    if len(aspects) == 2:
        return _("%(a)s and %(b)s") % {"a": aspects[0], "b": aspects[1]}
    return _("%(a)s to %(b)s") % {"a": aspects[0], "b": aspects[-1]}


def _clockwise_run(aspects: set[str]) -> list[str] | None:
    """Return ``aspects`` as one clockwise run, or None when they are not one.

    Args:
        aspects: Some of the eight aspects, not all and not none.

    Returns:
        The aspects in clockwise order from the run's first, or None.

    """
    for start in range(8):
        run = [_ASPECTS[(start + n) % 8] for n in range(len(aspects))]
        if set(run) == aspects and _ASPECTS[(start - 1) % 8] not in aspects:
            return run
    return None


def _aspects_phrase(aspects: list[str]) -> str:
    """Return where a problem faces: "all aspects", "all but S and SW", "N to E".

    Args:
        aspects: The problem's aspects.

    Returns:
        The phrase, naming whichever side is shorter; ``""`` when the
        bulletin names none.

    """
    held = {aspect for aspect in aspects if aspect in _ASPECTS}
    if not held:
        return ""
    if len(held) == 8:
        return _("all aspects")
    missing = set(_ASPECTS) - held
    if len(missing) <= 3:
        run = _clockwise_run(missing)
        if run is not None:
            return _("all but %(run)s aspects") % {"run": _aspect_run(run)}
    run = _clockwise_run(held)
    if run is not None:
        return _("%(run)s aspects") % {"run": _aspect_run(run)}
    ordered = [aspect for aspect in _ASPECTS if aspect in held]
    return _("%(list)s and %(last)s aspects") % {
        "list": ", ".join(ordered[:-1]),
        "last": ordered[-1],
    }


def _metres(value: int) -> str:
    """Return a height in words that never break: "2,000 m"."""
    return f"{value:,}\u00a0m"


def _bound(elevation: dict[str, Any], side: str) -> str:
    """Return one end of a height band: a height, the tree line, or ``""``.

    Args:
        elevation: The render model's parsed elevation.
        side: ``"lower"`` or ``"upper"``.

    Returns:
        The end in words, ``""`` when the band is open that side.

    """
    if elevation.get("treeline") and elevation.get("treeline_side") == side:
        return _("the tree line")
    value = elevation.get(side)
    return _metres(value) if isinstance(value, int) else ""


def _height_phrase(elevation: dict[str, Any] | None) -> str:
    """Return a problem's height band: "above 2,000 m", "below the tree line".

    Either end may be CAAML's tree line instead of a height; both ends are
    kept whichever form each takes.

    Args:
        elevation: The render model's parsed elevation, or None.

    Returns:
        The phrase, or ``""`` for every height.

    """
    if not elevation:
        return ""
    low, high = _bound(elevation, "lower"), _bound(elevation, "upper")
    if isinstance(elevation.get("lower"), int) and isinstance(
        elevation.get("upper"), int
    ):
        return f"{elevation['lower']:,}–{high}"
    if low and high:
        return _("from %(low)s to %(high)s") % {"low": low, "high": high}
    if low:
        return _("above %(low)s") % {"low": low}
    if high:
        return _("below %(high)s") % {"high": high}
    return ""


def _join_names(names: list[str]) -> str:
    """Return problem names as one subject: "Wind slabs", "Wet and gliding snow".

    Args:
        names: The translated names, in the bulletin's order.

    Returns:
        The names joined, sharing a last word they all end in.

    """
    if len(names) == 1:
        return names[0]
    words = [name.split() for name in names]
    tail = words[0][-1]
    if all(len(w) > 1 and w[-1] == tail for w in words):
        heads = [" ".join(w[:-1]) for w in words]
        heads = [heads[0]] + [head.lower() for head in heads[1:]]
        return _("%(heads)s and %(last)s %(tail)s") % {
            "heads": ", ".join(heads[:-1]),
            "last": heads[-1],
            "tail": tail,
        }
    rest = [name[0].lower() + name[1:] for name in names[1:]]
    return _("%(first)s and %(rest)s") % {
        "first": ", ".join([names[0], *rest[:-1]]),
        "rest": rest[-1],
    }


def _danger_line(render_model: dict[str, Any]) -> str:
    """Return the danger card's line: each problem and where it is.

    Built only from the bulletin's fields, so it reads the same way every
    day (Hugo, 29 Dec 2026, option F without "tomorrow"): "Wind slabs, all
    aspects above 2,000 m. Wet and gliding snow below 2,400 m." Problems in
    the same place share one sentence. A bulletin naming no problem falls
    back to the first sentence of ``danger_summary``.

    Args:
        render_model: The source bulletin's stored render model.

    Returns:
        The line, or ``""`` when the bulletin has nothing to say.

    """
    groups: dict[tuple[str, str], list[str]] = {}
    seen: set[str] = set()
    for trait in render_model.get("traits") or []:
        for problem in trait.get("problems") or []:
            kind = problem.get("problem_type") or ""
            if kind not in _PROBLEM_NAMES or kind in seen:
                continue
            seen.add(kind)
            place = (
                _aspects_phrase(problem.get("aspects") or []),
                _height_phrase(problem.get("elevation")),
            )
            groups.setdefault(place, []).append(_(_PROBLEM_NAMES[kind]))
    if not groups:
        return _first_sentence(danger_summary(render_model, max_chars=None))
    sentences = []
    for index, ((aspects, height), names) in enumerate(groups.items()):
        subject = _join_names(names)
        if index and height and aspects == _("all aspects"):
            # After the first, "all aspects" goes without saying: "Wet and
            # gliding snow below 2,400 m." as on the board Hugo chose.
            sentences.append(
                _("%(names)s %(height)s.") % {"names": subject, "height": height}
            )
            continue
        where = " ".join(filter(None, (aspects, height)))
        if not where:
            sentences.append(_("%(names)s.") % {"names": subject})
            continue
        sentences.append(
            _("%(names)s, %(where)s.") % {"names": subject, "where": where}
        )
    return " ".join(sentences)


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
        "summary": _danger_line((source.render_model or {}) if source else {}),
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
    """Return the lead point's week as the weather card states it.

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
    place: str = "",
    elevation_m: int | None = None,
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
        place: The resort point's name ("Verbier village"), or "".
        elevation_m: Its height, or None.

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
        "place": place,
        "elevation_m": elevation_m,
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
        The resort's ``ScanBody``: the snow card when its lead point's week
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
        base = next((p for p in points if p["role"] == "base"), points[0])
        row = base["weather"]
        weather = _weather(
            row,
            resort_freezing_level(
                [
                    p["weather"].freezing_level_height
                    for p in points
                    if p["weather"] is not None
                    and p["weather"].freezing_level_height is not None
                ]
            ),
            snow_cm=None if snow is not None else _stated_snow_cm(week),
            place=(row.location.name or resort.name) if row is not None else "",
            elevation_m=base["elevation_m"],
        )
    return ScanBody(
        title=resort.name,
        eyebrow=_eyebrow(day, today, near=near),
        day=day,
        danger=_danger(region, day),
        snow=snow,
        weather=weather,
        map_url=_map_url(resort_slug=resort.slug),
        map_card=_resort_map_card(resort, points),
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
        map_card=_region_map_card(region, nearest),
    )


def _region_map_card(
    region: MicroRegion, nearest: NearestForecast | None
) -> dict[str, Any] | None:
    """Return a region's map card: its centre, a label at the borrowed point.

    Args:
        region: The region.
        nearest: The forecast point its weather card reads.

    Returns:
        ``_map_card``'s context, centred on the region's centre, else on the
        borrowed point; None with neither.

    """
    label = (
        _map_point(nearest.row, nearest.location, nearest.elevation_m)
        if nearest is not None
        else None
    )
    centre = region.centre_point() or (
        (nearest.location.latitude, nearest.location.longitude)
        if nearest is not None
        else None
    )
    return _map_card(centre, [label] if label is not None else [], region.region_id)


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
