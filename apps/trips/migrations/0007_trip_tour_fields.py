"""
apps/trips/migrations/0007_trip_tour_fields.py — a tour is a closed trip (SNOW-1562).

``closed_at`` says whether a trip is a plan (null) or a tour (set), and the
recorded fields a tour made from a timed GPX carries, named and typed as
``Route``'s are. All nullable or blank, so every existing trip stays a plan.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Add Trip.closed_at and the recorded fields."""

    dependencies = [
        ("trips", "0006_trip_crossed_regions"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="closed_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When the day this trip was for ended. Set means the trip is a TOUR, a record of a day skied; null means it is a PLAN. A tour made from an uploaded GPX closes at the recording's finish.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="finished_at",
            field=models.DateTimeField(
                blank=True,
                help_text="A tour's last recorded point's own <time>. Null on the same condition as started_at; the pair is read together.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="gpx_creator",
            field=models.CharField(
                blank=True,
                default="",
                help_text="The uploaded GPX root's creator attribute, the device or app that recorded the tour, as Route.gpx_creator. Blank for a plan.",
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="gpx_element",
            field=models.CharField(
                blank=True,
                choices=[("TRK", "Track (<trk>)"), ("RTE", "Route (<rte>)")],
                default="",
                help_text="Which GPX element a tour's points came from, as Route.gpx_element. Blank for a plan.",
                max_length=3,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="original",
            field=models.JSONField(
                blank=True,
                help_text="The tour before its organiser first removed its start or its end, in Route.original's shape (apps/routes/services/edits.py). Null means never edited.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="source_point_count",
            field=models.PositiveIntegerField(
                blank=True,
                help_text="How many coordinates the tour's uploaded file carried before simplification, as Route.source_point_count. Null for a plan.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="started_at",
            field=models.DateTimeField(
                blank=True,
                help_text="A tour's first recorded point's own <time>, as on a Route. Null for a plan.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="trip",
            name="timing",
            field=models.JSONField(
                blank=True,
                help_text="A tour's recording: pauses, signal gaps and lift rides as offsets on the points' t, in Route.timing's shape (track/timing.py). Null for a plan and for an untimed tour.",
                null=True,
            ),
        ),
    ]
