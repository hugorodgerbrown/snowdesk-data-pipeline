# SNOW-1510: Resort.curated. A resort is listed before it is curated: an
# uncurated resort is on the map, search and its page, but its pin buys no
# weather fetch and borrows the nearest fetched forecast. Every existing
# resort was curated, so the column defaults to True and no row changes.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("regions", "0028_resort_canton_blank"),
    ]

    operations = [
        migrations.AddField(
            model_name="resort",
            name="curated",
            field=models.BooleanField(
                default=True,
                help_text="Whether staff have curated this resort (SNOW-1510). A curated resort's pin and points fetch their own weather; an uncurated one is listed — on the map, search and its page — and borrows the nearest fetched forecast. Every resort before SNOW-1510 is curated.",
            ),
        ),
    ]
