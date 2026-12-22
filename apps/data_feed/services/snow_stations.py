"""
apps/data_feed/services/snow_stations.py — apply the v2 ``snow-stations`` feed.

SNOW-1725.

Staging has no scheduler, so it never fetches SLF's stations.
``pull_reference_data`` copies production's instead, so staging's resort
pages show the same snow depth. Each item is one station, matched on its
network and code, and written through ``store_snow_station``, the write
``fetch_snow_depths`` uses: a reading with no depth, or an older one,
keeps the depth already held.
"""

from __future__ import annotations

import logging
from typing import Any

from apps.data_feed import contract
from apps.weather.models import SnowStation
from apps.weather.services.snow_depth import store_snow_station

logger = logging.getLogger(__name__)


def apply_snow_station(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``snow-stations`` item.

    Args:
        item: ``{network, code, fields}``.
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
    return store_snow_station(
        {"network": network, "code": str(item["code"]), **values}, commit=commit
    )
