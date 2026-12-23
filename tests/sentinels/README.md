# Sentinel Bulletins

This directory contains **thirteen hand-picked "sentinel" bulletin artefacts** — five
each from SLF and ALBINA and three from Météo-France — that each illustrate a
distinct structural variant.  They exist to:

1. Give developers concrete examples of each variant when reading or extending the
   parsers and render model.
2. Act as a regression harness: `test_sentinel_round_trip.py` verifies that every
   `source.json` passes through `build_render_model()` without raising, and that
   every MF `source.xml` round-trips through `parse_dpbra_xml()` back to its
   committed `source.json`.

---

## Variant taxonomy

| Label | Short name | What makes it that variant |
|---|---|---|
| **A** | single-level / single-problem | One danger rating covering all elevations; one active problem type. |
| **B** | structurally enhanced single rating | A single rating that carries additional structure indicating heightened complexity — but not two fully independent ratings with separate elevation bands. |
| **C** | complex — split + multi-problem | Bulletin complexity expressed through both a structural split (time-period or elevation) *and* at least two distinct avalanche problem types. |

### Source-specific expression of variants

Each upstream source uses its own schema idioms to represent the same real-world
complexity.  The abstract labels above map onto source-specific signals as follows:

| Variant | SLF | ALBINA | Météo-France |
|---|---|---|---|
| **B** | One `dangerRating` with `customData.CH.subdivision: plus` — the rating sits at the upper boundary of its band (approaching the next level).  No second rating with a separate elevation range. | Two `dangerRating` entries with different `elevation` bounds and the same `validTimePeriod`. | Two `dangerRating` entries: `RISQUE1` below `ALTITUDE` and `RISQUE2` above — an explicit altitude-split in the XML. |
| **C** | `dangerRatings` that differ between `earlier` and `later` `validTimePeriod` values, plus two distinct `problemType` values across the `avalancheProblems` list. | `dangerRatings` that differ between `earlier` and `later` `validTimePeriod` values, plus two distinct `problemType` values across the `avalancheProblems` list. | `RISQUE1` ≠ `RISQUE2` (elevation split) *plus* both `SAT1` and `SAT2` set (two distinct problem types).  DPBRA does not use time-period splits — MF expresses C-equivalent complexity via elevation + multi-problem rather than time + multi-problem. |

### SLF's two export shapes: aggregated and per-region

SLF's sentinels come in two kinds, because SLF publish in two shapes
(SNOW-900, SNOW-998):

| Kind | Sentinels | What it is |
|---|---|---|
| **aggregated** | A, B, C | The 2025/26 export: one bulletin per danger area, so one `bulletinID` covers many micro-regions (A, B and C carry 93, 65 and 13). The whole stored history is this shape and is never re-ingested. |
| **per-region** | D, E | The 2026/27 export: one bulletin per micro-region, about 149 per issue, each with its own `bulletinID` and the new `customData.CH.weather` block. From SLF's preview sample (`samples/slf-2026-27-preview`, commit `44695ba0`). |

D (`D-per-region-single-problem`, moderate, one problem) and E
(`E-per-region-two-problems`, considerable, two problems) are graded by
problem count rather than A/B/C's structure, because every bulletin in the
sample is a single `all_day` rating. `tests/ingest/normalise/test_slf.py`
asserts which kind each sentinel is.

**Not a sentinel: `slf/per-region-slice.ndjson`.** Twelve bulletins from the
same sample (D and E among them, four moderate and eight considerable), one
per line in the `slf_archive.ndjson` format. It is the fixture for the
end-to-end `fetch_bulletins --local-mirror` test and for the per-region
storage figures `bin/measure-slf-sentinels` prints, because one bulletin
cannot show what a page of them does. It is ~200 KB against the 8.9 MB the
whole sample would be. No collector reads it: they glob `*/*/source.json`.
The sample's GeoJSON variant (`slf-v5-bulletins.geojson.json`) is not used
anywhere — its geometry is a five-point bounding box per region, not an
outline.

**Not a sentinel: `slf/tendency-sample.ndjson`.** Three of SLF's tendency
bulletins from the single-bulletin endpoint (published 23 Dec 2026, valid
24 Dec 16:00 → 25 Dec 16:00), one per line: one with one avalanche problem,
one with two, and a real entry with its `dangerRatings` and
`avalancheProblems` removed, since that day's feed had no unrated region.
The fixture for `read_slf_tendency`, `ingest_slf_tendencies` and the
`fetch_bulletins` tendency step (SNOW-999). No collector reads it.

**Practical consequence:** when reading or writing parser code, do not assume
"variant C = time split".  For MF bulletins, the equivalent structural complexity
is expressed entirely through elevation bands and problem-type slots.

---

## Directory layout

```
tests/sentinels/
  README.md                               ← this file
  fidelity.py                             ← the rendered/excluded path table (see below)
  test_sentinel_round_trip.py             ← parametrised smoke test
  test_fidelity.py                        ← every rendered path reaches the page
  test_fidelity_lint.py                   ← unit tests for the table's helpers
  slf/
    A-single-level/
      source.json    ← raw CAAML bulletin record (as stored in ndjson archive)
      README.md      ← bulletinID, date, region, variant justification, how to spot-check
    B-subdivision-plus/   (same shape)
    C-split-day-multi-problem/   (same shape)
    D-per-region-single-problem/   (same shape; 2026/27 per-region export)
    E-per-region-two-problems/     (same shape; 2026/27 per-region export)
    per-region-slice.ndjson   ← NOT a sentinel: twelve per-region bulletins, see above
    tendency-sample.ndjson    ← NOT a sentinel: three tendency bulletins, see above
    new-format-preview/   ← NOT a sentinel: SLF 2026/27 schema fragment, no source.json
  albina/
    A-single-level/   (same shape as slf/)
    B-elevation-band-split/
    C-split-day-multi-problem/
    D-salzburg-service/              (EAWS feed; a service beyond EUREGIO)
    E-aineva-split-day-highlights/   (EAWS feed; AINEVA, 23:00Z, key message)
  meteofrance/
    A-single-level/
      source.xml     ← raw DPBRA XML from Météo-France
      source.json    ← output of parse_dpbra_xml(source.xml) at commit time
      source.pdf     ← PDF published by Météo-France
      README.md
    B-elevation-band-split/   (same shape)
    C-elevation-split-multi-problem/   (elevation + multi-problem; MF has no time splits)
```

