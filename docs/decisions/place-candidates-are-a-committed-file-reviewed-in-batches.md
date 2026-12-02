---
name: place-candidates-are-a-committed-file-reviewed-in-batches
description: PlaceCandidate import from OSM and GeoNames — place_candidates.tsv, score bands, review_place_candidates, map review (?edit=places), osm_id
status: current
last-reviewed: 2026-12-02
---

# Place candidates are a committed file, reviewed in batches

SNOW-1609. Builds on
[a place is listed before it is curated](a-place-is-listed-before-it-is-curated.md).

## Decision

**The villages come from a committed file, not a live query.**
`build_place_candidates` reads OpenStreetMap through Overpass (towns,
villages and hamlets; aerialway lines and stations; `landuse=winter_sports`
areas and `site=piste` relations) and the GeoNames per-country dumps, and
writes `apps/locations/data/place_candidates.tsv`. The file is committed,
as `locations.tsv` is, and `import_place_candidates` loads it on each
environment into `PlaceCandidate`, the review queue.

**The extent is the avalanche regions.** The builder queries Overpass by
each `SubRegion`'s bounding box (tiled above 1°) for the countries asked
for, and keeps only settlements `regions_for_points` places in one of that
country's `MicroRegion` rows.

**The selection rule**, settled with Hugo on 1 Dec 2026: a town or village
within 2 km of a lift (an aerialway line or station) or a mapped ski area,
or a hamlet with an aerialway station within 500 m. Each candidate carries
its nearest station within 10 km, whatever qualified it.

**Only lifts that serve skiing count** (2 Dec 2026). The first real build
gave 3,501 candidates, many of them towns such as Bregenz, Locarno and
Kriens that a city or valley cable car qualified. So a cable car or gondola
counts only where its line comes within 1 km of a ski area or of another
lift, and a station only where it is within 100 m of a lift that counts
(`skiing_lifts`). Every other aerialway kind always counts.

**Alternate names** are OSM's `alt_name` and `name:*` tags, merged with the
names of the GeoNames populated place of the same name within about 1 km.
Links, short codes, names under three characters, names outside the
Latin script and names with no capital letter are dropped. The last are
GeoNames romanisations of other scripts, such as the pinyin "a er shan lu
sheng an dong" for St. Anton. They land on the place as `Location.alt_names`,
search matches them (`alt` in `/api/places.json`), and a row still shows and
ranks by its name.

**Each candidate is scored against our resorts**, 0–100, with the reason in
words (`place_candidates.match_score`). Name similarity — exact, one name
containing the other, or a shared word, accent-folded and with every
"saint" one word — is weighed with the distance to the resort's pin and its
`ResortLocation` points within 5 km. A resort with no point is compared by
name alone, capped at 80. The bands:

| Score | Band | In a batch |
|---|---|---|
| 90–100 | Matched | Left out; `list_excluded_place_candidates` lists it |
| 60–89 | Likely already <resort> | Defaults to drop |
| 25–59 | Possibly <resort> | Defaults to approve |
| 0–24 | New | Defaults to approve |

**Staff review a region at a time, from chat.** `next_place_candidates`
returns about fifty pending candidates for a micro-, sub- or major region;
`review_place_candidates` approves, renames or drops each, preview then
commit, re-planned under a row lock so a concurrent or retried commit
refuses a row rather than failing the batch. An approval lists the place
through the same helper `create_place` uses, with its `osm_id` and
`alt_names`. A drop is for good: `override: true` approves a resort match,
never a dropped candidate. **Removing an imported place drops its
candidate**: `remove_place` sets the approved candidate to dropped in the
same transaction, so a refresh never lists it again.

**The import never undoes a decision.** It upserts by `osm_id`. A pending
candidate takes the file's values and is scored again, so a resort added
since moves it. A dropped one stays dropped. An approved one keeps its
status; its place takes the new point (through `Location.move_to`) and
alternate names, and keeps a staff rename. A point in no region is skipped
and counted.

## Review on the map

SNOW-1616. **The map is now the main review surface; the chat tools
remain.** A superuser opening `/map/?edit=places` sees every candidate still
to decide as a dot coloured by band (New, Possibly, Likely; 90+ left out),
from z9, with a leader line to its matched resort's pin when that resort has
one. Tapping a dot opens an object sheet with Approve, Rename and Drop, one
click each (a deliberate exception to design rule 5,
[recorded](../design-system.md)); a decision takes the dot off the map and
an Undo shows for six seconds. The editors' bar counts what is left,
approved and dropped.

**One workflow behind both surfaces.** The review moved out of
`apps/mcp_server/place_tools.py` into
`apps/locations/services/place_review.py`, so the map never imports
`apps.mcp_server`. The chat tools turn its `PlaceReviewError` into their
`ToolError` and answer as before; each write's audit names the surface it
came through ("via the ops MCP server", "via the map editor"). The map adds
an **undo** the chat tools never had: undoing an approval takes the place off
the list through `unlist_place` (the row is kept for any reader who saved
it) and releases its `osm_id`, so the candidate can be approved again;
undoing a drop makes it pending. An undo of a place a resort now pins is
refused. On the map an approval always lists the candidate as its own place,
never merged into its matched resort.

## Why

- **Production edits reference data from a committed file**
  ([why](reference-data-has-one-source-of-truth.md)), and `run_command`
  takes no `--file`, so the data must sit at the default path. A file also
  makes a refresh a diff a reviewer can read.
- **Both sources are keyless**, so building the file needs no provider
  credential in a cloud session
  ([why](cloud-sessions-hold-no-provider-credentials.md)).
- **The avalanche regions are the right extent.** A place is shown with its
  region's bulletin; outside every region there is nothing to show, and the
  bulletin regions already trace the mountains.
- **A score, not a yes/no.** The resort list was curated by hand and names
  villages loosely ("Nendaz" for Haute-Nendaz, "Thyon" for Thyon 2000); an
  exact-name test would list duplicates and miss near ones. Bands let the
  near-certain be left out, the likely default to drop and the rest be
  judged in seconds, with the reason in view.
- **Batches of about fifty a region** are what a person can check against a
  map in one sitting, and keep about 1,000 places a few dozen sittings.
- **`osm_id` on the place** is what lets a refresh update a place rather
  than list it twice, and what credits OpenStreetMap on its sheet ("Map
  data · OpenStreetMap").

## Consequences

- `PlaceCandidate` is per-instance operations data: never in the feeds,
  cleared by `bin/sync-staging-data`. Staging refills it with
  `import_place_candidates`. `osm_id` and `alt_names` travel with the place
  in the v1 feed and the v2 location document; a document without them
  leaves both columns alone.
- `import_place_candidates` is `mcp_runnable` and does not use
  `enqueue_each`: about 1,000 rows, no outside call, one transaction.
- The colophon credits GeoNames (CC BY 4.0) beside OpenStreetMap.
- WePowder's village list measures how complete the OSM list is; it is
  never a source.
- A place still costs no weather request, and no resort is created or
  changed by the import.
- At the time of writing the committed file holds its header row only:
  Overpass reset the connection from the cloud session that built the
  first one, so the first real build is still to run.
