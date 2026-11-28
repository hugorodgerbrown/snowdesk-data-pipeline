"""
apps/trips/migrations/0010_remove_trip_closed_at.py — drop Trip.closed_at (SNOW-1569).

``has_happened`` (0009) replaces the set-once timestamp. Kept in its own
migration so the derivation in 0009 runs against a schema that still has
the column, and a rollback to 0009 restores it empty.
"""

from django.db import migrations


class Migration(migrations.Migration):
    """Remove Trip.closed_at."""

    dependencies = [
        ("trips", "0009_trip_has_happened"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="trip",
            name="closed_at",
        ),
    ]
