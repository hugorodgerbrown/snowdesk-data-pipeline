"""
tests/regions/management/commands/test_load_region_fixtures.py

Covers ``load_region_fixtures`` (SNOW-1674):
  - A dry run reports each fixture's object counts and writes nothing.
  - ``--commit`` loads the named fixtures, then relinks every centroid that
    the reload cleared.
  - No country means all four; an unknown one is a usage error.
  - It is offered to the ops MCP server's ``run_command``.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core import remote_commands
from apps.core.models import CommandRun
from apps.regions.management.commands.load_region_fixtures import (
    COUNTRIES,
    count_fixture,
)
from apps.regions.models import MicroRegion

COMMAND = "load_region_fixtures"

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    """Run the command and return what it printed."""
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


class TestDryRun:
    """No ``--commit``: report, write nothing."""

    def test_writes_nothing(self) -> None:
        """A bare run loads no region."""
        _run("FR")

        assert not MicroRegion.objects.exists()

    def test_reports_each_fixtures_counts(self) -> None:
        """Each named fixture is listed with its object count per model."""
        out = _run("FR")

        micro = count_fixture("FR")["regions.microregion"]
        assert f"{micro} regions.microregion" in out
        assert "eaws_FR" in out
        assert "eaws_CH" not in out

    def test_no_country_means_all_four(self) -> None:
        """A bare run previews every country's fixture."""
        out = _run()

        for country in COUNTRIES:
            assert f"eaws_{country}" in out

    def test_tallies_what_it_would_load(self) -> None:
        """The register row records the fixtures and objects."""
        _run("FR")

        run = CommandRun.objects.get(command=COMMAND)
        assert run.counts["fixtures"] == 1
        assert run.counts["objects"] == sum(count_fixture("FR").values())


class TestCommit:
    """``--commit``: load, then relink."""

    def test_loads_the_fixture(self) -> None:
        """Every micro-region in the fixture is in the database afterwards."""
        _run("FR", "--commit")

        assert (
            MicroRegion.objects.filter(region_id__startswith="FR-").count()
            == count_fixture("FR")["regions.microregion"]
        )

    def test_relinks_every_centroid_the_reload_cleared(self) -> None:
        """No region with a boundary is left without its centroid Location.

        ``loaddata`` resets ``centroid_location`` (no fixture carries it),
        so a load that did not relink would leave every one NULL.
        """
        _run("FR", "--commit")
        _run("FR", "--commit")

        assert not MicroRegion.objects.filter(
            boundary__isnull=False, centroid_location__isnull=True
        ).exists()

    def test_a_relink_failure_exits_non_zero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The relink's CommandError is the command's exit status."""
        from apps.regions.management.commands import load_region_fixtures

        real = load_region_fixtures.call_command

        def fail_relink(name: str, *args: object, **kwargs: object) -> None:
            if name == "link_region_centroid_locations":
                raise CommandError("relink failed")
            real(name, *args, **kwargs)

        monkeypatch.setattr(load_region_fixtures, "call_command", fail_relink)

        with pytest.raises(CommandError, match="relink failed"):
            _run("FR", "--commit")


def test_rejects_an_unknown_country() -> None:
    """A country with no fixture is a usage error, before anything loads."""
    with pytest.raises(CommandError):
        _run("XX")


def test_is_runnable_from_the_ops_server() -> None:
    """A release can name it as a Deploy-Step the ops server can start."""
    assert COMMAND in remote_commands.runnable_commands()


def test_compute_basemap_download_is_runnable_from_the_ops_server() -> None:
    """SNOW-1674 offers the basemap precompute to run_command too."""
    assert "compute_basemap_download" in remote_commands.runnable_commands()
