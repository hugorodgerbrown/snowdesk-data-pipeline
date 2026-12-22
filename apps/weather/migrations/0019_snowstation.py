"""
apps/weather/migrations/0019_snowstation.py — SLF's measuring stations (SNOW-1725).

Adds ``SnowStation``, one SLF station (IMIS or study plot) keyed by
(network, code), with the latest snow depth it reported. Starts empty:
``fetch_snow_depths --commit`` fills it on production, and staging copies
it on the v2 ``snow-stations`` feed.
"""

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("weather", "0018_front"),
    ]

    operations = [
        migrations.CreateModel(
            name="SnowStation",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "network",
                    models.CharField(
                        choices=[
                            ("IMIS", "IMIS (automatic)"),
                            ("STUDY_PLOT", "Study plot (observer)"),
                        ],
                        help_text="The SLF network the station belongs to.",
                        max_length=16,
                    ),
                ),
                (
                    "code",
                    models.CharField(
                        help_text="SLF's station code, unique within its network (e.g. DAV2).",
                        max_length=16,
                    ),
                ),
                (
                    "label",
                    models.CharField(
                        help_text="SLF's name for the station.", max_length=128
                    ),
                ),
                ("latitude", models.FloatField(help_text="Latitude in degrees.")),
                ("longitude", models.FloatField(help_text="Longitude in degrees.")),
                (
                    "elevation_m",
                    models.FloatField(help_text="The station's height, in metres."),
                ),
                (
                    "country",
                    models.CharField(
                        blank=True,
                        db_index=True,
                        help_text="ISO-3166-1 alpha-2 code, as SLF gives it.",
                        max_length=2,
                    ),
                ),
                (
                    "station_type",
                    models.CharField(
                        blank=True,
                        help_text="The IMIS type: SNOW_FLAT, SNOW_SLOPE, WIND or FLOWCAPT; blank for a study plot.",
                        max_length=16,
                    ),
                ),
                (
                    "snow_depth_cm",
                    models.FloatField(
                        blank=True,
                        help_text="The latest snow depth reported, in cm; empty if none yet.",
                        null=True,
                    ),
                ),
                (
                    "measured_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="When the latest snow depth was measured.",
                        null=True,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "abstract": False,
                "constraints": [
                    models.UniqueConstraint(
                        fields=("network", "code"), name="snow_station_network_code"
                    )
                ],
            },
        ),
    ]
