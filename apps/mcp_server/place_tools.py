"""
apps/mcp_server/place_tools.py — the ops MCP server's place tools (SNOW-1608).

Two tools that let a staff account list a ski village as a **place** — a
named point search finds and the map flies to, with nothing promised beyond
its region's bulletin and a borrowed forecast — and take one away again:

* ``create_place`` — **writes.** Lists a ``Location`` of kind ``VILLAGE``
  with ``listed`` set, at a coordinate. The avalanche region comes from the
  point; a point in no region, or one whose region is in another country
  than the one given, is refused. A place buys no weather fetch
  (``Location.objects.fetched()`` does not reach it).
* ``remove_place`` — **writes.** Clears ``listed``. The row is never
  deleted: a reader who saved the place keeps it as their own pin, with the
  same name and point. A place a resort now pins is refused — it is the
  resort's, and ``retire_resort`` is the way to take that away.

Both follow ``apps.mcp_server.resort_tools``: preview first (``commit``
false writes nothing), then commit; a ``source`` is required and every
write records one admin ``LogEntry`` against the staff account, plus a
WARNING log line carrying ids only. Curating a place into a resort is
``create_resort`` with ``place``. Merged into the ops catalogue by
``apps.mcp_server.ops_tools``, so the tools are staff-only.

See docs/decisions/a-place-is-listed-before-it-is-curated.md.
"""

from __future__ import annotations

import logging
from typing import Any

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import transaction

from apps.locations.models import Location
from apps.mcp_server.resort_tools import (
    _COMMIT_SCHEMA,
    _SOURCE_SCHEMA,
    _commit,
    _coordinate,
    _source,
)
from apps.mcp_server.tools import ToolError, ToolSpec, _require_str
from apps.regions.models import MicroRegion
from apps.regions.services.point_match import region_for_point
from apps.regions.services.resort_edit import nearby_resorts

logger = logging.getLogger(__name__)

# How long a place's name may be: the column's own limit.
MAX_NAME_LENGTH: int = Location._meta.get_field("name").max_length or 0


def _audit(actor: Any, location: Location, action_flag: int, message: str) -> LogEntry:
    """Record one place write in the admin log and the application log.

    Args:
        actor: The staff user who made the change.
        location: The place written (already saved).
        action_flag: ``ADDITION`` or ``CHANGE``.
        message: What changed and why, as the History page should read it.

    Returns:
        The new ``LogEntry``.

    """
    entry: LogEntry = LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[location],
        action_flag=action_flag,
        change_message=message,
        single_object=True,
    )
    logger.warning(
        "ops_mcp: user id=%s %s place %s (admin log entry %s)",
        actor.pk,
        "created" if action_flag == ADDITION else "removed",
        location.short_id,
        entry.pk,
    )
    return entry


def _region(latitude: float, longitude: float, country: str) -> MicroRegion:
    """Return the region a new place lies in, its country checked.

    Raises:
        ToolError: No region contains the point, or it is in another country.

    """
    found = region_for_point(latitude, longitude)
    if found is None:
        raise ToolError(
            f"No avalanche region contains ({latitude:.5f}, {longitude:.5f}); "
            "check the coordinate."
        )
    region = MicroRegion.objects.select_related("subregion__major").get(pk=found.pk)
    actual = str(region.subregion.major.country).upper()
    if actual != country:
        raise ToolError(
            f"({latitude:.5f}, {longitude:.5f}) is in {region.name} "
            f"({region.region_id}), in {actual}, not {country}; check the "
            "coordinate or the country."
        )
    return region


def _similar(name: str, latitude: float, longitude: float) -> list[dict[str, Any]]:
    """Return the resorts and places a new place at this point may repeat.

    Resorts within ``nearby_resorts``' radius, and places of the same name.
    Listed for the operator to judge, never refused on: two villages may
    share a name.

    """
    found: list[dict[str, Any]] = [
        {
            "kind": "resort",
            "name": near.resort.name,
            "slug": near.resort.slug,
            "distance_km": round(near.distance_km, 2),
        }
        for near in nearby_resorts(latitude, longitude)
    ]
    found += [
        {"kind": "place", "name": place.name, "short_id": place.short_id}
        for place in Location.objects.places().filter(name__iexact=name)
    ]
    return found


