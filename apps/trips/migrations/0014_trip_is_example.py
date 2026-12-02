"""
apps/trips/migrations/0014_trip_is_example.py — the example trip flag (SNOW-1604).

Adds ``Trip.is_example`` and the partial unique constraint that allows at
most one marked row. Every existing trip is an ordinary one, so the default
is the whole backfill.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Add ``Trip.is_example`` and its one-example constraint."""

    dependencies = [
        ("trips", "0013_trip_share_help_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="is_example",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="The sample shared trip the homepage opens (SNOW-1604). Its link never expires, nobody can join it, and its page always shows today. At most one; set only by set_example_trip.",
            ),
        ),
        migrations.AddConstraint(
            model_name="trip",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_example", True)),
                fields=("is_example",),
                name="trips_trip_one_example",
            ),
        ),
    ]
