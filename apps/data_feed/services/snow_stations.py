"""
apps/data_feed/services/snow_stations.py — apply the v2 ``snow-stations`` feed.

SNOW-1725.

Staging has no scheduler, so it never fetches SLF's stations.
``pull_reference_data`` copies production's instead, so staging's resort
pages show the same snow depth. Each item is one station, matched on its
network and code, and written through ``store_snow_station``, the write
``fetch_snow_depths`` uses: a reading with no depth, or an older one,
keeps the depth already held.

SNOW-1726: each item names the weather point its station is linked to
(``location``, the point's ``source_uuid``), whether the station owns it
(``owns_location``) and whether the link is live (``location_active``). An
explicit null unlinks; an item with no ``location`` member at all — from
a release before the link — leaves the link alone. The ``locations`` feed
is pulled first, so the point is normally here; one this instance lacks
is logged and the link left empty until a later pull.
"""

from __future__ import annotations

import logging
from typing import Any

from apps.data_feed import contract
from apps.data_feed.services.reference import UNCHANGED, UPDATED
from apps.locations.models import Location
from apps.weather.models import SnowStation
from apps.weather.services.snow_depth import store_snow_station

logger = logging.getLogger(__name__)


def apply_snow_station(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``snow-stations`` item.

    Args:
        item: ``{network, code, fields}``, and the link members
            ``location``, ``owns_location`` and ``location_active``.
        commit: Whether to write.

    Returns:
        ``created``, ``updated`` or ``unchanged``.

    Raises:
        KeyError: The item has no network or code.
        ValueError: Its network is not one this release knows.

    """
    network = str(item["network"])
    if network not in SnowStation.Network.values:
        raise ValueError(f"unknown network {network!r}")
    values = contract.load_fields(
        SnowStation, contract.SNOW_STATION_FIELDS, item.get("fields") or {}
    )
    code = str(item["code"])
    outcome = store_snow_station(
        {"network": network, "code": code, **values}, commit=commit
    )
    if "location" not in item:
        return outcome
    if _link_location(network, code, item, commit=commit):
        return UPDATED if outcome == UNCHANGED else outcome
    return outcome


def _link_location(
    network: str, code: str, item: dict[str, Any], *, commit: bool
) -> bool:
    """Link a station to the weather point the item names (SNOW-1726).

    Args:
        network: The station's network.
        code: Its code.
        item: The item, holding ``location`` (the point's ``source_uuid``,
            or None for no point) and optionally ``owns_location`` and
            ``location_active``.
        commit: Whether to write.

    Returns:
        Whether the link changes.

    """
    source_uuid = item["location"]
    location_id: int | None = None
    if source_uuid:
        location_id = (
            Location.objects.filter(source_uuid=source_uuid)
            .values_list("pk", flat=True)
            .first()
        )
        if location_id is None:
            logger.info(
                "apply_snow_station: no location carries source uuid %s; "
                "%s %s left unlinked",
                source_uuid,
                network,
                code,
            )
    linked = location_id is not None
    wanted = {
        "location_id": location_id,
        "owns_location": linked and bool(item.get("owns_location", False)),
        "location_active": bool(item.get("location_active", True)) or not linked,
    }
    station = SnowStation.objects.filter(network=network, code=code).first()
    if station is None:
        # Created on a dry run, so nothing to compare: a link is a change.
        return linked
    changed = [
        name for name, value in wanted.items() if getattr(station, name) != value
    ]
    if not changed:
        return False
    if commit:
        for name in changed:
            setattr(station, name, wanted[name])
        station.save(
            update_fields=[
                "location" if name == "location_id" else name for name in changed
            ]
            + ["updated_at"]
        )
    return True
