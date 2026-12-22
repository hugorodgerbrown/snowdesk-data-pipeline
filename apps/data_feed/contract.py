"""
apps/data_feed/contract.py — The data feed's wire contract, shared by both sides.

The server (``feeds.py``) writes rows with these field lists and the client
(``services/apply.py``) reads them back with the same lists, so the two
cannot drift apart inside one codebase. A client on an older build simply
ignores a field it does not know.

**Every list is an allowlist.** A column is on the wire only because it is
named here; a new column on ``Weather``, ``Location`` or ``Resort`` is not
published until someone adds it. ``tests/data_feed/test_contract.py`` fails
when a model gains a column that is in neither the list nor the
``*_NOT_SENT`` set beside it, so the choice is always made rather than
defaulted.

Keys travel as natural keys, never primary keys: a bulletin by its
``bulletin_id``, a resort by its ``slug``, a location by its ``uuid``, a
region by its EAWS ``region_id``, a pass by its ``slug``. Two databases
seeded independently agree on all of those and on none of the integer ids.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from django.db import models
from django.utils.dateparse import parse_date, parse_datetime

from apps.ingest.public import FEED_DEFAULT_LIMIT, FEED_MAX_LIMIT, FEED_VERSION

# Bumped on a breaking change to any shape below; it is also the URL's /v1/.
# The version and the page sizes are the paging rule's, which ingest owns
# (apps/ingest/api/paging.py, SNOW-1250).
VERSION = FEED_VERSION

# The OAuth scope a service client's token must carry (config/settings/base.py).
SCOPE = "data"

# The feeds, in the order a full pull applies them. Locations come before
# the resorts that link to them and the weather that hangs off them.
FEEDS = ("locations", "resorts", "bulletins", "weather")

# Page size: the default, and the most a client may ask for.
DEFAULT_LIMIT = FEED_DEFAULT_LIMIT
MAX_LIMIT = FEED_MAX_LIMIT

WEATHER_FIELDS: tuple[str, ...] = (
    "fetched_at",
    "weather_code",
    "sunrise",
    "sunset",
    "temperature_2m_max",
    "temperature_2m_min",
    "apparent_temperature_max",
    "apparent_temperature_min",
    "precipitation_sum",
    "snowfall_sum",
    "precipitation_probability_max",
    "precipitation_hours",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "uv_index_max",
    "daylight_duration",
    "sunshine_duration",
    "freezing_level_height",
    "hourly",
    "forecast_on",
)
# The row's identity travels as keys, and the bookkeeping is each side's own.
WEATHER_NOT_SENT = frozenset(
    {"id", "uuid", "created_at", "updated_at", "location", "observed_on"}
)

LOCATION_FIELDS: tuple[str, ...] = (
    "short_id",
    "name",
    "kind",
    "latitude",
    "longitude",
    "elevation_m",
    "what3words",
    "what3words_fetched_at",
    # SNOW-1253: the weather service's id for a reference place. Sent so a
    # pulled location carries the key /api/data/v2/weather/ is matched on.
    "source_uuid",
    # SNOW-1608: a listed place is public, so it is served and rebuilt.
    "listed",
    # SNOW-1609: an imported place's OpenStreetMap id and the other names
    # search finds it by. Additive; an item without them leaves both alone.
    "osm_id",
    "alt_names",
)
# SNOW-1628: weather_requested_at is set where a reader opens a listed resort,
# on the instance that serves them; a pulled copy decides its own fetching.
LOCATION_NOT_SENT = frozenset(
    {"id", "uuid", "created_at", "updated_at", "weather_requested_at"}
)

RESORT_FIELDS: tuple[str, ...] = (
    "name",
    "kind",
    "tier",
    "name_alt",
    "canton",
    "notes",
    "latitude",
    "longitude",
    "geocode_source",
    "geocode_confidence",
    "geocoded_at",
    "needs_review",
    "operator_name",
    "website",
    "why_it_matters",
    "num_lifts",
    "num_runs",
    "total_piste_km",
    "base_elevation_m",
    "top_elevation_m",
    "typical_season_open",
    "typical_season_close",
    # SNOW-1271: the reference-data service's id for the resort, so a pulled
    # resort carries the key /api/data/v2/resorts/ is matched on.
    "source_uuid",
    # SNOW-1404: retirement is a state the feed carries, so a retired resort
    # is mirrored and pulled like any other, and restoring it travels too.
    # Additive, so the URL's /v2/ is not bumped.
    "retired_at",
    "retired_reason",
    "retired_note",
    # SNOW-1510: a resort listed before it is curated borrows its forecast.
    # Additive: an item without it is curated (RESORT_CURATED below).
    "curated",
)
# What an item from a producer that predates SNOW-1510 means: every resort
# it sends is curated, as every resort then was. Merged under the loaded
# fields, as RESORT_LIVE is.
RESORT_CURATED: dict[str, Any] = {"curated": True}
# What an item from a producer that predates SNOW-1404 means: it carries none
# of the retirement fields, and every resort it sends is live. Merged under
# the loaded fields, so an old-shape item restores a row retired here rather
# than leaving it as it was.
RESORT_LIVE: dict[str, Any] = {
    "retired_at": None,
    "retired_reason": "",
    "retired_note": "",
}
# region, location and passes are relations: they travel as natural keys
# in their own members of the item (see feeds.serialise_resort).
RESORT_NOT_SENT = frozenset(
    {
        "id",
        "uuid",
        "created_at",
        "updated_at",
        "slug",
        "region",
        "location",
        "passes",
    }
)


# SNOW-1657: the storm grid, its daily records and the storms found on it,
# so staging's storm page shows production's runs. A grid point travels by
# its coordinates (unique, ``grid_point_coordinate``), a record by its point
# and days, a storm by its run and first day (SNOW-1694: a storm is found on
# the whole grid and lists its countries, so country is no longer a key).
GRID_POINT_FIELDS: tuple[str, ...] = ("elevation_m", "country")
GRID_POINT_NOT_SENT = frozenset(
    {"id", "uuid", "created_at", "updated_at", "latitude", "longitude"}
)

GRID_FORECAST_FIELDS: tuple[str, ...] = (
    "lead_days",
    "snowfall_cm",
    "rain_mm",
    "freezing_level_min_m",
    "temperature_min_c",
    "gust_max_kmh",
    "wind_direction_deg",
    "wind_speed_700_kmh",
    "wind_direction_700_deg",
    "wind_speed_250_kmh",
    "wind_direction_250_deg",
    # SNOW-1664: the day's highs, appended. An older producer omits them,
    # which load_fields ignores, so the feed stays /v2/.
    "temperature_max_c",
    "freezing_level_max_m",
)
# location is never sent: only grid-owned records are served, and a place's
# records stay on production. source is always LIVE on the wire.
GRID_FORECAST_NOT_SENT = frozenset(
    {
        "id",
        "uuid",
        "created_at",
        "updated_at",
        "location",
        "grid_point",
        "forecast_on",
        "observed_on",
        "source",
    }
)

STORM_CANDIDATE_FIELDS: tuple[str, ...] = (
    # SNOW-1694: replaces the item's country. An item without it is an
    # older producer's country row, which the client skips.
    "countries",
    "last_day",
    "pattern",
    "grid_share",
    "points_total",
    "steering_direction_deg",
    "freezing_level_drop_m",
    "resorts_hit",
    "resorts_total",
    "threshold_cm",
    "regions",
    "runs_seen",
)
# continues links to production's row for the day before; the storm page
# reads runs_seen instead, so the link stays null on a pulled copy.
STORM_CANDIDATE_NOT_SENT = frozenset(
    {
        "id",
        "uuid",
        "created_at",
        "updated_at",
        "forecast_on",
        "first_day",
        "continues",
    }
)

# SNOW-1676: the fronts found on the grid, and a marker per run reconciled,
# so staging shows production's. A front travels by its snapshot key — run,
# valid_to, kind and anchor point — and its points as [lat, lon] pairs,
# never as grid point pks. A run marker travels by its run.
FRONT_FIELDS: tuple[str, ...] = (
    "valid_from",
    "countries",
    "points",
    "mean_direction_deg",
    "mean_change_c",
)
FRONT_NOT_SENT = frozenset(
    {
        "id",
        "uuid",
        "created_at",
        "updated_at",
        "forecast_on",
        "valid_to",
        "kind",
        "anchor_latitude",
        "anchor_longitude",
    }
)

FRONT_RUN_FIELDS: tuple[str, ...] = ("fronts_found",)
FRONT_RUN_NOT_SENT = frozenset(
    {"id", "uuid", "created_at", "updated_at", "forecast_on"}
)

# SNOW-1702: each grid point's latest run, hour by hour, so staging's staff
# weather page plays the same timeline, wind, wash, front symbols and rain
# rings as production's. A row travels by its point's coordinates and its
# run day, like a grid record; ``hours`` is the only field. It is trimmed
# to ``GRID_HOURLY_COLUMNS``, the series the weather page reads
# (``apps/weather_site/services/hours.py``, ``wind.py`` and, for the point
# sheet's temperature, ``point.py``, SNOW-1709), on both sides:
# the producer sends nothing else and the client stores nothing else.
GRID_HOURLY_FIELDS: tuple[str, ...] = ("hours",)
GRID_HOURLY_NOT_SENT = frozenset(
    {"id", "uuid", "created_at", "updated_at", "grid_point", "forecast_on"}
)
GRID_HOURLY_COLUMNS: tuple[str, ...] = (
    "time",
    "snowfall",
    "precipitation",
    "temperature_850hpa",
    "freezing_level_height",
    "wind_speed_700hpa",
    "wind_direction_700hpa",
    "temperature_2m",
)

# SNOW-1725: SLF's stations and the latest depth each measured, so
# staging's resort pages show production's snow depth. A station travels
# by its network and code (unique, ``snow_station_network_code``).
SNOW_STATION_FIELDS: tuple[str, ...] = (
    "label",
    "latitude",
    "longitude",
    "elevation_m",
    "country",
    "station_type",
    "snow_depth_cm",
    "measured_at",
)
# SNOW-1726: the link travels at the top of the item, not as fields:
# ``location`` as the point's ``source_uuid``, with ``owns_location`` and
# ``location_active`` beside it. ``store_snow_station`` writes the fields
# and knows nothing of the link.
SNOW_STATION_NOT_SENT = frozenset(
    {
        "id",
        "uuid",
        "created_at",
        "updated_at",
        "network",
        "code",
        "location",
        "owns_location",
        "location_active",
    }
)


def trim_hours(hours: Any) -> dict[str, Any]:
    """Return ``hours`` holding only the series ``GRID_HOURLY_COLUMNS`` names.

    Args:
        hours: A ``GridHourly.hours`` value, column-oriented.

    Returns:
        The named series that are present, in ``GRID_HOURLY_COLUMNS``
        order; an empty dict for anything that is not a dict.

    """
    if not isinstance(hours, dict):
        return {}
    return {name: hours[name] for name in GRID_HOURLY_COLUMNS if name in hours}


def to_wire(value: Any) -> Any:
    """Return a column value as JSON: dates and datetimes as ISO 8601.

    Args:
        value: A model field's value.

    Returns:
        The value, with ``date`` and ``datetime`` rendered as ISO strings
        and a ``UUID`` as its canonical string.

    """
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def dump_fields(instance: models.Model, names: tuple[str, ...]) -> dict[str, Any]:
    """Return ``names`` read off ``instance``, ready for the wire.

    Args:
        instance: The row.
        names: The allowlisted column names to send.

    Returns:
        ``{name: wire value}`` for every name.

    """
    return {name: to_wire(getattr(instance, name)) for name in names}


def load_fields(
    model: type[models.Model], names: tuple[str, ...], data: dict[str, Any]
) -> dict[str, Any]:
    """Return the allowlisted columns of ``data``, parsed back into Python.

    Only names in ``names`` are read, so a field a newer server sends is
    ignored rather than passed to the ORM. Date, datetime and UUID columns
    are parsed from their strings, so a loaded value compares equal to the
    stored one; everything else is JSON already.

    Args:
        model: The model the columns belong to.
        names: The allowlisted column names.
        data: The item's ``fields`` member.

    Returns:
        ``{name: python value}`` for every allowlisted name present.

    Raises:
        ValueError: A date, datetime or UUID string does not parse.

    """
    loaded: dict[str, Any] = {}
    for name in names:
        if name not in data:
            continue
        value = data[name]
        field = model._meta.get_field(name)
        if value is not None and isinstance(field, models.DateTimeField):
            value = _parsed(parse_datetime(value), name, value)
        elif value is not None and isinstance(field, models.DateField):
            value = _parsed(parse_date(value), name, value)
        elif value is not None and isinstance(field, models.UUIDField):
            value = uuid.UUID(value)
        loaded[name] = value
    return loaded


def _parsed(parsed: Any, name: str, raw: Any) -> Any:
    """Return ``parsed``, or raise naming the field when it did not parse.

    Args:
        parsed: The result of ``parse_date`` / ``parse_datetime``.
        name: The field's name, for the message.
        raw: The string that was parsed, for the message.

    Returns:
        ``parsed``.

    Raises:
        ValueError: ``parsed`` is None.

    """
    if parsed is None:
        raise ValueError(f"{name}: {raw!r} is not an ISO 8601 date or datetime")
    return parsed
