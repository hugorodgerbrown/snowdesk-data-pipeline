"""
apps/trips/urls.py — URL routing for the trips application.

Mounted under ``/trips/`` by ``config/urls.py``, registered BEFORE
``apps.public.urls`` so that app's generic ``<str:region_id>/`` catch-all
does not resolve "trips" as a region — the same ordering constraint
``favourites/``, ``routes/`` and ``downloads/`` carry.

URL structure:
  trips/                             GET  — the reader's own trips (SNOW-823)
  trips/new/                         GET  — the authoring form
  trips/partials/create/             POST — write a trip (SNOW-820)
  trips/partials/<uuid>/edit/        POST — update the plan
  trips/partials/<uuid>/delete/      POST — delete the trip
  trips/partials/<uuid>/rename/      POST — rename it in place (SNOW-1479)
  trips/partials/list/               GET  — the Saved tab's Trips rows
                                           (SNOW-1479)
  trips/partials/s/<token>/join/     POST — join the trip (SNOW-822)
  trips/partials/<uuid>/leave/       POST — leave it
  trips/partials/<uuid>/save-route/  POST — copy the route (SNOW-824)
  trips/partials/<uuid>/save-recorded-route/
                                     POST — Save to my routes (SNOW-1568)
  trips/partials/<uuid>/attach-recording/
                                     POST — Add to a same-day trip
  trips/partials/s/<token>/save-route/
                                     POST — the same, for a link-holder
  trips/what3words/                  GET  — the address under the Plan
                                           page's pin (SNOW-1214)
  trips/<uuid>/                      GET  — the trip's own page
  trips/lines.geojson                GET  — every trip's line at rest, for
                                           the map (SNOW-1731)
  trips/<uuid>/route.geojson         GET  — the route, for the map (SNOW-828)
  trips/<uuid>/share/                POST — mint/rotate the link (SNOW-821)
  trips/<uuid>/share/revoke/         POST — null the token (SNOW-1596)
  trips/<uuid>/track-share/          POST — share the track on the GPX
                                           Explorer (SNOW-1572)
  trips/<uuid>/track-share/revoke/   POST — stop sharing the track
                                           (SNOW-1596)
  trips/example/                     GET  — 302 to the example trip's
                                           share page (SNOW-1604)
  trips/s/<token>/                   GET  — the public page behind the link
  trips/s/<token>/route.geojson      GET  — the same route, for a link-holder
  trips/<uuid>/terrain.json          GET  — a tour's terrain rows (SNOW-1562)
  trips/<uuid>/tour.gpx              GET  — a tour as a .gpx
  trips/<uuid>/edit-route/           POST — cut a tour's start or end
  trips/<uuid>/restore-route/        POST — put the tour back

The four SNOW-1562 endpoints are a tour's route panel's, the twins of
``routes:terrain``, ``routes:gpx``, ``routes:edit`` and ``routes:restore``:
JSON or a download to a plain ``fetch()``, so outside ``partials/`` as
those are.

The two SNOW-1563 fragments are the Trip notes sheet's: ``notes/`` renders
and submits it, and ``upload/`` is its Upload GPX.

The two SNOW-1568 fragments act on a recorded trip:
``save-recorded-route/`` is Save to my routes, and ``attach-recording/`` is
Add to, which adds an upload's recording to a same-day trip.

The ``partials/`` prefix marks the HTMX fragment endpoints
(``@require_htmx``); the pages sit outside it because they are navigations
and not fragments.

JOIN IS ADDRESSED BY TOKEN AND LEAVE BY UUID, deliberately. Holding a live
link is what lets somebody join, and the token is the only identifier a
non-participant has been given — the uuid keys the participant-scoped
endpoints, so a link-holder must never see one. Leaving is a participant's
act and a participant has the uuid.

The SNOW-821 endpoints are outside it too, each for its own reason.
The ``share/`` writes (and SNOW-1572's ``track-share/`` pair) answer JSON
to a plain ``fetch()`` — their bodies
go to the native share sheet, not into the page. ``s/<token>/`` is the URL
a person is SENT in a message and opens in a browser, so it is short
(``/trips/s/…``, the shape ``/s/…`` already set for bulletin and route
shares) and it is emphatically not a fragment.
"""

