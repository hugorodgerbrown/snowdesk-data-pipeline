---
name: meteofrance-mapping
description: Field-by-field DPBRA XML to CAAML JSON mapping for meteofrance_translator — bulletinID synthesis, SAT_TO_EAWS, customData.MF
status: current
last-reviewed: 2026-11-21
---

# MeteoFrance DPBRA → CAAML JSON mapping spec

**Status:** implemented — see `apps/ingest/normalise/meteofrance/translator.py`; this doc is the field-mapping reference.
**Scope:** authoritative field-by-field translation reference for the
MeteoFrance source adapter — a function that converts one DPBRA XML
document into the same CAAML JSON dict shape that SLF and ALBINA emit,
ready to feed straight into `apps/bulletins/services/slf_fetcher.py::upsert_bulletin()`.
**Source format:** Météo-France DPBRA XML
(`<BULLETINS_NEIGE_AVALANCHE>` root element with bulletin attributes on
the root itself — there is no inner `<BULLETIN>` wrapper despite the
plural element name).
**Target:** CAAML v6 JSON dict, identical in shape to the SLF and ALBINA
payloads stored in `SourceBulletin.caaml`. Provider-specific extras
go under `customData.MF` (mirroring `customData.CH` for SLF and
`customData.ALBINA` for ALBINA).
**Evidence base:** 35 live bulletins covering every active French massif
plus 1 delegated-region redirect, captured on 2026-05-18. See
[`docs/research/meteofrance/`](research/meteofrance/) for the raw XML,
the parsed catalogue (`massifs.json`), the SAT vocabulary survey
(`sat_vocabulary.md`), and a field-coverage report (`field-coverage.md`).

