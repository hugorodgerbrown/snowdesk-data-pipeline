# SNOW-1509: Resort.canton may be blank. It stays the Swiss canton and is
# required only for a resort in Switzerland (validate_canton enforces it on
# every write path); a resort in Austria, Italy or France carries none.
# Only blank and help_text change, so no SQL runs: a state-only change.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("regions", "0027_resort_slug_not_null"),
    ]

    operations = [
        migrations.AlterField(
            model_name="resort",
            name="canton",
            field=models.CharField(
                blank=True,
                help_text="Swiss canton abbreviation, e.g. 'VS', 'GR'. Required for a resort in Switzerland and blank everywhere else (SNOW-1509): outside Switzerland the area is the EAWS major region's name, read from the region, not stored here.",
                max_length=5,
            ),
        ),
    ]
