"""
tests/offline/shards.py — split the offline suite across parallel CI jobs.

The suite runs one test at a time inside a job (``-n 0`` in tox.ini), and a
passing run took about 32 minutes on release v85. Most of that is the
Martigny-Verbier journeys, each a full real download. So CI runs the suite
as several jobs side by side, and each job keeps only its share of the
collected tests (``SNOWDESK_OFFLINE_SHARD=<index>/<total>``, 1-based).

Each test lands in exactly one shard, so every shard together is the whole
suite whatever is added or renamed. ``assign`` balances the shards on
``MINUTES``: how long each test took on the v85 run (1 December 2026), to
the nearest tenth of a minute. A test missing from the table counts as
``DEFAULT_MINUTES``, so a new test still runs and can only make the split a
little less even. Update the table when the split drifts; the run log's
per-test timestamps give the numbers.

The assignment is longest-first greedy, ties broken by test id, so every
job computes the same split from the same collection.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

logger = logging.getLogger(__name__)

# The environment variable a CI job sets, e.g. ``2/4``.
SHARD_ENV = "SNOWDESK_OFFLINE_SHARD"

# Minutes for a test the table does not name.
DEFAULT_MINUTES = 1.0

# Minutes per test on the passing release v85 run (1 December 2026), keyed
# by the node id below ``tests/offline/``.
MINUTES: dict[str, float] = {
    "test_dead_network_conditions.py::test_a_hanging_network_does_not_hang_the_map[chromium]": 2.5,
    "test_dead_network_conditions.py::test_the_header_reports_offline_when_the_route_dies_silently[chromium]": 0.4,
    "test_downloaded_area_renders_offline.py::test_a_downloaded_region_draws_with_the_network_switched_off[chromium]": 1.0,
    "test_downloaded_area_renders_offline.py::test_outside_the_downloaded_area_no_detail_is_stored[chromium]": 0.7,
    "test_downloaded_area_renders_offline.py::test_the_base_layer_reaches_ground_no_area_covers[chromium]": 0.8,
    "test_downloaded_area_renders_offline.py::test_stored_tiles_overzoom_past_the_band_and_the_base_layer_holds_below_it[chromium]": 0.9,
    "test_downloaded_area_renders_offline.py::test_a_swiss_region_saved_under_another_map_draws_swisstopo_offline[chromium]": 0.9,
    "test_downloaded_tours_open_offline.py::test_a_downloaded_tour_opens_offline[chromium]": 0.7,
    "test_martigny_verbier_downloads.py::test_a_region_downloads_with_every_flag_on[chromium]": 2.3,
    "test_martigny_verbier_downloads.py::test_a_region_downloads_after_a_worker_update[chromium]": 2.1,
    "test_martigny_verbier_downloads.py::test_a_custom_area_downloads[chromium]": 1.5,
    "test_martigny_verbier_downloads.py::test_sync_now_finishes_over_a_downloaded_region[chromium]": 1.8,
    "test_martigny_verbier_downloads.py::test_a_failed_region_is_named_and_completes_from_its_row[chromium]": 2.4,
    "test_martigny_verbier_downloads.py::test_a_tour_that_503s_leaves_the_area_amber_and_it_mends_itself[chromium]": 2.2,
    "test_martigny_verbier_downloads.py::test_a_tile_host_that_503s_leaves_the_area_red_and_it_mends_itself[chromium]": 1.6,
    "test_martigny_verbier_downloads.py::test_a_tour_that_404s_fails_the_download_and_the_log_names_it[chromium]": 1.9,
    "test_martigny_verbier_downloads.py::test_saved_downloads_reads_the_device_with_no_connection[chromium]": 1.9,
    "test_offline_toggle_is_watertight.py::test_offline_mode_stops_all_traffic_while_the_network_is_available[chromium]": 0.5,
    "test_offline_toggle_is_watertight.py::test_offline_mode_holds_when_the_worker_cannot_classify_the_tile_origin[chromium]": 0.4,
    "test_offline_toggle_is_watertight.py::test_switching_offline_mode_back_off_restores_the_network[chromium]": 0.5,
    "test_sprite_failure_keeps_map.py::test_a_sprite_that_will_not_load_keeps_the_map_and_says_so[chromium]": 0.5,
    "test_update_keeps_downloaded_content.py::test_an_update_keeps_the_downloaded_bulletins_and_sheets[chromium]": 0.8,
    "test_martigny_verbier_downloads.py::test_a_failed_region_is_named_and_completes_from_its_row[webkit]": 2.1,
    "test_martigny_verbier_downloads.py::test_a_tile_host_that_503s_leaves_the_area_red_and_it_mends_itself[webkit]": 1.7,
}


def parse_shard(value: str) -> tuple[int, int]:
    """Read ``<index>/<total>`` (1-based) into ``(index, total)``.

    Args:
        value: The variable's value, e.g. ``"2/4"``.

    Returns:
        The 1-based shard index and the shard count.

    Raises:
        ValueError: If the value is not two whole numbers with
            ``1 <= index <= total``.

    """
    index_text, sep, total_text = value.partition("/")
    if not sep:
        raise ValueError(f"{SHARD_ENV}={value!r}: expected <index>/<total>")
    index, total = int(index_text), int(total_text)
    if not 1 <= index <= total:
        raise ValueError(f"{SHARD_ENV}={value!r}: need 1 <= index <= total")
    return index, total


def short_id(nodeid: str) -> str:
    """Return a node id relative to ``tests/offline/``, the table's key."""
    return nodeid.split("tests/offline/", 1)[-1]


def is_webkit(nodeid: str) -> bool:
    """Whether a node id is a test's WebKit run (``…[webkit]``)."""
    return nodeid.endswith("[webkit]")


def minutes(nodeid: str) -> float:
    """Return a test's weight: the table's minutes, else the default.

    This module's own tests (``test_shards.py``) take milliseconds and
    weigh nothing, so they never tip the split.
    """
    key = short_id(nodeid)
    if key.startswith("test_shards.py"):
        return 0.0
    return MINUTES.get(key, DEFAULT_MINUTES)


def assign(nodeids: Sequence[str], total: int) -> list[list[str]]:
    """Split node ids into ``total`` shards of about equal minutes.

    Every WebKit test goes to the last shard, so only that job installs
    WebKit's system libraries: on 2 December 2026 that apt step took 7 and
    15 minutes on two of four runners. The rest go longest first, each to
    the shard with the fewest minutes so far (the lowest index on a tie).
    Every id lands in exactly one shard.

    Args:
        nodeids: The collected tests' node ids.
        total: How many shards.

    Returns:
        One list of node ids per shard, in collection order within each.

    """
    order = {nodeid: position for position, nodeid in enumerate(nodeids)}
    loads = [0.0] * total
    shards: list[list[str]] = [[] for _ in range(total)]
    for nodeid in nodeids:
        if is_webkit(nodeid):
            shards[-1].append(nodeid)
            loads[-1] += minutes(nodeid)
    rest = [nodeid for nodeid in nodeids if not is_webkit(nodeid)]
    by_weight = sorted(rest, key=lambda nodeid: (-minutes(nodeid), nodeid))
    for nodeid in by_weight:
        lightest = loads.index(min(loads))
        shards[lightest].append(nodeid)
        loads[lightest] += minutes(nodeid)
    for shard in shards:
        shard.sort(key=order.__getitem__)
    logger.debug("Offline shard loads (minutes): %s", [round(x, 1) for x in loads])
    return shards