Tracks SNOW-177. See also the
[data-pipeline-separation discussion](https://linear.app/hugorodgerbrown/issue/SNOW-177/add-meteofrance-data-for-french-alps)
for the wider adapter-layout context.

## 1. What changes between the feeds

The three providers we now plan to consume differ along enough axes that
they justify a shared adapter contract rather than three near-duplicate
fetchers. MeteoFrance is the most divergent of the three.

| Axis | SLF | ALBINA | MeteoFrance (DPBRA) |
|---|---|---|---|
| Format | CAAML v6 JSON | CAAML v6 JSON (+ provider extras) | Custom XML — not CAAML. Translator emits CAAML v6 JSON to match the other providers. |
| Discovery | Single paginated list endpoint `?limit&offset` | Per-`(date, region)` GET on CDN; 404 = "no bulletin" | One XML per massif from `public-api.meteofrance.fr/public/DPBRA/v1/…`; regions enumerated via `liste-massifs` |
| Auth | Public, no key | Public, no key | APIM key required (`METEOFRANCE_API_KEY`) |
| Region ID scheme | Flat `CH-XXXX` | Hierarchical `AT-07-23-02` (mixed levels in one feed) | Massif names (`@MASSIF="Chablais"`) + codes from `liste-massifs.geojson` |
| Identifier | UUID in `bulletinID` | UUID in `bulletinID` | No UUID — `@ID` is an MF-internal sequence; must be synthesised |
| Time semantics | UTC, 16:00→16:00, `Z`-tagged | Same UTC + `customData.ALBINA.mainDate` for the "named" day | Naive local time (Europe/Paris); 16:00 → 18:00 next day (26h window) |
| Update cadence | ~17:00 CET; occasional 08:00 update | ~17:00 CET; `unscheduled` re-issues | One daily 16:00 issue; re-issues flagged `@AMENDEMENT="true"` |
| Languages | en/de/fr/it | en/de/it | fr only |
| Aspects | Per-problem 8-point compass | Per-problem 8-point compass | Bulletin-wide rose (`PENTE/@NE`, `@E`…) — not per-problem |
| Elevation banding | Per-problem `lowerBound`/`upperBound` | Same | Bulletin-wide split altitude (`RISQUE/@ALTITUDE`); per-problem only in prose |
| Problem vocabulary | EAWS 5-token | EAWS 5-token (+ `customData.ALBINA.avalancheType`) | MF's own 1–6 `SitAvalTyp` codes (5 problems + `no_distinct`) — lookup verified, see §5.4 |
| `avalancheSize` | Numeric attribute | Numeric attribute | Free-text prose only ("Taille 1 à 2") |
| Snowpack-stability codes | Per problem | Per problem | Absent |
| Tendency / outlook | Tendency block | Tendency block + `customData.ALBINA` extras | `RisqueJ2` numeric + prose + dated J+2 |
| Historical context | Not in feed | Not in feed | `BSH` block: 7 days of past danger, snow, weather |
| Forecast in bulletin | Not in feed | Not in feed | 3-hourly `METEO` over validity window (wind at two altitudes, ISO0, rain-snow line, weather code) |
| Snow cover | Not in feed | Not in feed | `ENNEIGEMENT`: snow depth cm at 1000/1500/2000m × N/S |
| Historical archive | Same feed | Same feed | The BRA archive on data.gouv.fr: the same XML per issue, filed by issue day (SNOW-1538) |

## 2. Translator scope

One DPBRA XML document = one CAAML JSON bulletin dict for one massif
covering one validity window. The translator is pure (no I/O, no DB):

```python
def parse_dpbra_xml(xml_bytes: bytes) -> dict[str, Any]: ...
```

The returned dict has the same top-level keys as the SLF API response —
`bulletinID`, `validTime`, `publicationTime`, `lang`, `unscheduled`,
`regions`, `dangerRatings`, `avalancheProblems`, `snowpackStructure`
(only when `<QUALITE>/<TEXTE>` is present), `avalancheActivity`,
`tendency`, `customData`. `nextUpdate` is never emitted (§5.1).
Feeding it into `upsert_bulletin(raw, run)` requires no other changes;
the existing GeoJSON-envelope wrapping, region linkage, and render-model
build all work unchanged.

Discovery, retry, and persistence are the orchestrator's job — see the
follow-up ticket for HTTP/scheduling work.

## 3. Identifier strategy

DPBRA exposes no UUID. The synthesised `bulletinID` is deterministic so
re-fetches are idempotent:

```
bulletinID = "FR-{NN}-{validity_date}-{publication_stamp}"
```

- `{NN}`: the MF integer massif ID zero-padded to two digits,
  matching the EAWS `FR-NN` region ID (1:1 mapping established by
  SNOW-179 — see `apps/regions/management/commands/build_france_fixture.py`).
  Example: massif `Chablais` (`@ID="1"`) → `FR-01`.
- `validity_date`: `@DATEVALIDITE` truncated to date in Europe/Paris.
- `publication_stamp`: `@DATEDIFFUSION` as `YYYYMMDDHHMMSS` in **UTC**.

Built by `apps/ingest/normalise/meteofrance/identity.build_bulletin_id`, which the
archive loader also uses so both ingest paths share one grammar.

The publication stamp is load-bearing, not decoration. Météo-France publishes
more than one BRA per massif per covered day — typically a previous-evening
issue and a morning refresh — so without it the day's issues collide, and SNOW-559
found that the live fetcher then silently *skipped* the second while the archive
loader silently *overwrote* one with the other. It also removes any need for an
amendment suffix: a same-day amendment carries its own `@DATEDIFFUSION`, so it
lands on its own row, with `unscheduled` recording that it was one. Full
reasoning and the measurements:
[`docs/decisions/meteofrance-bulletin-identity.md`](decisions/meteofrance-bulletin-identity.md).

`bulletinID` is globally unique by construction — the `FR-` prefix
separates MF from SLF (`CH-`) and ALBINA (`AT-…`, `IT-…`).

## 4. Timezone handling

Every `DATE*` attribute in DPBRA is naive local time in Europe/Paris. The
translator MUST localise on the way in and emit ISO-8601 UTC strings
ending in `Z` — exactly the format SLF emits, exactly what
`parse_dt()` in `apps/ingest/normalise/slf.py` expects:

```python
_PARIS = ZoneInfo("Europe/Paris")

def _parse_local_to_utc(value: str) -> str:
    """DPBRA local-time string → CAAML JSON UTC string."""
    dt = datetime.fromisoformat(value).replace(tzinfo=_PARIS).astimezone(UTC)
    return dt.isoformat().replace("+00:00", "Z")
```

(`_parse` in the tables below is shorthand for `_parse_local_to_utc`.)

The original local-time strings are preserved verbatim under
`customData.MF.rawLocalTimes` for debugging.

## 5. Field-by-field map

### 5.1 Top-level CAAML JSON

| CAAML key | DPBRA source | Transform |
|---|---|---|
| `bulletinID` | `@ID`, `@DATEVALIDITE`, `@DATEDIFFUSION` | see §3 |
| `lang` | — | constant `"fr"` |
| `validTime.startTime` | `@DATEBULLETIN` | `_parse` |
| `validTime.endTime` | `@DATEVALIDITE` | `_parse` |
| `publicationTime` | `@DATEDIFFUSION` | `_parse` |
| `nextUpdate` | — | omit key (DPBRA has no `nextUpdate` semantic; see §9 item 4 on issue cadence) |
| `unscheduled` | `@AMENDEMENT` | `xml.attrib.get("AMENDEMENT") == "true"` |

### 5.2 Regions

```python
massif_id = int(xml.attrib["ID"])
caaml["regions"] = [{
    "regionID": f"FR-{massif_id:02d}",
    "name": xml.attrib["MASSIF"],
}]
```

Each DPBRA document covers exactly one massif. The `FR-NN` ↔ MF integer
mapping is 1:1 and was established by **SNOW-179**: massif `Chablais`
(`@ID="1"`) maps to EAWS region `FR-01`, `Mercantour` (`@ID="23"`) to
`FR-23`, `Cinto-Rotondo` (`@ID="40"`) to `FR-40`, and so on. All 35
active massif IDs are already present in `apps/regions/fixtures/eaws_FR.json`
as `MicroRegion` rows, so `upsert_bulletin`'s `_get_region` lookup will
resolve them without further fixture work.

**Confirmed catalogue (2026-05-18 fetch):** 35 active massifs in three
ID bands:

- `1..23` — Alps (23 massifs, "Chablais" to "Mercantour")
- `40..41` — Corse (2 massifs)
- `64..70, 72..74` — Pyrenees (10 massifs)
- `71` — Andorre, returns `<message>` (see §7)

Full list in [`docs/research/meteofrance/massifs.json`](research/meteofrance/massifs.json).

### 5.3 Danger ratings (`dangerRatings`)

DPBRA gives a single `<RISQUE>` element with up to two stacked bands
separated by `@ALTITUDE`. Translates to one or two CAAML `dangerRatings`
entries:

```python
# Two-band case (54% of the 2026-05-18 sample)
split = int(risque.attrib["ALTITUDE"])
caaml["dangerRatings"] = [
    {
        "mainValue": _DANGER_LEVEL[int(risque.attrib["RISQUE1"])],   # "low" / "moderate" / …
        "elevation": {"upperBound": str(split)},
        "validTimePeriod": "all_day",
    },
    {
        "mainValue": _DANGER_LEVEL[int(risque.attrib["RISQUE2"])],
        "elevation": {"lowerBound": str(split)},
        "validTimePeriod": "all_day",
    },
]

# Single-band case (46%) — no @ALTITUDE / @RISQUE2
caaml["dangerRatings"] = [{
    "mainValue": _DANGER_LEVEL[int(risque.attrib["RISQUE1"])],
    "validTimePeriod": "all_day",
}]
```

`_DANGER_LEVEL` is the EAWS mapping shared with SLF/ALBINA
(1=`low`, 2=`moderate`, 3=`considerable`, 4=`high`, 5=`very_high`).

**No rating (`-1`).** Météo-France writes `RISQUE1="-1"` (and may write
`RISQUE2="-1"`) when it issues a bulletin without a danger level, as in
Queyras's issue of 4 December 2025 (`Queyras_20251204162000.xml`). The
translator maps `-1` (`_NO_RATING_LEVEL`) to CAAML `mainValue: "no_rating"`
for that band, and emits no `tendency` when `RISQUE1` is `-1`, since there is
no level today to compare `RISQUEMAXIJ2` with. Downstream, `_resolve_danger`
skips the unknown token, so a bulletin with no rated band resolves to
`no_rating` and its day rating is `NO_RATING` (SNOW-1437). Any other value
outside 1..5 is still refused with `MeteoFranceTranslationError`.

`LOC1`/`LOC2` (e.g. `<2200`, `>2200`) are decorative — `@ALTITUDE` is the
source of truth.

### 5.4 Avalanche problems (`avalancheProblems`)

DPBRA collapses problems into one `<STABILITE>` block with up to two
situation-types in `<SitAvalTyp SAT1="…" SAT2="…"/>`. Each non-empty SAT
emits one CAAML `avalancheProblems` entry:

```python
problems = []
for slot in ("SAT1", "SAT2"):
    code = sit_aval_typ.attrib.get(slot, "").strip()
    if not code:
        continue
    problem = {
        "problemType": SAT_TO_EAWS[int(code)],
        "aspects": _aspects_from_pente(pente),           # CAAML 8-letter compass list
        "validTimePeriod": "all_day",
    }
    elev = _elevation_from_prose(texte_node)
    if elev:
        problem["elevation"] = elev                       # {"upperBound": "2400"} etc.
    problems.append(problem)
caaml["avalancheProblems"] = problems
```

DPBRA encodes neither `avalancheSize` (only free-text "Taille 1 à 2" in
prose) nor `snowpackStability` — both keys are omitted from the emitted
problem dict, matching how ALBINA handles partial data.

**`SAT_TO_EAWS` lookup (verified against the MF avalanche guide 2025):**

| SAT code | MF label | EAWS token |
|---|---|---|
| 1 | Neige fraîche | `new_snow` |
| 2 | Neige ventée | `wind_slab` |
| 3 | Couche fragile persistante | `persistent_weak_layers` |
| 4 | Neige humide | `wet_snow` |
| 5 | Avalanches de fond | `gliding_snow` |
| 6 | Aucune situation avalancheuse typique prédominante | `no_distinct_avalanche_problem` |

Source: `guide-avalanche-2025-meteo-france.pdf` p.13 — the section
"Situations avalancheuses typiques" lists the six categories in this
order. The numeric code is the 1-based position in the list. Empirically
confirmed against the 2026-05-18 sample: bulletins with `SAT1=2` carry
wind-slab text ("plaques à vent"), `SAT1=4` carry wet-snow text ("neige
récente peut couler ... réchauffement diurne"), and `SAT1=6` are
late-season massifs with no dominant problem.

Cross-check during MF translator implementation: when ingesting a
peak-season day for the first time, raise on any SAT code outside
`{1..6}` so an MF feed extension doesn't ship silently. EAWS publishes a
5-problem set plus `no_distinct`; the table above covers all six MF
positions exactly.

The implementation MUST raise (not silently fall back) on unknown SAT
codes — silent fallback would mask MF feed changes. The orchestrator
catches and increments `PipelineRun.records_failed`, matching SLF/ALBINA
behaviour.

### 5.5 Aspects

`<PENTE>` carries 8 boolean attributes. One helper, applied bulletin-wide:

```python
_ASPECTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

def _aspects_from_pente(pente: Element) -> list[str]:
    return [a for a in _ASPECTS if pente.attrib.get(a) == "true"]
```

The returned list goes into each problem's `aspects` key. Every problem
inherits the same rose — DPBRA does not distinguish per problem.

### 5.6 Per-problem elevation (prose fallback)

DPBRA's per-problem altitude is only in prose. A bounded-regex parser
handles the common patterns and emits a CAAML `elevation` object
(`{"upperBound": "2400"}`, `{"lowerBound": "2400"}`, or both); on miss,
fall back to the bulletin-wide split:

```python
_ABOVE = re.compile(r"[Aa]u-dessus de (\d{3,4})\s?m")
_BELOW = re.compile(r"[Ee]n dessous de (\d{3,4})\s?m")
_BETWEEN = re.compile(r"[Ee]ntre (\d{3,4})\s?(?:et|à)\s?(\d{3,4})\s?m")
```

Order: `_BETWEEN` → `_ABOVE` → `_BELOW` → bulletin-wide split. Match must
be inside the problem's `<TEXTE>` body, not the bulletin's general prose.

### 5.7 Snowpack structure (`snowpackStructure`)

```python
caaml["snowpackStructure"] = {
    "comment": format_comment_as_html(qualite_texte.text),
}
```

DPBRA's `<QUALITE>/<TEXTE>` is a free-text description of snow quality
and cover — semantically the same as CAAML's `snowpackStructure.comment`.
The key is omitted when the element is absent. `format_comment_as_html`
turns the plain-text `Heading : body` / `* bullet` lines into the limited
HTML the page's `snowdesk_html` filter accepts (`reformat_mf_comments`,
which re-ran it over stored rows, was retired by SNOW-1337). The same formatter
is applied to `avalancheActivity.comment` and the tendency comment.

### 5.8 Avalanche activity (`avalancheActivity`)

| CAAML key | DPBRA source |
|---|---|
| `avalancheActivity.highlights` | `CARTOUCHERISQUE/RESUME` first line (split on `\n`) |
| `avalancheActivity.comment` | `STABILITE/TEXTESANSTITRE` if present, else strip the title from `STABILITE/TEXTE` |

`CARTOUCHERISQUE/ACCIDENTEL` and `CARTOUCHERISQUE/NATUREL` are redundant
with `STABILITE/TEXTE`; preserve them under `customData.MF` only (see §5.10).

### 5.9 Tendency (`tendency`)

One CAAML `tendency` entry for J+2:

```python
caaml["tendency"] = [{
    "tendencyType": _evolution_from_levels(risque1_today, risque1_j2),  # "increasing" / "steady" / "decreasing"
    "highlights": cartouche.find("RisqueJ2").text.strip(),
    "comment": format_comment_as_html(cartouche.find("CommentaireRisqueJ2").text),
    "validTime": {
        "startTime": _parse(date_risque_j2),
        "endTime": _parse_plus_one_day(date_risque_j2),
    },
}]
```

`_evolution_from_levels` is a 3-way comparator on the numeric danger
codes — DPBRA gives us a numeric next-day value (`RISQUEMAXIJ2`), which
SLF/ALBINA don't, so the tendency for MF is more deterministic than for
the other two providers. When `RISQUEMAXIJ2` or `DATE_RISQUE_J2` is absent
or unparseable the list is empty rather than raising — tendency is
non-blocking.

### 5.10 `customData.MF`

Everything DPBRA carries that CAAML can't represent goes here, mirroring
the `customData.CH` (SLF) and `customData.ALBINA` (ALBINA) conventions.
The render-model builder reads keys from this namespace when an
MF-specific field is needed; nothing here is required for the basic
calendar / map render. What `_parse_custom_data_mf` emits today:

```python
caaml["customData"] = {
    "MF": {
        "mfInternalId": int(root.attrib["ID"]),
        "amendment": root.attrib["AMENDEMENT"] == "true",
        "rawLocalTimes": {                       # for debugging the UTC conversion
            "issuedAt": root.attrib["DATEBULLETIN"],
            "validTo": root.attrib["DATEVALIDITE"],
            "publishedAt": root.attrib["DATEDIFFUSION"],
        },
        "images": {                              # PNG asset filenames MF publishes
            "danger": image_risque.text,         # ImageRisque, or None
            "aspectRose": image_pente.text,      # ImagePente, or None
        },
        "snowCover": {                           # ENNEIGEMENT, or None when absent
            "date": ...,
            "snowLineNorthM": int(...LimiteNord),
            "snowLineSouthM": int(...LimiteSud),
            "depthsCm": [{"altitudeM": ..., "north": ..., "south": ...}, ...],
        },
        "j2Outlook": {                           # None when RISQUEMAXIJ2 / DATE_RISQUE_J2 absent
            "maxDanger": int(risque.attrib["RISQUEMAXIJ2"]),
            "date": risque.attrib["DATE_RISQUE_J2"],
            "label": risque_j2.text,
            "comment": commentaire_risque_j2.text,
        },
        "redundantProse": {                      # preserved for completeness; not used by render
            "accidentel": cartouche.find("ACCIDENTEL").text,
            "naturel": cartouche.find("NATUREL").text,
        },
        "massif": root.attrib["MASSIF"].upper(), # canonical slug for the archive-PDF URL resolver
    },
}
```

Not carried (the spec originally listed them, the translator never emitted
them): the `BSH` seven-day history block, the 3-hourly `METEO` forecast
echeances, `NEIGEFRAICHE` (`fresh24h`), the four remaining image
filenames, and the static vigilance URL. They remain available in the
raw XML if a surface ever wants them; adding one is a translator change
plus a row in `tests/sentinels/fidelity.py`.

camelCase keys mirror the surrounding CAAML JSON convention. The `MF`
namespace is unique (SLF uses `CH`, ALBINA uses `ALBINA` and
`LWD_Tyrol`) — no collision risk.

## 6. Deliberately dropped DPBRA content

| DPBRA element | Why dropped |
|---|---|
| `?xml-stylesheet` PI | XSL reference is irrelevant to ingestion |
| `TexteMeta/EnteteGenerique`, `BasDePageGenerique`, `Partenaires` | Boilerplate — same on every bulletin |
| `TexteMeta/LienDocumentation` | Static link to the MF guide |
| `AVIS`, `VIGILANCE` (when empty) | Translator emits `None`; the consumer can opt to ignore |

## 7. Errors and validation

The translator raises `MeteoFranceTranslationError` (one exception class)
on:

- Bytes that do not parse as XML.
- Missing required attribute (`@ID`, `@MASSIF`, `@DATEBULLETIN`,
  `@DATEVALIDITE`, `@DATEDIFFUSION`), or a non-integer `@ID`.
- Missing `<CARTOUCHERISQUE>`, `<RISQUE>` or `<PENTE>`.
- Danger level not in `1..5`.
- SAT code non-numeric or not in `SAT_TO_EAWS` (the {1..6} keys defined in §5.4).

`@ID` is **not** checked against the SNOW-179 catalogue by the translator;
an unknown massif surfaces one step later, when `upsert_bulletin`'s region
lookup fails to resolve `FR-{NN}`.

The orchestrator catches per-bulletin and increments
`PipelineRun.records_failed`, matching the existing SLF/ALBINA behaviour.

### 7.1 Delegated-region redirect (the Andorre case)

Some massif IDs return a non-bulletin payload:

```xml
<message><![CDATA[Pour connaître les conditions neige et avalanche sur
l'Andorre, consultez le service météorologique d'Andorre :
https://www.meteo.ad/fr/etatneige .]]></message>
```

Observed for massif `71` in the 2026-05-18 fetch. The translator MUST
detect this at the root-element check (`root.tag != "BULLETINS_NEIGE_AVALANCHE"`)
and raise a distinct `MeteoFranceDelegatedRegionError` so the orchestrator
can:

- skip the massif silently rather than counting it as a failure
- record the redirect destination once per pipeline run

These massifs must NOT be discovered every day; the orchestrator should
maintain a static "delegated regions" set seeded from the catalogue.

## 8. Out of scope for this spec

- **Render-model aggregation.** The "blank problem cards" issue lived in
  `build_render_model`, not the translator. Resolved there: the
  `MeteoFranceAdapter` (and `AlbinaAdapter`) synthesise an aggregation
  from top-level `avalancheProblems` — see
  [`docs/render-model.md`](render-model.md).
- **Discovery / HTTP.** The DPBRA endpoint shape (single massif fetch URL,
  rate limits, auth header) is the orchestrator's concern.
- **Region fixtures.** Already loaded by **SNOW-179**
  (`apps/regions/fixtures/eaws_FR.json` — 35 `MicroRegion` rows, EAWS `FR-NN`
  IDs 1:1 with MF integer massif codes).
- **Backfill.** The live API is forward-going only, but Météo-France's
  open-data BRA archive on data.gouv.fr holds every issue's XML — the same
  document DPBRA serves — and PDF, filed under
  `data/BULLETIN/BRA/YYYY/MM/DD/{xml,pdf}/` by the Paris day it was
  published. `fetch_bulletins --source meteofrance` reads a past day from
  it (SNOW-1538): the issue day before (afternoon issues) and the day itself
  (morning refreshes) are listed through the bucket's S3
  ListObjectsV2 endpoint and each XML runs through this translator, so an
  archive bulletin gets the id the live API would have given it. Each
  bulletin's PDF link is resolved from the same listing: the massif's
  `pdf/` key (slug folded by `normalise_slug`) whose UTC stamp is nearest
  the issue's publication time. The archive uploads an issue the day
  after, so a fresh bulletin's link is filled in on a later run. Older
  seasons are available as PDF only, which a community project (see §10)
  has scraped into CSV.

## 10. Related projects

### Historical backfill — multi-coop/meteofrance_bra_hist (GitLab)

[`gitlab.com/multi-coop/meteofrance_bra_hist`](https://gitlab.com/multi-coop/meteofrance_bra_hist)
(MIT) scrapes the historical BRA PDFs MF publishes at
`donneespubliques.meteofrance.fr` and republishes them as one CSV per
massif at `data/<MASSIF>/hist.csv`. Coverage runs from at least
2018-12-17 and is kept current. The CSV schema captures `risque1`,
`risque2`, altitude split, the bulletin's free-text comment, the
download URL of the source PDF, and weather snapshots at 00 h / 06 h /
12 h (sky, isotherms, wind at two altitudes, rain-snow line).

**Useful for:** historical backfill of French danger ratings into
Snowdesk's `Bulletin`/`RegionDayRating` tables before the XML archive
begins — saves writing a PDF scraper of our own. Forward-going ingestion
(SNOW-177) is in production, and a past day this season is read from the
BRA XML archive (SNOW-1538); a pre-archive backfill remains a follow-up
SNOW ticket.

**Not useful for** the remaining open items in this spec:

- The project's CSV does not contain `SitAvalTyp` (SAT) codes. Their
  ROADMAP issues #60 and #61 cover adding SAT extraction; until then
  the SAT vocabulary completeness gap can only be closed via a
  peak-season live-XML fetch.
- The CSV does not preserve XML-level attributes like `@AMENDEMENT`
  or `@ID`, so it can't answer the amendment-behaviour question
  either.

### Cross-validation

Comparing the output of `apps/ingest/normalise/meteofrance/translator.py`
against the same `(date, massif)` row in
`meteofrance_bra_hist`'s CSV catches translation bugs the unit-test
fixtures may miss — particularly around the elevation-split semantics
and `evolurisque` evolution arrows. Low-cost validation; high signal.

## 9. Open items before this spec ships

1. ~~**Confirm `SAT_TO_EAWS` table.**~~ **Resolved.** The lookup in §5.4
   is verified against `guide-avalanche-2025-meteo-france.pdf` p.13.
   Empirically aligned with the 2026-05-18 sample for codes {2, 4, 6}.
2. ~~**Amendment behaviour.**~~ **Resolved by SNOW-559 — no suffix needed.**
   The `bulletinID` now carries `@DATEDIFFUSION`, so an amendment is separated
   from the issue it amends by its own publication instant and lands on its own
   row; `unscheduled` records that it was one. This subsumed the question rather
   than answering it: the amendment case was only ever hard because the id
   omitted the publication time, which also caused the day's two *scheduled*
   issues to collide. The INFO log that anticipated a suffix implementation has
   been removed.
3. ~~**Massif code scheme.**~~ **Resolved by SNOW-179.** All 35 massifs
   are already loaded as `MicroRegion` rows in
   `apps/regions/fixtures/eaws_FR.json`, with `FR-NN` ↔ MF integer ID 1:1
   (`int("FR-68".split("-")[1]) == 68`). Catalogue cross-reference at
   [`docs/research/meteofrance/massifs.json`](research/meteofrance/massifs.json).
   No further fixture or migration work required for ingestion.
4. ~~**One bulletin per day, or two?**~~ **Resolved.** Guide p.9 (line
   323-324): "Des bulletins quotidiens […] rédigés vers 16 h, ce sont des
   prévisions jusqu'au lendemain soir." Strictly one issue per massif per
   day, 16:00 Europe/Paris. The "twice daily at 6h and 16h" on p.15 refers
   to the *vigilance* map (separate product), not the BRA.
