"""
tests/seeding.py — Shared helper to build the navigable test dataset.

Replaces the old ``loaddata test_data`` fixture path: loads the CH region/resort
reference data, then runs ``seed_test_data --all --commit`` to build the full
bulletin/location/favourite dataset (and the two named dev accounts) from the
factories. Used by the smoke, home-page, and e2e tests that need a navigable
database rather than a handful of hand-built factory rows.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.core.management import call_command
from django.test import override_settings

# The hosts a seed would otherwise reach. ``tests/conftest.py`` points them at
# the closed discard port for every test (``_no_live_terrain_origin`` and
# ``_no_live_lift_tiles``); a seed that runs in a class- or session-scoped
# fixture runs before those function fixtures, so it applies the same values
# through ``no_live_hosts``. Without them the seeded routes sample real
# terrain tiles, which took a class-scoped ``--all`` seed from ~2 s to ~25 s.
LIVE_HOST_STUBS: dict[str, str] = {
    "TERRAIN_TILE_BASE_URL": "http://127.0.0.1:9/terrain/v1",
    "LIFT_TILES_SWISSTOPO_URL": "http://127.0.0.1:9/ch/{z}/{x}/{y}.pbf",
    "LIFT_TILES_OPENFREEMAP_TILEJSON": "http://127.0.0.1:9/planet",
    "FIVEBAR_TOKEN": "",
    "FIVEBAR_DOMAIN": "",
    # SNOW-1535: Suunto's OAuth and API hosts. Tests mock the client.
    "SUUNTO_API_BASE_URL": "http://127.0.0.1:9/suunto-api",
    "SUUNTO_AUTH_BASE_URL": "http://127.0.0.1:9/suunto-oauth",
}


@contextmanager
def no_live_hosts() -> Iterator[None]:
    """Point every outbound host a seed reaches at the closed discard port.

    For seeds that run outside a test function, where the autouse fixtures
    in ``tests/conftest.py`` have not applied yet.
    """
    with override_settings(**LIVE_HOST_STUBS):
        yield


def seed_test_dataset() -> None:
    """Load region reference data and seed the full factory dataset.

    Mirrors what a fresh dev/CI database gets: ``loaddata`` of the four EAWS
    fixtures (the resort sheet lists resorts in all four countries since
    SNOW-1510), ``import_resorts --commit``
    followed by ``seed_test_data --all --commit``. Requires ``DEBUG=True`` (the
    default in the test settings), which ``seed_test_data`` enforces.
    """
    call_command("loaddata", "eaws_CH", "eaws_AT", "eaws_FR", "eaws_IT", verbosity=0)
    call_command("import_resorts", commit=True, verbosity=0)
    call_command("seed_test_data", "--all", commit=True, verbosity=0)
