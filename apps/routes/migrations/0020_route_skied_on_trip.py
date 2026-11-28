"""
apps/routes/migrations/0020_route_skied_on_trip.py — the skied link (SNOW-1568).

Adds Route.skied_on_trip, a nullable one-to-one link to the trip whose
recorded line Save to my routes copied. SET_NULL, so deleting the trip
leaves the route. Every existing row keeps null: no route was saved from a
trip this way before. One AddField, behind SNOW-1537's
``0019_route_gpx_provenance`` and trips' ``0008_trip_notes``.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Add Route.skied_on_trip."""

    dependencies = [
        ("routes", "0019_route_gpx_provenance"),
        ("trips", "0008_trip_notes"),
    ]

    operations = [
        migrations.AddField(
            model_name="route",
            name="skied_on_trip",
            field=models.OneToOneField(
                blank=True,
                help_text="The trip whose recorded line this route was saved from, by Save to my routes (SNOW-1568). Each keeps its own copy of the line, so deleting either leaves the other and nulls this link. Never carried onto a claimed copy. Null for every other route.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="saved_route",
                to="trips.trip",
            ),
        ),
    ]
