"""
apps/public/urls.py — URL routing for the public bulletin site.

URL structure:
  /                                            Marketing homepage — a static page
                                               with a link into the map. With
                                               map query parameters it 301s to
                                               /map/?<same query>.
  /map/                                        Interactive map (the app).
  /terms/                                      Permanent 301 redirect to
                                               /terms-of-service/ (SNOW-770).
  /verbier                                     Temporary 302, tagged for the
                                               printed flier's QR code
                                               (SNOW-1590): the home page or
                                               the map on Verbier, by the
                                               verbier_card_to_home switch
                                               (SNOW-1623). Any capitalisation.
  /scan                                        The promo QR sticker's scan
                                               page (SNOW-1773): one place's
                                               conditions. An untagged visit
                                               302s once to the tagged
                                               address (SNOW-1710). Any
                                               capitalisation.
  /partials/scan/local/?lat=&lon=              The scan page's body for the
                                               phone's place (HTMX only,
                                               never cached).
  /today/                                      The Today page, where every
                                               alert lands: the day for each
                                               place the person follows;
                                               tomorrow once it is out
                                               (SNOW-1497).
  /today/<date>/                               The Today page taking that date
                                               as today (SNOW-1497).
  /partials/today/?d=<date>                    The map's old Today card: the Today
                                               page's cards for the map's day
                                               (SNOW-1507, HTMX only).
  /alerts/<date>/                              Permanent redirect to
                                               /today/<date>/ (SNOW-1328's
                                               old landing page).
  /forecast-accuracy/                           How accurate snow forecasts
                                               are: a dated December 2026
                                               snapshot (SNOW-1797).
  /help/                                        Plain-language "how it works"
                                               help page (SNOW-456).
  /compare/                                     Public comparison of the
                                               avalanche apps in this
                                               category (SNOW-836).
  /claude/                                      Snowdesk in Claude and other
                                               assistants: example answers,
                                               the connector address and
                                               setup steps (SNOW-1606).
  /observations/                                Permanent 301 redirect to
                                               /map/?panel=reports — the map with
                                               the reports sheet open (SNOW-804).
  /resorts/<slug>/                             Resort detail page — danger
                                               chip, bulletin link, favourite
                                               toggle (SNOW-504; slug-keyed
                                               since SNOW-796).
  /resorts/<slug>/<date>/                      The resort page on that day
                                               (SNOW-1164); today's redirects
                                               to the bare URL.
  /resorts/<id>/<slug>/                         Permanent 301 redirect to the
                                               slug-keyed page (SNOW-796).
  /examples/random/                            Renders a random bulletin inline
                                               using the canonical view.
  /examples/category/<danger_level>/           Renders a random bulletin matching
                                               the given danger level inline.
  /random/                                     Deprecated → /examples/random/.
  /_briefing/<slug>/<date>/                    Staff: the day's social briefing
                                               — four slides and the caption
                                               (SNOW-1630).
  /social/briefing/<slug>/<date>/<n>/          One briefing slide at 1080 ×
                                               1350, for the screenshot job;
                                               noindex (SNOW-1630).
  /<region_id>/                                Renders today's bulletin in place.
  /<region_id>/<slug>/                         Renders today's bulletin in place.
  /<region_id>/<slug>/<date>/                  Renders that day's bulletin; 302s
                                               to the canonical form when the
                                               URL components don't match.

All three forms are served by ``bulletin_detail``. The ``lowercase_region_id``
decorator on ``bulletin_detail`` (and the other region-accepting views)
301-redirects any mixed-case ``region_id`` to its canonical lowercase form
before any view logic runs. Form 3 (with an explicit date) additionally 302s
to the canonical form ``/<canonical_region_id>/<name_slug>/<date>/`` when
the inbound path doesn't already match. Every render emits a
``<link rel="canonical">`` pointing at the form-3 canonical URL so SEO
collapses all three forms into one indexed destination.

The map lived at ``/`` from SNOW-344 until the marketing homepage took the
root, so bookmarks and shared links carry map state on ``/`` (``?d=``,
``?panel=``, ``?route_share=``, …). ``views.home`` 301s any ``/`` request
whose query string holds more than attribution parameters (``utm_*``,
``ref``, …) to ``/map/`` with the query preserved; a bare ``/`` renders the
homepage. ``public:home`` is the homepage and ``public:map`` is the map —
a link that means "the map" reverses ``public:map``.

The ``/terms/`` and ``/examples/`` routes are registered before
the generic ``<region_id:region_id>/<slug:slug>/`` pattern so Django's URL
resolver matches the literal suffixes first.
"""

