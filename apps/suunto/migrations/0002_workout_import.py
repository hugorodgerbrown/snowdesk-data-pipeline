"""SNOW-1652: Suunto workouts arrive as trips.

Adds the workout import's three fields to ``SuuntoConnection``, the
``SuuntoImportedWorkout`` ledger, and a unique constraint on a non-blank
``username``, so a webhook naming a Suunto account finds one reader.

Before the constraint, ``dedupe_usernames`` deletes all but the most
recently updated connection for any username two readers share (the
latest connect wins, as ``apps.suunto.services.connect`` makes it from now
on). ``updated_at``, not ``created_at``, because a reconnect updates the
row in place. The other readers see "Not connected" and may connect again.
"""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def dedupe_usernames(apps, schema_editor):  # noqa: ARG001 — migration signature
    """Keep only the latest-updated connection for each non-blank username."""
    connection_model = apps.get_model("suunto", "SuuntoConnection")
    seen: set[str] = set()
    stale: list[int] = []
    rows = (
        connection_model.objects.exclude(username="")
        .order_by("-updated_at", "-pk")
        .values_list("pk", "username")
    )
    for pk, username in rows:
        if username in seen:
            stale.append(pk)
        else:
            seen.add(username)
    if stale:
        connection_model.objects.filter(pk__in=stale).delete()


class Migration(migrations.Migration):
    """Add the workout import's fields, ledger and username constraint."""

    dependencies = [
        ("suunto", "0001_initial"),
        ("trips", "0015_trip_pace"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SuuntoImportedWorkout",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "workout_key",
                    models.CharField(
                        help_text="Suunto's key for the workout.", max_length=100
                    ),
                ),
            ],
            options={
                "verbose_name": "Suunto imported workout",
                "ordering": ["-created_at"],
                "abstract": False,
            },
        ),
        migrations.AddField(
            model_name="suuntoconnection",
            name="import_enabled",
            field=models.BooleanField(
                default=False,
                help_text="Bring in my tours: workouts recorded on the watch become trips.",
            ),
        ),
        migrations.AddField(
            model_name="suuntoconnection",
            name="import_since",
            field=models.DateTimeField(
                blank=True,
                help_text="Workouts that started before this are never brought in.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="suuntoconnection",
            name="last_imported_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When a workout last arrived as a trip.",
                null=True,
            ),
        ),
        migrations.RunPython(dedupe_usernames, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="suuntoconnection",
            constraint=models.UniqueConstraint(
                condition=models.Q(("username", ""), _negated=True),
                fields=("username",),
                name="suunto_connection_unique_username",
            ),
        ),
        migrations.AddField(
            model_name="suuntoimportedworkout",
            name="trip",
            field=models.ForeignKey(
                blank=True,
                help_text="The trip the workout became; empty once that trip is deleted.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="suunto_imports",
                to="trips.trip",
            ),
        ),
        migrations.AddField(
            model_name="suuntoimportedworkout",
            name="user",
            field=models.ForeignKey(
                help_text="The reader whose watch recorded the workout.",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="suunto_imported_workouts",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddConstraint(
            model_name="suuntoimportedworkout",
            constraint=models.UniqueConstraint(
                fields=("user", "workout_key"),
                name="suunto_imported_workout_unique_key",
            ),
        ),
    ]
