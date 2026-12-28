"""
apps/public/api_urls.py — URL routing for the public JSON API.

Mounted at ``/api/`` from ``config/urls.py``. Kept separate from
``apps/public/urls.py`` so the page-serving routes and the JSON endpoints
don't share a namespace — ``{% url "api:ratings" %}`` vs
``{% url "public:bulletin_date" %}``.
"""

from django.urls import include, path

from apps.map import api as map_api, editor, problem_terrain

from . import api, widget_api

app_name = "api"

urlpatterns = [
    # PWA shell contract — server-authoritative version + kill-switch state
    # consumed by the client on cold start / every 15 min while active
    # (spec §5.2 / §5.10 / SNOW-369 / SNOW-372).
    path("version", api.version, name="version"),
    path("sw-config", api.sw_config, name="sw_config"),
    # Share-create endpoint (SNOW-217). POST only; returns a tokenised short URL.
    path("bulletins/share/", api.share_create, name="share_create"),
    # Per-bulletin JSON endpoints (SNOW-394). Two representations of the
    # same stored bulletin — the render model (canonical presentation
    # shape) and the raw CAAML in its GeoJSON Feature envelope. Both are
    # advertised on the bulletin HTML page via ``<link rel="alternate"
    # type="application/json">`` so LLM crawlers and generic fetchers
    # can pivot from HTML to structured data in one hop. The
    # ``.caaml.json`` suffix distinguishes the raw endpoint from the
    # render-model endpoint at the URL level (rather than via
    # ``Accept``) so both are independently discoverable and cacheable.
    path(
        "bulletins/<str:bulletin_id>/",
        api.bulletin_render_model,
        name="bulletin_render_model",
    ),
    path(
        "bulletins/<str:bulletin_id>.caaml.json",
        api.bulletin_caaml,
        name="bulletin_caaml",
    ),
    # SNOW-239: unified ratings endpoint. Replaces today-summaries + season-ratings.
    # Accepts optional ?d=YYYY-MM-DD and ?country=ch|fr|at|it filters.
    path("ratings/", map_api.ratings, name="ratings"),
    # The Android home screen widget's snapshot of one resort today: the
    # region's level and summary, and the Base / Mid / Top weather.
    path(
        "widget/resorts/<slug:slug>/",
        widget_api.widget_resort,
        name="widget_resort",
    ),
    # SNOW-1529: SLF's sub-levels (3-, 3=, 3+) for the danger map, the same
    # filters as ratings/. Its own feed so ratings/'s int shape stays put.
    path(
        "rating-subdivisions/",
        map_api.rating_subdivisions,
        name="rating_subdivisions",
    ),
    # SNOW-1456: a 3D test result a reader chose to send. POST only, CSRF
    # protected, rate limited per IP, stored with no user, session or IP.
    path("map-3d-test/", map_api.map_3d_test_receive, name="map_3d_test"),
    # SNOW-1194: every region's problem-terrain rules for a day — the
    # "Highlight problem terrain" layer paints the whole map from it.
    path("problem-terrain/", problem_terrain.problem_terrain, name="problem_terrain"),
    path("resorts-by-region/", map_api.resorts_by_region, name="resorts_by_region"),
    path("resorts.geojson", map_api.resorts_geojson, name="resorts_geojson"),
    path("regions.geojson", map_api.regions_geojson, name="regions_geojson"),
    # SNOW-761: the map's Weather overlay. ONE feed, anchored on Location —
    # it replaces the resort-anchored /api/forecast-weather.geojson and the
    # region-anchored /api/region-weather.geojson that SNOW-762 removed.
    # Filtered by Location.objects.public(), never active(): the latter also
    # reaches favourites, and a public feed built from it leaks private pins.
    # SNOW-1276: swisstopo's ski-touring segments crossing one rectangle —
    # the vector network a drawn route snaps to. Public reference data.
    path(
        "ski-network.geojson", map_api.ski_network_geojson, name="ski_network_geojson"
    ),
    path("ski-tours.geojson", map_api.ski_tours_geojson, name="ski_tours_geojson"),
    # SNOW-1384: FOEN's wildlife rest zones in one rectangle, for one day —
    # the map's "Wildlife rest zones" layer, behind the route_drawing flag.
    path("rest-zones.geojson", map_api.rest_zones_geojson, name="rest_zones_geojson"),
    # SNOW-1294: every SAC summit and hut as a search row, read once.
    path("ski-summits.json", map_api.ski_summits_json, name="ski_summits_json"),
    # SNOW-1608: every listed place as a search row, read once.
    path("places.json", map_api.places_json, name="places_json"),
    path("weather.geojson", map_api.weather_geojson, name="weather_geojson"),
    # SNOW-761: the sheet body behind a tap on a weather symbol. Keyed on
    # Location like the feed it is tapped from, and 404s for anything
    # outside Location.objects.public() — see the view.
    # SNOW-797: keyed on Location.short_id; the integer form 301s to it.
    path(
        "weather/<int:location_id>/detail/",
        map_api.weather_detail_legacy_redirect,
        name="weather_detail_legacy",
    ),
    path(
        "weather/<short_id:short_id>/detail/",
        map_api.weather_detail,
        name="weather_detail",
    ),
    path(
        "major-regions.geojson",
        map_api.major_regions_geojson,
        name="major_regions_geojson",
    ),
    path(
        "sub-regions.geojson",
        map_api.sub_regions_geojson,
        name="sub_regions_geojson",
    ),
    # SNOW-521: full precomputed basemap_download blob (incl. z tile
    # ranges) for one MicroRegion, fetched on demand when the
    # #region-readout download icon is clicked.
    path(
        "region-basemap-tiles/",
        map_api.region_basemap_tiles,
        name="region_basemap_tiles",
    ),
    # SNOW-953: what one rectangle contains — the micro-regions it touches
    # and the public weather locations inside it. Date-free: the client
    # holds its own day window and composes the urls, which is what makes
    # this answer cacheable and the same for everyone.
    path(
        "area-content/",
        map_api.area_content,
        name="area_content",
    ),
    # SNOW-965: the signed-in user's own trips and pins inside one
    # rectangle, each pin with the curated forecast it borrows. Private and
    # never cached — area-content's public twin above is the cacheable one.
    path(
        "area-items/",
        map_api.area_items,
        name="area_items",
    ),
    # SNOW-323: dissolved bulletin grouping boundaries for ONE date
    # (``?d=`` is required). map.js fetches a day at a time and memoises
    # each for the session — the whole-season payload went when the
    # historical backfill pushed it past the worker's memory limit.
    path(
        "bulletin-groupings.geojson",
        map_api.bulletin_groupings_geojson,
        name="bulletin_groupings_geojson",
    ),
    path(
        "region/<region_id:region_id>/summary/",
        map_api.region_summary,
        name="region_summary",
    ),
    # SNOW-419: community-reports overlay — anonymised, clustered
    # FieldObservation pins from the last 48 hours. Public: no auth gate
    # and no flag (SNOW-724 retired the rollout flags).
    path(
        "community-reports.geojson",
        map_api.community_reports_geojson,
        name="community_reports_geojson",
    ),
    # SNOW-74 — edit-resorts mode endpoints. Always registered; the
    # views inline-gate on ``request.user.is_superuser`` (SNOW-724) and
    # 404 for everyone else, so non-superusers see the same response
    # shape they did when this was DEBUG-only.
    path(
        "edit/resorts/queue/",
        editor.edit_resorts_queue,
        name="edit_resorts_queue",
    ),
    # Literal segment, declared before the ``<slug:slug>`` pattern. The
    # two cannot collide anyway — different final segment — but the
    # ordering keeps the intent visible now that the key IS non-numeric
    # (SNOW-798: the editor addresses a resort by its slug, like every
    # other surface since SNOW-796).
    path(
        "edit/resorts/create/",
        editor.edit_resort_create,
        name="edit_resort_create",
    ),
    path(
        "edit/resorts/<slug:slug>/save/",
        editor.edit_resort_save,
        name="edit_resort_save",
    ),
    # SNOW-755 — edit-locations mode endpoints, gated the same way. The
    # literal segments ("create", "links") are declared before the keyed
    # patterns for the same reason the resort routes above are, and
    # ``links/`` is its own prefix because unlink names the LINK, not the
    # location: a location reached by four resorts has four links to
    # choose between, and the pair of ids that would otherwise be needed
    # is exactly what the link row's own identity already is. SNOW-798:
    # a location is addressed by its short id and a link by its uuid —
    # the last integer keys in the URL tree are gone.
    path(
        "edit/locations/queue/",
        editor.edit_locations_queue,
        name="edit_locations_queue",
    ),
    path(
        "edit/locations/create/",
        editor.edit_location_create,
        name="edit_location_create",
    ),
    path(
        "edit/locations/links/<uuid:link_uuid>/unlink/",
        editor.edit_location_unlink,
        name="edit_location_unlink",
    ),
    path(
        "edit/locations/<short_id:short_id>/save/",
        editor.edit_location_save,
        name="edit_location_save",
    ),
    path(
        "edit/locations/<short_id:short_id>/link/",
        editor.edit_location_link,
        name="edit_location_link",
    ),
    # SNOW-1616 — the place review (``?edit=places``), gated the same way.
    # A candidate is addressed by its uuid: its OSM id carries a slash.
    path(
        "edit/places/queue/",
        editor.edit_places_queue,
        name="edit_places_queue",
    ),
    path(
        "edit/places/<uuid:candidate_uuid>/decide/",
        editor.edit_place_decide,
        name="edit_place_decide",
    ),
    path(
        "edit/places/<uuid:candidate_uuid>/undo/",
        editor.edit_place_undo,
        name="edit_place_undo",
    ),
    # SNOW-391: hosted MCP (Model Context Protocol) JSON-RPC endpoint.
    # Final URLs: POST /api/mcp/ (canonical, reverses as api:mcp:endpoint)
    # and POST /api/mcp (slash-less alias). Mounted at "" so apps.mcp_server.urls
    # owns the "mcp" path segment and can register both spellings — see the
    # module docstring there for why the slash-less alias exists.
    path("", include(("apps.mcp_server.urls", "mcp"), namespace="mcp")),
    # SNOW-1197: production's read-only data feed for service clients —
    # GET /api/data/v1/<feed>/ (api:data_feed:<feed>). Mounted at "" so
    # apps.data_feed.urls owns the versioned "data/v1/" prefix a client's
    # token is bound to.
    path("", include(("apps.data_feed.urls", "data_feed"), namespace="data_feed")),
]
