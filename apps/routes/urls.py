"""
apps/routes/urls.py — URL routing for the routes application.

Mounted under ``/routes/`` by ``config/urls.py`` (registered before
``apps.public.urls`` so its generic ``<str:region_id>/`` catch-all does not
swallow this prefix).

URL structure:
  routes/partials/create/            POST — upload and ingest a .gpx
  routes/partials/<uuid>/rename/     POST — rename a route
  routes/partials/<uuid>/delete/     POST — delete a route
  routes/partials/list/              GET  — owner's routes list (SNOW-686)
  routes/partials/share/<token>/claim/
                                     POST — claim a copy (SNOW-764)
  routes/partials/upload/claim/      POST — save the route carried over
                                            from the GPX Explorer
                                            (SNOW-1542)
  routes/routes.geojson              GET  — owner's routes as GeoJSON (SNOW-687)
  routes/<uuid>/terrain.json         GET  — owner's terrain rows (SNOW-1146)
  routes/<uuid>/edit/                POST — remove the start or the end
                                            (SNOW-1536)
  routes/<uuid>/restore/             POST — restore the original (SNOW-1536)
  routes/<uuid>/legs.json            GET  — the legs Edit recording lists
                                            (SNOW-1741)
  routes/<uuid>/save-line/           POST — save part of a recording as a
                                            line (SNOW-1743)
  routes/s/<token>/                  GET  — follow a share link (SNOW-764)
  routes/s/<token>/3d/               GET  — follow a share link into the
                                            3-D map
  routes/s/<token>/terrain.json      GET  — a pending share's terrain rows
                                            (SNOW-1230)
  routes/s/<token>/dismiss/          POST — drop a pending share from the
                                            session (SNOW-1230)
  routes/example/                    GET  — open the example route (SNOW-1230)
  routes/drawn/                      POST — store a route drawn on the map
                                            (SNOW-1255, route_drawing flag)
  routes/drawn/preview/              POST — describe a draft route, unsaved
                                            (SNOW-1257, route_drawing flag)
  routes/<uuid>/route.gpx            GET  — download an owned route as GPX
                                            (SNOW-1260, route_drawing flag)
  routes/ski-tours/<uuid>/feature.json
                                     GET  — an SAC tour as the route panel
                                            draws it (SNOW-1278)
  routes/ski-tours/<uuid>/your-time.json
                                     GET  — the reader's own time for an
                                            SAC tour, never cached (SNOW-1651)
  routes/ski-tours/<uuid>/terrain.json
                                     GET  — an SAC tour's terrain rows
                                            (SNOW-1278)
  routes/ski-tours/<uuid>/save/      POST — copy an SAC tour onto the
                                            account (SNOW-1278)
  routes/partials/ski-tours/         GET  — the list of tours under a tap
                                            or to a summit (SNOW-1278)

``routes.geojson`` sits OUTSIDE the ``partials/`` prefix on purpose: that
prefix marks the HTMX fragment endpoints (``@require_htmx``), and this one
is a plain-JSON layer consumed by a ``fetch()`` from static/js/map.js.
Mirrors ``favourites/favourites.geojson``.

``<uuid>/terrain.json`` is outside it for the same reason as
``routes.geojson``: plain JSON for a ``fetch()`` from
static/js/route_rail.js (SNOW-1146).

The SNOW-764 endpoint outside that prefix is outside it for the same rule.
(SNOW-1733 retired its twin, ``<uuid>/share/``: Share line is
``lines:route_share``.) ``s/<token>/`` is a NAVIGATION: it is the URL a
person is sent in a message and opens in a browser, so it is short
(``/routes/s/…``, the shape ``/s/…`` already set for bulletin shares) and
it is emphatically not a fragment. Only the claim is, and it sits under
``partials/`` with the rest.
"""

from django.urls import path

from . import views

app_name = "routes"

urlpatterns = [
    path(
        "partials/create/",
        views.route_create,
        name="create",
    ),
    path(
        "partials/<uuid:uuid>/rename/",
        views.route_rename,
        name="rename",
    ),
    path(
        "partials/<uuid:uuid>/delete/",
        views.route_delete,
        name="delete",
    ),
    path(
        "partials/list/",
        views.route_list,
        name="list",
    ),
    path(
        "partials/share/<str:token>/claim/",
        views.route_share_claim,
        name="share_claim",
    ),
    path(
        "partials/upload/claim/",
        views.route_upload_claim,
        name="upload_claim",
    ),
    # SNOW-1255: drawing a route. JSON endpoints called by fetch, so not
    # under partials/ — see apps.routes.views.route_create_drawn.
    path(
        "drawn/",
        views.route_create_drawn,
        name="create_drawn",
    ),
    # SNOW-1761: a guest's route, moved into the account that signs in.
    path(
        "device/import/",
        views.route_device_import,
        name="device_import",
    ),
    # SNOW-1762: a GPX file read for a guest, who keeps the answer.
    path(
        "device/file/",
        views.route_device_file,
        name="device_file",
    ),
    path(
        "drawn/preview/",
        views.route_draw_preview,
        name="draw_preview",
    ),
    # SNOW-1278: SAC's tours. The feature and the save are JSON for a
    # fetch; the list is a fragment.
    path(
        "ski-tours/<uuid:uuid>/feature.json",
        views.ski_tour_feature,
        name="ski_tour_feature",
    ),
    # SNOW-1651: the reader's own time, apart from the shared feature.
    path(
        "ski-tours/<uuid:uuid>/your-time.json",
        views.ski_tour_your_time,
        name="ski_tour_your_time",
    ),
    path(
        "ski-tours/<uuid:uuid>/terrain.json",
        views.ski_tour_terrain,
        name="ski_tour_terrain",
    ),
    path(
        "ski-tours/<uuid:uuid>/save/",
        views.ski_tour_save,
        name="ski_tour_save",
    ),
    path(
        "<uuid:uuid>/route.gpx",
        views.route_gpx,
        name="gpx",
    ),
    path(
        "routes.geojson",
        views.routes_geojson,
        name="geojson",
    ),
    path(
        "<uuid:uuid>/terrain.json",
        views.route_terrain,
        name="terrain",
    ),
    # SNOW-1536: plain JSON for the route panel's fetch.
    path(
        "<uuid:uuid>/edit/",
        views.route_edit,
        name="edit",
    ),
    path(
        "<uuid:uuid>/restore/",
        views.route_restore,
        name="restore",
    ),
    # SNOW-1741: the legs Edit recording lists, plain JSON for its fetch.
    path(
        "<uuid:uuid>/legs.json",
        views.route_legs,
        name="legs",
    ),
    # SNOW-1743: Edit recording's Save as line, plain JSON for its fetch.
    path(
        "<uuid:uuid>/save-line/",
        views.route_save_line,
        name="save_line",
    ),
    path(
        "s/<str:token>/",
        views.route_share_redirect,
        name="share_redirect",
    ),
    path(
        "s/<str:token>/3d/",
        views.route_share_redirect_3d,
        name="share_redirect_3d",
    ),
    path(
        "s/<str:token>/terrain.json",
        views.route_share_terrain,
        name="share_terrain",
    ),
    path(
        "s/<str:token>/dismiss/",
        views.route_share_dismiss,
        name="share_dismiss",
    ),
    path(
        "example/",
        views.route_example,
        name="example",
    ),
]
