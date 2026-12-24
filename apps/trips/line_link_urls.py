"""
apps/trips/line_link_urls.py — URL routing for a line's link (SNOW-1733).

Mounted at ``/l/`` by ``config/urls.py``, before ``apps.public.urls`` so
its catch-all does not take the prefix. Trips and routes share it, as they
share one token namespace (``apps.trips.services.line_links``).

URL structure:
  l/<token>/                    GET  — the link: a redirect to the map
  l/<token>/line.geojson        GET  — the line, allow-listed, for the map
  l/<token>/terrain.json        GET  — its terrain rows
  l/partials/<token>/save/      POST — Save a copy (HTMX, require_htmx)
  l/trip/<uuid>/share/          POST — Share line, anyone on the trip
  l/trip/<uuid>/stop/           POST — Stop sharing, anyone on the trip
  l/route/<uuid>/share/         POST — Share line, the route's owner
  l/route/<uuid>/stop/          POST — Stop sharing, the route's owner

The share and stop posts answer JSON to a ``fetch()`` (their body goes to
the share sheet), so they sit outside ``partials/``, as every share mint
does. The fixed prefixes come first; a token is 22 characters
(``secrets.token_urlsafe(16)``), never one of them.
"""

from django.urls import path

from apps.trips import line_link_views as views

app_name = "lines"

urlpatterns = [
    path("partials/<str:token>/save/", views.line_save, name="save"),
    path("trip/<uuid:uuid>/share/", views.trip_line_share, name="trip_share"),
    path("trip/<uuid:uuid>/stop/", views.trip_line_stop, name="trip_stop"),
    path("route/<uuid:uuid>/share/", views.route_line_share, name="route_share"),
    path("route/<uuid:uuid>/stop/", views.route_line_stop, name="route_stop"),
    path("<str:token>/", views.line_link, name="link"),
    path("<str:token>/line.geojson", views.line_geojson, name="geojson"),
    path("<str:token>/terrain.json", views.line_terrain, name="terrain"),
]
