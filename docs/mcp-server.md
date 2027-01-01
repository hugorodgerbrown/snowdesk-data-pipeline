---
name: mcp-server
description: MCP /api/mcp/, staff /api/ops/mcp/, mcp-auth, tools, weather_page flag, trips scope, MCP Apps (danger map, Alps' week, place snow), /claude/
status: current
last-reviewed: 2027-01-01
---

# MCP server

Snowdesk hosts a small [MCP](https://modelcontextprotocol.io) server so an
LLM client (Claude Desktop, claude.ai's remote-MCP UI, or any other MCP
client) can query current conditions and danger-rating history directly,
rather than scraping rendered bulletin pages, and, since SNOW-1512, plan a
trip with the skier turn by turn ([Trip planning tools](#trip-planning-tools)).
Since SNOW-1794 it also reads the weather Snowdesk holds: the Alps' week,
a place's 7-day forecast, measured snow, forecast accuracy and field
observations ([Weather tools](#weather-tools)).
Every tool reads, except `create_trip` and `update_trip`, which write only
on a connection granted the separate `trips` permission. `/llms.txt`
advertises the endpoint under its own "MCP server" section.

## Where users connect

The public page for connecting is `/claude/` (`public:claude`,
`apps.public.views.claude_page`, SNOW-1606), which the homepage's Ask Claude
card opens. It shows six example answers, each a real answer this server gave
on one dated day (`CLAUDE_EXAMPLES_DAY`, fixed copy in
`apps/public/templates/public/claude/`, not refreshed), the connector address
(`SITE_BASE_URL` plus `api:mcp:endpoint`) with a Copy button
(`static/js/copy_text.js`), and three setup steps for Claude (claude.ai/plugins,
Add custom connector) and for ChatGPT (Settings, Plugins, Add MCP server),
behind a switch that needs no JavaScript. Both assistants sign in through the
same OAuth path ([`docs/oauth.md`](oauth.md)); the approval step's picture
copies the wording of `mcp_auth/authorize.html`, and a test keeps the two in
step. Help's "Use Snowdesk in Claude" topic is two sentences pointing there.

When a tool is added or its answers change shape, the examples on `/claude/`
stay as they were: they are a dated record. Replace them as a set, from one
day, and change `CLAUDE_EXAMPLES_DAY` with them.

## Endpoint and transport

```
POST /api/mcp/
Content-Type: application/json
Authorization: Bearer <access token>
```

The endpoint speaks plain **JSON-RPC 2.0 over a single Django POST view**
(`apps/mcp_server/views.py::mcp_endpoint`) — there is no `mcp` SDK, no ASGI, no
Starlette. Snowdesk is WSGI-only (`gunicorn config.wsgi`), and the MCP
Streamable-HTTP spec permits a POST-only endpoint that returns
`application/json` and rejects GET with 405; that is exactly what a plain
Django view provides, so implementing the JSON-RPC envelope directly
sidesteps standing up an ASGI stack for this one surface.

* **Trailing slash is optional.** Both `POST /api/mcp/` (canonical) and
  `POST /api/mcp` route to the same view. The slash-less alias exists
  because remote MCP connectors POST `initialize` to exactly the URL the
  user typed, and `APPEND_SLASH` cannot redirect a POST to the canonical
  URL without dropping the body (the client replays the 301 as a GET → the
  405 below), so a URL pasted without the slash would otherwise fail to
  connect. See `apps/mcp_server/urls.py`.
* **`GET /api/mcp/`** → `405` with `Allow: POST`.
* **Requires a verified Snowdesk account (SNOW-1035, SNOW-1193).** Every
  request carries an OAuth access token — see [Authentication](#authentication) below.
* **CSRF-exempt** — JSON-RPC clients cannot mint CSRF tokens, the endpoint
  reads no session cookie (the bearer token is the only credential), so a
  cross-site form cannot reach even the two trip writes. Same rationale as
  `apps.analytics.views.telemetry_receive` (`docs/telemetry-pipeline.md`).
* **Rate-limited** twice: 120 requests/minute per source IP
  (`django-ratelimit`, `block=True` — an over-limit request is rejected
  with a bare `403` before the view body runs, which also throttles token
  guessing), and 60 requests/minute per authenticated user (`429`,
  mcp-auth's `USER_RATE_PER_MINUTE`).
* **`Cache-Control: no-store`** on every response — every reply is
  per-request JSON-RPC state, never safe to cache.
* **Stateless** — no `Mcp-Session-Id` handling; each request is
  independent. No batched JSON-RPC requests in v1 (one request object per
  POST body).
* Negotiates protocol version in `initialize`: if the client's requested
  `protocolVersion` is one this server recognises (`2024-11-05`,
  `2025-03-26`, `2025-06-18`, or `2025-11-25` — see
  `apps/mcp_server/protocol.py::SUPPORTED_PROTOCOL_VERSIONS`), the server
  echoes it back; otherwise it returns its preferred version
  (`"2025-06-18"`, `PROTOCOL_VERSION`) and lets the client decide whether
  to disconnect, per spec.

## Authentication

The OAuth server is mcp-auth on django-oauth-toolkit (SNOW-1193); the flow,
endpoints and what Snowdesk adds are in [`docs/oauth.md`](oauth.md). Both
views are wrapped in mcp-auth's `@mcp_endpoint`, which:

* reads `Authorization: Bearer <token>` **before** the body, and accepts it
  only if it is an unexpired access token with the `mcp` scope, bound to
  this endpoint's URL (RFC 8707 — a token with no `resource` is refused),
  held by an account the connect rule (`apps.oauth.policy.verified_account`)
  admits;
* answers anything else with a `401` and

  ```
  WWW-Authenticate: Bearer … resource_metadata="<origin>/.well-known/oauth-protected-resource<path>"
  ```

  where `<path>` is the path called, so the metadata document's `resource`
  equals the URL the user typed, which Claude requires (Claude ignores the
  header on any status but 401);
* applies the per-user limit, sets `no-store`, offers only POST, and is
  CSRF-exempt.

Access tokens live one hour; a connector refreshes them with its thirty-day
rotating refresh token. Disconnecting the app on `/account/settings/` makes
the next call a 401. mcp-auth's `MCPAuthContract` runs against both
endpoints in `tests/mcp_server/test_views.py`.

## Methods

| Method | Notes |
|--------|-------|
| `initialize` | Returns `protocolVersion`, `capabilities: {"tools": {}, "resources": {}}`, `serverInfo: {name: "snowdesk", version: <APP_VERSION>}`. |
| `notifications/initialized` | A notification (no `id`) — accepted, no response body (`202 Accepted` — the Streamable HTTP transport requires 202; a `204` stalled Claude's connector after the handshake). |
| `ping` | Liveness check; empty result `{}`. |
| `tools/list` | Returns 33 tools: the seventeen below, the six [weather tools](#weather-tools), the two [Alps' week view tools](#mcp-apps-alps-week-view), the [place's snow view tool](#mcp-apps-places-snow-view), the four [trip planning tools](#trip-planning-tools) and the three [docs tools](#documentation-tools), with `name`, `description`, `inputSchema`, `_meta` for the five MCP Apps tools, and write `annotations` for `create_trip` and `update_trip`. |
| `tools/call` | `{"name": ..., "arguments": {...}}` → a `CallToolResult` (`content`, `structuredContent`, `isError`). |
| `resources/list` | Lists the MCP Apps `ui://` views (see [MCP Apps](#mcp-apps-danger-map-view)), then one `docs://<id>` resource per doc in the server's [corpus](#documentation-tools). |
| `resources/read` | `{"uri": "ui://…"}` → the view's HTML plus `_meta.ui.csp`; `{"uri": "docs://…"}` → the doc as `text/markdown`; an unknown URI is `-32002`. |

## Tools

These seventeen are implemented in `apps/mcp_server/tools.py`, composed from
services that already exist elsewhere in the codebase — no new query
logic.

**Casing convention (SNOW-404):** `list_regions` and `region_info`
deliberately emit **UPPER CASE** response constants (`kind: "MICRO"`,
provider values `"SLF"` / `"ALBINA"` / `"METEOFRANCE"` — the
`Bulletin.Source` enum *names*, never the raw lowercase literals) with
case-insensitive input normalisation. Every other tool below uses the
lowercase constants shown in its own `Returns` line. This is an approved
inconsistency, not an oversight — see each tool's section for its exact
casing.

### `search_regions`

Fuzzy-searches `Resort` / `MicroRegion` / `MajorRegion` names by a
free-text place name. Tolerates missing/wrong accents, typos, punctuation,
and whitespace variance (`Val d'Isere`, `Zermat`, `St Anton`, `Val-Thorens`
all resolve). Call this first when you only have a place name rather than
an exact `region_id`.

* **Params:** `query` (string, required).
* **Returns:** `{query, results: [{region_id, name, kind, parent, score}], count, summary}`.
  `kind` is `"micro"` (a bulletin region), `"major"` (an EAWS L1 region —
  resolves to one representative child micro-region), or `"resort"`.
  Ties are broken micro > major > resort. Empty `results` on no match — a
  successful response, not an error.

Implementation: `apps/mcp_server/resolvers.py::search_places` — NFKD ASCII-fold
+ lowercase + `sankt`/`st.` → `saint` + punctuation strip
(`apps/mcp_server/normalise.py::normalise`), scored with
`rapidfuzz.process.extract(scorer=WRatio, score_cutoff=70)`. The candidate
pool (~1500 rows) is cached in the Django default cache under a key
fingerprinted on `max(updated_at)` **and the row count** across the four
source tables (`MicroRegion`, `MajorRegion`, `Resort`, `RegionAlias`) —
any create, edit, or delete is a guaranteed cache miss, no explicit
invalidation call site needed. The count is what covers deletes
(SNOW-552): removing a row whose `updated_at` is not the maximum leaves
the timestamp aggregate unchanged, so a timestamp-only fingerprint went
on serving the deleted row for up to the one-hour `_POOL_TTL`.

### `get_current_conditions`

Returns the danger rating and forecaster prose for one region on one day.

* **Params:** `region_id` (string, required), `date` (`YYYY-MM-DD`,
  optional — defaults to today).
* **Returns:** `{region_id, region_name, date, has_bulletin, danger_level,
  danger_ratings, prose: {snowpack_structure, weather_forecast,
  avalanche_activity}, summary}`. When no bulletin covers `date`,
  `has_bulletin` is `false` and the rest is a structured "no data" result
  — a quiet day with no forecast is a legitimate outcome, not an error.

`danger_level` is the day's `RegionDayRating.max_rating` — the same peak
`get_danger_history` reports for that day, so the two never disagree on a
split AM/PM day — falling back to the render model's `danger.key` only
when the day has no rating row yet. `danger_ratings` lists the keys of
the render model's `danger.ratings`. Nothing here reads `raw_data`
(SNOW-1342).

**Prose is plain text** (SNOW-1793). `snowpack_structure`,
`weather_forecast` and both parts of `avalanche_activity` (`highlights`,
`comment`) arrive from the providers as HTML; `tools._prose_text` turns block
tags (`<p>`, `<h2>`, `<li>`, `<br>`…) into spaces, drops the other tags,
decodes entities such as `&nbsp;` and collapses whitespace, so an assistant
can show the text as it is. The summary quotes the same clean text. A field
with nothing readable left is `null`. `bulk_current_conditions` answers each
region the same way. The website's `plain_text` is unchanged.

### `get_avalanche_problems`

Returns the structured avalanche-problem list for one region on one day —
the decision-support detail behind the scalar `danger_level` returned by
`get_current_conditions`. Sourced from the bulletin's render model —
every problem of every `traits[]` entry, in trait order (SNOW-1342; it
parsed the CAAML `avalancheProblems` before). `valid_time_period` is the
trait's window; `comment` is the problem's `comment_html` as plain text,
cleaned as the conditions prose is (SNOW-1793);
`elevation` bounds are rebuilt as the CAAML strings (`"2200"`,
`"treeline"`) from the projected bounds and `treeline_side`.

* **Params:** `region_id` (string, required), `date` (`YYYY-MM-DD`,
  optional — defaults to today).
* **Returns:** `{region_id, region_name, date, has_bulletin, problems: [{
  problem_type, danger_rating_value, valid_time_period, elevation:
  {lower_bound, upper_bound} | null, aspects, comment, avalanche_size}],
  count, summary}`. `elevation` is `null` when the source problem carries
  no elevation constraint; otherwise both bounds are always present,
  either of which may itself be `null`. When no bulletin covers `date`,
  `has_bulletin` is `false` and `problems`/`count` are empty/`0` — the
  same structured "no data" shape as `get_current_conditions`. A bulletin
  whose render model holds no problems is a distinct, non-error case
  (`has_bulletin: true`, `problems: []`, and a different summary wording)
  from "no bulletin at all".

**Curated field subset.** Deliberately omits provider-specific fields —
`subdivision` (SLF's CH sub-level qualifier), `avalanche_type` (ALBINA's
slab/loose/glide axis), `snowpack_stability`, and `frequency` — as
low-value for a general-purpose LLM caller. The full field set they are
drawn from is the render model's problem shape (`_build_problem` in
`apps/ingest/normalise/render_model.py`).

### `get_danger_history`

Returns per-day minimum/maximum danger ratings for one region over a date
range.

* **Params:** `region_id` (required), `from_date` / `to_date`
  (`YYYY-MM-DD`, required), `min_rating` (optional:
  `low|moderate|considerable|high|very_high`).
* **Returns:** `{region_id, region_name, requested_from, requested_to,
  effective_from, effective_to, window_start, window_end, clamped, days:
  [{date, min_rating, max_rating}], count, count_at_or_above_min_rating,
  summary}`.

**Cost cap:** the window holds at most 366 days
(`_DANGER_HISTORY_MAX_DAYS`). It ends at the earlier of `to_date` and
tomorrow (the latest day a bulletin can target), and `window_start` is 365
days before `window_end`. A longer range is clamped from its start. There is
no fixed season: a range that crosses 1 November, or runs through the
summer, is answered as asked (SNOW-1431,
[`decisions/date-windows-follow-the-data.md`](decisions/date-windows-follow-the-data.md)).
`clamped` reports whether either bound was adjusted. A range entirely after
tomorrow returns `days: []` with `clamped: true` — a successful empty
response, not an error. `days` is always the **full,
unfiltered** list for the effective range; `min_rating` narrows only the
`count_at_or_above_min_rating` metric (computed against each day's peak
`max_rating`, per the compressed-views peak rule —
`docs/compressed-views-rating-rule.md`) — it does not remove rows from
`days`.

### `list_resorts_in_region`

Lists the geocoded ski resorts within one micro-region — the same
`Resort.objects.geocoded()` filter as `/api/resorts-by-region/`, scoped to
a single region.

* **Params:** `region_id` (string, required).
* **Returns:** `{region_id, region_name, resorts: [{name, latitude,
  longitude, canton}], count, summary}`.

### `list_locations_in_region`

Lists the **named** public locations — resort villages, mid-stations and
peaks — reached by one micro-region's resorts, with the `short_id` each
weather page is keyed on (SNOW-799). The discovery half of the weather
pair: an LLM client cannot guess an eleven-character opaque id, so this is
how one is found from a region. A region's anonymous centroid is not
listed; the region's own bulletin tools already cover it.

* **Params:** `region_id` (string, required).
* **Returns:** `{region_id, region_name, locations: [{short_id, name,
  kind, elevation_m, latitude, longitude, weather_url}], count, summary}`.
  `kind` is one of `village` / `mid` / `peak`, or `null`.

### `get_location_weather`

One location's daily weather for one day — the `/weather/<short_id>/`
page as data. The one location-scoped tool; every other tool is region- or
bulletin-scoped. Resolves the `short_id` over `Location.objects.public()`
only, so a private favourite pin is never addressable.

* **Params:** `short_id` (string, required); `date` (ISO-8601, optional,
  defaults to today).
* **Returns:** `{short_id, name, kind, elevation_m, latitude, longitude,
  weather_url, date, has_weather, fetched_at, weather: {weather_code,
  temperature_2m_max, temperature_2m_min, apparent_temperature_max,
  apparent_temperature_min, precipitation_sum, snowfall_sum,
  precipitation_probability_max, precipitation_hours, wind_speed_10m_max,
  wind_gusts_10m_max, wind_direction_10m_dominant, freezing_level_height,
  uv_index_max, sunshine_duration, sunrise, sunset}, summary}`. When no row
  covers the day the result is `has_weather: false` with no `weather` key
  — a structured empty, not an error. Temperatures are °C, precipitation
  mm, snowfall cm, wind km/h, heights m; precipitation_hours is hours and
  sunshine_duration is seconds. Sunrise and sunset are ISO datetime strings.
* **Gusts in the summary** (SNOW-1793): when the day's gusts are much
  stronger than its wind (at least 40 km/h and at least 20 km/h above the
  sustained maximum) the summary reads `wind to 18 km/h, gusts to 70 km/h`.
  It is the only MCP weather summary that mentions wind.

### `get_bulletin_metadata`

Returns provenance metadata for the bulletin covering one region on one
day — the fields a downstream LLM needs to quote freshness or attribute
the source without hallucinating.

* **Params:** `region_id` (string, required), `date` (`YYYY-MM-DD`,
  optional — defaults to today).
* **Returns:** `{region_id, region_name, date, has_bulletin, bulletin_id,
  issued_at, valid_from, valid_to, next_update_expected, source_provider
  ("SLF"|"ALBINA"|"METEOFRANCE"|null), source_url, language,
  language_variants_available, summary}`. `source_url` prefers the
  bulletin's stored `pdf_url` and falls back to the provider's landing
  page when none is recorded. `language_variants_available` reports the
  languages Snowdesk has stored for this bulletin — currently always a
  single-item list (`Bulletin.bulletin_id` is unique so only one language
  variant survives per row). When no bulletin covers `date`,
  `has_bulletin` is `false` and provenance fields are omitted — a
  structured "no data" result, not an error. `source_provider` is the
  row's `Bulletin.source` column (SNOW-1342), so it answers even when the
  render model failed to build; `null` only for a row whose provider was
  never detected.

### `get_bulletin_raw`

Escape hatch: returns the full CAAML v6 payload (wrapped in the GeoJSON
Feature envelope Snowdesk stores) for one region on one day. Use this
when the flattened tools have dropped a field the caller needs — payload
is ~10-30 KB per bulletin, so it is not the default.

* **Params:** `region_id` (string, required), `date` (`YYYY-MM-DD`,
  optional — defaults to today).
* **Returns:** `{region_id, region_name, date, has_bulletin, provider,
  issued_at, caaml: {type: "Feature", geometry, properties: {...}},
  summary}`. When no bulletin covers `date`, `has_bulletin` is `false`
  and the `caaml` key is omitted. The one MCP tool that reads CAAML: a
  `Bulletin` keeps none since SNOW-1337, so it reads the ingest service's
  (`source_caaml`); where the service holds none (staging), `caaml` is
  `null` and the summary says no CAAML is held.

### `bulk_current_conditions`

The batched form of `get_current_conditions`. Prevents a "show me
Valais today" prompt from turning into 20+ sequential MCP round-trips
through a client that is already going through an LLM. Batched in the
database too (SNOW-1342): the regions, the day's bulletins
(`select_bulletins_for_regions`) and the day's `RegionDayRating` rows are
one query each, so 20 regions cost the queries one does.

* **Params:** `region_ids` (array of strings, 1..20, required), `date`
  (`YYYY-MM-DD`, optional — defaults to today).
* **Returns:** `{query: {region_ids, date}, results: [...], count,
  summary}`. Each entry in `results` matches
  `get_current_conditions`'s response shape when the region resolves,
  or `{region_id, has_bulletin: false, error: "unknown_region",
  summary}` when it doesn't.
* **Cost cap:** hard-capped at 20 region_ids per call (see
  `_BULK_CURRENT_CONDITIONS_CAP`). An empty or over-cap batch is
  rejected as JSON-RPC `-32602` (invalid params), not silently
  truncated. Unknown region_ids inside a valid batch are per-item
  errors — one stale id doesn't wipe out the other 19.
* **Duplicates** in `region_ids` are allowed and return duplicate
  entries in `results` — the caller's own bug, not something for the
  tool to hide.

### `find_regions_near`

Reverse geolocation: given `(lat, lon, radius_km)` return the covered
avalanche-warning regions inside the radius, nearest first. Skiers know
their trailhead coordinates from a mapping app but not the SLF region
slug — `search_regions` covers the opposite direction (place name →
region).

* **Params:** `lat` (number, required, `[-90, 90]`), `lon` (number,
  required, `[-180, 180]`), `radius_km` (number, required, positive,
  capped at 100), `limit` (integer, optional — default 10).
* **Returns:** `{query: {lat, lon, radius_km}, results: [{region_id,
  name, kind: "micro", distance_km, provider}], count, summary}`.
  Nearest first. `provider` is derived from the region's country
  (`"SLF"` / `"ALBINA"` / `"METEOFRANCE"`).
* **Cost cap:** `radius_km` is hard-capped at 100 km per call (see
  `_FIND_REGIONS_NEAR_RADIUS_CAP_KM`). Over-cap radius, out-of-range
  lat/lon, non-positive radius, and non-integer `limit` are all
  rejected as JSON-RPC `-32602` (invalid params).
* **Distance:** pure-Python haversine
  (`apps.mcp_server.resolvers._haversine_km`) against
  `MicroRegion.centre` — no PostGIS or Shapely dependency, matching
  the request-path point-in-polygon precedent.
* **Empty results** when nothing is inside the radius (e.g. a query
  point outside Snowdesk's coverage) — a legitimate empty response,
  not an error.

### `get_danger_trend`

Returns the danger rating series for one region over the trailing N
days plus a computed trend layer — answers "is danger rising or
falling in Verbier?" in one call.

* **Params:** `region_id` (string, required), `days` (integer,
  optional — default 14, cap 90).
* **Returns:** the full `get_danger_history` envelope (366-day cap)
  plus three fields:
  - `direction`: `"rising"` / `"stable"` / `"falling"` from a mean-
    shift comparison of the first vs last third of the window; the
    threshold is `_TREND_DIRECTION_THRESHOLD` (0.5 rating steps).
  - `change_point`: `{date, from_rating, to_rating}` for the most
    recent transition, or `null` if the window is flat.
  - `current_streak`: `{rating, days}` for the trailing consecutive
    days at the current peak rating, or `null` if the window is empty.
* **Cost cap:** window capped at 90 days (see `_TREND_MAX_DAYS`).
  Non-positive or over-cap `days` values raise a domain-level
  `isError` — this is the same convention as
  `get_danger_history`'s `min_rating` rejection (a tool that tried
  and couldn't satisfy), not a JSON-RPC parameter failure.
* **Windows with no rated day** (a summer week, say) return `days:
  []` with `direction: "stable"`, `change_point: null`,
  `current_streak: null` — a structured empty result, not an error.

### `list_regions`

Lists every avalanche-warning micro-region Snowdesk knows about,
optionally filtered by country and/or provider. Runs with no arguments to
return the full reference list.

* **Params:** `country` (string, optional — `CH`/`AT`/`IT`/`FR`, matched
  case-insensitively), `provider` (string, optional —
  `SLF`/`ALBINA`/`METEOFRANCE`, matched case-insensitively).
* **Returns:** `{filters: {country, provider}, regions: [{region_id,
  name, kind: "MICRO", country, provider}], count, summary}`, ordered by
  `region_id` (the model default).
* **Filters are orthogonal and ANDed** — supplying both narrows to their
  intersection. An unrecognised `country` or `provider` value raises a
  domain-level `isError`, not a JSON-RPC parameter error — same
  convention as `get_danger_history`'s `min_rating` rejection.
* **Uncovered regions are included.** A `MicroRegion` with no
  `RegionDayRating` rows is still a real, listable region; `region_info`
  is where the coverage window (or its absence) is reported.
* **UPPER CASE response constants** (`kind: "MICRO"`, `provider:
  "SLF"`/`"ALBINA"`/`"METEOFRANCE"`) — see the casing note above.
* **No result cap** — the full list runs ~150-300 rows, per the approved
  SNOW-404 scope.

### `region_info`

Returns full reference-data metadata for one micro-region: its EAWS
parent hierarchy, source provider, resorts, a computed bounding box, its
`RegionDayRating` coverage window, and a static published issue schedule.

* **Params:** `region_id` (string, required).
* **Returns:** `{region_id, region_name, country, eaws_parent:
  {major_prefix, major_name, sub_prefix, sub_name}, source_provider,
  resorts: [{name, latitude, longitude, canton}], resort_count, bbox:
  {min_lon, min_lat, max_lon, max_lat} | null, coverage_first_date,
  coverage_last_date, issue_schedule, summary}`.
* **`bbox`** is computed in pure Python from `MicroRegion.boundary`
  GeoJSON (`Polygon` or `MultiPolygon`) — no Shapely, no PostGIS, the
  same dependency-free precedent as
  `apps.mcp_server.resolvers._haversine_km`. `null` when the boundary is
  missing or malformed.
* **`coverage_first_date`/`coverage_last_date`** come from
  `RegionDayRating.objects.filter(region=region).aggregate(Min("date"),
  Max("date"))`; both `null` for a region with no ingested day ratings —
  a legitimate outcome, not an error.
* **`issue_schedule`** is a static, hand-written string describing each
  provider's published cadence (SLF ~17:00 CET daily, +08:00 update in
  season; ALBINA ~17:00 for the following day, +08:00 when needed;
  Météo-France ~16:00 local per massif in season) — general publication
  information, not a live per-bulletin field.
* **Elevation bounds were assessed and dropped (SNOW-404).** Analysed
  against a season of bulletins and found not to add reliable value at
  the region level (bounds vary per avalanche problem, not per region) —
  no `elevation_min`/`elevation_max` field is returned. Revisit only if a
  concrete caller need emerges.
* **UPPER CASE response constants** (`source_provider:
  "SLF"`/`"ALBINA"`/`"METEOFRANCE"`) — see the casing note above.
* Raises a domain-level `isError` for an unknown `region_id`.

### `get_regional_snapshot`

Returns a per-region peak-danger entry for every region in a country or
major-region scope, plus a scope-level summary — answers "where should
I go?" in one call instead of an N-region fan-out over
`get_current_conditions` (149 calls to cover Switzerland alone). A
natural companion to `bulk_current_conditions` for the case where the
caller doesn't yet know which `region_ids` they want.

* **Params:** exactly one of `country` (ISO-3166-1 alpha-2, e.g. `"CH"`)
  or `major_region_id` (a `MajorRegion.prefix`, e.g. `"CH-4"`) is
  required; both are mutually exclusive. `date` (`YYYY-MM-DD`, optional
  — defaults to today).
* **Returns:** `{scope: {country, major_region_id}, date, regions: [{
  region_id, name, danger_level, min_rating, has_bulletin}], count,
  count_with_bulletin, summary}`. `regions` is ordered by `region_id`
  (`MicroRegion.Meta.ordering`, alphabetical) and includes every region
  in scope that gets a bulletin of its own, regardless of
  `display_on_map` — this is a coverage query, not a map-visibility one.
  `danger_level` (the day's peak rating) and `min_rating` are `null` when
  `has_bulletin` is `false` — a covered region with no bulletin on that
  day is a legitimate outcome, not an error.
* **Which regions are listed** (SNOW-1793). `resolvers.regions_for_scope`
  keeps a region with at least one `RegionDayRating` row on any date (an
  uncached `Exists`, the predicate `covered_region_ids()` gives the map).
  A parent group no bulletin ever names is left out: 35 of Austria's 173
  rows and 9 Swiss Jura and Mittelland rows on 1 Jan 2027. The rule reads
  the data, not the ID's shape: in AT-03 and AT-06 it is often the parent
  that bulletins name and the children that never appear. Five Jura
  regions (CH-8214, 8215, 8221, 8222, 8224) that SLF names only now and
  then stay listed, with `has_bulletin: false` on their empty days.
* **`has_bulletin` means a rated row.** It reads
  `RegionDayRating.objects.rated()` (a `source_bulletin` and a
  `max_rating` other than `no_rating`), the test the season ribbon uses;
  `count_with_bulletin` counts the same rows, and the summary's
  "N/M regions with a bulletin" says how many have one today.

**Source: `RegionDayRating`, not a per-region bulletin scan.** A naive
implementation would call the equivalent of `get_current_conditions`
once per region — for CH's 149 MicroRegions, 149 sequential lookups per
`tools/call`. Instead this tool issues one indexed
`RegionDayRating.objects.filter(region__in=…, date=…)` query.
`danger_level` reads `RegionDayRating.max_rating` — the same
peak-rating semantic already established for the choropleth, map
tooltip, and season ribbon (`docs/compressed-views-rating-rule.md`)
and already read by `get_danger_history` / `get_danger_trend`.
`min_rating` is included alongside it at zero extra query cost (same
row) — split-day variability is exactly what a "where to go" caller
wants visibility into.

* **Cost:** no per-call cap. The largest scope (`AT`, 153 regions) costs
  one indexed row lookup — roughly the same as a single
  `get_danger_history` call, not a 153x fan-out.
* **Validation:** supplying both `country` and `major_region_id`,
  supplying neither, an unrecognised `country`, or an unrecognised
  `major_region_id` all raise a domain-level `isError` — the same
  convention as `get_current_conditions`'s unknown `region_id`
  rejection.

## Weather tools

SNOW-1794. Six read-only tools in `apps/mcp_server/weather_tools.py`
(`WEATHER_TOOLS`), merged into `protocol.PUBLIC_SERVER`. Each reads a
service a page already uses, so the connector and the site agree:

| Tool | Reads | Params |
|------|-------|--------|
| `get_alps_week` | The weather page's week (`cached_story`, `narrative.day_title`, `snowfall.day_level`, `narrative.amount`) | none |
| `get_place_forecast` | 7 days at each of a place's points (`resort_points_by_role`, `borrowed_base`) | `place` |
| `get_measured_snow` | Daily `SnowStationDay` rows at the resort page's stations (`resort_snow_stations`) | `place`, `days` (optional) |
| `get_forecast_accuracy` | Measured new snow beside live `ForecastRecord`s 1–6 days out (`apps.weather.services.forecast_check`) | `place`, `days` (default 7) |
| `get_forecast_changes` | Each live run's `snowfall_cm` for a coming day, at the place's one point | `place`, `date` (optional) |
| `get_observations` | Field reports near a place (`apps.observations.services.ground.reports_near`) | `place`, `days` (default 7, at most 14) |

**A place** is a resort's name, through `search_places` (the best resort
hit), or a public location's `short_id` (`resolvers.resolve_place`). A
match on a region alone is refused, pointing to `list_locations_in_region`;
a private pin is never found. A `short_id` a resort stands at gets the
resort's Base, Mid and Top in `get_place_forecast`; in the other tools it
is that exact point. **One point**, where a tool needs one, is
`resolvers.lead_point`: the snow week's `lead_index`, the highest point in
2,000–3,000 m, else Top, else the highest.

**Borrowed forecasts.** A listed place, or an uncurated resort's Base,
with no row of its own today reads the nearest fetched point's, as the
resort page does (`borrowed_base`). Each point in `get_place_forecast`
carries `borrowed_from`: `null`, or `{label, distance_km, elevation_m}`.

**The weather page flag.** `get_alps_week` follows the page: it answers
staff, and any account the `weather_page` flag is on for
(`weather_page_open`). `ToolSpec.required_flag` names the flag;
`mcp_endpoint` binds the flags on for the account as `ToolServer.flags`;
`_call_tool` refuses the call before its handler runs: "get_alps_week is
not available on this account." It is still listed. A percentage or
testing-cookie rollout is not reliable over MCP, which sends no browser
cookies: turn the flag on for named users or everyone. The other five
tools are not gated. The [Alps' week view's](#mcp-apps-alps-week-view)
two tools follow the same flag.

### `get_alps_week`

* **Returns:** `{run, opening_day, days: [{date, past, snow_alert,
  heading, wind_line, levels: {north|inner|south: {level, amount}}}],
  weather_url, summary}`. `level` is `no_data`, `none`, `light`,
  `moderate` or `heavy`; `amount` a cm range (`5–10 cm`, `up to 4 cm`) or
  `dry`, `rain`, `no data`. `past` days come first, told "per the model".
  `weather_url` is `weather_page_url` with `SITE_BASE_URL`'s scheme. With
  no run, `run` is `null` and `days` is empty.
* **Cost:** the days are cached under `mcp:alps-week:v1:` plus
  `story_cache_key(run)`, so a repeat call does not unpickle the `Story`.

### `get_place_forecast`

* **Returns:** `{place: {name, country, short_id, url}, points: [{id, role,
  name, elevation_m, borrowed_from, days: [{date, snowfall_cm,
  temperature_max_c, temperature_min_c, gust_max_kmh, wind_direction_deg,
  freezing_level_m}]}], summary}`. `wind_direction_deg` is the day's prevailing wind direction, not the gust's. Seven days per point, from today; a day
  with no row is nulls. `role` is `base`, `mid`, `top`, or `point` for a
  lone point. Reads `Weather` with `hourly` deferred.

### `get_measured_snow`

* **Stations:** for a resort, the resort page's (`RADIUS_KM`, its height
  range, reported within 36 hours); for a point, the station linked to it,
  else the nearest depth station within 12 km and 200 m of its height.
* **Window:** every day from the record's first day (the earliest
  `SnowStationDay`) to today, Europe/Zurich; `days` keeps the last N, and
  a `days` longer than the record returns what it holds, never an error. One
  query for the days, whatever the window.
* **Returns:** `{place, record_starts, from, to, stations: [{name, network,
  code, elevation_m, distance_km, new_snow, days: [{date, new_snow_cm,
  snow_depth_cm}]}], reason, summary}`. `new_snow` is `modelled` (IMIS) or
  `observed` (study plot). A day with no reading is null. With no station,
  `reason` is `outside_switzerland` or `no_station`, each with its own
  summary.

### `get_forecast_accuracy`

* **Window:** the `days` days ending yesterday (today's measurement is
  still running), no further back than the record's start; a longer ask
  returns what exists and the summary says where the record starts.
* **Returns:** as `get_measured_snow`, each station with `forecast_from`
  (its linked weather point, or the nearest grid point and its distance,
  as the ops `forecast_check` reads it), `days: [{date, measured_cm,
  forecast_cm: {"1".."6"}}]` and `totals` per lead over the days with both
  figures. Live records only; a missing record is null.

### `get_forecast_changes`

* **Params:** `date`, an ISO date from today to today + 6; anything else
  is an error naming the range. Without it, every coming day.
* **Returns:** `{place, point, days: [{date, runs: [{forecast_on,
  days_before, snowfall_cm}]}], summary}`, each day's runs earliest first,
  at the place's one point (read from its lender when it borrows).

### `get_observations`

* **Returns:** `{place, days, radius_km, reports: [{types, type_labels,
  family, observed_at, observed_on, region_id, region_name, latitude,
  longitude, distance_km}], count, summary}`: the last `days` local days,
  within 12 km, at most 50 reports, newest first. Coordinates are rounded
  to 3 dp (`public_point`, the map's rule) and the distance is measured
  from them. No user, trip, GPS fix, accuracy radius, `mine`, `submission`
  or what3words.

## Trip planning tools

SNOW-1512. Four tools in `apps/mcp_server/trip_tools.py`, merged into the
public catalogue by `protocol.PUBLIC_SERVER`, so a skier can ask Claude for
"something near Verbier on Saturday", narrow it, book one and change it,
from a phone. Every result has a short `summary` (the text a phone shows)
and the links that matter; there is no MCP Apps view.

**Who the tools act for.** `mcp_endpoint` binds the token's user as the
server's `actor` and the token's scopes as its `scopes`
(`PUBLIC_SERVER._replace(actor=…, scopes=frozenset(token.scope.split()))`).
A `ToolSpec` that `writes` or `reads_actor` is called with the actor and
refused without one; a `ToolSpec` with a `required_scope` is refused, before
its handler runs, on a token that lacks it:
"This needs the 'Create and change trips' permission, which this connection
was not given. Reconnect Snowdesk to grant it." The sentence names the
scope by its description in `OAUTH2_PROVIDER["SCOPES"]`
(`protocol.missing_scope_message`).

**The `trips` scope.** A client asks for it beside `mcp`
([`docs/oauth.md`](oauth.md#scopes)); `DEFAULT_SCOPES` stays `["mcp"]`, so a
connection that does not ask is read-only, and the consent page names the
permission on its own line only when it is asked for. `find_trip_options` and `my_trips` need
no scope beyond `mcp`: reading the skier's own routes and trips is part of a
read-only connection, and the consent page says so (SNOW-1776).

**Writes preview, then commit**, as the ops [resort tools](#resort-tools)
do: `commit` is required and has no default. A preview validates the
change and returns what it would write, writing nothing; the tool
descriptions tell Claude to show it and commit only after the skier says
yes.

### `find_trip_options`

Reads the actor. **Args:** `date` (today or later), and `place` (a resort or
region name, through `resolvers.search_places`) or `region_id`; optional
`max_ascent_m`, `max_hours`, `avoid_aspects` (octant names, e.g. "less
north-facing" is `["NW", "N", "NE"]`) and `previous_date`.

Lists up to eight options whose lines start within 15 km of the place
(`SEARCH_RADIUS_KM`, a resort's pin or a region's centre): up to four of
the skier's own routes and SAC tours (`SkiTour.objects.intersecting`) to
fill the rest, nearest start first. A tour the skier has saved is listed
once, as their route. Nobody else's route is read. Each option carries:

* `danger` — the day's level for every region the line crosses, in route
  order (`plan_days.trip_dangers`), "Not rated for this day" where no
  bulletin rated it;
* `exposure` — how many metres of its steep ground (30° and over) fall in
  the day's problem aspects and heights, from its terrain record and each
  segment's region's terrain rules
  (`apps.trips.services.exposure`, the map's precedence where it paints by
  the bulletin's rules; see
  [`decisions/the-bulletin-terrain-layer-paints-what-it-cannot-decide.md`](decisions/the-bulletin-terrain-layer-paints-what-it-cannot-decide.md)).
  Most Swiss ground on the map is rated by the SLABS model instead, so the two
  can differ on a slope
  ([`decisions/swiss-problem-terrain-is-the-slabs-model.md`](decisions/swiss-problem-terrain-is-the-slabs-model.md)).
  A line never sampled, or outside the terrain model (outside
  Switzerland), has `exposure: null` and an `exposure_note` saying why;
* `forecast` — the day from a public forecast point at tour height: the
  nearest point between 2,000 and 3,000 m within 10 km of the start, else
  the nearest point at any height (`nearest_forecasts` with a `band`,
  SNOW-1793,
  [why](decisions/tour-forecasts-prefer-a-point-at-tour-height.md)). It
  carries `point`, `point_elevation_m`, `point_distance_km`, the day's
  figures and `wind_gust_kmh`, and the option's `line` ends
  "forecast at Mont Fort, 2,750 m". Trip pages keep the nearest point;
* `ascent_m`, `descent_m`, `descent_only`, `time` (SAC's guide time, or a
  route's recorded time), `grade` and `url` (SAC's guide, or the Plan page
  for a route). An option that climbs 50 m or less and drops at least 100 m is
  `descent_only`: its line reads `descent 800 m`, not `↑0 m`.

**The order** (SNOW-1793): options that keep to every limit first, then
least problem terrain (`exposure.described_share`), then distance. An
option whose exposure is not known (no terrain record, all its steep ground
in an unrated region, or no steep ground found but some of the line with no
terrain data) follows those whose exposure is. `changes` states the order.

**Limits reorder, never filter**
([why](decisions/location-first-information-model.md)): an option over the
ascent or time limit, or with steep ground on an avoided aspect, goes
after those that keep to them, and none leaves the list. `over_limits`
says which limit and by how much (`climbs 1,500 m, 300 m over your
1,200 m`, `takes 5 h, 30 min over your 4 h 30`, `75 m of steep ground
faces NW`, naming only the avoided aspects the line actually faces), and
the option's line ends `Breaks your limit: …`. `changes` states the order
and how many options break a limit, and, with `previous_date`, what the
change of day did to each option's danger and problem terrain.
`next_question` suggests what to ask next. The tool keeps no state:
narrowing is a repeat call, and nothing is saved.

### `create_trip`

Writes; needs `trips`. **Args:** `option_id` (from `find_trip_options`),
`date`, `start_time` (`HH:MM`), `commit`; optional `meeting_latitude` and
`meeting_longitude` (both or neither), `name`, `description`.

From an SAC tour the trip's route is the skier's copy of it: the one they
already saved, or one saved now with `save_ski_tour`, which holds the
route cap. From one of the skier's routes, that route as it is. Another
skier's route is answered as an id that names nothing. The trip is made by
`apps.trips.services.trips.create_trip`, exactly as the Plan page makes
one; with no meeting point it is the route's first point. Trips have no
cap (SNOW-1737), so the routes cap is the only one it can meet. **No share
link is minted** (`share_token` stays null): the reply carries the
absolute `trips:detail` URL for the organiser, who invites the group from
the trip page.

### `update_trip`

Writes; needs `trips`. **Args:** `trip_id`, `commit`; any of `date`,
`start_time`, `name`, `description`, `meeting_latitude` +
`meeting_longitude`. Only a trip the skier organises; anyone else's,
including one they joined, is refused. The preview's `diff` is each changed
field's old and new value; the commit goes through
`apps.trips.services.trips.update_trip`.

### `my_trips`

Reads the actor; no arguments. The skier's upcoming trips, organised and
joined (`Trip.objects.for_user(…).upcoming(today)`), soonest first, each
with its trip page link and whether they organise it. A trip dated today
is upcoming.

## Cost caps

* `get_danger_history` is capped to one region and 366 days per call,
  ending no later than tomorrow (above).
* `search_regions` returns at most 10 candidates.
* `bulk_current_conditions` caps its `region_ids[]` input at 20 entries per
  call.
* `find_regions_near` caps its search radius at 100 km per call.
* `find_trip_options` lists at most eight options, from lines starting
  within 15 km of the place, in a fixed number of queries whatever the
  number of options (one region lookup, one ratings query, one bulletins
  query, one forecast lookup, and one forecast panel per distinct forecast
  point, which neighbouring options share);
  `test_the_query_count_does_not_grow_with_the_options` holds it.
* `list_locations_in_region` and `get_location_weather` need no cap — a
  single region or a single location, a single day.
* The weather tools answer for one place. `get_measured_snow` and
  `get_forecast_accuracy` read at most a season (366 days) in one query
  each; `get_observations` reads at most 14 days and returns at most 50
  reports.
* Most bulletin-scoped tools (`get_current_conditions`,
  `get_avalanche_problems`, `get_bulletin_metadata`, `get_bulletin_raw`,
  `list_resorts_in_region`) take a single, already-resolved `region_id`.
  Start with `search_regions` or `find_regions_near` when you only have a
  place name or coordinates, then pass the returned `region_id` to the
  bulletin-scoped tools. `get_regional_snapshot` and
  `bulk_current_conditions` are the exceptions — they cover a scope or a
  batch in one call.

## MCP Apps: danger-map view

A spike of the [MCP Apps extension](https://modelcontextprotocol.io/extensions/apps/overview)
(`io.modelcontextprotocol/ui`, spec revision `2026-01-26`): a tool whose
`tools/list` entry carries `_meta.ui.resourceUri` is rendered by an
Apps-capable host (Claude, Claude Desktop) as an interactive HTML view in
the conversation. A host without Apps support ignores `_meta` and shows
the text result, so nothing is negotiated per client — the server is
stateless and always advertises the metadata.

### `show_danger_map`

`get_regional_snapshot` plus a dated bulletin page `url` per region, a
`scope_label`, and `map_url` (the Snowdesk map for the day, `/map/?d=<date>`),
with `_meta.ui.resourceUri = "ui://snowdesk/danger-map.html"`.

* **Params:** as `get_regional_snapshot` — exactly one of `country` /
  `major_region_id`, optional `date`. Lists the same regions: those that
  get a bulletin of their own (SNOW-1793).

### `get_danger_map_geometry`

The boundaries of the same regions as `show_danger_map` (a region no
bulletin ever names is left out, SNOW-1793) as a GeoJSON FeatureCollection
(`features[].properties = {region_id, name}`, `bbox`). Carries
`_meta.ui.visibility = ["app"]`: the host keeps it out of the model's tool
list and only the view calls it, so ~150 KB of Swiss coordinates never
reach the model's context. A generic MCP client with no Apps support still
sees it in `tools/list`.

### The view

`apps/mcp_server/ui/danger_map.html`, registered in
`apps/mcp_server/ui_resources.py`. It speaks the postMessage JSON-RPC
dialect directly, without the `@modelcontextprotocol/ext-apps` SDK:

1. `ui/initialize` → `ui/notifications/initialized`.
2. `ui/notifications/tool-input` gives the scope; the view starts the
   `get_danger_map_geometry` call at once, before the result arrives.
3. `ui/notifications/tool-result` gives the snapshot; the view joins the
   ratings onto the boundaries and draws them in the EAWS colours.
4. The ‹ › buttons call `show_danger_map` for the neighbouring day through
   the host's `tools/call` proxy. Clicking a region sends
   `ui/update-model-context` (the model learns the selection without a new
   turn); the panel's buttons send `ui/open-link` (bulletin page, or the
   Snowdesk map framed on the region as `map_url#<region_id>`) and
   `ui/message` (a follow-up question in the chat). **Open map** in the
   header sends `ui/open-link` with `map_url`: the view is a fixed
   overview, and zooming or panning happens on the Snowdesk map.

The view loads MapLibre 4.7.1 from `cdn.jsdelivr.net` and the OpenFreeMap
Liberty basemap from `tiles.openfreemap.org`; both origins are declared in
the resource's `_meta.ui.csp`. MapLibre starts its worker from a `blob:`
URL, and the spec's CSP has no `worker-src` directive, so a host that
builds its policy strictly from the spec refuses the worker. The view
draws an SVG choropleth from the same GeoJSON straight away and swaps in
MapLibre only once its style loads. A refused worker raises a
`securitypolicyviolation` event, which abandons MapLibre at once; no
`load` within 8 s, or no `maplibregl` global, abandons it too, and the SVG
stays. MCP Explorer takes this path. The SVG lays the regions over raster tiles —
swisstopo's winter map (`wmts.geo.admin.ch`) when every region in scope is
Swiss, OpenStreetMap (`tile.openstreetmap.org`) otherwise. A raster tile is
an `<image>`, loaded under `img-src`, so it needs no worker; both origins
are in `resourceDomains`. Which path Claude's sandbox takes is not yet
measured.

### Testing locally

Claude cannot reach a localhost server as a connector. `bin/mcp-app-host`
is a minimal host for the Browser pane (launch config "MCP App host"): it
calls a tool, fetches the view with `resources/read`, renders it in a
`sandbox="allow-scripts"` iframe under a CSP built from `_meta.ui.csp`,
answers the view's `ui/*` requests, proxies its `tools/call` (refusing a
tool whose visibility excludes `"app"`), and logs every message.

```bash
bin/mcp-app-host --port 8765 --mcp http://localhost:8000/api/mcp/
```

The upstream URL is fixed at startup (`--mcp`, default
`http://localhost:8000/api/mcp/`) and must be `http://localhost`; the page
cannot redirect the proxy. Open `http://localhost:8765/`.

The endpoint needs a bearer token, so mint one and paste it into the
page's **Token** field (kept in `sessionStorage`; the host forwards it as
`Authorization: Bearer …` and reconnects):

```bash
uv run python manage.py mint_mcp_token --username you@example.com \
    --resource http://localhost:8000/api/mcp/ --commit -v 0
```

`--resource` must name the endpoint (mcp-auth's default is `/mcp`); change
the port if Django runs elsewhere.
With no token, or a rejected one, the host logs the `401`.

Add `?worker=blob` to allow `worker-src blob:` and see the MapLibre path.
To test inside Claude itself, expose the dev server through a tunnel and
add the tunnel's `/api/mcp/` URL as a custom connector; Claude runs the
OAuth flow in [Authentication](#authentication) to connect.

### When the view will not load

Claude renders the view inside a sandbox page on its own host,
`<hash>.claudemcpcontent.com/mcp_apps?…`. The host builds that URL from
the resource's `_meta.ui.csp`, so it has already read the resource (or
holds a cached copy — a missing `resources/read` in Snowdesk's logs does
not mean the read never happened). The page itself is served by
Anthropic, and the HTML is handed to it only once it has loaded, so a
connection error on that URL cannot come from `danger_map.html`; the CSP
only shapes the page's headers, not whether the connection succeeds.

The known case (2026-09-26, Android, staging): the Claude app showed
"Web page not available … `net::ERR_CONNECTION_ABORTED`" in place of the
map. The cause was the mobile carrier's content filter, Vodafone UK
**Secure Net**, which blocks `claudemcpcontent.com` and intercepts its TLS
with its own certificate. The app's WebView drops the connection; Chrome
on the same phone shows `ERR_CERT_AUTHORITY_INVALID`, and proceeding past
the warning reveals Vodafone's "The page is blocked" page. Turning off the
parental-control profile alone did not clear it; on wifi the map rendered.

To triage a view that will not open:

1. Open the failing `claudemcpcontent.com` URL in the device's browser. A
   certificate error there means something on the network is intercepting
   it.
2. Retry on a different network (wifi rather than mobile data, VPN and
   Private DNS off). If it renders there, nothing in Snowdesk needs to
   change: the fix is the network's filter setting (for Vodafone, Secure
   Net itself, not only its parental profile).
3. If it fails on every network, check the same conversation on desktop
   or web before suspecting the view.

A user behind such a filter still gets the tool's text result; only the
map is lost. The blocked host is Anthropic's, so it cannot be worked
around from this server.

## MCP Apps: Alps' week view

SNOW-1795. The weather page in a Claude chat, beside the danger map: the
week's title and the shown day's headline ("Fri 1 · Snow from the west:
9–30 cm in the Northern Alps"), the page's new-snow map for that day, a
row of day buttons (past days faded, snow alert days marked), the snow by
day for the Northern, Inner and Southern Alps, the day's wind line and an
**Open** link to the page. Tapping a day changes the map, the headline,
the grid's highlight and the wind line. Whole days only: no Play, no
climate-band tints, no wind arrows (Hugo, 1 Jan 2027). The animation stays
on the page. Both tools are in `apps/mcp_server/alps_week_tools.py`
(`ALPS_WEEK_TOOLS`) and follow the `weather_page` flag
(`required_flag`), as `get_alps_week` does.

### `show_alps_week`

Exactly `get_alps_week`'s result and text `summary`, with
`_meta.ui.resourceUri = "ui://snowdesk/alps-week.html"`. A host without
Apps shows the summary, so the week reads the same as text. No params.

### `get_alps_week_dots`

App-only (`_meta.ui.visibility = ["app"]`): the map's thousands of rows
never reach the model.

* **Params:** `run`, the ISO date `show_alps_week` returned. A run that is
  no longer the latest complete one (`latest_complete_run`) is refused,
  as the page's JSON endpoints refuse it.
* **Returns:** `{run, points, days, bounds, scale, key, summary}`.
  `points` and `days` are `map_layers.dots(cached_story(run))` unchanged:
  `days` keyed by ISO date, rows `[i, cm, band, rain]`, snowier rows last,
  the shape `storm_map.js`'s `expandDots` reads. `bounds` is
  `map_layers.bounds`, `scale` is `map_layers.band_scale()`, and `key` is
  `[{key, label}]` from `map_layers.BANDS`. `summary` is one line, so the
  text content is not the rows.

### The view

`apps/mcp_server/ui/alps_week.html`, registered as `ALPS_WEEK_URI` in
`ui_resources.py`. It speaks the same postMessage dialect as the danger
map: `ui/initialize`, then the week from `ui/notifications/tool-result`,
then `tools/call get_alps_week_dots` for the week's `run`, and
`ui/open-link` for **Open** (the page on the shown day, `?day=`) and the
credits (OpenStreetMap, OpenFreeMap, Open-Meteo).

It draws as the danger map does: an SVG at once, the dots over
OpenStreetMap raster tiles under a white veil, then MapLibre on
OpenFreeMap's `positron` style once that loads. The page's swisstopo
winter style draws nothing past the Swiss border without
`map_beyond_switzerland.js`. CSP: `connectDomains` is
`tiles.openfreemap.org`; `resourceDomains` adds `cdn.jsdelivr.net` and
`tile.openstreetmap.org`.

The dots are the page's: radii, strokes and the rain ring are `DOT` and
`RING` from `static/js/storm_map.js`, and colours are the light
`--color-snow-*` and `--color-rain` tokens, kept light in dark mode. The
view cannot read `src/css/main.css`, so it copies them into one `TOKENS`
block. `tests/mcp_server/test_ui_resources.py` pins that block, `DOT`,
`RING` and the grid key's cm bounds (`snowfall.LIGHT_FROM_CM` and the
rest) to their sources. The grid's cells carry their `level` as a colour
and their `amount` as a title. The strings are English; `bin/i18n-lint`
and `bin/ds-lint` do not scan `apps/mcp_server/ui/`.

`tests/js/test_mcp_alps_week.js` drives the view through
`tests/js/helpers/mcp_app_host.js`, which writes a view into an iframe
and plays the host's side of the dialect. Without `maplibregl`, jsdom
covers the SVG path. To check by hand, run `bin/mcp-app-host` (see
[Testing locally](#testing-locally)), call `show_alps_week`, and add
`?worker=blob` for the MapLibre path.

## MCP Apps: place's snow view

SNOW-1796. "How much snow is Verbier getting, and can I trust it?" as one
card: the point and its height ("Verbier · Ruinettes, 2,177 m"), the
week's forecast total as the title ("53 cm forecast over the next 7
days"), one 14-day chart, three figures, a strip when a coming day's
forecast changed a lot, **Base · Mid · Top** switches and an **Open**
link to the place's page. Not flag-gated. The tool is in
`apps/mcp_server/place_snow_tools.py` (`PLACE_SNOW_TOOLS`).

### `show_place_snow`

* **Params:** `place`, a resort's name or a location's `short_id`
  (`resolvers.resolve_place`; a `short_id` a resort stands at widens to
  the resort's points, as in `get_place_forecast`).
* **Returns:** `{place, today, past_dates, measured, points,
  default_point, summary}`, with
  `_meta.ui.resourceUri = "ui://snowdesk/place-snow.html"`. Every point is
  in the result, so a switch calls nothing.
  * `measured`, the station's part, the same whichever point is shown:
    `station` (the first `get_measured_snow` returns for the place, as
    `docs/decisions/snow-depth-matches-at-render.md` picks it), the 7
    `days` before today in Europe/Zurich (`new_snow_cm`,
    `snow_depth_cm`, null for a gap), `total` over the days measured, and
    `depth`, the latest depth in those days with its date. With no
    station: `station` null, `reason` (`outside_switzerland` or
    `no_station`) and `message`, `get_measured_snow`'s words.
  * each of `points` (Base, Mid, Top): `label`, `title` (the total over
    the coming days that have a forecast value, and how many when fewer
    than 7), `forecast` (today and the 6 days after),
    `forecast_3_days_before` (each past day's lead-3 live record at the
    point, read from its lender when it borrows), `paired` (measured and
    forecast totals over the days with both), `gust` (today's strongest
    gust, with the day's prevailing wind direction: the forecast holds no
    gust direction, so the card says "92 km/h gusts, W wind", never
    "from") and `shift`.
  * `default_point`: `resolvers.lead_point`, the highest point in
    2,000–3,000 m, else Top, else the highest.
* **Changed a lot (`forecast_shift`):** for each of the next 6 days, the
  forecasts made 5, 3 and 1 days before it that exist, plus the current
  one when it is not among them; at least two. A lot is a first-to-latest
  difference of at least 10 cm and at least half the larger value, a rise
  or a fall. The day with the biggest difference is shown; on a tie, the
  earliest. Per point.
* **Summary:** the same figures as the card, for a client without Apps:
  the default point's total and day count, measured against its 3-day-out
  forecast, the depth and its date, the gust with the day's wind, the
  change line, the no-measurement message and the other points' totals.

The per-point reads use `forecast_check.read_forecasts` directly:
`get_forecast_accuracy` reads each station's own forecast, not a point's,
and `get_forecast_changes` reads one point. So the card's 3-day-out
figure can differ from `get_forecast_accuracy`'s for the same days: the
tool's description says so, and the summary names the point ("23 forecast
at Mid 3 days out"). A point no resort stands at is named without a role
("Champex · 2,540 m").

### The view

`apps/mcp_server/ui/place_snow.html`, registered as `PLACE_SNOW_URI` in
`ui_resources.py`. It speaks the same postMessage dialect (`ui/initialize`,
`ui/notifications/tool-result`, `ui/open-link` for **Open** and the SLF and
Open-Meteo credits) and checks each message's `source`. The chart is
inline SVG: on the last 7 days, measured new snow as dark bars with a red
dash at what was forecast 3 days before; on the next 7, forecast bars in
the snow blue; a dashed line at today. One scale serves every point, so a
switch redraws the point's layer (`#point-layer`: bars, dashes, values),
the title, the measured-against-forecast figure, the gust and the strip,
and leaves the measured bars (`#measured-bars`), the measured total and
the depth as they were. A gap draws no bar. An IMIS station's new snow is
footnoted as modelled from the measured depth. Outside Switzerland, or
with no station near, no measured bars or dashes are drawn and the card
says which.

It loads nothing from any origin: the CSP's `connectDomains` and
`resourceDomains` are empty. Colours are `src/css/main.css` tokens
(`text-1` for measured, `snow-2` for forecast, `form-error` for the dash,
`text-2`, `tag`) copied into `TOKENS` (light) and `TOKENS_DARK` (`.dark`);
the host's theme picks one. `tests/mcp_server/test_ui_resources.py` pins
both blocks. Text is set with `textContent`; the strings are English.

`tests/js/test_mcp_place_snow.js` drives the view through
`tests/js/helpers/mcp_app_host.js`. To check by hand, run
`bin/mcp-app-host` (see [Testing locally](#testing-locally)) and call
`show_place_snow`.

## Documentation tools

SNOW-1393. Both servers carry `search_docs`, `read_doc` and `list_docs`
(`apps/mcp_server/docs_tools.py`) so an LLM can answer "how does Snowdesk
work?" without the codebase. Same names and arguments on both; what they
can see is split by audience (`apps/mcp_server/docs_corpus.py`):

| Server | Corpus | Holds |
|--------|--------|-------|
| `/api/mcp/` | `public_corpus()` | The `/help/` topics (`help/<slug>`, rendered from `public/help/_topic_*.html` in English; the flag-gated `what3words` and `sync-log` topics left out), `docs/bulletin-guide`, and `docs/explainers/*` reduced to text |
| `/api/ops/mcp/` | `ops_corpus()` | All of the above, plus `AGENTS.md`, `apps/*/CLAUDE.md` and every `docs/**/*.md` outside the dated folders (`code-reviews`, `page-audits`, `qa`, `research`) |

| Tool | Does |
|------|------|
| `search_docs` | `query` (required), `limit` (1–25, default 8), `kind`. BM25 over sections — a heading's words weigh three times the body's, at most two hits per doc — each hit with its doc id, section heading, kind, status and a snippet. The text content lists every hit too, for a client that reads only text |
| `read_doc` | `doc` (an id, a path with `.md`, a `docs://` URI or a unique slug) and `section` (a heading, or words from exactly one). `offset` (the `next_offset` of a cut reply). The text is Markdown and is also the tool's text content; a reply holds at most 40,000 characters and, when cut, gives `next_offset` and says so in the text — a single section can run past the limit (docs/README.md's routing table does), so the offset, not the section, is what reaches the rest |
| `list_docs` | Every doc's id, title, description, kind and status; `kind` lists one kind |

Kinds: `help`, `guide`, `explainer` (both servers); `doc`, `decision`,
`runbook`, `rulebook` (ops). `status` comes from the frontmatter, so a
superseded decision reads `historical`.

The corpora are read from the files the running build ships, once per
process (`functools.cache`) — a deploy is the only way a doc changes, so
the answer always matches the code it describes. Building the public one
renders eighteen templates (about two seconds, cold); a search is a few
milliseconds. A corpus is built only when a tool searches or reads, or a
client reads a `docs://` resource: `resources/list`, which every client
sends as it connects, reads the slim `public_listing()` / `ops_listing()`
(ids, titles and descriptions only), so connecting costs about 3 MB rather
than the corpus's 50 ([why](decisions/the-web-worker-is-recycled-daily.md)). Why it is built this way:
[`docs/decisions/docs-are-served-from-the-build.md`](decisions/docs-are-served-from-the-build.md).

## The ops server (staff only)

`apps/mcp_server/ops_tools.py` (SNOW-1191) is a second catalogue served by
the same protocol code: `protocol.dispatch(payload, server)` takes a
`ToolServer` (name, tools, views), and the ops one is `snowdesk-ops` with
`OPS_TOOLS` and no views. The public endpoint cannot call an ops tool.
Every tool answers about the environment it runs on, and every one is
read-only except the two waffle setters, `run_command` and the two resort
writes below.

| Tool | Answers |
|------|---------|
| `list_commands` | Which commands have run here (run count, commit runs, last run) and which project commands never have |
| `list_command_runs` | Runs from the `CommandRun` register, newest first, filtered by command, status, mode, `invoked_via`, release, git SHA prefix, `since` |
| `get_command_run` | One run in full: argv, counts, output tail, traceback, host and Render instance, and the runs it started |
| `command_history` | One command's runs grouped by build, latest dry run beside latest commit run, and whether it committed on the build now deployed |
| `deploy_steps_status` | Each step in the release's `DEPLOY_STEPS` (from its `Deploy-Step:` trailers) as `DONE`, `FAILED`, `DRY_RUN_ONLY`, `PENDING` or `UNKNOWN_COMMAND` on the release now deployed |
| `build_info` | Git SHA, release, `released_at` (the `BUILT_AT` stamp `bin/build.sh` writes), `booted_at`, Python/Django, unapplied migrations |
| `ingest_status` | Per provider: latest issue, hours since, target date; the last `fetch_bulletins` run; 24 h of `PipelineRun` by status, the summary counting `FAILED` and `PARTIAL` runs (a finished run with failed records, SNOW-1228) |
| `bulletin_coverage` | Per provider, for a day: regions expected versus rated, and which are missing. A region split into finer ones is not expected (SNOW-1458) |
| `task_queue_health` | `django_tasks_db` backlog by status, oldest waiting task, 24 h of failures (inline backends report no queue) |
| `weather_freshness` | Active locations with today's `Weather` row, the last fetch time and the last `fetch_weather` run |
| `storm_candidates` | The storms `detect_storms` found in the grid's recent daily runs (SNOW-1642), newest run first: the countries it covers (one storm across a border, SNOW-1694), run, first and last day, pattern, whether two runs confirmed it, "N of M resorts" and the avalanche regions; filtered by `country` (the storms covering it, before the limit, `total` counting every match), `confirmed_only` and `days` (runs back, default 7, max 90) |
| `storm_grid_forecast` | One storm grid run's forecast for one day at every grid point (SNOW-1654): `columns` and one row per point (lat, lon, elevation, country, new snow, lowest freezing level, overnight low, gusts, 700 hPa wind direction and speed, rain, then since SNOW-1664 the day's high and highest freezing level), plus per country the points at `STORM_POINT_SNOW_CM` out of its grid points (where it snows; `detect_storms` reads connected areas on the whole grid since SNOW-1694); `run` (default today), `day` (default the day after, up to six days on), `country`, `min_snow_cm` |
| `forecast_check` | One day's measured new snow at each depth snow station in `country` (default `CH`) beside the forecast made 0–6 days before (SNOW-1782): per station its network (`IMIS` is SNOWPACK-modelled from measured depth, `STUDY_PLOT` observed), code, label, elevation, measured new snow and depth, `forecast_from` (its linked weather point, else the nearest same-country grid point with `distance_km`) and `leads` `"0"`–`"6"` (null where no live record); `totals` per lead sum the stations with both figures. Lead 0 is the on-the-day stand-in storm scoring uses; `day` is required |
| `fronts` | The warm and cold fronts `detect_fronts` found (SNOW-1676), from the newest run, or with `day` the newest on or before it: per 6-hour snapshot its kind, run, `valid_from` and `valid_to`, countries, direction, mean 850 hPa change and leading-edge points, and `matching_storms` (same run, day and country, labelled approximate; `[]` when none); filtered by `day` (the UTC day a snapshot ends), `kind` and `country` (before the limit, `total` counting every match). `storm_candidates` rows carry a `fronts` summary by kind under the same caveat |
| `location_estate_health` | Location count by kind, and rows without elevation, without what3words, and orphaned (`LocationQuerySet.orphaned()`) |
| `ingest_report` | What each scheduled feed pulled in over `window` (`1h`, `24h`, `7d`): per feed its state (ok, warn, red, off), figures, run strip, newest data and next run; the runs that changed something or failed; the task queue. The `/_ingest/` page's data ([`ingest-report.md`](ingest-report.md), SNOW-1423) |
| `feature_flags` | Each waffle flag's live targeting, each switch's state and note, each sample's percent, drift from `apps/core/fixtures/waffle_flags.json`, and the last ten waffle changes from the admin log (`recent_changes`: who, when, why) |
| `set_switch` | **Writes.** Turns an existing switch `on` or `off` — e.g. a `schedule_<job>` switch to pause a scheduled job |
| `list_runnable_commands` | The commands `run_command` can start (`mcp_runnable = True`): help, options, whether each has `--commit`, its last run, and whether this environment has a task worker |
| `run_command` | **Writes.** Queues one runnable command on the task worker and returns its task id at once — see [Running commands](#running-commands) |
| `get_command_task` | A queued command's task state and, once it has started, its register row: status, counts, duration, output tail |
| `search_docs` / `read_doc` / `list_docs` | The full docs corpus — see [Documentation tools](#documentation-tools) |
| `set_flag` | **Writes.** Sets an existing flag's `everyone` override `on` or `off`, or `targeted` to clear it so percent, staff, groups and users decide again |
| `get_resort` | One resort in full by uuid, slug or name: every editable field, region, canton, pin, passes, page URL, which fields are empty, and its last five admin History entries — see [Resort tools](#resort-tools) |
| `find_resorts` | A resort worklist, CORE tier first then by name, filtered by `region_id`, `country`, `kind`, a field still empty (`missing`) or `needs_review` |
| `update_resort` | **Writes.** Corrects one resort's editorial fields — preview, then a commit quoting the preview's `updated_at` |
| `create_resort` | **Writes.** Adds a resort at a coordinate, region from the point, flagged `needs_review` — preview (with likely duplicates), then commit |
| `retire_resort` | **Writes.** Retires one resort — a soft delete: off every public surface, page 410 Gone, row and favourites kept (SNOW-1404) — preview, then commit |
| `restore_resort` | **Writes.** Brings a retired resort back — preview, then commit |
| `create_place` | **Writes.** Lists a village as a place at a coordinate — searchable, shown with its region's bulletin and a borrowed forecast, never fetched (SNOW-1608) — preview, then commit — see [Place tools](#place-tools) |
| `remove_place` | **Writes.** Takes a place off the list; the row and its savers' pins are kept; refused for a place now a resort — preview, then commit |
| `next_place_candidates` | The next batch (50 by default) of pending place candidates in a micro-, sub- or major region: name, point, region, nearest lift, match score, band and reason, plus the counts still left and left out (SNOW-1609) — see [Place tools](#place-tools) |
| `list_excluded_place_candidates` | The candidates in a region left out as matching a resort (90+), each with the resort, its score and the reason |
| `review_place_candidates` | **Writes.** Approves, renames or drops a batch of place candidates; an approval lists the place — preview, then commit |
| `list_place_suggestions` | Readers' suggestions for places (open by default, or checked / rejected), newest first, each with its place, fact, value, source and sender (SNOW-1610) — see [Place tools](#place-tools) |
| `check_place_suggestion` | **Writes.** Checks one suggestion: the fact's checked value, or a "Not a ski village?" that takes the place off the list — preview, then commit |
| `reject_place_suggestion` | **Writes.** Rejects one suggestion; it leaves the sheet and its sender is emailed — preview, then commit |

### The waffle setters

`set_switch` and `set_flag` are the only ops tools that change anything,
so each is made deliberate rather than convenient:

- **Every argument is required** — `name`, `state` and a `reason` (at most
  500 characters). There is no default state and no toggle.
- **Existing rows only.** An unknown name is an error; the manifests
  (`sync_waffle_flags`, the switch manifest) own creating and deleting rows.
  Neither manifest re-applies state to an existing row, so a change made
  here sticks across deploys.
- **No-op when already in that state** — nothing is saved and nothing is
  logged; the summary says so.
- **Audited** as an admin `LogEntry` (action CHANGE) against the staff
  account the token belongs to, with the old state, new state and reason in
  the change message — so it shows on the row's admin History page next to
  admin edits — plus a `WARNING` line from `apps.mcp_server.ops_tools`.
  `feature_flags` returns the latest of these as `recent_changes`.
- **Attributed or refused.** A tool marked `writes=True` on its `ToolSpec`
  is called with the request's user, which `ops_mcp_endpoint` binds per
  request with `OPS_SERVER._replace(actor=request.user)`; a server with no
  actor bound refuses the call. `tools/list` advertises the setters with
  MCP `annotations` (`readOnlyHint: false`, `destructiveHint: true`) so the
  client asks before it calls one.
- **Immediate.** waffle flushes its cache when the save commits, so the
  next request — and the next scheduled-job firing — reads the new state.

### Resort tools

`get_resort`, `find_resorts`, `update_resort`, `create_resort` and, since
SNOW-1404, `retire_resort` and `restore_resort` live in
`apps/mcp_server/resort_tools.py` (SNOW-1401). They exist so a staff
account can correct the resort estate from a chat — reading a reference
book and dictating the figures — on the environment the connector points
at. Production's database owns `Resort`
([why](decisions/resorts-are-editable-data.md)), so a production connector
edits the real thing; staging's resorts are overwritten from production
by the 07:20 UTC `pull_reference_data`, so staging is for rehearsing the
tools, not for staging data.

- **Editable fields only.** `RESORT_EDIT_FIELDS` in `apps/regions/forms.py`:
  the map editor's twelve metadata fields plus `name`, `notes` and
  `needs_review`. `slug`, `region`, `canton`, the pin, `kind`, `passes` and
  the geocode provenance are refused by name — each has its own writer.
- **Validated by the model**, through `ResortEditForm` (column limits,
  MM-DD season dates, URLs, non-negative counts, top at or above base).
  `update_resort`'s description carries `why_it_matters`' help text, and a
  preview reports the sentence's length against the field's `max_length`.
- **Preview, then commit.** `commit` is required. A preview writes nothing
  and returns the diff and `updated_at`. An update's commit must pass that
  value as `expected_updated_at`; the row is re-read under
  `select_for_update` and a row changed since is refused. A commit that
  changes nothing writes nothing.
- **Sourced and audited.** `source` (at most 500 characters — the book and
  page) is required. Each commit is one admin `LogEntry` against the staff
  account (CHANGE for an update, listing every field old → new; ADDITION
  for a create) plus a `WARNING` line carrying ids only — the values and
  the account's email stay in the access-controlled admin log. The
  resort's admin History is its change log, and `get_resort` returns the
  latest entries.
- **Creating.** The region is `region_for_point`'s; a point outside every
  region is refused. An omitted canton is the region's resorts' vote
  (`apps.regions.services.resort_edit.canton_for_region`, shared with the
  map editor). The preview lists likely duplicates — same or fuzzy-similar
  name anywhere, or a pin within 2 km (`nearby_resorts`) — and a same-name
  resort in the same region is refused. A created row is stamped
  `geocode_source=IMPORT`, `needs_review=True` (a book's coordinate is data,
  not a placement) and pinned through `set_resort_pin`. Like a map-editor
  creation it exists only in that database until `dump_resorts_sheet`
  carries it into `resorts.tsv`.
- **Retiring and restoring** (SNOW-1404). `retire_resort` takes a `reason`
  (`NOT_A_SKI_RESORT`, `DUPLICATE`, `CLOSED`, `OTHER`) and an optional
  `note`; `restore_resort` clears all three columns. The same preview /
  `expected_updated_at` / `source` / `LogEntry` shape as an update, and a
  preview says how many favourites hold the resort (they are kept either
  way). Re-retiring for the same reason keeps the original `retired_at`.
  Every tool reads `Resort.all_objects`, so a retired resort is found by
  `get_resort` (which reports `retired_at`, `retired_reason` and
  `retired_note`) and can still be corrected; `find_resorts` lists live
  ones unless passed `retired: retired | all`; `create_resort` lists a
  retired duplicate with its reason and points a same-region namesake at
  `restore_resort`.
- **Downstream.** Nothing else to run: the search pool's cache key moves
  with `updated_at` and the live row count, and `mirror_reference_data`
  copies the edit — a retirement included, as fields — into the
  reference-data service within the hour.

### Place tools

`create_place` and `remove_place` live in `apps/mcp_server/place_tools.py`
(SNOW-1608, [why](decisions/a-place-is-listed-before-it-is-curated.md)). A
place is a `Location` of kind `VILLAGE` with `listed` set that nothing
curates: public and searchable, but it buys no weather fetch.

- **Creating.** `name`, `latitude`, `longitude`, `country` (ISO alpha-2),
  `source` and `commit`. The region is `region_for_point`'s; a point in no
  region, or in a region of another country, is refused. The preview lists
  resorts within 2 km and places of the same name, for the operator to
  judge; neither is refused.
- **Removing.** `short_id`, `source` and `commit`. Clears `listed` and never
  deletes the row, so a reader who saved the place keeps it as their own
  pin. A place a resort now pins is refused, naming `retire_resort`.
- **Curating.** `create_resort` with `place` (a short id) and no coordinate
  makes that very row the resort's pin (`set_resort_pin(place=…)`): it is
  then fetched, and search, its sheet and its savers show the resort.
- Both writes are audited as `resort_tools` writes are: one admin `LogEntry`
  against the staff account (on the `Location`), with the source, plus a
  `WARNING` line carrying ids only.

**Reviewing the bulk import** (SNOW-1609,
[why](decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md)).
`import_place_candidates` loads the villages built from OpenStreetMap into
`PlaceCandidate`; three tools review them a region at a time.

- **`next_place_candidates`** — `region_id` (micro `CH-4115`, sub `CH-41` or
  major `CH-4`) and an optional `limit` (50, at most 200). Read-only.
  Returns the pending candidates, each with `nearest_lift` ("No lift mapped
  within 10 km" when none), `match_score`, `band`, `band_label` ("Likely
  already Verbier", "Possibly Saas-Fee", "New"), `match_reason` and a
  `default_action` (drop for Likely, approve otherwise), and the counts
  `remaining` and `excluded`.
- **`list_excluded_place_candidates`** — the same arguments; the candidates
  scored 90+ against a resort, left out of the batches.
- **`review_place_candidates`** — `decisions` (a list of `{osm_id, action:
  approve | rename | drop, name?, override?}`), `source` and `commit`. An
  approval or rename lists the place through `create_place`'s helper
  (`_list_place`), with the region check, the candidate's `osm_id` and
  `alt_names`, and one `LogEntry` on the new `Location`; a drop records a
  `LogEntry` on the candidate. A candidate already approved or dropped is
  refused, and so is one matched to a resort unless its decision carries
  `override: true`. A commit re-reads the batch under `select_for_update` and
  checks it again, so a row another commit has decided meanwhile is refused.
  Refused rows are listed with their reason; the rest go ahead, in one
  transaction. `remove_place` on an imported place drops its candidate, so a
  refresh never lists it again.

**Reviewing readers' suggestions** (SNOW-1610,
[why](decisions/place-suggestions-are-unchecked-until-staff-check-them.md)).
A signed-in reader suggests a place's lifts, base or top lift height,
website or why it matters from its sheet, or says it is not a ski village;
the suggestion shows at once as unchecked. Three tools decide them, through
`apps.locations.services.place_suggestions` as the admin's Check and Reject
actions do.

- **`list_place_suggestions`** — an optional `status` (`open`, the default;
  `checked`; `rejected`) and `limit`. Read-only. Each row has its
  `suggestion_id`, `place`, `short_id`, `field` and `fact`, `value` as the
  sheet shows it, `source`, `sender` (the account's email; staff only) and
  `status`.
- **`check_place_suggestion`** — `suggestion_id`, `source` and `commit`.
  The preview says what the sheet will show ("From skiers · checked",
  Described lit for a first fact; for a removal, that the place leaves
  search and the map, and how many readers keep it as a pin). Refused when
  the fact already has a checked value, the place is now a resort or has
  been removed, or the suggestion is decided. A checked removal clears
  `listed` through `unlist_place`, the step `remove_place` takes.
- **`reject_place_suggestion`** — the same arguments. The suggestion leaves
  the sheet and its sender is emailed; the `source` is recorded, never sent.
- Each decision records one `LogEntry` on the suggestion against the staff
  account, with the source; a checked removal records one on the place too.

### Running commands

`list_runnable_commands`, `run_command` and `get_command_task` live in
`apps/mcp_server/command_tools.py`; the rules are
`apps/core/remote_commands.py`'s. A command is offered only when its class
sets `mcp_runnable = True` (`RegisteredCommand`, off by default — the
attribute is the allow-list, pinned by
`tests/core/test_command_register_guard.py`).

- **It returns at once.** `run_command` never runs the command in the web
  request: it queues one `run_command_task` and returns the task id.
  A long request would hold one of the web service's four threads, and a
  restart during it would leave the run's register row `RUNNING` for ever.
- **No worker, no run.** Where the task backend is `ImmediateBackend` —
  staging, dev and test — an enqueue would run inline, so `run_command`
  refuses and says to use a shell (Hugo, 2026-11-01).
  `list_runnable_commands` says so in `worker_available`.
- **Every argument is deliberate.** `command`, `commit` (no default) and
  `reason` (at most 500 characters) are required; `arguments` is a list of
  command-line tokens. `--commit` inside `arguments` is refused — a write
  is always the separate `commit: true`. The tokens are parsed with the
  command's own parser before anything is queued.
- **Nothing outside the command.** `--settings`, `--pythonpath` and every
  option that names a server file (`DENIED_OPTIONS`: `--file`,
  `--manifest`, `--archive`, `--local-mirror`, …) are refused, compared
  after parsing so an abbreviation is caught too.
- **One at a time.** A command with a `RUNNING` register row younger than
  six hours, from any caller, or a `run_command` task still queued for it,
  is not started again. The check and the enqueue run under a 30-second
  per-command `Lease`, so two requests arriving together cannot both pass
  it; the second is refused as already queued (SNOW-1490).
- **Recorded.** The run is a `CommandRun` row with `invoked_via=MCP`, the
  staff account as operator, the reason and the task id; a run it starts
  through `call_command` keeps `CALL_COMMAND`. The enqueue is a `WARNING`
  log line. The task re-checks the attribute before running, so a command
  that lost it in a deploy between queueing and running is refused, and a
  command's `sys.exit` fails the task rather than the worker.

Opt a command in only if it finishes in minutes: the worker that runs it
is the one that sends email. A job over thousands of rows enqueues a task
per row and returns (AGENTS.md management-command rule 7).

**Served at `POST /api/ops/mcp/`** (and `/api/ops/mcp`), by
`apps.mcp_server.views.ops_mcp_endpoint`: the same `@mcp_endpoint`
authentication, and then a `403` (`{"error": "forbidden"}`, no challenge)
for an account that is not staff — the token is good, and a 401 would only
send the client round the OAuth dance again. It is a sibling of `/api/mcp/`,
never beneath it: django-oauth-toolkit accepts a token at any URL under its
`resource`, so a public-catalogue token would otherwise open the ops server.
Connect it in Claude as a second custom connector,
`https://<host>/api/ops/mcp/`; the OAuth flow binds that connection's
tokens to the ops URL.

## Error codes

Standard JSON-RPC 2.0 reserved codes (`apps/mcp_server/protocol.py`):

| Code | Meaning | When |
|------|---------|------|
| `-32700` | Parse error | Request body isn't valid JSON. |
| `-32600` | Invalid Request | Not a JSON object, wrong/missing `jsonrpc`, missing `method`. |
| `-32601` | Method not found | Unrecognised top-level JSON-RPC method (e.g. `prompts/list`). |
| `-32002` | Resource not found | `resources/read` of a URI no view holds (MCP's code, not a JSON-RPC reserved one). |
| `-32602` | Invalid params | `params`/`arguments` not an object, or `tools/call` names an unregistered tool. |
| `-32603` | Internal error | An unhandled exception in a method handler — logged server-side, generic message to the client. |

A **domain-level** tool failure (unknown `region_id`, malformed date, bad
`min_rating`) is *not* a JSON-RPC error — `tools/call` still returns a
normal `result` envelope with `isError: true` and a human-readable
`content` message, per the MCP convention that a tool's own failure is a
successfully-routed call the tool couldn't satisfy.

## Pointing a client at it

**Claude.ai / Claude Desktop / Claude Code:** add the deployed
`https://<host>/api/mcp/` URL as a custom connector. Claude's first call
gets the 401 above, follows `resource_metadata` to the discovery
documents, registers (CIMD, or DCR as the fallback), and opens Snowdesk's
sign-in and consent page in the browser. After Allow, tools work. Locally,
put the dev server behind a tunnel (`ngrok http 8000`) and add the tunnel
URL — Claude's hosted apps cannot reach `localhost`. Details in
[`docs/oauth.md`](oauth.md#testing).

**MCP Inspector** (local smoke test) runs the same OAuth flow:

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP: http://localhost:8000/api/mcp/
```

**curl**, three-request smoke test. Mint a token first — the command
prints it once:

```bash
TOKEN=$(uv run python manage.py mint_mcp_token --username you@example.com \
    --resource http://localhost:8000/api/mcp/ --commit -v 0)

curl -s -X POST http://localhost:8000/api/mcp/ \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"0.0.1"}}}'

curl -s -X POST http://localhost:8000/api/mcp/ \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

curl -s -X POST http://localhost:8000/api/mcp/ \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"search_regions","arguments":{"query":"Verbier"}}}'
```

Without the header each call is a `401` carrying the `WWW-Authenticate`
challenge.

## Known v1 limitations

* **Language-pair aliasing is curated, not exhaustive.** Fuzzy matching
  handles accents, typos, punctuation, and whitespace, but not name pairs
  that share almost no letters (`Sion` (fr) vs `Sitten` (de), `Loèche`
  (fr) vs `Leuk` (de)). `regions.RegionAlias` (SNOW-409) closes this gap
  with a hand-curated `(region, alias_text)` table — `search_places` folds
  its rows into the candidate pool alongside `MicroRegion`/`MajorRegion`/
  `Resort` names (`apps/mcp_server/resolvers.py::_build_candidate_pool`). Only
  ~10 rows are seeded so far (see `apps/regions/fixtures/region_aliases.json`)
  — each was verified against the committed EAWS fixtures before being
  added, so coverage is intentionally narrow rather than guessed. A query
  with no curated alias and no letter overlap with the canonical name
  (e.g. `Coire` for `Chur`) still returns no match; add a row to the
  fixture as usage surfaces more of these.
* **Major-region representative.** A `search_regions` hit on a
  `MajorRegion` name (e.g. "Wallis"/"Valais") resolves to one
  alphabetically-first child `MicroRegion`'s `region_id` — a best-effort
  representative for major regions with multiple children, since a major
  region has no bulletin page of its own.
* **Resources are views and docs only.** Reference data (`list_regions`,
  `region_info`) is exposed as `tools/call` methods, not as MCP resources;
  `resources/list` holds the MCP Apps `ui://` views and the `docs://` docs.

## See also

* [`docs/oauth.md`](oauth.md) — the OAuth 2.1 authorization server (mcp-auth)
  the endpoints' bearer tokens come from.
* [`docs/telemetry-pipeline.md`](telemetry-pipeline.md) — the other
  CSRF-exempt, rate-limited, stateless JSON POST endpoint in this
  codebase; `mcp_endpoint` mirrors its shape.
* [`docs/compressed-views-rating-rule.md`](compressed-views-rating-rule.md)
  — the peak (`max_rating`) semantics `get_danger_history` reads.
* [`docs/map-and-api.md`](map-and-api.md) — the GET JSON/GeoJSON API this
  server composes on top of.
