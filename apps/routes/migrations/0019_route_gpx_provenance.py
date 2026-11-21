"""
apps/routes/migrations/0019_route_gpx_provenance.py — GPX provenance (SNOW-1537).

Adds Route.gpx_element and Route.gpx_creator, the uploaded file's
provenance, for the route panel's Recorded / Planned label. Both are blank
by default, which every existing row keeps: the file is discarded at
upload (docs/decisions/gpx-uploads-are-parsed-not-stored.md), so there is
nothing to backfill from. Two AddFields, behind SNOW-1536's
``0018_route_original``.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Add Route.gpx_creator and Route.gpx_element."""

    dependencies = [
        ("routes", "0018_route_original"),
    ]

    operations = [
        migrations.AddField(
            model_name="route",
            name="gpx_creator",
            field=models.CharField(
                blank=True,
                default="",
                help_text="The GPX root's creator attribute, the device or app that wrote the file, stripped and cut to 64 characters (SNOW-1537). Blank when the file names none, and for a drawn or SAC route.",
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name="route",
            name="gpx_element",
            field=models.CharField(
                blank=True,
                choices=[("trk", "Track (<trk>)"), ("rte", "Route (<rte>)")],
                default="",
                help_text="Which GPX element the points came from: trk, a recorded track, or rte, a planned route (SNOW-1537). Blank for a drawn or SAC route, and for an upload from before it was kept, which the panel labels Recorded.",
                max_length=3,
            ),
        ),
    ]
