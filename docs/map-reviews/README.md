# Map reviews

Most recent cycle: [2026-11-29](2026-11-29.html) — the terrain-first rewrite (SNOW-1586) retires the map's Dated/Terrain mode split in favour of one "Conditions" switch over an always-visible terrain, with "suppression, never preference" confirmed unchanged; no new findings, so no new parent ticket, the fourth cycle running with that result; both children carried from `SNOW-1363` (`SNOW-1364`/`SNOW-1365`) remain open and unchanged. Two corrections to this document's own running counts, not to the product: a sixth own-`styledata`-listener instance (genuinely new) and a four-file correction to the typed-`*_core.js`-module denominator this series had carried unchecked for six cycles.

## Purpose

Longitudinal technical review of **one subsystem**: the map. `static/js/map*.js`
and the `*_core.js` modules it reads, `apps/map/api.py`'s map endpoints,
`map.html` and `_map_embed.html`, `static/css/map.css`. (SNOW-1047 split the
map off `/` onto `/map/`; `home.html` is now the static marketing homepage
and is out of scope — see the 2026-10-11 cycle. SNOW-1428 later moved the map
page and its JSON API out of `apps/public` into their own `apps/map` app —
see the 2026-11-08 cycle.)

It exists because the map is where the complexity is. It is the heaviest page
on the site, it holds roughly 76,000 lines of first-party JavaScript across
117 files (2026-10-01; 44,506 across 75 at the first cycle) loaded as classic
scripts in a load-bearing order, and it is the one part of
the codebase where the tooling that guards everything else — `ruff`, `mypy`,
pre-commit — does not reach.

### How it differs from the two sibling series

Three review series, three questions, deliberately disjoint:

| Series | Asks |
|--------|------|
| `docs/code-reviews/` | Is the implementation sound, across the whole codebase? Drift, dead code, pattern consistency. |
| `docs/page-audits/` | Is each public page finished, reachable, and telling the truth? |
| `docs/map-reviews/` | Is the map subsystem well built — its architecture, failure modes, payload, and testability? |

The difference from `code-reviews` is depth against breadth. The 17-item
whole-codebase checklist cannot spend a cycle establishing that a 210-line
popup chain is unreachable, or measuring what the page actually ships. This
one reads one subsystem properly.

**Unlike `audit-pages`, this series creates Linear tickets.** A page audit
deliberately only reports, because a page audit that also edits pages stops
being a measurement. That reasoning does not carry here: these findings are
engineering work with owners and sizes, and a finding with no ticket is a
finding that gets rediscovered next cycle. Each cycle is a parent ticket with
one child per finding.

## Format

Each cycle is a **self-contained HTML file** (`YYYY-MM-DD.html`), matching
`docs/page-audits/`. No `<!doctype>`, `<html>`, `<head>` or `<body>` tags — it
is written to be published as an Artifact and still render opened from disk.
Fonts are linked from Google Fonts, never inlined as base64.

`bin/docs-lint` only scans `*.md`, and this directory is in its
`EXCLUDED_DIRS`, so neither the dated files nor this README carry frontmatter
or a routing-table entry — matching `code-reviews`, `page-audits`, `qa`,
`research` and `screenshots`.

## The document has two halves, and they age differently

Sections 01–07 **explain the subsystem** in plain English, for a technical
reader who does not write JavaScript. Sections 08–11 are **the review**.

That is not decoration. Most of what makes this subsystem hard is structural —
feature-state versus geometry, the shared global scope, one-writer-per-fact,
what a basemap swap destroys — and a finding list written for someone who
already holds all of that in their head is a finding list only its author can
act on.

The two halves are maintained differently:

- **The explainer is carried forward and corrected**, not rewritten. Each
  cycle checks its claims against the code and edits what has moved. The
  numbers in it are measurements and get re-measured; the mechanisms change
  rarely. Its delta is a diff, and a cycle where the explainer is unchanged is
  a normal cycle.
- **The review is rewritten every cycle**, as Closed / Unchanged / New. An
  audit that reads the same as last week's has failed.

## Cadence

Weekly, via the **"Weekly Snowdesk map review"** Routine, cron `0 6 * * 2`.
Tuesday keeps it clear of the Monday page audit and the Sunday-evening slot
that already holds the code review, the dependency updates and the competitor
scan. Routine crons are fixed UTC, so that is 07:00 under BST and 06:00 under
GMT — the same one-hour seasonal drift the page-audit Routine has.

