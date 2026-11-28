"""
apps/trips/migrations/0012_trackshare.py — the TrackShare table (SNOW-1572).

One link to a trip's recorded track on the GPX Explorer, with a partial
unique constraint allowing one live (unrevoked) share per trip.
"""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trips", "0011_trip_planned_estimate"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TrackShare",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "token",
                    models.CharField(
                        help_text="URL-safe random token in the Explorer's /t/<token>/ address, from secrets.token_urlsafe(8). Kept after a revoke, so the old link can say it is no longer shared.",
                        max_length=32,
                        unique=True,
                    ),
                ),
                (
                    "revoked_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="When Stop sharing the track turned the link off; null while live.",
                        null=True,
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        help_text="The organiser who shared the track; the page's 'Shared by' is their display name, when they set one.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="track_shares",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "trip",
                    models.ForeignKey(
                        help_text="The trip whose recorded track this link shows. CASCADE: a deleted trip's track link answers not found.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="track_shares",
                        to="trips.trip",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "abstract": False,
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("revoked_at__isnull", True)),
                        fields=("trip",),
                        name="unique_live_track_share",
                    )
                ],
            },
        ),
    ]
