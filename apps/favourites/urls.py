"""
apps/favourites/urls.py — URL routing for the favourites application.

Mounted under ``/favourites/`` by ``config/urls.py`` (registered before
``apps.public.urls`` so its generic ``<str:region_id>/`` catch-all does not
swallow this prefix).

URL structure:
  favourites/partials/create/               POST — save a new favourite
  favourites/partials/resort/create/        POST — save a resort favourite (SNOW-499)
  favourites/partials/place/save/           POST — save a listed place (SNOW-1608)
  favourites/partials/resort/<slug>/toggle/  POST — toggle a resort favourite,
                                             online-only (SNOW-504)
  favourites/partials/region/<region_id>/toggle/
                                             POST — toggle a region pin,
                                             online-only (SNOW-802)
  favourites/partials/region/<region_id>/alerts/
                                             GET/POST — read or switch the
                                             region's alerts (SNOW-1498)
  favourites/partials/<uuid>/rename/         POST — rename a favourite
  favourites/partials/<uuid>/delete/         POST — delete a favourite
  favourites/partials/<uuid>/card/           GET  — detail card (SNOW-415)
  favourites/partials/places/                GET  — the app's Places list (SNOW-1479)
  favourites/favourites.geojson              GET  — the user's own pins
  favourites/<uuid>/                         GET  — 301 to the pin's weather
                                             page (SNOW-800; was the SNOW-507
                                             detail page)
"""

from django.urls import path

from . import views

app_name = "favourites"

urlpatterns = [
    path(
        "partials/create/",
        views.favourite_create,
        name="create",
    ),
    path(
        "partials/resort/create/",
        views.favourite_create_from_resort,
        name="resort_create",
    ),
    # SNOW-1608: the place sheet's star on a listed place.
    path(
        "partials/place/save/",
        views.favourite_save_place,
        name="save_place",
    ),
    path(
        "partials/resort/<slug:slug>/toggle/",
        views.favourite_resort_toggle,
        name="resort_toggle",
    ),
    # SNOW-802: the region pin — the control the region + date panel and
    # the region popup carry beside the bulletin link.
    path(
        "partials/region/<region_id:region_id>/toggle/",
        views.favourite_region_toggle,
        name="region_toggle",
    ),
    # SNOW-1498: a region bulletin's "Alerts for this region" switch.
    path(
        "partials/region/<region_id:region_id>/alerts/",
        views.favourite_region_alerts,
        name="region_alerts",
    ),
    path(
        "partials/<uuid:uuid>/rename/",
        views.favourite_rename,
        name="rename",
    ),
    path(
        "partials/<uuid:uuid>/delete/",
        views.favourite_delete,
        name="delete",
    ),
    path(
        "partials/<uuid:uuid>/card/",
        views.favourite_card,
        name="card",
    ),
    # SNOW-1481 retired ``partials/list/`` (``favourites:list``), the pins
    # list the star roundel opened: the sheet lists Places (``places``
    # below) on every screen now.
    #
    # SNOW-814: the pinned regions, listed in the region + date panel rather
    # than in the pins sheet.
    path(
        "partials/regions/",
        views.region_pin_list,
        name="region_list",
    ),
    # SNOW-1479: Saved → Places — the saved regions and resorts with the
    # pins in each, and the pins in no region last; no danger or weather
    # since SNOW-1508.
    path(
        "partials/places/",
        views.places,
        name="places",
    ),
    # SNOW-1760: a guest's saves are on their device, which posts them to be
    # drawn; at sign-in it moves them into the account one by one.
    path("partials/device/places/", views.device_places, name="device_places"),
    path("partials/device/import/", views.device_import, name="device_import"),
    path("device.geojson", views.device_feed, name="device_feed"),
    path(
        "favourites.geojson",
        views.favourites_geojson,
        name="geojson",
    ),
    # SNOW-800: the detail page is gone — a favourite is a map pin, not a
    # document — but the URL was bookmarkable, so it 301s to the pin's
    # weather page. The old ``favourites:detail`` name is deliberately NOT
    # kept: a template that still reversed it would link to a redirect,
    # and a NoReverseMatch is the louder failure.
    path(
        "<uuid:uuid>/",
        views.favourite_detail_redirect,
        name="detail_redirect",
    ),
]