- **Unattended:** the Routine calls `/audit-map routine`, which runs
  end-to-end with no approval gate — branch → re-verify → new findings →
  parent + child tickets → dated doc → PR.
- **On-demand:** run `/audit-map` interactively for a fresh read at any time.

## The rule that matters

**Verify every finding against the code, never against ticket state or
against a doc.** A ticket says what someone intended to ship. A doc says what
was true when it was written.

The first cycle is the cautionary tale. `docs/map-and-api.md` stated that
`api:region_summary` was "currently unused by the client". It is not —
`map_region_panel.js` fetches it, caches it per region and date, and
prefetches it. A reviewer trusting that line would have deleted a live
endpoint. The same cycle found the reverse case one file away: a popup
subsystem the same doc described as merely "untriggered" that is in fact
wholly unreachable, with nine live call sites that are permanent no-ops.

Corollary: when a check comes back clean, prove it twice. Greps miss
`{% include %}` chains, context built in views, and — in this subsystem
specifically — names reached through `window.snowdeskMapState` rather than as
bare identifiers.

## Findings are rated on the EAWS danger scale

The product's own visual language, reused for its own defects. It reads
instantly to anyone who works on this codebase, and it forces the distinction
that matters most: whether a user is affected.

| | Meaning |
|---|---|
| **1** | Cosmetic. Carrying cost only, no reader or user affected today. |
| **2** | Carrying cost. Slows or misleads the next person to read the code. |
| **3** | Structural. A missing defence, or a shape that makes defects likely. |
| **4** | User-visible. Someone gets a broken or degraded page. |
| **5** | Data or safety. Wrong avalanche information, or data loss. |

## Measuring

Two mistakes cycle 01 made, both worth inheriting as rules.

