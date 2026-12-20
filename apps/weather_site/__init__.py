"""
apps/weather_site — the staff weather page at weather.snowdesk.info (SNOW-1655).

One page: the latest weather grid run as a map of forecast snow, and each
climate band's week told in words, day by day, by fixed sentence rules
(SNOW-1690). Staff
only; anyone else gets the not-found page. It owns no table: it reads
``GridPoint``, ``ForecastRecord`` and ``StormCandidate`` from
``apps.weather`` and the region outlines from ``apps.regions``.

It answers only on its own host, ``WEATHER_HOST``, or at ``/weather/`` when
``WEATHER_SITE_AT_PATH`` is on (staging), routed by
``apps.weather_site.middleware.WeatherHostMiddleware``
(docs/decisions/the-weather-site-is-a-host-routed-app.md).
"""
