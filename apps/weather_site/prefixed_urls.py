"""
apps/weather_site/prefixed_urls.py — the weather page under /weather/ (SNOW-1705).

Staging has no weather host, so ``WEATHER_SITE_AT_PATH`` (on there) serves
the page at ``/weather/`` on the staging host instead (``/storms/`` before
SNOW-1705, which now redirects). The routes are included, not re-rooted, so
``{% url %}`` reverses to ``/weather/…``. The middleware sends only the
page's own paths here; the main site keeps ``/weather/<id>/``.
``robots.txt`` is not mounted: the staging root keeps the main site's.
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.weather_site import urls as weather_urls
from apps.weather_site.middleware import WEATHER_SITE_PATH

urlpatterns: list[URLPattern | URLResolver] = [
    path(f"{WEATHER_SITE_PATH}/", include(weather_urls.page_patterns)),
]

handler400 = weather_urls.handler400
handler403 = weather_urls.handler403
handler404 = weather_urls.handler404
handler500 = weather_urls.handler500
