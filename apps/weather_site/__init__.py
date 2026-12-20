"""
apps/weather_site — the weather page at /weather/ (SNOW-1655, SNOW-1707).

One page: the latest weather grid run as a map of forecast snow, and each
climate band's week told in words, day by day, by fixed sentence rules
(SNOW-1690). Staff always see it; anyone else only while the
``weather_page`` waffle flag is on for them, and the not-found page
otherwise (SNOW-1707). It owns no table: it reads ``GridPoint``,
``ForecastRecord`` and ``StormCandidate`` from ``apps.weather`` and the
region outlines from ``apps.regions``.

It answers at ``/weather/`` when ``WEATHER_SITE_AT_PATH`` is on (production
and staging), where its first host, ``WEATHER_HOST``, redirects; with the
path form off, on that host. Routed by
``apps.weather_site.middleware.WeatherHostMiddleware``
(docs/decisions/the-weather-site-is-a-host-routed-app.md).
"""
