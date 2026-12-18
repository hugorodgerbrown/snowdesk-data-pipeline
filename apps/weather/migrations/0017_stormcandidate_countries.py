"""
apps/weather/migrations/0017_stormcandidate_countries.py — storms on the whole grid (SNOW-1694).

A storm is now found on the whole grid as connected areas, not country by
country, so a candidate lists every country it covers (``countries``) in
place of one ``country``, and a run's candidates are keyed by
(``forecast_on``, ``first_day``). The cold-front pattern goes: fronts come
from SNOW-1676.

The existing candidates are staff-only shadow data, keyed by country, and
two of them can share both dates; they are deleted first, so the new
constraint never meets a collision. ``detect_storms --commit --last-runs 7``
rebuilds the last week after deploy. The reverse keeps nothing: it
restores the columns, not the rows.

A candidate points at the one it continues (``continues``, SET_NULL), so
the delete first nulls those links, which queues deferred foreign-key
checks on the same table. Postgres refuses to ALTER a table with pending trigger
events, so ``delete_candidates`` fires them before the DDL that follows
(the same fix as ``accounts/0009`` and ``core/0006``).
"""

from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def delete_candidates(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Delete every storm candidate, then fire the deferred FK checks it queued.

    Django creates Postgres foreign keys DEFERRABLE INITIALLY DEFERRED, so the
    SET_NULL updates and the deletes queue trigger events that wait for COMMIT. The
    RemoveConstraint that follows runs in the same transaction, and Postgres
    refuses to ALTER a table with pending trigger events. SQLite has no
    deferred triggers and rejects the statement, so it runs on Postgres only.
    """
    apps.get_model("weather", "StormCandidate").objects.all().delete()
    if schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    """Delete the candidates, then swap country for countries and the key."""

    dependencies = [
        ("weather", "0016_gridhourly"),
    ]

    operations = [
        migrations.RunPython(delete_candidates, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="stormcandidate",
            name="storm_candidate_run_window",
        ),
        migrations.RemoveField(
            model_name="stormcandidate",
            name="country",
        ),
        migrations.AddField(
            model_name="stormcandidate",
            name="countries",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="ISO-3166-1 alpha-2 codes of the countries the storm's areas cover, sorted; a point outside every country adds none.",
            ),
        ),
        migrations.AlterField(
            model_name="stormcandidate",
            name="freezing_level_drop_m",
            field=models.FloatField(
                blank=True,
                help_text="The day before's median freezing level less the window's lowest daily median, in metres. Null when the day before has none. Stored, not used to label the storm (fronts: SNOW-1676).",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="stormcandidate",
            name="grid_share",
            field=models.FloatField(
                help_text="The largest connected area forecast significant snow on any day of the window, as a share (0–1) of all grid points."
            ),
        ),
        migrations.AlterField(
            model_name="stormcandidate",
            name="pattern",
            field=models.CharField(
                choices=[
                    ("NORDSTAU", "Nordstau"),
                    ("SUEDSTAU", "Südstau"),
                    ("WESTLAGE", "Westlage"),
                    ("OTHER", "Other"),
                ],
                help_text="Named from the steering wind's direction.",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="stormcandidate",
            name="points_total",
            field=models.PositiveIntegerField(
                help_text="All the grid's points, the share's base."
            ),
        ),
        migrations.AlterField(
            model_name="stormcandidate",
            name="resorts_total",
            field=models.PositiveIntegerField(
                help_text="Resorts in every country the grid covers with a forecast point."
            ),
        ),
        migrations.AddConstraint(
            model_name="stormcandidate",
            constraint=models.UniqueConstraint(
                fields=("forecast_on", "first_day"),
                name="storm_candidate_run_first_day",
            ),
        ),
    ]
