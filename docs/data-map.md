---
name: data-map
description: Data map of what we fetch and store (regions, resorts, weather, snow); data-map.yaml, render-data-map, ontology sync
status: current
last-reviewed: 2027-01-01
---

# Data map

![What Snowdesk fetches and stores](img/data-map.svg)

One picture of the data behind regions, resorts and weather. It is drawn as a metro
map: one line per feed (avalanche bulletins and regions, resorts and places, weather
forecasts, measured snow), each running from its source, through the job that fetches
it, into the ingest tables and then the Snowdesk tables, to what reads it. A black bar
joins two tables where one points at the other: every bar ends at the resorts line,
because every weather row, region centre and snow station's point is a `Location`.

Only bulletins, Open-Meteo forecasts and SLF measurements are fetched. Region shapes
are EAWS snapshots in `apps/regions/fixtures/`, loaded on deploy; resorts and their
points are curated in the sheets under `apps/regions/data/` and `apps/locations/data/`.

## One registry, checked three ways

[`docs/data-map.yaml`](data-map.yaml) is the registry: the lines, their stations, the
tables on each with what one row is and how long it is kept, the links, and the stored
models left off on purpose (`not_on_map`, each with a reason). Its header comment
states every key. Hugo asked for the map to stay in sync with the ontology
(1 Jan 2027); [`tests/bin/test_render_data_map.py`](../tests/bin/test_render_data_map.py)
fails when:

- **the models move:** a concrete model in `apps.regions`, `apps.locations`,
  `apps.weather`, `apps.bulletins` or `apps.ingest` is neither a table on a line nor
  in `not_on_map`, or the registry names a model that is gone;
- **the ontology moves:** a table on the map is named nowhere in
  [`docs/ontology.yaml`](ontology.yaml), or a concept coded as a model in one of those
  apps is missing from the map, or a link's `rel` is not a relation of its concept
  that names the table it points at; the ontology must also parse without bogus keys,
  since an unquoted comma inside `rel: {…}` silently splits a relation;
- **the picture moves:** `docs/img/data-map.svg` is not exactly what
  `bin/render-data-map` draws from the registry.

So a PR that adds a stored model in those apps, or renames one, edits the registry
and the ontology in the same change.

## Redrawing it

    uv run python bin/render-data-map --svg     # rewrite docs/img/data-map.svg
    uv run python bin/render-data-map --check   # exit 1 if it is stale

The artifact at <https://claude.ai/artifact/U9yQJhJZhmvVY9wU7RPZZh> is the same
diagram with a table per line and live row counts:

    uv run python bin/render-data-map --html /tmp/data-map.html \
        --counts /tmp/counts.json

`counts.json` is filled by hand from the production ops tools (`ingest_status`,
`bulletin_coverage`, `location_estate_health`, `weather_freshness`,
`storm_grid_forecast`, `find_resorts`); its shape is in the script's header. The page
is never committed, because its counts go stale.
