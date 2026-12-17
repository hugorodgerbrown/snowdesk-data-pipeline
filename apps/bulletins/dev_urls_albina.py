"""
apps/bulletins/dev_urls_albina.py — Development-only URL routes for the ALBINA mirror.

Mounted under ``/dev/albina-mirror/`` from ``config/urls.py`` only when
``settings.DEBUG`` is true. Production never imports this module.

The mirror replicates the avalanche.report EAWS feed URL shape::

    /<date>/<date>-<region>.json

so that ``fetch_bulletins --source albina --local-mirror`` can replay the
on-disk archive (``apps/bulletins/local_mirrors/albina_archive.ndjson``)
end-to-end through the production fetcher without any code change.

A separate URL module (rather than appending to ``apps.bulletins.dev_urls``) avoids
the ``urls.W005`` duplicate-namespace warning that arises when the same app_name
is declared twice.
"""

from django.urls import re_path

from apps.bulletins.dev_views import albina_mirror

app_name = "dev_albina"

# Matches /<date>/<date>-<region>.json where:
#   - <date> is YYYY-MM-DD
#   - <region> is an EAWS region code like AT-05, IT-25, IT-32-BZ
#
# Named group ``region`` captures everything between the filename's date
# and ``.json``.
_DATE_REGION_PATTERN = (
    r"(?P<date_str>\d{4}-\d{2}-\d{2})/"
    r"\d{4}-\d{2}-\d{2}-(?P<region>[A-Z]{2}-[\w-]+)\.json"
)

urlpatterns = [
    re_path(
        _DATE_REGION_PATTERN,
        albina_mirror,
        name="albina_mirror",
    ),
]