def create_place(
    name: str,
    latitude: float,
    longitude: float,
    country: str,
    source: str,
    commit: bool,
    actor: Any,
) -> dict[str, Any]:
    """Preview or commit a new place — a listed village — at a coordinate.

    Args:
        name: The village's name.
        latitude: Its latitude (WGS-84).
        longitude: Its longitude (WGS-84).
        country: The ISO alpha-2 country it is in, checked against its region.
        source: Where the place comes from; recorded with it.
        commit: False to preview, True to write.
        actor: The staff user creating it.

    Returns:
        ``name``, ``latitude``, ``longitude``, ``country``, ``region_id``,
        ``region_name``, ``similar``, ``short_id`` (once committed),
        ``committed``, ``log_entry_id`` and ``summary``.

    Raises:
        ToolError: The point is in no region or in another country.

    """
    region = _region(latitude, longitude, country)
    similar = _similar(name, latitude, longitude)
    preview: dict[str, Any] = {
        "name": name,
        "latitude": latitude,
        "longitude": longitude,
        "country": country,
        "region_id": region.region_id,
        "region_name": region.name,
        "similar": similar,
    }
    if not commit:
        warning = (
            f" {len(similar)} resort(s) or place(s) nearby or of that name — "
            "check them first."
            if similar
            else ""
        )
        return {
            **preview,
            "short_id": None,
            "committed": False,
            "log_entry_id": None,
            "summary": (
                f"Preview: {name} would be listed as a village in {region.name} "
                f"({region.region_id}), {country}. It gets no weather fetch of "
                f"its own.{warning}"
            ),
        }
    with transaction.atomic():
        place = Location.objects.create(
            name=name,
            kind=Location.KIND.VILLAGE,
            listed=True,
            latitude=latitude,
            longitude=longitude,
        )
        entry = _audit(
            actor,
            place,
            ADDITION,
            f"Listed as a place via the ops MCP server in {region.region_id} at "
            f"({latitude}, {longitude}). Source: {source}",
        )
    return {
        **preview,
        "short_id": place.short_id,
        "url": place.get_absolute_url(),
        "committed": True,
        "log_entry_id": entry.pk,
        "summary": (
            f"Listed {name} in {region.name} ({region.region_id}), short id "
            f"{place.short_id}."
        ),
    }


