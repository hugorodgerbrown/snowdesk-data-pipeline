"""
apps/weather_site/urls.py — the weather page's whole URL conf (SNOW-1655).

Not included from ``config/urls.py``: it is the ROOT URL conf of a request
to ``WEATHER_HOST``, swapped in by ``apps.weather_site.middleware``. So the
main site's URL names do not exist here, and the page's templates resolve
none of them. django-csp-plus's report endpoint is repeated because its
header middleware reverses it on every response.

``hours.json`` is the timeline's hour-by-hour snow (SNOW-1693), in
``page_patterns`` so it is reversed for the host and for ``/weather/`` alike;
``wind.json`` beside it is the Wind switch's 700 hPa wind (SNOW-1695), and
``air.json`` the air-change wash's 850 hPa change (SNOW-1708), and
``point.json`` one tapped dot's weather for the point sheet (SNOW-1709).

``page_patterns`` are also mounted under ``/weather/`` (production and staging)
(``apps.weather_site.prefixed_urls``); ``robots.txt`` is only at the root of
the weather host.
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.weather_site import views

page_patterns: list[URLPattern | URLResolver] = [
    path("", views.weather_page, name="weather_page"),
    path("hours.json", views.weather_hours, name="weather_hours"),
    path("wind.json", views.weather_wind, name="weather_wind"),
    path("air.json", views.weather_air, name="weather_air"),
    path("point.json", views.weather_point, name="weather_point"),
    path("csp/", include("csp.urls")),
]

host_root_patterns: list[URLPattern | URLResolver] = [
    path("robots.txt", views.robots, name="robots"),
]

urlpatterns: list[URLPattern | URLResolver] = [*page_patterns, *host_root_patterns]

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
