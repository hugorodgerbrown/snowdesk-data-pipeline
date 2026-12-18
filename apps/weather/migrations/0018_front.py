"""
apps/weather/migrations/0018_front.py — fronts on the storm grid (SNOW-1676).

Adds ``Front``, one warm, cold or occluded front found in one 6-hour
snapshot of the grid's latest run, keyed by (run, ``valid_to``, kind,
anchor point), and ``FrontRun``, the marker ``detect_fronts --commit``
writes for every run it reconciles. Both start empty: past runs cannot be
rebuilt, since ``GridHourly`` keeps only the latest run's hours.
"""

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("weather", "0017_stormcandidate_countries"),
    ]

    operations = [
        migrations.CreateModel(
            name="FrontRun",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "forecast_on",
                    models.DateField(
                        help_text="The run: the UTC day of the grid forecast.",
                        unique=True,
                    ),
                ),
                (
                    "fronts_found",
                    models.PositiveIntegerField(
                        default=0, help_text="How many front snapshots the run holds."
                    ),
                ),
            ],
            options={
                "ordering": ["-forecast_on"],
                "abstract": False,
            },
        ),
        migrations.CreateModel(
            name="Front",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "forecast_on",
                    models.DateField(
                        help_text="The run: the UTC day of the grid forecast this was found in."
                    ),
                ),
                (
                    "valid_from",
                    models.DateTimeField(
                        help_text="The start of the hours the snapshot covers, in UTC."
                    ),
                ),
                (
                    "valid_to",
                    models.DateTimeField(
                        help_text="The end of the hours the snapshot covers, in UTC: valid_from plus FRONT_STEP_HOURS."
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("WARM", "Warm"),
                            ("COLD", "Cold"),
                            ("OCCLUDED", "Occluded"),
                        ],
                        help_text="Warm when the 850 hPa air warms, cold when it cools.",
                        max_length=8,
                    ),
                ),
                (
                    "countries",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="ISO-3166-1 alpha-2 codes of the countries its points lie in, sorted; a point outside every country adds none.",
                    ),
                ),
                (
                    "points",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="The grid points along its leading edge: sorted [lat, lon] pairs.",
                    ),
                ),
                (
                    "mean_direction_deg",
                    models.FloatField(
                        blank=True,
                        help_text="The direction it moves towards, in degrees: the speed-weighted mean 700 hPa wind over its points, plus 180°. Null when the winds are missing or cancel.",
                        null=True,
                    ),
                ),
                (
                    "mean_change_c",
                    models.FloatField(
                        help_text="The mean smoothed 850 hPa temperature change over its points across the snapshot, in °C."
                    ),
                ),
                (
                    "anchor_latitude",
                    models.FloatField(
                        help_text="The latitude of its smallest [lat, lon] point: part of its key."
                    ),
                ),
                (
                    "anchor_longitude",
                    models.FloatField(
                        help_text="The longitude of its smallest [lat, lon] point: part of its key."
                    ),
                ),
            ],
            options={
                "ordering": ["-valid_to"],
                "abstract": False,
                "constraints": [
                    models.UniqueConstraint(
                        fields=(
                            "forecast_on",
                            "valid_to",
                            "kind",
                            "anchor_latitude",
                            "anchor_longitude",
                        ),
                        name="front_snapshot_key",
                    )
                ],
            },
        ),
    ]
