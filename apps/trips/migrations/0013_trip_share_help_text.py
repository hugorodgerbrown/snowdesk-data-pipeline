"""
apps/trips/migrations/0013_trip_share_help_text.py — help text only (SNOW-1584).

A trip's link now lasts until the end of the day after the trip, or 24 hours
from a share made on the day or later, and Stop sharing is gone. Links
already minted keep their stored expiry; no column changes.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0012_trackshare"),
    ]

    operations = [
        migrations.AlterField(
            model_name="trip",
            name="share_expires_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When the link stops working: the end of the day after the trip when shared before it, or 24 hours after a share made on the day or later — see share_is_live.",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="trip",
            name="share_token",
            field=models.CharField(
                blank=True,
                db_index=True,
                help_text="URL-safe random token used in the /trips/s/<token>/ short URL. Null until the organiser shares the trip; sharing again replaces it.",
                max_length=32,
                null=True,
                unique=True,
            ),
        ),
    ]
