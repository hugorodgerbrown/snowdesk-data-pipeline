"""
apps/observations/migrations/0013_fieldobservation_trip.py — an observation's
trip (SNOW-1563).

``FieldObservation.trip``, the trip an observation was added to from its
Trip notes sheet. Nullable, ``SET_NULL``: every existing observation has
none, and one outlives a deleted trip as an ordinary observation.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("observations", "0012_drop_fieldobservation_coordinate_columns"),
        ("trips", "0008_trip_notes"),
    ]

    operations = [
        migrations.AddField(
            model_name="fieldobservation",
            name="trip",
            field=models.ForeignKey(
                blank=True,
                help_text="The trip this observation was added to from its Trip notes, or null. Set at submission only; the observation is an ordinary map observation either way.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="observations",
                to="trips.trip",
            ),
        ),
    ]
