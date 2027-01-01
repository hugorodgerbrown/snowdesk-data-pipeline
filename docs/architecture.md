---
name: architecture
description: Architecture diagrams and repo map — edge, Render services, Postgres, snowdesk-tiles origin, the twenty-two apps, track/, boundaries
status: current
last-reviewed: 2026-12-20
---

# Architecture

How Snowdesk runs, how its code is layered, and what each directory and app
owns. The rules that bind them are in [`AGENTS.md`](../AGENTS.md).
What each feed fetches and stores, table by table, is the
[data map](data-map.md).

## How it runs

![Runtime: Render production and staging, Postgres, the tiles origin and the outside services](img/architecture-runtime.svg)

- **Production** is three Render services on the `release` branch, all on the
  one `snowdeskdb` database: `snowdesk-website` (gunicorn, and the only
  service that migrates), `snowdesk-scheduler` (`run_scheduler`, the
  timetable in [`schedule.py`](../schedule.py)) and
  `snowdesk-background-tasks` (`db_worker`, which runs every task queued in
  the database — [`async-operations.md`](async-operations.md)).
  `snowdesk-website` also answers on gpx.snowdesk.info, the GPX Explorer,
  which gets its own URL conf by host (SNOW-1540,
  [`decisions/the-explorer-is-a-host-routed-app.md`](decisions/the-explorer-is-a-host-routed-app.md)),
  and on weather.snowdesk.info the same way (SNOW-1655), which since
  SNOW-1707 redirects to the weather page at snowdesk.info/weather/
  ([`decisions/the-weather-site-is-a-host-routed-app.md`](decisions/the-weather-site-is-a-host-routed-app.md)).
- **Staging** is one web service on `main` plus a 07:20 UTC cron job that
  pulls production's data feed (`pull_reference_data`). It has no scheduler
  and no worker, so its tasks run inline. Its database, `snowdesk_staging`,
  sits on the same Postgres instance as production's.