**Measure a function by brace matching, and report code lines separately
from span.** Cycle 01 took each function's span as *"start line to the next
top-level `const … = ("*, which swallowed the following event handler and
reported a 14-line function as 215 lines. Comments are ~56% of `map.js`, so
a raw span overstates everything. The `audit-map` skill carries the script.

**Before writing "X should be extracted", grep for whether it already has
been.** The same finding named a decision that was already a pure function
in `choropleth_core.js` with six unit tests. The child ticket it produced
was work someone had finished months earlier.

Both errors survived into `SNOW-892`'s dated artefact, which is not edited
to hide them — see the note in the History table.

## Trivial vs spin-off rule

Inherited from `docs/code-reviews/README.md`, and applied the same way.

**Inline-fix** in the cycle's own PR anything that is single-file, no
behaviour change, no new tests required, and introduces no new abstraction.
The stale documentation line above is the canonical example: ticketing a
one-sentence correction and leaving it wrong for a sprint is worse than
fixing it in the pass that found it.

**Spin off** as a child ticket anything needing new tests, multi-file changes,
or a design decision.

**Watching** is the third disposition and is legitimate. A finding whose own
recommendation is "do this opportunistically" should not become a ticket that
sits open forever; record it, re-measure it next cycle, and raise a ticket if
it worsens.

## Layout of each cycle

- **Masthead** — cycle number, date, baseline commit → current, parent ticket
- **Figures strip** — the measurements, re-taken each cycle
- **01–07 Explainer** — the subsystem in plain English
- **08 What holds up** — the strengths, with evidence
- **09 Findings** — each rated, each with the check that established it
- **10 If only three things get done** — ranked, with reasons
- **11 What this cycle raised** — tickets, plus what was inline-fixed and what
  is being watched, each with the reason it was not ticketed

From cycle 02, section 09 splits into **Closed** (with the evidence that
proves it, and the ticket that did it), **Unchanged** (with a
re-verification note), and **New**.

## History

| Date | Baseline | Ticket | Headline |
|------|----------|--------|----------|
| [2026-11-29](2026-11-29.html) ([artifact](https://claude.ai/artifact/G6k1q8QXSJK5zAecSgeLsV)) | `9500dfa` → `18a59f7` | none (no new findings) — children `SNOW-1364`/`SNOW-1365` of `SNOW-1363` carried, unchanged | Twelfth cycle, headlined by SNOW-1586: the map's Dated/Terrain mode split (cycles 02–11) is retired outright in favour of "terrain-first" — the map is always the terrain, and one "Conditions" switch lays the day's bulletins, weather and field reports over it, so steep terrain, SAC's ski tours and the wildlife rest zones now draw alongside the danger choropleth for the first time rather than on a map that hid them from each other. `pwaMapModeCore.ONLY_IN.terrain` is now an empty frozen list and `ONLY_IN.dated` gained `community_reports`; "suppression, never preference" — the rule the whole mechanism exists to protect — was checked against the current code rather than the decision doc's prose and holds unchanged, the biggest test it has had. Elsewhere: a staff-only "Tune the overlays" panel (`map_layer_tuning.js`/`_core.js`) joins the existing relief-tuning panel for clean screenshots, correctly gated and verified not to fight it for the same MapLibre methods; a new centralised tap resolver (SNOW-1585) gives the desktop pointer a cursor wherever a click would act, shipped rAF-throttled from its first commit — avoiding a repeat of cycle 04's unthrottled-`mousemove` finding (`SNOW-1041`) on a new handler of exactly that shape; and a downloaded area's offline status (SNOW-1582/1583) is now judged by whether the map itself landed, not by every bundled overlay, with a background retry and its own run log. Both carried findings were re-derived from the code, not trusted from Linear: `SNOW-1364` (14 stale `home.html` comments, re-grepped to the identical fourteen) and `SNOW-1365` (`ski_tours_geojson` varying on `Cookie` it doesn't need, `apps/map/api.py` carrying zero diff this cycle) are both exactly as scoped, both still `Ready for dev`. No new finding cleared this series' bar for a ticket — the fourth cycle running with that result — but two corrections landed to the document's own six-cycle-running counts rather than to the product: a genuine sixth own-`styledata`-listener instance outside `repaintAfterStyleSwap` (`map_layer_tuning.js`, joining the five tracked since cycles 09–11), and a four-file correction to what "`*_core.js` modules read by `/map/`" has meant since cycle 06 — `basemap_cache_core.js` (Service-Worker-only via `importScripts`), `basemap_style_core.js` (trip-page/GPX-Explorer-only), `reset_data_summary_core.js` (`/offline/`-only) and `map_edit_locations_core.js` (superuser `?edit=`-only) were never served by a plain anonymous request to `/map/`, this series' own stated measurement method, yet were counted in the tracked total for six cycles; the genuinely untyped, genuinely served backlog is seven files, not eleven. Figures: 178 first-party scripts (176 last cycle); 50,299 code lines (47,281); 92 layers/38 sources, up from 91/38 (the staff tuning panel's own screenshot-fade layer); 7 SQL queries to render, unchanged (~66–95 ms, noisier but not a regression on an unchanged query count); 757.9 KiB gzipped (740.8) — +2.3%, matching cycle 11's own +2.3% almost exactly. The comment-to-code ratio fell for a fifth cycle, by a bigger step than cycle 11's (53.6%, down from 54.0%). Every lint/type guard this subsystem has (`ds-lint` 648/0, `js-globals-lint` 221/0, `i18n-lint`, `fidelity-lint` 78/11, `e2e-lint` 13/17/25, `js-types` clean) re-ran clean at a larger scale again. |
| [2026-11-22](2026-11-22.html) ([artifact](https://claude.ai/artifact/3vdY26pRsNwHhsgCejYHUB)) | `a83fc1d` → `9500dfa` | none (no new findings) — children `SNOW-1364`/`SNOW-1365` of `SNOW-1363` carried, unchanged | Eleventh cycle, the series' largest diff yet by commit count — 87 commits, mostly feature work — and the first to share live infrastructure with a second product: the GPX Explorer (`gpx.snowdesk.info`, SNOW-1540) draws its own map with `static/js/map_beyond_switzerland.js`, rewritten this cycle from a single-map IIFE into a per-element engine factory (`createEngine`/`attach`, a `WeakMap` keyed by element) so `/map/` and the explorer's per-upload maps each get their own workers and relief tuning without fighting over one MapLibre protocol registration — `/map/`'s own boot calls the same `attach()` directly, confirmed unchanged by reading the code rather than the docstring. On the main map: SLF's sub-levels now dot the danger choropleth (SNOW-1529, its own CH-only feed, no reopening of the old SNOW-957 per-country boot cost), a recorded route's lift rides draw over its legs (SNOW-994, wired into the existing `installRoutesLayer`/`raiseMarkerLayers` pattern), a route can be trimmed from either end (SNOW-1536), the winter map gained contour lines past the Swiss border through a worker pool (SNOW-1533), and a failed sprite fetch no longer blanks the whole map (SNOW-1531) — a direct, fully-tested fix to the exact failure-handling gap cycle 01 first named. A boot-order regression (the danger fill moved to `style.load` for a ~1s perceived-speed win) was caught and fully fixed within the same two-day window, with new tests either way. Both carried findings were re-derived from the code, not trusted from Linear: `SNOW-1364` (14 stale `home.html` comments, re-grepped to the identical fourteen, no fifteenth) and `SNOW-1365` (`ski_tours_geojson` varying on `Cookie` it doesn't need, now at `apps/map/api.py:1621` as the file grew around it) are both exactly as scoped, both still `Ready for dev`. No new finding cleared this series' bar for a ticket — the third cycle running with that result — though two things were checked carefully enough to have become one: a parked 3D live-flight research spike (SNOW-1549, verdict "no-go" the same day) still ships ~6.5 KiB to every reader, but its own ticket (SNOW-1544) is `Deferred` rather than `Done`, a deliberate choice to keep it dormant rather than an oversight; and a broader, case-insensitive re-grep of the own-`styledata`-listener pattern this series has watched since cycle 09 found a fifth instance (`map_beyond_switzerland.js`, carried since cycle 09 but never tallied), not a new one — a correction to the series' own count, sharpening rather than resetting the standing recommendation to automate the check. Figures: 176 first-party scripts served by `/map/` (167 last cycle); 47,281 code lines (44,919); 91 layers/38 sources resolvable by diff, up from 90/34 (plus up to two more contour layers that remain data-driven and uncounted, the same exemption cycle 10 gave the OSM/relief splice); 7 SQL queries to render on a warm cache, unchanged (~59 ms, up from ~48 ms, noise rather than a regression on an unchanged query count); 740.8 KiB gzipped (723.9 last cycle) — +2.3%, far below the 10.3% and 49% moves of the two cycles before it. The comment-to-code ratio continued falling for a fourth cycle but by its smallest step yet (54.0%, down from 54.2%). Every lint/type guard this subsystem has (`ds-lint` 610/0, `js-globals-lint` 215/0, `i18n-lint`, `fidelity-lint` 78/11, `e2e-lint` 13/17/25, `js-types` 0 errors across 61 of 72 typed core modules) re-ran clean at a larger scale again. |
| [2026-11-15](2026-11-15.html) ([artifact](https://claude.ai/artifact/LZ4Gg2n2gm3bVUsfCxWCt2)) | `ababe1f` → `a83fc1d` | none (no new findings) — children `SNOW-1364`/`SNOW-1365` of `SNOW-1363` carried, unchanged | Tenth cycle, launch day: 50 commits (26 touching this subsystem), headlined not by a map feature but by `route_drawing`, `map_modes`, `map_3d`, `map_beyond_switzerland` and `bulletin_alerts` all opening from superusers-only to `everyone=True` — so the 3D view and the beyond-Switzerland winter map, both praised last cycle for shipping "correctly inert" to ordinary visitors, are now live for everyone. Checked independently rather than taken on the commit's own word: both gate functions in `apps/public/map_shared.py` now read signed-out requests, `apps/mcp_server/docs_corpus.py`'s `GATED_HELP_TOPICS` correctly dropped `"map-modes"`, and the mechanism that looked at first read like it might not actually flip anything live (`sync_waffle_flags` never edits an existing flag's targeting in place) turned out to be the project's own established, already-precedented pattern (`what3words`), confirmed by setting the DB rows directly rather than trusting the doc. Underneath the launch, real feature work: every map sheet gained one shared height mechanic on a phone (SNOW-1486/#1599, peek/half/full, re-fitting as rows load), Saved split cleanly into a Places/Routes/Trips/Observations panel with Today moved to its own `/today/` page (SNOW-1507/1508), resorts stopped being a switchable layer and draw only when saved or picked (SNOW-1504, a same-day decision doc and a full reference-doc sweep), and a press-and-hold gesture now drops a pin (SNOW-1485). Both carried findings re-derived from the code, not trusted from Linear: `SNOW-1364` (14 stale `home.html` comments) and `SNOW-1365` (`ski_tours_geojson` varying on `Cookie` it doesn't need) are both exactly as scoped, both still `Ready for dev` — and the same grep that re-verified `SNOW-1364` caught a fifteenth file with the identical defect, new this cycle, fixed inline rather than folded into the ticket. No new finding cleared this series' bar for a ticket. A first attempt to recount the layer/source figure from scratch, by regex, undercounted badly (16 sources/28 layers against the true 90/34) by missing ids built inside a shared drawing module's loop; caught before publishing by checking the diff instead, which showed zero added or removed `addLayer`/`addSource`/`styledata`-listener lines, so the figure carries forward unchanged, verified rather than guessed. Figures: 167 first-party scripts post-launch (156 on an apples-to-apples pre-launch basis, up from 146 — ten of that organic, eleven from the launch); 44,919 code lines post-launch (42,094 pre-launch, up from 36,329); 90 layers/34 sources, unchanged; 7 SQL queries to render on a warm cache, unchanged (13 on a cold one, the launch's own documented one-week cost); 723.9 KiB gzipped (655.4 last cycle) — 478.0 KiB of that is organic first-party growth (+10.3%, back in the series' normal range after cycle 09's 49% outlier) and 24.0 KiB is the newly-unconditional 3D/beyond-Switzerland scripts. The comment-to-code ratio fell for a third cycle running on a like-for-like basis — 54.8%, down from 55.9% — the first three-cycle run in either direction the series has recorded. Every lint/type guard this subsystem has (`ds-lint`, `js-globals-lint`, `i18n-lint`, `e2e-lint`, `fidelity-lint`, `js-types`) re-ran clean at a larger scale again. |
| [2026-11-08](2026-11-08.html) ([artifact](https://claude.ai/artifact/SiepJ6CNEe2yJwnXxp5A8i)) | `0b9ed87` → `ababe1f` | none (no new findings) — children `SNOW-1364`/`SNOW-1365` of `SNOW-1363` carried, unchanged | Ninth cycle, 141 commits (96 touching this subsystem), almost entirely structural rather than feature-by-feature: the map page and its JSON API moved out of `apps/public` into a new `apps/map` app (`SNOW-1428`); the map's ~130 classic scripts now ship as two built bundles in production instead of one tag each (`SNOW-1412`, `bin/bundle-js`); and a second 3D arc folded a full Dated/Terrain mode toggle into the map (`SNOW-1394`/`1421`/`1422`, suppression-never-preference, the same discipline as the date-write rule) with 3D as a view of either mode (`SNOW-1449`/`1452`) and a flag-gated "beyond Switzerland" OSM-restyled winter map (`SNOW-1460`). Both carried findings were re-derived from the code, not trusted from Linear, and both are still open: `SNOW-1364` (14 stale `home.html` comments) and `SNOW-1365` (`ski_tours_geojson` varying on `Cookie` it doesn't need, now at its new post-split location) are both exactly as scoped, both still `Ready for dev`. No new finding cleared this series' bar for a ticket — a brand-new sibling endpoint, `rest_zones_geojson`, varies on `Cookie` too but correctly justifies it (its flag check reads the session), the opposite verdict from `ski_tours_geojson` in the same file. Two one-sentence doc corrections were small enough to fix inline: `docs/map-and-api.md`, reviewed the very day the app split landed, still pointed at the old `apps/public/api.py` path twice. Per this series' own rule, no new findings means no parent ticket this cycle. Figures moved with the diff's structural size rather than with a single feature: 146 first-party scripts (127) — but only 22 `<script>` tags in production now, against one per file before; 36,329 code lines (30,405); 90 layers/34 sources, literal call sites only (84/32 — the new "beyond Switzerland" OSM style splice is excluded, being data-driven rather than resolvable from source); 7 SQL queries to render (8); 655.4 KiB gzipped (439.0 — the series' largest single-cycle wire-cost move, proportional to real always-on growth rather than a regression, watched rather than ticketed). The comment-to-code ratio fell for a second cycle running — 55.9%, down from 57.6% — the first time this metric has moved the same direction twice. Every lint/type guard this subsystem has (`ds-lint`, `js-globals-lint`, `i18n-lint`, `e2e-lint`, `fidelity-lint`, `js-types`) re-ran clean at a larger scale again. |
| [2026-11-01](2026-11-01.html) ([artifact](https://claude.ai/artifact/B2AAGHiCeiEnN8b7Em5J8y)) | `b09d298` → `0b9ed87` | `SNOW-1363`, children `SNOW-1364`/`SNOW-1365` | Eighth cycle, 165 commits (72 touching this subsystem) — the series' largest *in-scope* diff, unlike cycle 07's equally large one. All three carried-forward findings closed, each re-derived from the code: `SNOW-957` (season-ratings boot cost, open six cycles) finally got a targeted fix — `country_load_core.js`'s `planCountryFeeds` gained a `boundaryOnly` flag threaded through both the boot loop and the basemap-swap handler, with six new/changed tests; `SNOW-1040` (the route rail's undocumented registry exception, open four cycles) closed two ways — a decision doc (`docs/decisions/the-route-rail-keeps-its-own-lifetime.md`) that named its own follow-on Escape-ordering gap, fixed in the same cycle as `SNOW-1335`; and `SNOW-1093` (stale `home.html` comments) closed for the exact sixteen files it scoped. Re-grepping past that sixteen-file list rather than trusting it exhaustive found a second tranche of fourteen more files in `tests/js/` making the identical stale claim — child `SNOW-1364`. A second new finding came from the same discipline applied to this cycle's new SAC ski-touring endpoints (SNOW-1276–1354, a network and tours drawn on the main map behind the superusers-only `route_drawing` prototype flag): `ski_tours_geojson` varies on `Cookie` despite reading no `request.user`, contradicting a rule this same file's sibling endpoints and its own documentation both state explicitly — child `SNOW-1365`. One further stale comment (`map_state.js`'s `IS_PLAYING`, describing a request-suppression job the guard stopped doing when its last caller was retired) was small enough to fix inline. This is the first map-review cycle run after Codex's one-round scope review became the standard path to `Ready for dev`, landed earlier in this same diff — so both children went through the four-section scoping comment and the `@Codex` review request rather than straight to Ready for dev. Figures moved with the diff's size: 127 first-party scripts (119), 30,405 code lines (25,333), 84 layers/32 sources (56/26 — almost entirely the new, flag-gated SAC-tours drawing), 8 SQL queries to render (7 — one new, described, fixed-size resort-guide query), 439.0 KiB gzipped (419.2). The comment-to-code ratio moved sharply for the first time in the series — 57.6%, down from 61.5%, a bigger single-cycle swing than any before it. Every lint/type guard this subsystem has (`ds-lint`, `js-globals-lint`, `i18n-lint`, `e2e-lint`, `fidelity-lint`, `js-types`) re-ran clean at a larger scale again. |
| [2026-10-25](2026-10-25.html) ([artifact](https://claude.ai/artifact/VtNFhPMxNBL6jCN7VfVJQy)) | `20bd41e` → `b09d298` | `SNOW-1233` (reference only — no findings ticket) | Seventh cycle, the series' largest diff yet (145 commits against cycle 06's 33), and no new findings. The bulk of it — a resort-page rebuild (SNOW-1143–1178) and a Plan/trip-page rebuild (SNOW-1203–1230) — sits outside this series' boundary and was checked against that boundary rather than assumed out of it. The in-scope remainder mostly extended patterns this series already approved: a trip's route is now drawn on the main map by the same shared drawing code the map, the Plan page and the meeting picker all use (SNOW-1212/1213/1218, extracted into the new `route_drawing_core.js`), a cached `problem_terrain` endpoint joined its siblings (SNOW-1194/1196), and a one-off "pending share" line and colour token were retired with zero dangling references. Four new overlay-adjacent surfaces from the onboarding/help arc (SNOW-1117–1119, SNOW-1230) each answered the single-open-surface registry question explicitly — the help menu and the one-time tour offer registered with `window.pwaMapOverlays` the ordinary way, help mode and the first-run example-route guide each documented inline, specifically, why not — sharpening the contrast with the series' one standing exception, the route rail (`SNOW-1040`, now 4th cycle open, still just a rewritten comment with no decision doc). `SNOW-957` (boot fetches season ratings for every basemap-covered country) is unchanged for a 6th cycle; `SNOW-1186`'s batching change this week was read in full and ruled out as an accidental fix. `SNOW-1093` (stale `home.html` comments) is unchanged. `SNOW-1116` (closed last cycle, the morning after publication) was independently re-derived from the current code rather than carried forward, and still holds. Figures moved proportionally with 23 new first-party files (119 scripts, 56/26 layers/sources — entirely the new on-map trip-route drawing, resolved id-by-id rather than trusted from a call-site count — 419.2 KiB gzipped, 61.5% comments, 7 queries/~42 ms after one new, described, indexed-`EXISTS` query from the first-run onboarding feature). Every lint/type guard this subsystem has (`ds-lint`, `js-globals-lint`, `i18n-lint`, `e2e-lint`, `fidelity-lint`, `js-types`) re-ran clean. No new findings clear the bar for a ticket, so — following the precedent at cycle 03 (`SNOW-1005`) — this cycle raises only a bare reference ticket, closed on creation, rather than a parent-and-children ticket. |
| [2026-10-18](2026-10-18.html) ([artifact](https://claude.ai/artifact/Qf1HzyxX5dKYae26EMMVfV)) | `c721895` → `20bd41e` | `SNOW-1115`, child `SNOW-1116` | Sixth cycle. A mobile-sheet detents arc (SNOW-1097–1102, SNOW-1106) rolled "peek, half, full" out to the region, place, route and weather surfaces, with a new decision doc naming three map-panel kinds and recording why two more surfaces were cancelled (SNOW-1102, SNOW-1106); three of the four new sheets correctly joined `window.pwaMapOverlays` through `MapSheet.attach`. A second arc repainted the main map's slope layer from the project's own terrain-class tiles rather than swisstopo's raster (SNOW-1073), deleting `slope_overlay_core.js` outright with no dangling references, and folded the terrain filter into the standard docked panel (SNOW-1104). A new public −/+ zoom control (SNOW-1077) shipped a cheap, correctly-guarded `map.on('zoom', …)` listener and a frozen `window.pwaZoomGates` registry other gated features can join with one line. Tracing the series' third-cycle-open `SNOW-1040` (route-rail registry opt-out, no decision doc — unchanged) past "no decision doc" and against this cycle's own phone-sheet rollout found a concrete, reproducible bug `SNOW-1040`'s own scope excludes: the rail is now a phone sheet too (SNOW-1099) but still isn't registered, so tapping a favourite pin or a weather symbol while a route is open stacks that sheet directly on top of the still-open rail — severity 4, child `SNOW-1116` (resolved before this review merged, by #1077 `cffbbca` — `closeOtherSheets` in `map_sheet.js`; noted in the document). `SNOW-957` (boot-fetches-every-country-ratings) is unchanged for a fifth cycle, the series' longest-open finding; `SNOW-1093` (stale `home.html` comments) is unchanged, no commits against it. One further new finding, inline-fixed rather than ticketed: a comment added this cycle in `map_sheet.js`, in the same commits that wrote the detents rollout it describes, named both the weather and route sheets as bypassing `attach` — only the route sheet does; the weather sheet's own header says otherwise four lines above. Figures moved proportionally with four new first-party files (96 scripts, 41/19 layers/sources, 381.0 KiB gzipped, 60.3% comments) and six queries/~36 ms, unchanged for a sixth cycle; every lint/type guard this subsystem has (`ds-lint`, `js-globals-lint`, `i18n-lint`, `e2e-lint`, `fidelity-lint`, `js-types`) re-ran clean. |
| [2026-10-11](2026-10-11.html) ([artifact](https://claude.ai/artifact/BuhWphJ7H2jDDyxkYdiaV4)) | `bbc1577` → `c721895` | `SNOW-1082`, child `SNOW-1093` | Fifth cycle, one finding — and the first cycle to span two sessions. Drafted 2026-10-04 against `be778da` (41 commits) and opened as PR #1037, which sat as an unmerged draft for a week; this document finishes that cycle against today's HEAD rather than opening a near-duplicate cycle 06, after confirming the four intervening commits (two dependency bumps, a competitor-scan doc, SNOW-1083's new `Pass` model) touch nothing in this subsystem. The cycle's actual content: "one route panel, points only" (SNOW-1052/1053/1062/1064–1069, SNOW-976/978) deleted rail two outright — `route_rail_two.js`, `route_rail_two_core.js`, `bank_ribbon_core.js` — replacing its band/wedge readout with a point card and a new aspect-wheel widget, and added an on-device terrain-class filter (SNOW-978), both shipping a decision doc on day one. As an unrelated side effect, the same redesign deleted the native `mousemove` listener behind cycle 04's `SNOW-1041` finding — closed in code, not by the rAF-coalescing fix that was scoped, marked Done with a comment recording the real resolution path. `SNOW-1040` (the route-rail's undocumented opt-out from the surface-exclusivity registry) is unchanged for a second cycle, sharper now that this cycle's two new surfaces both got that same question right via the documented pattern. `SNOW-957` (boot-fetches-every-country-ratings) is unchanged for a fourth cycle, now the series' longest-open finding. SNOW-1047 split the map off the site root onto `/map/`, leaving `/` a static marketing page — this series' own README named the wrong template for the map page as a result, corrected inline — but sixteen more files under `static/js/` and the map-bundle test carry the same stale `home.html` comment and are multi-file, so they went to child `SNOW-1093` (Ready for dev, comment-only) instead. Figures mostly flat (6 queries, ~50 ms, 370.8 KiB gzipped); layers/sources re-derived by exact call-site count rather than a literal-string regex, giving 38/18 against a looser first pass's 40/20. The scratch-copy `bin/minify-js` mishap recorded in cycle 05's draft recurred independently in this session too — recorded in the footer as a pattern, not a one-off. |
| [2026-09-27](2026-09-27.html) ([artifact](https://claude.ai/artifact/JdXm5h32epbGEVcis9ifns)) | `a7d3f99` → `bbc1577` | `SNOW-1039` | Fourth cycle. A second consecutive route-rail feature series (SNOW-1016–1024, SNOW-1030–1033, "legs, not slope classes") retired last cycle's own headline feature — slope-coloured route lines, crux markers, fall-line arrows — within a week of it being reviewed clean, and mostly followed the map's established patterns. Two departures didn't: the new rail mechanism opts out of the single-open-surface registry with only a file-header comment for reasoning (`SNOW-1040`), and an unthrottled `mousemove` handler reprojects every route segment on every event (`SNOW-1041`) — the series' first severity-3 findings since cycle 01. SNOW-957 (season-ratings boot cost) is unchanged for a third cycle. The comment-to-code ratio, which climbed for two cycles, reversed (62.3% → 60.5%). A first-party-only wire-cost re-measurement nearly reported a false 57% payload improvement by silently dropping the two vendored scripts (htmx, MapLibre GL) last cycle's figure included; caught before publishing — the comparable total moved from 352.5 KB to 371.7 KB, a modest, proportional increase. A service-worker update-mechanism rework and a new MCP danger-map view were both checked in full and found out of scope for this series. |
| [2026-09-20](2026-09-20.html) ([artifact](https://claude.ai/artifact/U9McxiwnA2p6zJzmmKs4AV)) | `ace484e` → `a7d3f99` | `SNOW-1005` | Third cycle, no findings ticket. Eighteen of the cycle's 38 commits were one "terrain-aware routes" series (slope colouring, crux/no-fall-passage markers, a fall-line arrow, a redesigned docked route panel) plus an offline-downloads hardening series — reviewed against the architecture and found to follow every existing pattern (idempotent layer installs, the surface registry, pure tested core modules). SNOW-957 (the boot-fetches-every-country-ratings cost from cycle 02) is re-verified unchanged, still open. Two minor observations — a duplicated, already-justified fetch-budget constant, and a redesign with no decision doc — both dispositioned watching rather than ticketed. The comment-to-code ratio moved from a flat 58.8% to 62.3%, the first real change in that metric across three cycles. |
| [2026-09-13](2026-09-13.html) ([artifact](https://claude.ai/code/artifact/98928bf7-9fb4-4368-95d0-17fce233e557)) | `6824c52d` → `ace484e` | `SNOW-956` | Second cycle. All seven cycle-01 findings closed in code, matching Linear (six tickets Done; the comment-ratio watch item re-measured flat at 58.8%). One new finding: SNOW-891's basemap-scoped Boundary layers fixed a real blank-outline bug but left its own boot loop fetching season ratings for every basemap-covered country regardless of whether a visitor's providers want it — the decision doc that shipped it names this exact cost as an open question. Child `SNOW-957` stays at Todo on a named open question rather than being force-promoted. |
| [2026-09-10](2026-09-10.html) ([artifact](https://claude.ai/code/artifact/c6a9af11-14d4-43ae-accd-134e9541ab2d)) | — → `6824c52d` | `SNOW-892` | First cycle. Seven findings: a WebGL failure blanks the map silently and nothing reports it; 210 lines of unreachable popup code with nine live call sites into it; no type checking on 44k lines of JS. The payload turned out to be a non-finding — the deploy already minifies. **Known error, uncorrected in the file:** finding 02 reports `repaintAfterStyleSwap` at 215 lines; it is 14, and the decision it names was already extracted and tested. See "Measuring" above. The artefact is left as published — rewriting a dated record to be right after the fact is how a series stops being evidence. |
