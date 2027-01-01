"""
tests/bulletins/management/commands/test_round_grouping_boundaries.py — Tests
for the round_grouping_boundaries management command (SNOW-1788).

Covers the read-only default, ``--commit``, a second run changing nothing,
and a row an ingest removed or rounded while the command was running.
"""

from __future__ import annotations

from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command

from apps.bulletins.management.commands.round_grouping_boundaries import _round_row
from tests.factories import BulletinGroupingFactory


def _square(tail: float) -> dict[str, Any]:
    """Return a square whose coordinates carry ``tail`` beyond 6 places."""
    west, east, south, north = 7.0 + tail, 7.1 + tail, 46.0 + tail, 46.1 + tail
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]]
        ],
    }


FULL = _square(0.00000012345)
ROUNDED = _square(0.0)


def _run(*args: str, verbosity: int = 1) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command("round_grouping_boundaries", *args, verbosity=verbosity, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_read_only_by_default() -> None:
    """Without --commit it counts, writes nothing and prints one summary line."""
    full = BulletinGroupingFactory.create(boundary=FULL)
    BulletinGroupingFactory.create(boundary=ROUNDED)

    out = _run()

    full.refresh_from_db()
    assert full.boundary == FULL
    assert "1 would be updated, 0 deleted, 1 unchanged" in out
    assert len(out.splitlines()) == 1


@pytest.mark.django_db
def test_commit_rounds_and_a_second_run_changes_nothing() -> None:
    """--commit rewrites the full-precision row once."""
    full = BulletinGroupingFactory.create(boundary=FULL)

    out = _run("--commit")

    full.refresh_from_db()
    assert full.boundary == ROUNDED
    assert f"{full.pk} {full.target_date} CH" in out
    assert "1 updated" in out
    assert "0 updated, 0 deleted, 1 unchanged" in _run("--commit")


@pytest.mark.django_db
def test_a_row_ingest_reached_first_is_left_alone() -> None:
    """A row gone, or already rounded, since it was read is not written."""
    rounded = BulletinGroupingFactory.create(boundary=ROUNDED)
    assert _round_row(rounded.pk) is False
    assert _round_row(999_999) is False
