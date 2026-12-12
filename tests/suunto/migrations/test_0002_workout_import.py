"""
tests/suunto/migrations/test_0002_workout_import.py.

Migrates to just before suunto 0002 and checks its dedupe (SNOW-1652): two
readers holding the same Suunto username keep only the most recently
updated connection (a reconnect updates in place, so not the newest row),
so the unique constraint can be added; a blank username is never deduped.
Ends on the latest migration so later tests see the full schema.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("suunto", "0001_initial")]
AFTER = [("suunto", "0002_workout_import")]


def _migrate(targets: list[tuple[str, str]]) -> MigrationExecutor:
    """Migrate to ``targets`` and return a fresh executor for its state."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection)


def _leaf() -> None:
    """Migrate everything forward again."""
    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_the_latest_updated_connection_for_a_username_is_kept() -> None:
    """Two readers on one Suunto account: the later connect wins.

    The row created first was reconnected (updated in place) most
    recently, so it is the one kept.
    """
    old = _migrate(BEFORE).loader.project_state(BEFORE).apps
    User = old.get_model("auth", "User")
    Connection = old.get_model("suunto", "SuuntoConnection")
    expires = timezone.now() + timedelta(hours=1)
    users = [User.objects.create(username=f"reader{n}") for n in range(4)]
    reconnected = Connection.objects.create(
        user=users[0], username="hugo", expires_at=expires
    )
    stale = Connection.objects.create(
        user=users[1], username="hugo", expires_at=expires
    )
    Connection.objects.filter(pk=reconnected.pk).update(
        created_at=timezone.now() - timedelta(days=2),
        updated_at=timezone.now() + timedelta(minutes=5),
    )
    Connection.objects.filter(pk=stale.pk).update(
        updated_at=timezone.now() - timedelta(days=1)
    )
    blank_a = Connection.objects.create(user=users[2], username="", expires_at=expires)
    blank_b = Connection.objects.create(user=users[3], username="", expires_at=expires)

    new = _migrate(AFTER).loader.project_state(AFTER).apps

    kept = set(
        new.get_model("suunto", "SuuntoConnection").objects.values_list("pk", flat=True)
    )
    assert kept == {reconnected.pk, blank_a.pk, blank_b.pk}
    new.get_model("suunto", "SuuntoConnection").objects.all().delete()
    User.objects.all().delete()
    _leaf()