from django.urls import path, re_path
from django.views.generic import RedirectView

from apps.design_system import views as design_system_views
from apps.map import (
    map_3d,
    place_sheet,
    place_suggest,
    region_sheet,
    views as map_views,
    weather_panel,
)

from . import alert_views, avalanche_panel, briefing_views, debug_views, views
from .feeds import CountryBulletinFeed

app_name = "public"

urlpatterns = [
    # SNOW-1590: the Verbier flier's QR code; SNOW-1623 lets a switch pick
    # its target. The per-letter classes match any capitalisation (the card
    # may be typed as /Verbier) and, unlike an inline (?i), still reverse.
    # Both slash spellings match here so the slashless QR URL is one hop,
    # not an APPEND_SLASH 301 then this.
    re_path(
        r"^[vV][eE][rR][bB][iI][eE][rR]/?$",
        views.verbier_flier,
        name="verbier_flier",
    ),
    # SNOW-1710: the promo QR sticker's address, spelled like /verbier above.
    # SNOW-1773: the scan page itself, once the visit carries the tags.
    re_path(
        r"^[sS][cC][aA][nN]/?$",
        views.scan_sticker,
        name="scan_sticker",
    ),
    # SNOW-1773: the scan page's body for the phone's place (HTMX only).
    path("partials/scan/local/", views.scan_local, name="scan_local"),
    # The marketing homepage. A request carrying map query parameters (the
    # map's URLs from when it lived here) is 301'd on to /map/ by the view.
    path("", views.home, name="home"),
    # The interactive map — the app. This reverses SNOW-344, which had made
    # /map/ a redirect to /.
    path("map/", map_views.map_page, name="map"),
    # SNOW-1438's 3D sandbox, retired by SNOW-1450: old links redirect to
    # /map/?view=3d, or to a route share's 3D follow.
    path("map/3d/", map_3d.map_3d_redirect, name="map_3d"),
    # SNOW-770 merged the old /terms/ page into /terms-of-service/. The URL
    # stays registered — and stays HERE, ahead of the generic
    # <str:region_id>/ patterns, or "terms" starts resolving as a region_id
    # — so inbound links and anything indexed keep working. The name is kept
    # so existing reverse() calls still resolve.
    path(
        "terms/",
        RedirectView.as_view(
            pattern_name="public:terms_of_service",
            permanent=True,
            query_string=True,
        ),
        name="terms",
    ),
    # The Today page, where every alert lands (SNOW-1497; SNOW-1328 before
    # it at /alerts/<date>/, which now redirects). Ahead of the generic
    # <region_id>/ patterns so "today" and "alerts" never resolve as region ids.
    path("today/", alert_views.today, name="today"),
    path("today/<str:day>/", alert_views.today, name="today_as_of"),
    path("alerts/<str:day>/", alert_views.alerts_day, name="alerts_day"),
    # SNOW-1507: the map's old Today card. Kept for one release (SNOW-1779),
    # for a map left open across the deploy.
    path(
        "partials/today/",
        alert_views.today_sheet_partial,
        name="today_sheet_partial",
    ),
    # SNOW-1751: Your regions, in the phone's Avalanche panel.
    path(
        "partials/avalanche-panel/",
        avalanche_panel.avalanche_panel_partial,
        name="avalanche_panel_partial",
    ),
    # SNOW-1750: the phone's Weather panel, for the map's day.
    path(
        "partials/weather-panel/",
        weather_panel.weather_panel_partial,
        name="weather_panel_partial",
    ),
    # Technology credits and attribution page (SNOW-122).
    path("colophon/", views.colophon, name="colophon"),
    # Public comparison of the avalanche apps in this category (SNOW-836).
    # Registered here, ahead of the generic <region_id:region_id>/ patterns,
    # so "compare" never resolves as a region id.
    path("compare/", views.compare, name="compare"),
    # Legal pages — registered before generic <str:region_id>/ patterns
    # so these slugs never resolve as region IDs (SNOW-153).
    path("privacy/", views.privacy, name="privacy"),
    path("terms-of-service/", views.terms_of_service, name="terms_of_service"),
    # Static reference guide: how to read the SLF avalanche bulletin.
    path(
        "how-to-read-a-bulletin/",
        views.how_to_read_bulletin,
        name="how_to_read_bulletin",
    ),
    # SNOW-1797: how accurate snow forecasts are. Ahead of the generic
    # <region_id:region_id>/ patterns, like "help".
    path("forecast-accuracy/", views.forecast_accuracy, name="forecast_accuracy"),
    # Plain-language "how it works" help page (SNOW-456) — registered before
    # the generic <region_id:region_id>/ patterns so "help" never resolves
    # as a region id.
    path("help/", views.help_page, name="help"),
    # SNOW-1606: Snowdesk in Claude and other assistants. Registered here,
    # ahead of the generic <region_id:region_id>/ patterns, for the same
    # reason "help" is — so "claude" never resolves as a region id.
    path("claude/", views.claude_page, name="claude"),
    # SNOW-930: what this device has saved offline. Registered here, ahead
    # of the generic <region_id:region_id>/ patterns, for the same reason
    # "help" is — so "offline" never resolves as a region id. Public: every
    # reading on it is this browser's own storage, and the page is most
    # worth opening when something has already gone wrong.
    path("offline/", views.offline_page, name="offline_page"),
    # SNOW-804: the recent-observations stream (SNOW-476) was a filtered
    # view of map data — the map has the layer, the sheet and the submit
    # flow — so the page is gone and the URL 301s to the map with the
    # reports sheet open (``?panel=`` is consumed by static/js/map.js).
    # Registered here, ahead of the generic <region_id:region_id>/ patterns,
    # so "observations" never resolves as a region id; the name is kept so
    # an old reverse still resolves.
    path(
        "observations/",
        RedirectView.as_view(
            url="/map/?panel=reports", permanent=True, query_string=True
        ),
        name="observations",
    ),
    # SNOW-1150: the resorts index — today's conditions board for the CORE
    # resorts plus every resort by canton; the hub each resort page hangs
    # off. Literal, so it too must precede the generic <region_id> patterns.
    path("resorts/", views.resorts_index, name="resorts"),
    # Resort detail page (SNOW-504) — registered before the generic
    # <region_id:region_id>/ patterns so "resorts" never resolves as a
    # region id (though the RegionIdConverter regex already rejects it,
    # since it requires a two-letter-country-code + digit prefix).
    path(
        "resorts/<slug:slug>/",
        views.resort_detail,
        name="resort",
    ),
    # SNOW-796: the pre-slug shape. Indexed and bookmarked, so it stays as
    # a permanent redirect to the slug-keyed page — the ADR's "every changed
    # route keeps a permanent redirect from its integer form".
    path(
        "resorts/<int:resort_id>/<slug:slug>/",
        views.resort_legacy_redirect,
        name="resort_legacy",
    ),
    # SNOW-1164: the resort page on a named day, so the map's sheet and the
    # page can show the same one. After the legacy route, whose first
    # segment is an integer; the dated URL for today redirects to the bare.
    path(
        "resorts/<slug:slug>/<str:date_str>/",
        views.resort_detail,
        name="resort_date",
    ),
    # SNOW-761: the full forecast for one Location — the page the map's
    # weather card hands off to via "View forecast". Keyed on Location
    # rather than on a resort or a region because most of the estate is
    # neither: 461 of 540 public locations are region centroids, which had
    # no page of their own before this one. SNOW-797: keyed on the opaque
    # short id, not the pk; the integer form keeps a permanent redirect.
    # The int route is listed first, but the two cannot compete anyway —
    # the short_id converter wants exactly eleven characters.
    path(
        "weather/<int:location_id>/",
        views.location_weather_legacy_redirect,
        name="location_weather_legacy",
    ),
    path(
        "weather/<short_id:short_id>/",
        views.location_weather,
        name="location_weather",
    ),
    # Component library — staff-only design-system page (SNOW-103).
    # Underscore prefix follows the project convention for staff-only routes.
    path(
        "_components/",
        design_system_views.component_library,
        name="components_index",
    ),
    path(
        "partials/_components/<slug:slug>/",
        design_system_views.component_library_panel,
        name="components_panel",
    ),
    # SNOW-791: every icon bucket against every candidate set, side by side.
    # A working surface for choosing a set. The only place the sets are
    # drawn together now that SNOW-842 removed the floating strip.
    path(
        "_icon-sets/",
        design_system_views.icon_set_comparison,
        name="icon_sets",
    ),
    # SNOW-1151: each error page as its handler renders it, with its real
    # status — the handlers never run in a DEBUG build.
    path(
        "_errors/<str:kind>/", design_system_views.error_preview, name="error_preview"
    ),
    # Web Push spike — staff-only demo page.
    path("_push-demo/", debug_views.push_demo, name="push_demo"),
    # SNOW-949: a season of bulletin alerts for one region, replayed.
    path("_alerts-replay/", debug_views.alerts_replay, name="alerts_replay"),
    # SW shell cache-version page — staff-only, surfaces live vs deployed
    # CACHE_VERSION (SNOW-517).
    path("_sw-version/", debug_views.sw_version, name="sw_version"),
    # SNOW-1423: what the scheduled jobs pulled in, refreshed every minute.
    path("_ingest/", debug_views.ingest_report, name="ingest_report"),
    path(
        "partials/_ingest/",
        debug_views.ingest_report_panel,
        name="ingest_report_panel",
    ),
    # SNOW-1020: one route's angle, aspect, bearing and track gradient per
    # segment, with a CSV of the same rows. Linked from the Route admin.
    path(
        "_route-terrain/<uuid:route_uuid>/",
        debug_views.route_terrain,
        name="route_terrain",
    ),
    # SNOW-1630: the daily social briefing. The staff preview shows a day's
    # four slides and caption; the slide page is one slide at 1080 × 1350,
    # public so the screenshot job needs no session, noindex and unlinked.
    path(
        "_briefing/<slug:slug>/<str:day>/",
        briefing_views.briefing_preview,
        name="briefing_preview",
    ),
    path(
        "social/briefing/<slug:slug>/<str:day>/<int:n>/",
        briefing_views.briefing_slide,
        name="briefing_slide",
    ),
    # Examples — sample bulletin links rendered inline using the canonical view.
    path("examples/random/", views.examples_random, name="examples_random"),
    path(
        "examples/category/<str:danger_level>/",
        views.examples_category,
        name="examples_category",
    ),
    # Deprecated — redirect to /examples/random/
    path("random/", views.random_redirect, name="random"),
]

