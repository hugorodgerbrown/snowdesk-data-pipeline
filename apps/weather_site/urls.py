"""
apps/weather_site/urls.py — the storm page's whole URL conf (SNOW-1655).

Not included from ``config/urls.py``: it is the ROOT URL conf of a request
to ``WEATHER_HOST``, swapped in by ``apps.weather_site.middleware``. So the
main site's URL names do not exist here, and the page's templates resolve
none of them. django-csp-plus's report endpoint is repeated because its
header middleware reverses it on every response.

``page_patterns`` are also mounted under ``/storms/`` on staging
(``apps.weather_site.prefixed_urls``); ``robots.txt`` is only at the root of
the weather host.
"""

from django.urls import URLPattern, URLResolver, include, path

from apps.weather_site import views

page_patterns: list[URLPattern | URLResolver] = [
    path("", views.storm_page, name="storm_page"),
    path("partials/map/", views.storm_map, name="storm_map"),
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
