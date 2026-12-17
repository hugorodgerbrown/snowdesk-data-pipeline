---
name: albina-reads-the-eaws-feed
description: ALBINA reads the EAWS feed (eaws_bulletins, ALBINA_REGIONS, Austria and northern Italy, ALBINA_SERVICE_LINKS, day-after file)
status: current
last-reviewed: 2026-12-13
---

# ALBINA reads the EAWS feed, not the EUREGIO CDN

**Decision.** SNOW-1458 (13 Dec 2026). The ALBINA source reads
`https://static.avalanche.report/eaws_bulletins/{date}/{date}-{region}.json`,
one `{"bulletins": [...]}` file per date and region, for the fourteen regions
in `ALBINA_REGIONS`: every Austrian state service (AT-02 to AT-08) and every
northern-Italian one (IT-21, IT-23, IT-25, IT-32-BZ, IT-32-TN, IT-34, IT-36).
Until then it read `static.avalanche.report/bulletins/{date}/{date}_{region}_en_CAAMLv6.json`
for the EUREGIO three only, and the rest of Austria and Italy showed no
bulletin. The provider stays one `Bulletin.Source`, `ALBINA`, labelled
"ALBINA (Austria/Italy)"; each bulletin is credited to the service that wrote
it.

**Why.**

- **One feed already carries them all.** avalanche.report publishes every
  Austrian and northern-Italian service's bulletin in CAAML v6, in the shape
  the EUREGIO files had. Reading it is a URL and a region list, not a new
  provider with its own fetcher, translator and adapter.
- **The old host is gone.** `static.avalanche.report/bulletins` now redirects
  to the website, so the EUREGIO three needed the switch anyway.
- **One source, many services.** A new `Bulletin.Source` per service would
  multiply choices, migrations and adapters for bulletins with one shape. The
  service is a credit, not a source: `source.provider` in the payload names
  it, and `ALBINA_SERVICE_LINKS` (`apps/public/bulletin_panels.py`) holds the
  same name and website by major region, so the Source cell and the JSON-LD
  `sourceOrganization` read the same whatever the payload carries.

**Consequences.**

- A file holds the bulletins valid on its date, so the evening bulletin for
  tomorrow is in tomorrow's file. `iter_albina` reads the day after its
  window; the `issued_at` window still decides what is kept.
- AINEVA's validity runs from 23:00Z (midnight in Italy), not 16:00Z.
  Sentinel `albina/E-aineva-split-day-highlights` holds one.
- Only the services that write in ALBINA itself (AT-02, AT-07, IT-32-BZ,
  IT-32-TN) have a PDF on avalanche.report; `albina_pdf_url` returns `""`
  for the rest.
- Some services send a top-level `highlights`, the day's key message; render
  model v12 carries it as `prose.highlights`.
- When a service splits a region (Lower Austria and Styria on 1 Aug 2026),
  the retired region stays in the fixtures, because ratings and resorts point
  at it, and the builders draw each region from its outline in force
  (`current_features`). `bulletin_coverage` does not expect a split region.
- Licensing: every service publishes under CC BY 4.0 through avalanche.report;
  the terms and colophon say so.
