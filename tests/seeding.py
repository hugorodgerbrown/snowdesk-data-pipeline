"""
tests/seeding.py — Shared helper to build the navigable test dataset.

Replaces the old ``loaddata test_data`` fixture path: loads the CH region/resort
reference data, then runs ``seed_test_data --all --commit`` to build the full
bulletin/location/favourite dataset (and the two named dev accounts) from the
factories. Used by the smoke, home-page, and e2e tests that need a navigable
database rather than a handful of hand-built factory rows.
"""

from __future__ import annotations

from django.core.management import call_command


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