- **Map tiles** never touch Render. The browser fetches the basemap, the
  terrain-class tiles and the 3-D relief from `tiles.snowdesk-data.info`, a
  Cloudflare Worker over an R2 bucket. Django reads only the height grid
  there (`track.terrain`). The separate
  [snowdesk-tiles](https://github.com/hugorodgerbrown/snowdesk-tiles) repo
  builds and publishes all of it; this repo holds only the URLs
  ([`runbooks/self-hosted-tiles.md`](runbooks/self-hosted-tiles.md),
  [`runbooks/terrain-tileset.md`](runbooks/terrain-tileset.md)).

- **The edge.** Requests for snowdesk.info, www and gpx pass through our own
  Cloudflare zone, which challenges suspected bots on `/account/sign-in/`
  and `/feedback/*` and rate-limits those paths, then on through Render's
  own edge to `snowdesk-website`. The API, MCP, OAuth and verified crawlers
  are never challenged (SNOW-1588,
  [`runbooks/cloudflare-edge.md`](runbooks/cloudflare-edge.md), which
  lists what is live;
  [why](decisions/bot-control-lives-at-the-edge.md)).

- **The social briefing** (SNOW-1631) leaves Render once a day: a GitHub
  Actions workflow (`social-briefing.yml`) photographs the four public slide
  pages with Playwright, puts the JPEGs in the R2 bucket `snowdesk-social`
  behind its public domain and reports back to `/api/social/`; the scheduler
  then posts them to Instagram and the Facebook Page through Meta's Graph API
  ([`decisions/the-social-briefing-is-photographed-in-ci.md`](decisions/the-social-briefing-is-photographed-in-ci.md)).

Deploys and the release flow: [`deployment.md`](deployment.md). Service
definitions: [`render.yaml`](../render.yaml).

## How the code is layered

![Layers: surface apps, domain apps, and the core, ingest and track foundations, with the enforced boundaries](img/architecture-apps.svg)

Imports mostly run from surfaces down to foundations, but only the four
boundaries in red are enforced, each by a `test_boundary.py`. The diagrams
are hand-written SVG: edit the text in `docs/img/` when a service, a
schedule or a boundary changes.

## Repo map

```
config/          Django project settings (base + development/staging/
                 production/perf overlays — see "Conventions → Code")
apps/            Parent package for the twenty-two Django apps (SNOW-557 — moved
                 here without changing any app label; see
                 docs/decisions/ for the why)
  core/          Shared abstractions (BaseModel), HTTP-layer middleware, the
                 monitor_query_counts command, and the command run register —
                 ``CommandRun`` plus ``RegisteredCommand``, the base class
                 every project command inherits (SNOW-1189); ``Lease``, the
                 database lease behind run_command's one-at-a-time guard and
                 the outside-call slot lock (SNOW-1490); tunables, the
                 defaults staff change on the admin's "Defaults" page
                 (``apps.core.tunables``, ``TunableValue``; SNOW-1713)
  locations/     Location — the domain primitive every place reaches (SNOW-700):
                 a resort's village, mid-station and peak, a favourite, an
                 observation, a region centroid. A curated place is simply a
                 Location with a ``name``, so Mont Fort is one row that four
                 resorts share. Plus ``ResortLocation``, the through model
                 carrying the role each location plays for a resort. Its own
                 app because regions, favourites and observations all
                 reference it (see docs/decisions/)
  regions/       Geographic reference data — MicroRegion / MajorRegion /
                 SubRegion / Resort, plus the fixture-maintenance commands
                 (dump_resorts_sheet, refresh_eaws_fixtures) and the
                 curated resort sheet + its import_resorts command. A
                 resort is retired, never deleted (SNOW-1404):
                 Resort.objects is the live set, Resort.all_objects
                 the whole table and the base manager
  ingest/        The providers' fetch and normalisation code, built to be
                 rehostable (SNOW-1247): it imports NO other apps.* package,
                 and everything else imports it only through
                 apps/ingest/public.py — tests/ingest/test_boundary.py fails
                 the build otherwise. normalise/ holds the pure functions
                 (SLF shape detection, the Météo-France translator, Open-Meteo
                 parsing, and since SNOW-1270 the render model builder, its
                 prose parser, the period transition and the day-character
                 cascade — store_bulletin builds each bulletin's model onto
                 SourceBulletin and the feed serves it — plus the day-rating
                 reading, the target day and the problem-terrain rules;
                 SourceDayRating, rated from the service's own bulletins,
                 is served at /api/data/v2/day-ratings/ and copied over
                 RegionDayRating by apply_day_rating_item);
                 sources/ the HTTP (the three bulletin providers,
                 Open-Meteo forecast + elevation, what3words), settings read
                 only via conf.py; runs.py walks a provider and yields
                 NormalisedBulletin / FetchOutcome — the app decides what to
                 write (SNOW-1249). SourceBulletin holds what each provider
                 published; the bulletins data feed reads it and every
                 Bulletin is applied from it (SNOW-1250). The feed serves
                 the render model and identity fields, never the CAAML,
                 and a Bulletin keeps none (SNOW-1337): raw surfaces read
                 it with source_caaml. SourceLocation
                 (the reference places, keyed by the uuid each instance
                 holds as Location.source_uuid) and SourceWeather (their
                 days) are the weather service: fetch_weather mirrors the
                 curated estate in, fetches it and applies each row into
                 Weather; /api/data/v2/weather/ serves it (SNOW-1253).
                 SourcePass and SourceResort hold the passes and resorts
                 as documents; mirror_reference_data copies production's
                 estate in hourly and /api/data/v2/{locations,passes,
                 resorts}/ serve it (SNOW-1271). SourceSkiSegment and
                 SourceSkiTour are swisstopo's ski-touring network and
                 SAC's tours, imported weekly by import_ski_tours and
                 served at /api/data/v2/ski-{network,tours}/ (SNOW-1276).
                 SourceRestZone holds FOEN's wildlife rest zones,
                 imported weekly by import_rest_zones and served at
                 /api/data/v2/rest-zones/ (SNOW-1263).
                 Read
                 docs/decisions/ingestion-is-a-rehostable-unit.md before
                 importing from it
  bulletins/     Everything that originates from the three CAAML bulletin
                 providers — the models (Bulletin, RegionBulletin,
                 PipelineRun, RegionDayRating, …), the apply step that
                 writes them from ingest's SourceBulletin and
                 SourceDayRating (services/apply.py, day_rating.py), the
                 per-provider fetch commands' glue (the HTTP and
                 translators are ingest's), the render model's
                 presentation (services/render_model.py: labels and copy;
                 the builder is ingest's), the ingestion commands (see
                 docs/management-commands.md), and their admin classes
  weather/       The Open-Meteo domain, rebuilt by SNOW-759 — one model,
                 ``Weather``: what was known about one Location on one day,
                 one row per (location, observed_on), never rewritten once
                 that day is past. Plus ``services/upsert.py`` (the write
                 rule), ``services/fetch.py`` (one coordinate's fetch, for
                 a single location), ``services/reference.py`` (mirror the
                 curated estate into ingest's station list and apply its
                 SourceWeather rows, SNOW-1253) and the ``fetch_weather``
                 command, scheduled 4×/day. The backfill (SNOW-731) fills
                 *past* days from the historical forecast API — never
                 today — and since SNOW-1275 is the weather service's
                 (apps/ingest/backfill.py, writing SourceWeather);
                 ``services/backfill.py`` applies each row into Weather
                 behind both the ``backfill_weather`` command (an hourly
                 budgeted sweep since SNOW-1245) and the LocationAdmin
                 action. Migrations 0001–0006 belong to
                 the estate SNOW-762 stripped and are retained because six
                 migrations in four other apps depend on them; 0007 creates
                 the new table; 0009 (SNOW-1337) adds forecast_on and
                 drops the forecast[] list — each fetch writes seven
                 rows, today to six days ahead, each with its hourly.
                 Read
                 docs/decisions/weather-is-one-immutable-location-row.md
                 before changing the shape of a row
  accounts/      Signed-token account flow and the one account page,
                 /account/settings/ (see docs/accounts.md); owns the
                 ``Account`` profile model (OneToOne to auth.User, not
                 AUTH_USER_MODEL itself — SNOW-514 collapsed the former
                 ``Subscriber`` into it), ``PushSubscription`` (FK to
                 ``Account``) and ``PasskeyCredential`` (FK to auth.User,
                 so any authenticated user can register a passkey without
                 an Account profile). ``Subscription`` is gone — its rows
                 became region pins (SNOW-802) and SNOW-805 dropped the
                 table
  favourites/    The one saved-place model — ``Favourite`` is a map pin, a
                 saved resort, or a region pin (a region with no
                 coordinate, SNOW-802) — plus its relevance scoring and the
                 HTMX partials under /favourites/. The kinds are listed
                 on two surfaces: all three in Saved › Places
                 (``favourites:places``; the pins-only ``favourites:list``
                 was retired by SNOW-1481), and all three in search — dropped pins (SNOW-1264, "Pinned
                 places", matched by name), regions (SNOW-814,
                 ``favourites:region_list``) and resorts (SNOW-1229),
                 the pins and resorts read from favourites.geojson. A
                 pinned resort is drawn as a blue resort dot, not a star.
                 Region pins and resorts are also the places the Today
                 page shows (SNOW-1507,
                 ``apps/public/today_body.py``), and that the phone's
                 Avalanche panel lists by region (SNOW-1751,
                 ``apps/public/avalanche_panel.py``)
  observations/  Community field reports — the ``FieldObservation`` model and
                 the /partials/report/ submission endpoints
  routes/        Uploaded GPX routes (SNOW-685/686/690) — the ``Route`` model
                 (FK to auth.User), surfaced in the map's routes panel, plus
                 ``RouteShare``, the tokenised link whose claim COPIES a
                 route to another account (SNOW-764), and the glue that
                 runs track/'s terrain maths on a row (services/).
                 Also SkiSegment and SkiTour, the synced reference copy of
                 swisstopo's ski-touring network and SAC's tours
                 (SNOW-1276), served to draw mode by
                 /api/ski-network.geojson?bbox= (and ?overview=1 from
                 z9, SNOW-1322); a tour is found by its
                 summit and saved as a copy, source SKI_TOUR
                 (SNOW-1278, services/ski_tours.py). Every route stores
                 the avalanche regions its track crosses
                 (crossed_regions, SNOW-945), read by the Plan page,
                 the trip page and the trip alert
  trips/         Shareable trips (SNOW-819) — ``Trip`` (a route the organiser
                 owns, on a named day, at a stated time and meeting point)
                 and ``TripParticipant`` (every account that has SAVED it,
                 organiser included). ``/trips/`` is the one saved-thing
                 LIST page that survived SNOW-803, because a trip is
                 indexed by WHEN and the map indexes by where. The geometry
                 is a SNAPSHOT copied at creation and never re-read, so a
                 trip survives the source route being renamed or deleted.
                 SNOW-848 took the SOCIAL surface off it: no roster, no
                 count, no going state — someone plans a trip, sends the
                 link, and whoever opens it saves it, seeing neither who
                 else holds it nor how many do. The rows stay
                 (``for_user`` filters on them) and the organiser is still
                 named; read
                 docs/decisions/a-trip-is-one-object-with-a-roster.md,
                 whose disclosure-rule bullet SNOW-848 supersedes, before
                 putting anything about the other savers back on a page.
                 A trip copies its route's crossed_regions; its Plan
                 tiles and danger lines show every crossed region, and
                 the alert treats it as one place (SNOW-945).
                 ``TrackShare`` (SNOW-1572) is a recorded trip's line
                 shared on the GPX Explorer, revocable apart from the
                 trip's own link
                 (docs/decisions/a-track-share-is-its-own-revocable-row.md)
  downloads/     Offline basemap areas synced to an account (SNOW-749) — the
                 ``DownloadArea`` model (FK to auth.User) and its sync API.
                 The DEFINITION of an area only: the tiles stay in each
                 device's own pinned Cache Storage bucket and are never
                 uploaded, so a row carries no byte count and no tile indices
  feedback/      What readers tell Snowdesk (SNOW-1503) — ``FeedbackMessage``
                 (nullable FK to auth.User, so signed-out readers can send),
                 the one-box page at /feedback/ and its thank-you, the
                 ``{% feedback_url %}`` tag every entry point uses, and the
                 task that emails each message to FEEDBACK_NOTIFY_EMAIL with
                 Reply-To set to the sender. The admin changelist is the inbox
  social/        The daily social briefing's publishing (SNOW-1631) —
                 ``SocialPost``, one row per day carrying the resort,
                 caption, slide images and every Meta id through PENDING →
                 READY → PUBLISHED (or PARTIAL / FAILED / SKIPPED), with
                 Hold as a flag. The rotation, the Graph API client, the
                 prepare / publish / check_social_token commands, the
                 token-guarded render API at /api/social/ and the staff
                 page at /_social/. Reads the briefing from apps.public
                 (docs/decisions/the-social-briefing-is-photographed-in-ci.md)
  explorer/      The GPX Explorer at gpx.snowdesk.info (SNOW-1540) — no
                 models of its own (a shared track's page, /t/<token>/,
                 reads apps.trips' TrackShare; SNOW-1572).
                 ExplorerHostMiddleware gives a request to
                 EXPLORER_HOST its own URL conf (apps.explorer.urls), so the
                 page is served by the same web service on its own host
                 (on staging, at /gpx/ instead: EXPLORER_AT_PATH);
                 services/analyse.py parses an upload with parse_gpx, walks
                 the terrain and builds the track render, all in memory, and
                 stores nothing. Its fivebar goals go to its own site,
                 EXPLORER_FIVEBAR_DOMAIN
                 (docs/decisions/the-explorer-is-a-host-routed-app.md)
  weather_site/  The weather page at /weather/ (SNOW-1655, SNOW-1707), no
                 models; staff always, anyone else by the weather_page flag.
                 WeatherHostMiddleware routes /weather/ (WEATHER_SITE_AT_PATH,
                 on in production and staging) and redirects WEATHER_HOST,
                 weather.snowdesk.info, there;
                 services/story.py summarises a storm grid run,
                 narrative.py tells it by fixed rules, map_layers.py builds
                 its map's GeoJSON for MapLibre on the winter basemap
                 (docs/decisions/the-weather-site-is-a-host-routed-app.md)
  analytics/     fivebar goals and the /api/telemetry receiver (see
                 docs/telemetry-pipeline.md). NOTE: signals.py here means
                 *telemetry* signals, not django.db.models.signals — it does
                 not contradict the no-signals-for-side-effects rule below
  mcp_server/    JSON-RPC MCP tools at POST /api/mcp/ (docs/mcp-server.md);
                 no models of its own — it reads the bulletins/regions tables.
                 Every call needs an mcp-auth bearer token (SNOW-1193).
                 Both servers carry the docs tools (SNOW-1393,
                 docs_tools.py / docs_corpus.py): the public one over
                 the help topics, bulletin guide and explainers, ops
                 over every doc, decision and CLAUDE.md.
                 ops_tools.py is the staff ops catalogue, served at the
                 sibling POST /api/ops/mcp/ (SNOW-1191) — never nest it
                 under /api/mcp/: token audience is a URL prefix.
                 resort_tools.py (SNOW-1401) lets staff read and
                 correct resorts from a chat — get / find / update /
                 create / retire / restore, each write a preview then
                 an audited commit
  oauth/         Snowdesk's side of the MCP OAuth server (docs/oauth.md).
                 The server is mcp-auth on django-oauth-toolkit (SNOW-1193),
                 mounted from config/urls.py; this app holds the connect
                 rule (policy.verified_account), the verify-first gate in
                 front of /oauth/authorize/, the consent and returning
                 templates, the settings-page disconnect and the token
                 purge. No models — read
                 docs/decisions/mcp-auth-replaces-the-hand-written-oauth-server.md
                 before changing the flow
  data_feed/     Production's read-only data feed for other services
                 (SNOW-1197) — GET /api/data/v1/{bulletins,weather,
                 locations,resorts}/, OAuth client credentials issued only
                 to a hand-made service client — and its clients:
                 pull_production_data (v1: --type, --since, --commit), which
                 replays bulletins through upsert_bulletin, and
                 pull_reference_data (SNOW-1272), which seeds an instance
                 from v2 — the estate whole by source_uuid with its
                 tombstones, then --recent N or --golden-week days of
                 bulletins, day ratings and weather. No models; never
                 reads a user-owned table (docs/data-feed.md)
  design_system/ The staff-only component library (SNOW-1427): design
                 tokens, the component fixtures, the token system checks
                 and the /_components/, /_icon-sets/ and /_errors/ pages.
                 No models. Nothing imports it except public/urls.py,
                 which routes its views (tests/design_system/test_boundary.py)
  map/           The interactive map (SNOW-1428): map_page and its context
                 builders (views.py), the map's JSON feeds (api.py), the
                 in-map resort and location editor (editor.py), the region
                 and place sheets, weather_panel, area_items, problem_terrain,
                 dev_terrain_class, your_location and resort_guide. Five
                 feeds are stored ready to send: FeedBody, filled by
                 warm_map_feeds (services/feed_bodies.py, SNOW-1787).
                 Reads public/ only through bulletin_panels,
                 weather_points, decorators, errors, season_calendar and
                 map_shared, and weather_site/ only through
                 services.story and services.snowfall; only the URL
                 modules import it
                 (tests/map/test_boundary.py)
  public/        Public-facing bulletin site (route map: docs/site-structure.md)
                 Split by surface (docs/decisions/public-splits-by-surface.md):
                 the component library is in design_system/ (SNOW-1427) and
                 the map in map/ (SNOW-1428). urls.py and api_urls.py stay
                 here as the routing hub for all three
    api.py       Plain JsonResponse endpoints — share-create, /api/version
                 + sw-config and the bulletin JSON alternates
    api_urls.py  URL routing for /api/ (namespace: api:)
    debug_views.py Staff-only debug pages (mounted unconditionally, staff-gated — not a DEBUG gate)
track/           Pure track maths (SNOW-1316), root-level: imports no Django
                 and no apps.* (tests/track/test_boundary.py). The geo
                 helpers (track.geo), the terrain reader (terrain,
                 terrain_grid — load_grid takes the tile base URL), the
                 walk (slope_samples), legs, bank, fall line, passages,
                 the render builder (render: build_track_render, its fp)
                 and SAC tour ordering (sac). An instance draws an upload
                 with it; the reference-data service draws each SAC tour
                 with it (apps/ingest/ski_render.py, render_ski_tours)
templates/       Project-level templates shared across apps
  includes/      Reusable partials (bulletin_header.html, nav.html, …)
src/             Tailwind CSS source (main.css — not served directly)
static/          CSS/JS assets (includes compiled output.css)
logs/            Log files (gitignored except .gitkeep)
```

The `apps/bulletins/` ↔ `apps/regions/` split is deliberate — rationale in
[`docs/decisions/bulletins-regions-split.md`](decisions/bulletins-regions-split.md).