Only the Météo-France sentinels carry a `source.pdf`. Neither SLF nor ALBINA
publishes a stable archive-PDF URL (each `A-single-level/README.md` records
what was tried), so those directories hold `source.json` and `README.md` only.
Every collector globs `*/*/source.json`, which is why `slf/new-format-preview/`
— reference material for the SNOW-900 changeover — is never collected.

---

## Source origins

| Source | Archive file | Extraction method |
|---|---|---|
| SLF (A–C) | `apps/bulletins/local_mirrors/slf_archive.ndjson` | grep by `bulletinID` |
| SLF (D, E, slice) | `slf-v5-bulletins.json` on `samples/slf-2026-27-preview` (commit `44695ba0`) | the array entry for one `regionID`, copied verbatim |
| ALBINA (A–C) | `apps/bulletins/local_mirrors/albina_archive.ndjson` | grep by `bulletinID` |
| ALBINA (D, E) | the EAWS feed, `static.avalanche.report/eaws_bulletins/{date}/{date}-{region}.json` (SNOW-1458) | the `bulletins[]` entry for one `bulletinID`, keys sorted |
| Météo-France | `docs/research/meteofrance/bulletins-2026-05-18/massif-NNN.xml` | copied directly; `source.json` generated by `parse_dpbra_xml()` |

---

## How to add a new sentinel

1. Identify the bulletin in the relevant ndjson archive (or obtain the upstream
   XML for MF).
2. Create a new subdirectory under the appropriate source folder using the naming
   convention `{Variant}-{slug}` (e.g. `D-avalanche-cycle`).
3. Add `source.json` (and `source.xml` plus `source.pdf` for MF) and `README.md`
   following the pattern of an existing sentinel.
4. The smoke test in `test_sentinel_round_trip.py` is fully parametrised — it will
   automatically pick up the new `source.json` and `source.xml` without any code
   change.
5. Run `uv run tox -e test -- tests/sentinels/` and `uv run tox -e fidelity-lint`
   to confirm the new sentinel passes before committing. If it carries a field
   no existing sentinel does, the fidelity guard will fail until that field is
   classified — see "The fidelity contract" below.

---

## The fidelity contract (SNOW-671)

Snowdesk claims to show the provider's bulletin in full rather than a
simplified subset — follow the source link and you find the same data. The
sentinels are where that claim is enforced, because they are the committed,
graded, per-provider payloads the project already treats as canonical.

`tests/sentinels/fidelity.py` holds one row for **every dotted path in every
sentinel**. A path is either:

- **rendered** — it reaches a reader, and the row carries a *probe* saying how
  to recognise its value on the page plus the *surface* it lands on; or
- **excluded** — no surface shows it, and the row carries a written *reason*.

Two checks run against that table, deliberately split:

| Check | Asks | Needs | Runs in |
|---|---|---|---|
| `bin/fidelity-lint` | Is every path classified? Does every exclusion have a reason? Are any rows stale? | Nothing — pure JSON and Python | `tox -e fidelity-lint`, in the `lint-guards` CI matrix |
| `test_fidelity.py` | Does each rendered path's value actually reach the page? | Django, a DB, the whole template stack | `tox -e test` |

The first catches a provider adding a field; the second catches a template
refactor dropping one. `fidelity.py` therefore imports **nothing** from Django
or `apps/` — a test asserts this, because breaking it would pass locally and
fail in CI.

### The exclusion list is the point

A field no surface shows is a decision, and the table's job is that somebody
had to write the decision down. Review the whole list cold with:

```bash
bin/fidelity-lint --show-exclusions
```

A reason should say what a reader loses and why that is acceptable — not
restate the field name. Where the value does reach a reader under another
path's name, set `duplicate_of` to that path; the "excluded paths stay off the
page" check then skips the row, because the value legitimately does appear.

### Provider scoping

A table key may be scoped as `"<provider>:<path>"`, which wins over the bare
path for that provider's sentinels. This is not a convenience — the same CAAML
field can be a different kind of thing depending on who sent it.
`tendency[].highlights` is forecaster prose from ALBINA and the French name of
a danger level from Météo-France, and one shared row would have to lie about
one of them.

### When the guard fails

- **"unclassified CAAML path"** — a sentinel gained a field. Decide: add it to
  `RENDERED` with a probe, or to `EXCLUDED` with a reason. This failing is the
  feature.
- **"declared rendered but no representation was found"** — either a surface
  stopped rendering the field, which is the regression the guard exists to
  catch, or the field moved and its probe needs updating.
- **"stale row"** — the payload moved and the table didn't. Delete the row.

### Adding a sentinel

Step 5 of the procedure above covers this: a new `source.json` with a field no
existing sentinel carries will fail `bin/fidelity-lint` until it is classified.
Run `uv run tox -e fidelity-lint` alongside `tox -e test`.
