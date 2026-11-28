"""
apps/trips/migrations/0011_trip_planned_estimate.py — a plan's estimate (SNOW-1570).

Adds ``Trip.planned_duration`` and ``Trip.planned_moving``: the estimate a
plan carries from the recording it was planned from, shown on the trip's
page as "~4h30m, 3h00m moving". Kept apart from ``duration``, which Upload
GPX overwrites with the day's own recording.

The backfill copies ``duration`` into ``planned_duration`` for every plan
(``has_happened`` false) that has one and no estimate yet. The moving time
cannot be recovered: a plan's points are stored time-free, so
``planned_moving`` stays null and the page shows the total alone. A trip
that has happened is left alone: its ``duration`` is the day's recording,
not a plan's estimate.

Idempotent, so the reverse is a no-op.
"""

from typing import Any

from django.db import migrations, models

# Rows written per ``bulk_update``, matching the read's chunk size.
_BATCH = 2000


def backfill_planned_duration(apps: Any, schema_editor: Any) -> None:
    """Copy each plan's ``duration`` into ``planned_duration``.

    Streams the plans newest first and writes in batches, so a large table
    is never held in memory at once.

    Args:
        apps: The historical app registry.
        schema_editor: Unused.

    """
    trip_model = apps.get_model("trips", "Trip")
    batch: list[Any] = []
    rows = (
        trip_model.objects.filter(
            has_happened=False,
            duration__isnull=False,
            planned_duration__isnull=True,
        )
        .only("pk", "duration")
        .order_by("-id")
        .iterator(chunk_size=_BATCH)
    )
    for trip in rows:
        trip.planned_duration = trip.duration
        batch.append(trip)
        if len(batch) >= _BATCH:
            trip_model.objects.bulk_update(batch, ["planned_duration"])
            batch = []
    if batch:
        trip_model.objects.bulk_update(batch, ["planned_duration"])


class Migration(migrations.Migration):
    """Add the plan's estimate and backfill its total from ``duration``."""

    dependencies = [
        ("trips", "0010_remove_trip_closed_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="planned_duration",
            field=models.DurationField(
                blank=True,
                help_text="The planned estimate's total time, copied at creation from the source's recording (total time, stops included). Never touched by Upload GPX. Null when the source was untimed or the trip was made from an upload.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="planned_moving",
            field=models.DurationField(
                blank=True,
                help_text="The planned estimate's moving time: the source recording's total less its pauses and lift rides. Null on the same conditions as planned_duration, and when the source had no timing record.",
                null=True,
            ),
        ),
        migrations.RunPython(backfill_planned_duration, migrations.RunPython.noop),
    ]