urlpatterns += [
    # Per-country RSS/Atom feed (SNOW-396). Registered before the generic
    # <region_id:region_id>/ catch-all so `<country>/feed.rss` is never
    # mistaken for a region_id + slug pair. The region_id converter regex
    # requires a dash after the two-letter country code, so a bare
    # `ch`/`at`/`it`/`fr` first segment can't match it, but explicit
    # ordering keeps the intent visible.
    path(
        "<str:country>/feed.rss",
        CountryBulletinFeed(),
        name="country_bulletin_feed",
    ),
    # Share-redirect (SNOW-217) — registered before the generic
    # <str:region_id>/ catch-alls so "/s/<token>/" is never swallowed.
    path(
        "s/<str:token>/",
        views.share_redirect,
        name="share_redirect",
    ),
    # SNOW-1098: the body of the phone region sheet a map tap opens.
    # Registered before the generic <region_id:region_id>/ pattern too.
    path(
        "partials/region-sheet/<region_id:region_id>/",
        region_sheet.region_sheet_partial,
        name="region_sheet_partial",
    ),
    # SNOW-1378: the slopes notice's colour key, the region sheet's own.
    path(
        "partials/slopes-notice-key/<region_id:region_id>/",
        region_sheet.slopes_notice_key_partial,
        name="slopes_notice_key_partial",
    ),
    # SNOW-1100: the body of the phone place sheet a resort or pin tap opens.
    path(
        "partials/place-sheet/resort/<slug:slug>/",
        place_sheet.resort_sheet_partial,
        name="resort_sheet_partial",
    ),
    path(
        "partials/place-sheet/favourite/<uuid:uuid>/",
        place_sheet.favourite_sheet_partial,
        name="favourite_sheet_partial",
    ),
    path(
        "partials/device-pin-sheet/",
        place_sheet.device_pin_sheet_partial,
        name="device_pin_sheet_partial",
    ),
    # SNOW-1608: a listed place's sheet — a village search found.
    path(
        "partials/place-sheet/place/<short_id:short_id>/",
        place_sheet.place_sheet_partial,
        name="place_sheet_partial",
    ),
    # SNOW-1610: a reader's suggestion for a listed place's fact.
    path(
        "partials/place-sheet/place/<short_id:short_id>/suggest/",
        place_suggest.place_suggest_partial,
        name="place_suggest",
    ),
    # SNOW-1395: the sheet a tap on the locate-me dot opens.
    path(
        "partials/place-sheet/location/",
        place_sheet.location_sheet_partial,
        name="location_sheet_partial",
    ),
    # Bulletin pages — three forms, all served by ``bulletin_detail``.
    # Forms 1 + 2 default to today and render in place; form 3 redirects
    # to canonical when the URL components don't match.
    path(
        "<region_id:region_id>/",
        views.bulletin_detail,
        name="region_root",
    ),
    path(
        "<region_id:region_id>/<slug:slug>/",
        views.bulletin_detail,
        name="bulletin",
    ),
    path(
        "<region_id:region_id>/<slug:slug>/<str:date_str>/",
        views.bulletin_detail,
        name="bulletin_date",
    ),
]