from django.urls import path

from . import views

app_name = "trips"

urlpatterns = [
    path(
        "",
        views.trip_list,
        name="list",
    ),
    path(
        "new/",
        views.trip_new,
        name="new",
    ),
    # SNOW-1604: the sample trip's fixed address, before every <uuid>
    # pattern (none of which "example" could match, but the order says so).
    path(
        "example/",
        views.trip_example,
        name="example",
    ),
    # SNOW-1731: every line the reader's trips have, for the map at rest.
    path(
        "lines.geojson",
        views.trip_lines_geojson,
        name="lines_geojson",
    ),
    path(
        "partials/create/",
        views.trip_create,
        name="create",
    ),
    path(
        "partials/<uuid:uuid>/edit/",
        views.trip_edit,
        name="edit",
    ),
    path(
        "partials/<uuid:uuid>/delete/",
        views.trip_delete,
        name="delete",
    ),
    # SNOW-1479: the installed phone app's Saved → Trips list and its rows'
    # in-place rename.
    path(
        "partials/list/",
        views.trip_panel_list,
        name="panel_list",
    ),
    path(
        "partials/<uuid:uuid>/rename/",
        views.trip_rename,
        name="rename",
    ),
    path(
        "partials/s/<str:token>/join/",
        views.trip_join,
        name="join",
    ),
    path(
        "partials/<uuid:uuid>/leave/",
        views.trip_leave,
        name="leave",
    ),
    path(
        "partials/<uuid:uuid>/notes/",
        views.trip_notes,
        name="notes",
    ),
    path(
        "partials/<uuid:uuid>/upload/",
        views.trip_upload,
        name="upload",
    ),
    path(
        "partials/<uuid:uuid>/save-route/",
        views.trip_route_save,
        name="save_route",
    ),
    # SNOW-1568: Save to my routes on a recorded trip, and Add to.
    path(
        "partials/<uuid:uuid>/save-recorded-route/",
        views.trip_save_recorded_route,
        name="save_recorded_route",
    ),
    path(
        "partials/<uuid:uuid>/attach-recording/",
        views.trip_attach_recording,
        name="attach_recording",
    ),
    path(
        "partials/s/<str:token>/save-route/",
        views.trip_route_save_shared,
        name="save_route_shared",
    ),
    path(
        "<uuid:uuid>/share/",
        views.trip_share_create,
        name="share_create",
    ),
    path(
        "<uuid:uuid>/share/revoke/",
        views.trip_share_revoke,
        name="share_revoke",
    ),
    path(
        "<uuid:uuid>/track-share/",
        views.trip_track_share_create,
        name="track_share_create",
    ),
    path(
        "<uuid:uuid>/track-share/revoke/",
        views.trip_track_share_revoke,
        name="track_share_revoke",
    ),
    path(
        "s/<str:token>/",
        views.trip_share_page,
        name="share_page",
    ),
    path(
        "s/<str:token>/route.geojson",
        views.trip_share_route_geojson,
        name="share_route_geojson",
    ),
    path(
        "<uuid:uuid>/route.geojson",
        views.trip_route_geojson,
        name="route_geojson",
    ),
    path(
        "<uuid:uuid>/terrain.json",
        views.trip_terrain,
        name="terrain",
    ),
    path(
        "<uuid:uuid>/tour.gpx",
        views.trip_gpx,
        name="gpx",
    ),
    path(
        "<uuid:uuid>/edit-route/",
        views.trip_edit_route,
        name="edit_route",
    ),
    path(
        "<uuid:uuid>/restore-route/",
        views.trip_restore_route,
        name="restore_route",
    ),
    path(
        "what3words/",
        views.meeting_point_address,
        name="what3words",
    ),
    path(
        "<uuid:uuid>/",
        views.trip_detail,
        name="detail",
    ),
]
