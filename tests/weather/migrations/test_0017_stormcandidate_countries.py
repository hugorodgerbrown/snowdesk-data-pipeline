"""
tests/weather/migrations/test_0017_stormcandidate_countries.py — the 0017 data step.

The staging deploy of SNOW-1694 failed: the delete queued deferred FK
checks and Postgres refused the ALTER TABLE that followed. These tests pin
that ``delete_candidates`` deletes every candidate and flushes the checks on
Postgres only.
"""

import datetime
import importlib
from unittest import mock

import pytest
from django.apps import apps as django_apps
from django.db import connection

from apps.weather.models import StormCandidate
from tests.factories import StormCandidateFactory

migration = importlib.import_module(
    "apps.weather.migrations.0017_stormcandidate_countries"
)


@pytest.mark.django_db
def test_delete_candidates_deletes_every_candidate() -> None:
    """Every candidate goes, a continued one and its successor included."""
    first = StormCandidateFactory.create()
    StormCandidateFactory.create(
        forecast_on=first.forecast_on + datetime.timedelta(days=1), continues=first
    )

    migration.delete_candidates(django_apps, mock.Mock(connection=connection))

    assert not StormCandidate.objects.exists()


@pytest.mark.parametrize(
    ("vendor", "flushed"), [("postgresql", True), ("sqlite", False)]
)
def test_delete_candidates_flushes_deferred_checks_on_postgres(
    vendor: str, flushed: bool
) -> None:
    """Postgres fires the queued FK checks before the DDL; SQLite skips it."""
    schema_editor = mock.MagicMock()
    schema_editor.connection.vendor = vendor
    cursor = schema_editor.connection.cursor.return_value.__enter__.return_value
    apps = mock.Mock()

    migration.delete_candidates(apps, schema_editor)

    apps.get_model.return_value.objects.all.return_value.delete.assert_called_once_with()
    if flushed:
        cursor.execute.assert_called_once_with("SET CONSTRAINTS ALL IMMEDIATE")
    else:
        cursor.execute.assert_not_called()
