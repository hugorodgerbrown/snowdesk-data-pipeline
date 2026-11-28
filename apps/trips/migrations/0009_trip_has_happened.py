"""
apps/trips/migrations/0009_trip_has_happened.py — a trip has happened, derived (SNOW-1569).

Adds ``Trip.has_happened`` and derives it for every existing trip from the
three things that show a day happened: trip notes that are not blank, a
recording with times (``started_at``) and at least one observation filed
for the trip. ``closed_at`` is not read: a plan closed by an empty Submit
holds none of the three, so it becomes a plan again, as intended.
``closed_at`` itself is removed in 0010, in its own migration.

The derivation is idempotent, so the reverse is a no-op.
"""

from typing import Any

from django.db import migrations, models


def derive_has_happened(apps: Any, schema_editor: Any) -> None:
    """Set ``has_happened`` on every trip from notes, times and observations.

    Mirrors ``apps.trips.services.happened.recompute_has_happened``, which a
    migration cannot import: notes count once ``strip()`` leaves anything.
    Writes only the rows whose flag changes.

    Args:
        apps: The historical app registry.
        schema_editor: Unused.

    """
    trip_model = apps.get_model("trips", "Trip")
    observation_model = apps.get_model("observations", "FieldObservation")
    observed = set(
        observation_model.objects.filter(trip__isnull=False)
        .values_list("trip_id", flat=True)
        .distinct()
    )
    happened: list[int] = []
    not_happened: list[int] = []
    for pk, notes, started_at, current in (
        trip_model.objects.values_list("pk", "notes", "started_at", "has_happened")
        .order_by("-id")
        .iterator(chunk_size=2000)
    ):
        derived = bool(notes.strip()) or started_at is not None or pk in observed
        if derived != current:
            (happened if derived else not_happened).append(pk)
    if happened:
        trip_model.objects.filter(pk__in=happened).update(has_happened=True)
    if not_happened:
        trip_model.objects.filter(pk__in=not_happened).update(has_happened=False)


class Migration(migrations.Migration):
    """Add Trip.has_happened and derive it for every trip."""

    dependencies = [
        ("trips", "0008_trip_notes"),
        ("observations", "0013_fieldobservation_trip"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="has_happened",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="Whether the trip holds something that shows it happened: trip notes, an observation or a GPX with times. Derived by recompute_has_happened, never set by hand. False means a plan.",
            ),
        ),
        migrations.AlterField(
            model_name="trip",
            name="notes",
            field=models.TextField(
                blank=True,
                help_text="Trip notes: the organiser's write-up of how the day went, added on any day. Saved like any other field; notes make the plan a trip. Plain text, auto-escaped on render.",
            ),
        ),
        migrations.RunPython(derive_has_happened, migrations.RunPython.noop),
    ]
