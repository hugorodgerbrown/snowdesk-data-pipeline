"""
apps/trips/migrations/0008_trip_notes.py — a trip's notes (SNOW-1563).

``Trip.notes``, the organiser's after-the-day write-up, blank on every
existing trip. Submitting a plan's notes closes it.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0007_trip_tour_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="notes",
            field=models.TextField(
                blank=True,
                help_text="Trip notes: the organiser's write-up of how the day went, added from the plan's day onward. Submitting them closes the plan. Plain text, auto-escaped on render.",
            ),
        ),
    ]
