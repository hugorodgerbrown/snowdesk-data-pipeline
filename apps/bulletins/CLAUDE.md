# Bulletin providers

Three providers, one canonical storage shape (CAAML v6 JSON); all fetched
via the `fetch_bulletins` command.

- **SLF** (`apps/bulletins/services/slf_fetcher.py`) — paginated CAAML list API,
  no auth, no date filter:
  `https://aws.slf.ch/api/bulletin-list/caaml/{lang}/json?limit={n}&offset={n}`.
  Only roughly reverse-chronological (an issue can trail a newer one by
  about a day and a half), so the pipeline pages until it is two days past
  the start-date boundary. `limit` counts issues, about 2.3 MB each in
  2026/27; the walk asks for 2, then doubles up to 50 (SNOW-1567). The base is `settings.SLF_API_BASE_URL`; a non-empty
  `SLF_API_LEGACY_URL` overrides it for every fetch (SNOW-900), and the
  CAAML shape is detected per response, never assumed from the URL
  (`detect_caaml_shape`, in `apps/ingest/normalise/slf.py`;
  [why](docs/decisions/the-slf-caaml-shape-is-detected-not-assumed-from-the-url.md)).
  Historical depth limits: [`docs/slf-api-history.md`](docs/slf-api-history.md).
  From 2026/27 SLF publish **one bulletin per micro-region** (~149 an issue,
  about six 50-bulletin pages a day) and both shapes ingest side by side
  with no format branch (SNOW-998). A `bulletinID` repeated within one walk
  is a counted duplicate when identical (paging overlap) and
  `SlfConflictingBulletinIdError` — a failed run — when it differs.
  Per-season storage figures: `bin/measure-slf-sentinels`.
  SLF's **tendency bulletin** (published 16:00, valid 16:00 the next day →
  16:00 the day after) is served only by the single-bulletin endpoint,
  `https://aws.slf.ch/api/bulletin/caaml/{lang}/json?activeAt={instant}`
  (`settings.SLF_API_BULLETIN_URL`, read by `fetch_active_bulletins`).
  Every SLF run asks it for now + 24 h after the walk and stores the
  tendencies in `SourceTendency`, never as bulletins (SNOW-999,
  [why](docs/decisions/a-tendency-is-not-a-bulletin.md)); skipped for a
  past window, `--local-mirror` and the legacy pin. Fixture:
  `tests/sentinels/slf/tendency-sample.ndjson`.
- **ALBINA** (`apps/bulletins/services/albina_fetcher.py`) — the EAWS feed
  on the avalanche.report CDN, no auth:
  `https://static.avalanche.report/eaws_bulletins/{date}/{date}-{region}.json`,
  a `{"bulletins": [...]}` envelope of CAAML v6 bulletins. Since SNOW-1458 it
  covers every Austrian and northern-Italian warning service, fourteen
  regions in `ALBINA_REGIONS` (AT-02 to AT-08; IT-21, IT-23, IT-25,
  IT-32-BZ, IT-32-TN, IT-34, IT-36)
  ([why](docs/decisions/albina-reads-the-eaws-feed.md)). A file holds the
  bulletins valid on its date, so the walk also reads the day after its
  window, where the evening bulletin is filed. 404 means "no bulletin". Each
  bulletin names its service in `source.provider`; the page credits it from
  `ALBINA_SERVICE_LINKS` (`apps/public/bulletin_panels.py`). AINEVA's
  validity runs from 23:00Z, not 16:00Z. Only AT-02, AT-07, IT-32-BZ and
  IT-32-TN have an ALBINA PDF. The default start is at most 3 days back
  (SNOW-1566), so an off-season run does not walk every day since the last
  spring bulletin.
- **Météo-France** (`apps/bulletins/services/meteofrance_fetcher.py`,
  `apps/ingest/normalise/meteofrance/translator.py`) — DPBRA XML per massif behind an API key
  (`METEOFRANCE_API_KEY`), translated to the CAAML v6 shape that
  `upsert_bulletin` expects
  (mapping spec: [`docs/meteofrance-mapping.md`](docs/meteofrance-mapping.md)).
  The live API serves only today's issue; a past day in the window comes from
  the open-data BRA archive on data.gouv.fr, no key (SNOW-1538): the S3
  listings of the issue day before and the day itself (a morning refresh
  covers its own day; `METEOFRANCE_ARCHIVE_LIST_URL`) and their
  XML files (`METEOFRANCE_ARCHIVE_FILE_URL`), same translator, same ids. The
  PDF link comes from the same listing and lands a day late; the default
  start is capped at yesterday so each run re-reads it.

The pure normalisation each fetcher calls — response unwrapping, shape
detection, timestamp parsing, PDF URLs, the DPBRA translator, the NDJSON
archives — lives in `apps/ingest/normalise/` since SNOW-1248, and is imported
only through `apps.ingest.public`
([why](docs/decisions/ingestion-is-a-rehostable-unit.md)).

Raw bulletins from all three providers are wrapped in a GeoJSON Feature
envelope before storage — `{ type: "Feature", geometry: null, properties: {…} }`
([why](docs/decisions/geojson-feature-envelope.md)).

**Canonical payload examples** live in `tests/sentinels/` — three graded
cases (A single-level, B structurally-enhanced, C split-day multi-problem)
per provider, each with a README, enforced by a round-trip test. SLF has
two more, D and E, from the 2026/27 per-region export (A–C are the
aggregated 2025/26 shape); so does ALBINA, D (LWD Salzburg) and E (AINEVA
Lombardia), from the EAWS feed (A–C are EUREGIO only), plus `slf/per-region-slice.ndjson`, twelve
per-region bulletins that are not a sentinel but the fixture for the
end-to-end `--local-mirror` test. Read a
sentinel before reasoning about any provider's payload shape; don't trust
prose descriptions of the schema.

A full 2025/26 season for all three providers is committed under
`apps/bulletins/local_mirrors/*.ndjson` (git-tracked, one bare CAAML
bulletin per line) — written by `fetch_bulletins --stash` and the
`scripts/fetch_*_archive.py` season fetchers (Météo-France's from the BRA
archive's XML since SNOW-1539, no longer scraped from PDFs), and replayed by
the dev-mirror views. For testing
behaviour **across** days, load the *golden week* from it with
`seed_test_week --commit`: seven consecutive real days, all three providers,
morning and evening issues, a real danger swing
([`docs/decisions/golden-week-derived-not-committed.md`](docs/decisions/golden-week-derived-not-committed.md)).
Don't replay sentinels onto a shared date to simulate a day — that manufactures
region overlaps that cannot occur upstream.

Relative links above are written from the repo root.
