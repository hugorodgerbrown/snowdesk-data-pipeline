"""
apps/routes/migrations/0018_route_original.py — Route.original (SNOW-1536).

The route as it was before its owner first removed its start or its end.
Nullable: null means never edited, which is every existing row, so there
is nothing to backfill. A single AddField, behind SNOW-751's
``0017_route_timing``.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Add Route.original."""

    dependencies = [
        ("routes", "0017_route_timing"),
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
                    "is, in metres along those points, which each edit moves. "
                    "Written on the first edit and never cleared: Restore original "
                    "rewrites the route from it and sets kept to the whole. Null "
                    "means never edited. Not the uploaded file, which is never "
                    "stored."
                ),
                null=True,
            ),
        ),
    ]
