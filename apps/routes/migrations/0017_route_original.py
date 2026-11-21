"""
apps/routes/migrations/0017_route_original.py — Route.original (SNOW-1536).

The route as it was before its owner first removed its start or its end.
Nullable: null means never edited, which is every existing row, so there
is nothing to backfill. A single AddField on purpose, so the migration can
be renumbered behind SNOW-751's ``0017_route_timing`` without touching
anything but its name and dependency.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Add Route.original."""

    dependencies = [
        ("routes", "0016_rest_zone"),
    ]

    operations = [
        migrations.AddField(
            model_name="route",
            name="original",
            field=models.JSONField(
                blank=True,
                help_text=(
                    "The route as it was before its owner first removed its start "
                    "or its end (SNOW-1536): the stored points and the figures "
                    "they carried, plus 'kept', the stretch of them the route now "
                    "is, in metres along those points. Written on the first edit "
                    "and never changed after; cleared by Restore original. Null "
                    "means never edited. Not the uploaded file, which is never "
                    "stored."
                ),
                null=True,
            ),
        ),
    ]
