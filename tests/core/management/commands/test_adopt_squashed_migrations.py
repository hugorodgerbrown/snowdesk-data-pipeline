"""
tests/core/management/commands/test_adopt_squashed_migrations.py — SNOW-1739.

``adopt_squashed_migrations`` moves a database built before the migration
squash onto it by recording the squashed migrations as applied. Pinned: it
writes only with ``--commit``; it refuses a database that stopped short of
the squash or holds part of it; it leaves the old rows in place; and a fresh
or already adopted database is left alone. Each test sets the rows of a
fake migration recorder to stand for the database state under test.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command

from apps.core.management.commands.adopt_squashed_migrations import (
    SQUASHED_AFTER,
    SQUASHED_MIGRATIONS,
)
from apps.core.models import CommandRun

pytestmark = pytest.mark.django_db


class FakeRecorder:
    """Stands in for ``MigrationRecorder`` over an in-memory set of rows.

    The test database may be built with ``--nomigrations`` (CI does), in
    which case it has no ``django_migrations`` table, and SQLite cannot
    create one inside a test's transaction. The command only reads and
    appends rows, so a set is a faithful stand-in.
    """

    def __init__(self, rows: set[tuple[str, str]], *, has_table: bool = True) -> None:
        """Hold the rows the database is pretending to have recorded."""
        self.rows = set(rows)
        self._has_table = has_table

    def __call__(self, connection: Any) -> FakeRecorder:
        """Return itself, as the command constructs a recorder per connection."""
        return self

    def has_table(self) -> bool:
        """Report whether the migrations table exists."""
        return self._has_table

    def applied_migrations(self) -> dict[tuple[str, str], None]:
        """Return the recorded rows keyed like Django's recorder."""
        return dict.fromkeys(self.rows)

    def record_applied(self, app: str, name: str) -> None:
        """Record one migration as applied."""
        self.rows.add((app, name))


@pytest.fixture
def recorder() -> Iterator[FakeRecorder]:
    """Patch the command's recorder with an empty fake; tests set its rows."""
    fake = FakeRecorder(set())
    with mock.patch(
        "apps.core.management.commands.adopt_squashed_migrations.MigrationRecorder",
        fake,
    ):
        yield fake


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
        on_disk = {
            (path.parent.parent.name, path.stem)
            for path in Path(settings.BASE_DIR, "apps").glob("*/migrations/0*.py")
        }

        assert set(SQUASHED_MIGRATIONS) <= on_disk

    def test_a_dry_run_writes_nothing(self, recorder: FakeRecorder) -> None:
        """Without --commit a pre-squash database is reported and left as it was."""
        recorder.rows = _pre_squash()

        output = _run()

        assert "Would record 21 squashed migrations" in output
        assert recorder.rows == _pre_squash()

    def test_commit_records_the_squash_and_keeps_the_old_rows(
        self, recorder: FakeRecorder
    ) -> None:
        """--commit adds every squashed migration and deletes nothing."""
        recorder.rows = _pre_squash()

        _run("--commit")

        assert recorder.rows == _pre_squash() | set(SQUASHED_MIGRATIONS)
        run = CommandRun.objects.get(command="adopt_squashed_migrations")
        assert run.counts == {"recorded": 21}

    def test_an_adopted_database_is_left_alone(self, recorder: FakeRecorder) -> None:
        """A second run, or a database built from the squash, records nothing."""
        recorder.rows = set(SQUASHED_MIGRATIONS)

        output = _run("--commit")

        assert "already adopted" in output
        assert recorder.rows == set(SQUASHED_MIGRATIONS)

    def test_a_fresh_database_is_left_alone(self, recorder: FakeRecorder) -> None:
        """No rows for the squashed apps means migrate will build them."""
        recorder.rows = set()

        output = _run("--commit")

        assert "Fresh database" in output
        assert recorder.rows == set()

    def test_a_database_with_no_migrations_table_is_fresh(
        self, recorder: FakeRecorder
    ) -> None:
        """A database migrate has never touched needs nothing either."""
        recorder._has_table = False

        output = _run("--commit")

        assert "Fresh database" in output

    def test_a_database_short_of_the_squash_is_refused(
        self, recorder: FakeRecorder
    ) -> None:
        """A missing old migration stops the command, which writes nothing."""
        behind = _pre_squash() - {("ingest", SQUASHED_AFTER["ingest"])}
        recorder.rows = behind

        with pytest.raises(CommandError, match="ingest.0015_source_tendency"):
            _run("--commit")

        assert recorder.rows == behind

    def test_a_database_holding_part_of_the_squash_is_refused(
        self, recorder: FakeRecorder
    ) -> None:
        """Some squash rows but not all is a state nobody should be in."""
        recorder.rows = _pre_squash() | {SQUASHED_MIGRATIONS[0]}

        with pytest.raises(CommandError, match="only part of the squash"):
            _run("--commit")

    def test_verbosity_zero_is_silent(self, recorder: FakeRecorder) -> None:
        """The deploy and worktree scripts can run it quietly."""
        recorder.rows = _pre_squash()

        output = _run("--commit", "--verbosity", "0")

        assert output == ""