def remove_place(
    short_id: str, source: str, commit: bool, actor: Any
) -> dict[str, Any]:
    """Preview or commit taking a place off the list.

    Clears ``listed`` and nothing else: the row stays, so a reader who saved
    the place keeps it as their own pin. It leaves search, the map, its sheet
    and its page for everyone else.

    Args:
        short_id: The place's short id.
        source: Why; recorded with the change.
        commit: False to preview, True to write.
        actor: The staff user making the change.

    Returns:
        ``short_id``, ``name``, ``saved_by`` (how many readers saved it),
        ``committed``, ``log_entry_id`` and ``summary``.

    Raises:
        ToolError: No listed place has that short id, or a resort now pins it.

    """
    location = Location.objects.filter(short_id=short_id, listed=True).first()
    if location is None:
        raise ToolError(f"No listed place has short id {short_id!r}.")
    if not Location.objects.places().filter(pk=location.pk).exists():
        resort = location.pinned_resorts.first() or next(
            (link.resort for link in location.resort_locations.all()), None
        )
        named = f" {resort.name} (slug {resort.slug})" if resort is not None else ""
        raise ToolError(
            f"{location.name} is now the resort{named}, not a place; use "
            "retire_resort to take it off the map."
        )
    saved_by = location.favourites.count()
    preview: dict[str, Any] = {
        "short_id": location.short_id,
        "name": location.name,
        "saved_by": saved_by,
    }
    kept = (
        f" {saved_by} reader(s) who saved it keep it as their own pin."
        if saved_by
        else ""
    )
    if not commit:
        return {
            **preview,
            "committed": False,
            "log_entry_id": None,
            "summary": (
                f"Preview: {location.name} would leave search and the map; "
                f"the row is kept.{kept}"
            ),
        }
    with transaction.atomic():
        # set_resort_pin(place=…) takes the same row lock to adopt a place, so
        # re-check under it: a place curated since the check above is refused.
        locked = Location.objects.select_for_update().get(pk=location.pk)
        if not Location.objects.places().filter(pk=locked.pk).exists():
            raise ToolError(
                f"{locked.name} became a resort while this ran; use "
                "retire_resort to take it off the map."
            )
        locked.listed = False
        locked.save(update_fields=["listed", "updated_at"])
        entry = _audit(
            actor,
            locked,
            CHANGE,
            f"Removed from the places list via the ops MCP server. Source: {source}",
        )
    return {
        **preview,
        "committed": True,
        "log_entry_id": entry.pk,
        "summary": f"Removed {location.name} from the places list.{kept}",
    }


# ---------------------------------------------------------------------------
# JSON-RPC adapters
# ---------------------------------------------------------------------------


def _handle_create_place(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``create_place`` arguments and call it."""
    name = _require_str(arguments, "name").strip()
    if len(name) > MAX_NAME_LENGTH:
        raise ToolError(f"'name' must be at most {MAX_NAME_LENGTH} characters.")
    country = _require_str(arguments, "country").strip().upper()
    if len(country) != 2 or not country.isalpha():
        raise ToolError("'country' must be an ISO alpha-2 code, e.g. 'CH'.")
    return create_place(
        name,
        _coordinate(arguments, "latitude", 90),
        _coordinate(arguments, "longitude", 180),
        country,
        _source(arguments),
        _commit(arguments),
        actor,
    )


def _handle_remove_place(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``remove_place`` arguments and call it."""
    return remove_place(
        _require_str(arguments, "short_id").strip(),
        _source(arguments),
        _commit(arguments),
        actor,
    )


PLACE_TOOLS: dict[str, ToolSpec] = {
    "create_place": ToolSpec(
        name="create_place",
        description=(
            "List a ski village as a place on this environment: a named "
            "point map search finds, shown with its region's bulletin and "
            "the forecast of the nearest curated point. A place costs no "
            "weather request. The avalanche region comes from the point; a "
            "point in no region, or in another country than 'country', is "
            "refused. Always preview first (commit false) and show the "
            "operator any resort nearby or place of the same name before "
            "committing. Recorded with its source in the admin History. To "
            "make a place a resort later, use create_resort with 'place'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The village's name."},
                "latitude": {"type": "number"},
                "longitude": {"type": "number"},
                "country": {
                    "type": "string",
                    "description": "ISO alpha-2 country it is in, e.g. 'CH'.",
                },
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": [
                "name",
                "latitude",
                "longitude",
                "country",
                "source",
                "commit",
            ],
        },
        handler=_handle_create_place,
        writes=True,
        idempotent=False,
    ),
    "remove_place": ToolSpec(
        name="remove_place",
        description=(
            "Take a place off the list on this environment: it leaves search "
            "and the map, and its page and sheet stop answering. The row is "
            "kept, so readers who saved it keep it as their own pin. A place "
            "that is now a resort is refused: use retire_resort for that. "
            "Preview first (commit false), show the operator how many readers "
            "saved it, and commit only when they confirm."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "short_id": {
                    "type": "string",
                    "description": "The place's short id, as create_place gave it.",
                },
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["short_id", "source", "commit"],
        },
        handler=_handle_remove_place,
        writes=True,
    ),
}
