"""
tests/core/management/commands/test_adopt_squashed_migrations.py — SNOW-1739.

``adopt_squashed_migrations`` moves a database built before the migration
squash onto it by recording the squashed migrations as applied. Pinned: it
writes only with ``--commit``; it refuses a database that stopped short of
the squash or holds part of it; it leaves the old rows in place; and a fresh
or already adopted database is left alone. Each test rewrites this test
database's ``django_migrations`` rows to stand for the state under test.
"""

from __future__ import annotations

from io import StringIO
from unittest import mock

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder

from apps.core.management.commands.adopt_squashed_migrations import (
    SQUASHED_AFTER,
    SQUASHED_MIGRATIONS,
)
from apps.core.models import CommandRun

pytestmark = pytest.mark.django_db

OUR_APPS = set(SQUASHED_AFTER)


def _recorder() -> MigrationRecorder:
    """Return a recorder for the test database, its table ensured."""
    recorder = MigrationRecorder(connection)
    recorder.ensure_schema()
    return recorder


def _rows(recorder: MigrationRecorder) -> set[tuple[str, str]]:
    """Return the recorded (app, name) pairs for the squashed apps."""
    return {key for key in recorder.applied_migrations() if key[0] in OUR_APPS}


def _set_rows(recorder: MigrationRecorder, rows: set[tuple[str, str]]) -> None:
    """Replace the squashed apps' rows in ``django_migrations`` with ``rows``."""
    recorder.migration_qs.filter(app__in=OUR_APPS).delete()
    for app_label, name in sorted(rows):
        recorder.record_applied(app_label, name)


def _pre_squash() -> set[tuple[str, str]]:
    """Rows of a database that applied every old migration, plus an earlier one."""
    return set(SQUASHED_AFTER.items()) | {("bulletins", "0001_initial")}


def _run(*args: str) -> str:
    """Run the command and return what it wrote to stdout."""
    out = StringIO()
    call_command("adopt_squashed_migrations", *args, stdout=out)
    return out.getvalue()


class TestAdoptSquashedMigrations:
    """The four database states the command meets, and the refusals."""

    def test_every_squashed_migration_is_on_disk(self) -> None:
        """The command records nothing that the code does not hold."""
        on_disk = set(MigrationLoader(None, ignore_no_migrations=True).disk_migrations)

        assert set(SQUASHED_MIGRATIONS) <= on_disk

    def test_a_dry_run_writes_nothing(self) -> None:
        """Without --commit a pre-squash database is reported and left as it was."""
        recorder = _recorder()
        _set_rows(recorder, _pre_squash())

        output = _run()

        assert "Would record 21 squashed migrations" in output
        assert _rows(recorder) == _pre_squash()

    def test_commit_records_the_squash_and_keeps_the_old_rows(self) -> None:
        """--commit adds every squashed migration and deletes nothing."""
        recorder = _recorder()
        _set_rows(recorder, _pre_squash())

        _run("--commit")

        assert _rows(recorder) == _pre_squash() | set(SQUASHED_MIGRATIONS)
        run = CommandRun.objects.get(command="adopt_squashed_migrations")
        assert run.counts == {"recorded": 21}

    def test_an_adopted_database_is_left_alone(self) -> None:
        """A second run, or a database built from the squash, records nothing."""
        recorder = _recorder()
        _set_rows(recorder, set(SQUASHED_MIGRATIONS))

        output = _run("--commit")

        assert "already adopted" in output
        assert _rows(recorder) == set(SQUASHED_MIGRATIONS)

    def test_a_fresh_database_is_left_alone(self) -> None:
        """No rows for the squashed apps means migrate will build them."""
        recorder = _recorder()
        _set_rows(recorder, set())

        output = _run("--commit")

        assert "Fresh database" in output
        assert _rows(recorder) == set()

    def test_a_database_with_no_migrations_table_is_fresh(self) -> None:
        """A database migrate has never touched needs nothing either."""
        with mock.patch.object(MigrationRecorder, "has_table", return_value=False):
            output = _run("--commit")

        assert "Fresh database" in output

    def test_a_database_short_of_the_squash_is_refused(self) -> None:
        """A missing old migration stops the command, which writes nothing."""
        recorder = _recorder()
        behind = _pre_squash() - {("ingest", SQUASHED_AFTER["ingest"])}
        _set_rows(recorder, behind)

        with pytest.raises(CommandError, match="ingest.0015_source_tendency"):
            _run("--commit")

        assert _rows(recorder) == behind

    def test_a_database_holding_part_of_the_squash_is_refused(self) -> None:
        """Some squash rows but not all is a state nobody should be in."""
        recorder = _recorder()
        _set_rows(recorder, _pre_squash() | {SQUASHED_MIGRATIONS[0]})

        with pytest.raises(CommandError, match="only part of the squash"):
            _run("--commit")

    def test_verbosity_zero_is_silent(self) -> None:
        """The deploy and worktree scripts can run it quietly."""
        recorder = _recorder()
        _set_rows(recorder, _pre_squash())

        output = _run("--commit", "--verbosity", "0")

        assert output == ""
