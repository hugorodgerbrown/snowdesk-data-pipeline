---
name: offline-audit
description: /offline/ debug page panels — offline_audit.js, offline_journey.js, Last download, View log, verified stamp, bounded reads
status: current
last-reviewed: 2026-12-23
---

# The offline-content report (SNOW-907)

An on-device audit of what this browser can actually show without a
signal. One verdict, then the evidence behind it.

It exists because of a journey that went wrong in a way nothing on the
device could explain: a region deliberately downloaded while connected,
and then, underground, `static/offline.html` — "this page isn't available
offline" — with no map and no content.

## Why nothing could answer that

What makes Snowdesk work offline lives in four stores that know nothing
about each other, and each surface reporting on one of them reports only
its own half:

| What must be true | Where it lives | Who reported it before |
|---|---|---|
| The page HTML is in the shell cache **and** its `X-SW-Principal` stamp equals the principal signed in now | `snowdesk-shell-<hash>` | **nobody** |
| The shell's JS and CSS are in that same cache | `snowdesk-shell-<hash>` | nobody |
| An area's tiles are in its pinned bucket | `snowdesk-basemap-pinned-<id>` | Manage downloads sheet |
| Its style, TileJSON and sprite are too | same bucket | Manage downloads sheet |
| What the map draws outside a download: a browsed style and its tiles | `snowdesk-basemap-v1` (passive) | the picker's grey "partly cached" dot (SNOW-722) |
| The map's data feeds are cached | shell cache + `data:*` stores | the layers menu's sync dots |
| Nothing is stuck unsent | `queue:mutations` | the reset panel's count |

The first two rows are the ones that produce that exact symptom, and they
were the two nothing measured. A downloaded region is irrelevant if the
map page's own HTML was never cached — or was cached under a different
account, which `sw.js`'s `_networkFirstFallback` refuses to serve and
then falls through to `offline.html` without saying so anywhere.

## Where it is

**Two hosts, one module.** `static/js/offline_audit.js` paints the same
report into both:

- **`/offline/`** (`apps/public/templates/public/offline.html`). The
  proactive one: the surface to use *before* a journey. Sits above Reset
  local data on purpose — the two answer the same question, and until
  this existed, wiping every download was the only answer on the page.
  SNOW-930 moved it here from `/account/settings/ → This device`, where
  it had been gated behind a login for no reason but that settings was
  the only page available to put it in: every reading on it is this
  browser's own storage, and the page is most worth opening exactly when
  the reader may have been signed out. Being public also made it
  warmable — it is in `SHELL_PAGES` (`static/js/sw.js`), so the
  activation re-warms it alongside the map page. Its cached copy is still
  principal-partitioned like any other page's, and deliberately: see
  [the decision record](decisions/what-this-device-holds-is-a-public-page.md)
  for why a public page is not an identity-neutral document.
- **`static/offline.html`.** The reactive one, and the reason the module
  is precached at all: `/offline/` is a Django view, so even warmed it
  can be missing on a device whose worker has not activated since. The
  page a stuck user *can always* open is the one that has to carry this.
  It no longer links to `/offline/` (SNOW-1420).

**`/offline/` is a debug page (SNOW-1420).** Not staff-only, and nothing a
user sees links to it — not Help, settings or `static/offline.html` —
except "View log" on a failed download (SNOW-1582): the map's failed
toast and a failed Downloads row link to `/offline/#area-<id>`. A user's offline answer is the Downloads sheet's
([downloads-is-the-home-for-offline.md](decisions/downloads-is-the-home-for-offline.md)).

**Above the report, one panel per downloaded area (SNOW-1308).**
`static/js/offline_journey.js` paints them on both hosts from the
collection this module takes — see [The area panels](#the-area-panels)
below. They replaced the report's "Map downloads" section.

The app-side markup and its `{% trans %}` strings are
`templates/includes/_offline_audit_panel.html`; the offline page carries
the same markup contract inline, and English copy comes from the
module's own `FALLBACKS`.

## What it asks

A **fixed** list of capabilities, each answered Yes or No. Not an
inventory — how many program files are cached, how many reports are
stored, how many saved places there are is not a question anyone has.
"Will the bulletins I have opened still open?" is.

| Section | Rows |
|---|---|
| Getting in | Offline support is installed · The app may use the network · The app opens · The app looks right |
| The map | Danger ratings · Region outlines · one row per basemap the device holds anything for |
| Your content | Bulletins you have opened · Region details for downloaded days · Your saved places · Your routes · Community reports · Weather |

**Region details for downloaded days** (SNOW-1312) is Yes when the shell
cache holds any map region sheet (`/partials/region-sheet/<id>/?d=<day>`,
the key the worker keeps a downloaded sheet under), No when an area is
downloaded and none is held, and unknown with nothing downloaded — there
is nothing to have saved. A `/partials/` entry is classified `'partial'`,
not `'page'`, so the report reads no response per sheet. See
[a-download-looks-forward-and-carries-the-region-sheet.md](decisions/a-download-looks-forward-and-carries-the-region-sheet.md).

`ROWS` in `offline_audit_core.js` is a constant, declared before
anything is read, so a device with nothing stored produces the same rows
as a device with everything, all reading No. That is what makes the
table scannable, comparable between runs, and paintable before the first
reading lands.

**The first two rows were one row until SNOW-922**, and it was called
"Offline mode is on" while answering from `serviceWorker.controlled` —
"the offline machinery is installed and running", which is a different
thing from the account menu's Offline mode switch. A user stranded by
that switch read the row's green Yes as confirmation of it, and the
report never corrected them, because the mode had no row at all: the
`networkMode` reading was collected from the day this feature shipped
and consumed nowhere. The verdict then told them to "open the map once
while connected" — the one action a forced mode makes impossible, since
the worker refuses the network whatever the radio is doing. `network-use`
is that row, and `verdict-forced-lockout` is the verdict for the
combination. Full account:
[`decisions/the-way-out-of-offline-mode-is-on-the-page-it-strands-you-on.md`](decisions/the-way-out-of-offline-mode-is-on-the-page-it-strands-you-on.md).

`network-use` is deliberately **not** `critical`. A forced mode on a
device whose app is saved is working exactly as asked; it is a fault only
in combination with `app-opens` answering No, and `verdictFor` is the one
place those two meet.

**Since SNOW-1483 its forced and latched readings are `info`, not No.**
Being offline on purpose, or with no signal, is the state the page checks
readiness for, so it is never a fault against it. Hugo's plane test on
8 Nov 2026 read "13 of 14" and "not everything will be there" over a
device with everything saved, because Offline mode was the one No. An
`info` row answers in words (`answer-info-forced`, `answer-info-latched`),
is coloured neutrally, is left out of the counts line and never lowers the
verdict. Its sentence stays in the summary. `verdict-forced-lockout` reads
the reason, not the status, so the trap is still named.

**The downloads are not rows any more (SNOW-1308).** They were the one
exception to the fixed list — a named row per download under "Map
downloads" — and they moved, whole, to their own panels above the report
([The area panels](#the-area-panels)). The report's verdict still reads
the areas for "there is no map to show" and "none of your downloads will
draw"; nothing else in it names an area.

**A basemap gets its own row, in The Map.** Every download is made under
a basemap and records which, and the shared low-zoom layer is stored per
basemap too — rolling them up answers the question the per-area rows
cannot reach: *which map style will I actually see*. A device could hold
a complete Swisstopo download and be sitting on OpenFreeMap, and nothing
said so.

**The style on screen always gets a row, and says so** (SNOW-913). The
roll-up above is over what the device has *stored*, and on its own that
answered a question nobody asked. A reader who had switched to Swisstopo
— whose wide-band warm had not completed, so no record for it existed —
was shown one row, "OpenFreeMap basemap: No", about a style they were not
looking at, and no row at all for the one they were. The report has to
agree with what the reader can see; a row naming a basemap they are not
using corrodes the panel faster than a missing row would.

So `selectedBasemap` is a reading like any other: `localStorage`'s
`snowdesk.map.basemap` (`BASEMAP_STORAGE_KEY`, written only when someone
opens the picker and chooses), falling back to the deployed default the
host page carries as `data-default-basemap-key` — `settings.BASEMAP`,
which only a server can say, and which is what an untouched device is
actually looking at.

**Resolved the way the map resolves it**, not just read. `map.js` checks a
stored key against the catalogue it renders and falls back to the default
when it no longer appears:

```js
const preferred = (stored && BASEMAP_OPTIONS[stored]) ? stored : DEFAULT_BASEMAP_KEY;
```

A style retired from the picker leaves its preference behind in
`localStorage`, so a report that read the key alone would label a basemap
"on screen" that the map will not show — the same defect this row exists
to fix, one level down. `pageBasemaps()` reads the catalogue and the
default out of the **cached** page's own markup (its `data-basemap-key`
buttons and `#map`'s `data-default-basemap-key`), because that page is the
one that will boot, and `resolveBasemap()` mirrors the line above against
it. With no cached page there is no catalogue to check against and the
stored key stands — the page being absent is already the blocking row. It is first in the list whether or not a byte is
stored for it, and its label is `row-basemap-current` ("… (on screen)")
rather than `row-basemap`, because two rows reading "X basemap" and "Y
basemap" leave the reader no way to tell which is theirs.

`static/offline.html` is a static file with no server to ask, so on a
device that has never opened the picker it names no current basemap at
all — an omission rather than a guess, which is the rule every other
reading here follows.

**The row asks one thing: will I see a map at all on this style?** That
narrowing is a correction. The row used to answer two questions at once
— the style half AND the shared z0–7 base layer — and read No if either
was missing. On a device holding a complete Martigny-Verbier download
and no pinned base layer it therefore printed "Swisstopo (CH) basemap:
No" over a map that was drawing Martigny, Sion and Gstaad on screen at
that moment. A reader shown that concludes the app has no map.

So the style half alone decides it: the style document, each source's
TileJSON and the sprite, without which MapLibre cannot learn a single
tile URL and the map is blank however many tiles are pinned (SNOW-843).
Those travel with an area download, so a ready area is what makes this
Yes.

**The base layer is a caveat on a Yes, not a No.** It still matters —
it is what fills the map outside the boxes the user drew (SNOW-856) —
and it still reaches the reader, as a clause in the summary. What it
cannot be is a row of its own: every label for it either reaches for
zoom jargon, or claims something ("the complete map") that no device
ever has, because a basemap is never downloaded in full. A row whose
answer can only ever be No is not a question worth asking.

The note is also careful not to claim a blank screen, because the screen
very often is not blank. Outside a download the map draws from
`snowdesk-basemap-v1` — the passive browsing cache — which is real, is on
screen, and is not saved. So the clause says that: *outside your
downloads the map is only what you have browsed, and older areas drop out
as you look at new ones.* It used to end "may disappear when the device
needs the space", which was never the mechanism: Snowdesk trims that
cache itself, oldest tiles first, by count as the user browses
(SNOW-1060 — the cap counts tiles only, and the style documents sit
under a 200-entry backstop). SNOW-1058 corrected it, and no copy about
the passive cache may blame the device's storage.

**With nothing downloaded, the row reads the browsing cache (SNOW-1058).**
Reported from staging: `/offline/` said *"there is no map to show"* and
*"Swisstopo (CH) map (on screen): No"* while the map was drawing
Swisstopo offline behind it. The row only ever looked for a style in the
DOWNLOAD buckets, and the map was drawing from `snowdesk-basemap-v1`.

So where no ready download covers a basemap, the collector looks there
too. It takes each basemap's style URL off the cached map page's picker
(`data-basemap-url` beside `data-basemap-key`, read by `pageBasemaps`),
checks `caches.has` before opening the cache — `open` creates, and the
report never writes — lists it once, and makes one bounded `match` for the
style and one for each TileJSON a source names. The core's
`tileTemplatesForStyle` turns the style into tile-URL prefixes (a
source's own `tiles`, or its cached TileJSON's, each cut at the first
`{`; a source neither resolves — basemap.at's ESRI `root.json`, whose tile
path `map.js` builds itself, or a TileJSON not cached — falls back to its
URL's origin), and `browsedState` answers one of three:

| Passive cache holds | `browsed[key]` | Row | Verdict with no downloads |
|---|---|---|---|
| The style and at least one of its tiles | `'tiles'` | **Yes**, `reason: 'browsed-only'`, with the caveat that it is only what was browsed | `verdict-browsed-only` — *"The map shows what you have looked at, but nothing is downloaded. Download the map to ensure it isn't overwritten or deleted."* |
| The style, none of its tiles | `'style-only'` | **No**, `reason: 'style-only'` — *only the map style is saved, not the map itself* | `verdict-no-map`, as before |
| Nothing | `'none'` | **No**, `reason: 'style'`, as before | `verdict-no-map` |
| A read that did not come back | `null` | **unknown** — never a confident No | — |

**The style alone is not a Yes.** With none of its tiles MapLibre loads
the style and draws a background and nothing else — what SNOW-722 found
behind the picker's green dot, and why that dot went grey. A tile is a
passive entry with a numeric `/{z}/{x}/{y}` tail (SNOW-1060's
`isTileShapedURL` rule, restated in the core because the audit shares no
code with the basemap modules — it also runs on `static/offline.html`)
that starts with one of the style's prefixes, so a tile cached for a
DIFFERENT basemap's host does not count. A source whose tiles cannot be
resolved — an ESRI service root, or a TileJSON this device does not hold
or cannot parse — falls back to its URL's **site and directory**: the
hostname less its first label, under the source's own path
(`vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/` → any
`*.geo.admin.ch` host under `/tiles/ch.swisstopo.base.vt/v1.0.0/`). Not
the exact origin, because tile hosts are routinely siblings of the
TileJSON's (`vectortiles0`–`4`), and an origin fallback read them as
absent. Not the bare domain either, because `geo.admin.ch` also serves
other rasters — the slope overlay's, until SNOW-1073 removed it, and a
device that viewed it may still hold some — into the same passive cache,
and a domain-only match read one as basemap ground. The fallback can still count a tile
from another style under the same directory; that is only more generous
for basemaps that share one, and they genuinely draw each other's tiles.

The style and TileJSON are matched **exactly**, query included, because
that is how `sw.js`'s `_basemapStaleWhileRevalidate` serves them offline:
a style cached under another query is not one the worker would hand
MapLibre.

The browsed verdict **covers** the on-screen basemap's row as well as
`no-downloads`, so the summary does not restate a caveat the verdict has
just said. A download still decides the row whenever one is ready, and an
unreadable download bucket still answers unknown before the browsing
cache is consulted at all.

**A style the device holds nothing for gets no row**, unless it is the
one on screen. A base-layer record with an empty bucket — a warm started
and never finished — used to earn a row reading "OpenFreeMap basemap:
No" beside the reader's own style, about a map they were not looking at.
Two Nos under THE MAP is how the panel came to suggest there was no
basemap at all. The style on screen is always listed, whatever is
stored, because a reader looking at a style their device cannot draw is
exactly who needs telling.

Two questions, then, and each already has a home: *can I see anything at
all* is this row, and *can I see detail where I am going* is each
area's own panel (SNOW-1308).

Two more rows are answered from more than one reading:

- **The app opens** is the map page's HTML being in the shell cache, its
  `X-SW-Principal` stamp matching the account signed in now, *and* every
  same-origin module that page's HTML boots from being cached too. The
  user does not care which of the three failed; the summary says, the row
  does not. A page whose HTML is saved and whose scripts are not paints a
  blank frame, which is indistinguishable from never having been saved —
  so it is one question, not two. (It was two, and the second was
  labelled "The app is complete", which meant nothing to anyone.)

  **The third clause is the page's own list, not a count** (SNOW-912).
  It read `fileCounts(r).script > 0` — *is any script cached* — which is
  true on every device that has a worker at all, because `AUDIT_SCRIPTS`
  precaches two modules on install. So a device holding the HTML and none
  of the map's JavaScript read Yes and opened to a blank frame. The
  collector now reads the cached page's body, `pageDependencies()` pulls
  the same-origin `.js`/`.css` out of it, and `missingFrom()` answers it
  the way a download row is answered — the rule in
  [`docs/decisions/a-downloaded-area-is-verified-by-what-it-renders.md`](decisions/a-downloaded-area-is-verified-by-what-it-renders.md),
  applied to the page. An unreadable body is No (`reason: 'unreadable'`),
  because warming overwrites the entry and the panel's own Save control
  is therefore still the remedy; a page that names nothing on a device
  holding nothing is `unknown`, because an empty claim is not a pass.

  `sw.js` has a second implementation of the extraction
  (`_shellSubresources`) — the worker is a classic script and would have
  to `importScripts` this whole module to share one. They are held to the
  same answers by a shared fixture table in `tests/js/test_sw.js`, the
  same shape that keeps sw.js's inline core fallbacks honest. A drift
  between them means the report verifies a page against a different list
  from the one the warm fetches, which is how a row goes green over a
  page that will not open.
- **The app looks right** is the styling on its own, and is *not*
  critical: an unstyled app is ugly and usable, where an app that will
  not open is neither. It asks the same list for its **stylesheets** that
  the row above asks for its scripts (SNOW-914) — `fileCounts(r).style > 0`
  was "is any CSS cached", which the settings page's own stylesheet makes
  true on the very device reading the panel.

## Every row answers about what the user will SEE

A row that says Yes to someone looking at a blank map costs more than the
row is worth, and a false green is the only failure this panel cannot
survive. Four rows were counting something adjacent to the question, and
each of them read Yes on a device that would have shown the user nothing
(SNOW-914/915):

| Row | Counted | Asks now |
|---|---|---|
| Danger ratings | any `/api/ratings/` entry | the feed for the day the cached page will open on |
| Region outlines | any `/api/regions.geojson` entry | the country the cold open asks for |
| Bulletins you have opened | any cached page that is not the map or an account page | a page whose path is a bulletin |
| Your saved places / routes / reports / weather | the overlay row existing | a row this account can read, holding something — or, for routes and reports, the panel's own cached rows |

**The ratings row is the one that mattered most.** The map's cold open
fetches `RATINGS_URL + '?d=' + readDisplayDate() + '&country=ch'`, and
`readDisplayDate()` falls back to `#season-scrubber`'s `data-today` — the
day the **cached page** was rendered on, not the device's clock.
`_staleWhileRevalidate` matches exact URLs, so any other day's feed is a
miss and the choropleth paints nothing. The row prefix-matched the path
and said Yes for a feed from any day at all. Open the app at home on
Tuesday, open it on the mountain on Wednesday: blank map, green row —
which is the journey this app exists for. The collector now reads
`data-today` out of the cached HTML (`pageDay`) and the row asks for that
day's feed. `BOOT_COUNTRY` mirrors the country hard-coded in `map.js`; a
grep for it finds both sides.

**The bulletins row** counted every other public page, because every one
of them is cached by the visit that renders it — so reading `/help/` once
told the user their bulletins were saved. It now matches the region-id
shape Django routes bulletins on (`isBulletinPath`, restating
`RegionIdConverter.regex`, which is tight enough to reject `wp-login` and
so tight enough to reject `help`).

**The four content overlays** were answered by the presence of a row in
`data:map_overlays`. Presence is not readability: `getOverlay` returns
null for a row whose `principal` does not match the account signed in now
(favourites and routes are account-scoped, SNOW-493), so a row from
another session is on the device and invisible. Nor is presence content:
a row holding an empty FeatureCollection draws nothing. Both read Yes.
The collector now reads each row's feature count and stamp, and the three
states are told apart — Yes, No (absent, or another account's, with the
note saying which), and **unknown** for a row that is readable and empty,
because "you have no routes" is neither a capability nor a fault and
belongs on neither side of the tally.

**Three of those rows have a second source**, because the overlay is not
the only offline copy. The saved-places row also passes on a
`data:favourites` row or a guest's `data:device_saves` row (SNOW-1760), and the reports (SNOW-661) and routes (SNOW-950)
rows also pass on a `data:panel_rows` row for their panel (routes on a guest's
`data:device_routes` row too, SNOW-1761): a device
holding the panel's last list response has something to read there
whatever the map overlay holds. Leaving the routes row on the overlay
alone was what let the report say Yes while the panel beside it said
"Your routes couldn't be loaded" — a row and a surface disagreeing about
one thing on one device is the failure this panel cannot survive.

That second source is **principal-checked like the overlays**, and for the
same reason: every row in `data:panel_rows` is one user's own list, and
each panel's own module refuses a row stamped for another account. The
collector reads the stamp rather than the key alone (`readPanelRows`), and
`panelRowState` compares it **untouched** — which is the one place this
check is stricter than `overlayState`. A row carrying no stamp at all,
written before SNOW-661 began stamping them, matches nobody including an
anonymous reader, because that is what the panel does with it. Counting it
would make the report and the panel disagree the other way round.

It is also **content-checked like the overlays**. The idle warm stores a
successful list response for a user with nothing to list, so such a user
carries a panel row whose body is the empty clause and nothing else — the
panel's `features: 0`. The collector parses the body and counts its
`<li>` rows (every panel row is one, from `includes/_ugc_panel_row.html`),
and a readable row holding none answers **unknown** with the same
"you have not uploaded any routes yet" note an empty overlay gets, rather
than Yes, and rather than the No an absent overlay alone would have given.

## Two halves, doing two jobs

**The log is evidence.** One line per capability, and strictly one: label
and answer. Its job is to show that thirteen-odd separate things were
looked at, which is what makes the conclusion believable — nobody trusts
a single green tick from the app that just failed them.

**The summary is the answer.** A verdict sentence plus one paragraph of
ordinary prose saying what to expect and what fixes it, on a ground
tinted by the verdict. It is where detail a row cannot hold goes: which
area is incomplete, which account the saved page belongs to. Under both
sits the tally — "9 of 16 available offline".

The rule that keeps them apart: **a row never carries its own
explanation.** Per-row helper text made the log three times taller,
turned scanning into reading, and printed one shared remedy once per
row. `composeSummary` folds Nos with one shared remedy into a single
sentence — "Without a signal the app will show no danger ratings and
will draw no region outlines. Opening the map once while connected fixes
both." — and caps the loose clauses after it at three, because the table
above is already the inventory.

Whatever the verdict said is excluded from the paragraph: saying it twice
in three lines is how a summary starts reading like an error log.

### The build is an animation, and carries no timings

Every reading is taken before a single answer is painted. The rows then
fill in on a fixed `ROW_INTERVAL_MS` cadence. An earlier cut printed each
row's real elapsed time; on any ordinary device that was fifteen rows of
`0.00s`, which looked like precision and conveyed nothing.

What the build is for: the list of questions is on screen in full,
unanswered, from the first frame, and the reader watches each one get
settled. `prefers-reduced-motion` skips the cadence and paints the
finished report in one go — nothing is lost, because the report is
complete before the reveal starts.

## A No is not always a fault

Two rows are `critical`: offline mode being on, and the app opening. A No
on either blocks the headline verdict and paints red — there is no point
telling someone their bulletins are saved if the app will not open. Every
other No is amber: a capability this device does not have offline, which
is worth knowing and is not an error.

The all-clear is the all-clear, though. A single No anywhere downgrades
the verdict to "The app will open, but not everything will be there" —
"everything you need is on this device" printed over a table with six Nos
in it is the exact species of reassurance this feature exists to stop
being given.

### And a Yes is sometimes a Yes with a caveat (SNOW-926)

> **SNOW-1308:** the per-area rows this section describes are the area
> panels now, where the content age is a stage of its own — "Bulletins
> and weather", Yes only when `fresh` — beside the map stage, which keeps
> the tiles' answer. The reading below is unchanged and is what the
> stage reads.

A download has two halves. The tiles are a fixed grid over fixed ground
and never go stale; the bulletins, weather and ratings inside the same
boundary are new every day. That second half introduces a state the panel
had never had to express: **an area can go from complete to incomplete
overnight with nothing deleted and nothing broken.**

That must not read as a fault, so a downloaded area whose tiles verify
**keeps its Yes** and the age of its content becomes a clause in the
summary. The row asks whether the map draws, and it does — what is behind
is what the map draws *on*. The precedent is the shared base layer's
`downloads-only` reading, which is a caveat on a Yes for exactly the same
reason.

`areaContentState(area, now)` is the reading:

| | |
|---|---|
| `fresh` | `contentAt` falls on the same calendar day as the report's clock |
| `stale` | it falls on an earlier one |
| `never` | there is no `contentAt` — every area on every device on the day SNOW-924 shipped, and a real caveat rather than a No: the map draws, with nothing on it |
| `none` | the base layer (no boundary, so no content half) or an area whose tiles do not verify (already saying something stronger) |

**Calendar days, not elapsed hours, and in the reader's own zone.** The
question is "does this device hold *today's* bulletin", and a bulletin
belongs to a date rather than to a twenty-four-hour window: content
fetched at 23:00 last night is a day behind by 07:00, and content fetched
at 06:00 this morning is not.

The stale areas are **grouped**, not noted per row — one sentence naming
them all with one shared remedy, rather than filling the summary's
three-clause cap with the same fact restated over rows the table already
lists. A row still never carries its own explanation. An unparseable
stamp reads as `none`: a corrupt field is not evidence of anything.

### The remedy is on the panel (SNOW-925; moved by SNOW-1308)

Every area whose tiles verify carries one control, **Sync now**, on its
panel, which fetches that area's content and then **re-reads storage**
and repaints the panels (and the report, if it is on screen). The panel
already refuses to claim a green it has not verified, and the one place
the report is allowed to say a fetch worked is after checking.

SNOW-925 offered it only to a row reading `stale` or `never`, on the
ground that a `fresh` area has nothing to do. SNOW-951 widened
`completableArea` to every area whose tiles verify, and the reason is who
is asking: the control is now also what the network menu lands on (one
area per press under SNOW-951, every area under SNOW-1141's `?sync=all`),
and to a user about to lose signal `fresh` is an inference from a stamp while the thing they are going to rely on is the data. See
[a-pre-departure-sync-is-unconditional.md](decisions/a-pre-departure-sync-is-unconditional.md).
On the map page a sync fetches only what changed since SNOW-1416
([sync-fetches-only-what-changed.md](decisions/sync-fetches-only-what-changed.md));
`/offline/` keeps its own sequence.

**`?sync=all` runs every area** (SNOW-1141) — the network menu's Sync
handed to this page until SNOW-1415, which sent it to the map instead
(`/map/?sync=all`, removed by SNOW-1420, when the press became the Downloads
sheet's Sync all); the runner stays for the debug page's own use. The report runs, then
`offline_ready_core.js` (the same runner the menu uses on the map) drains
the mutation queue and fetches each area's content in turn; an area with no
control (its tiles do not verify) counts as not ready and is not fetched.
The report runs again over the result, and the status line under it states
the outcome ("1 of 2 ready · 2 changes still waiting to send"). SNOW-1415:
each area's content is warmed one stage at a time (bulletins, weather, the
reader's things), and the status line names the stage it is on.

**The panels stamp what they read** (SNOW-1415). Every settled paint writes
each panel's map and things answers onto its area record as `verified`
(`pwaOfflineAudit.stampVerified`, `verifiedFromStages`), so the Downloads
sheet's row dots (SNOW-1420; the header's connection panel under SNOW-1415)
can answer for the area from the record alone.
Only Yes and No are written, so static/offline.html, which cannot read
tiles, never overwrites what the map learned. See
[downloads-is-the-home-for-offline.md](decisions/downloads-is-the-home-for-offline.md).

**`?sync=<area id>` runs it on arrival** (SNOW-951). The page takes its
report first — if the area cannot be updated, no control is painted for
it and the report names the remedy instead, which is the honest answer —
then finds that area's control and presses it. Either id form resolves:
the bucket id as minted, or a bare region id through
`pwaBasemapDownloadCore.areaIdForRegion`. The parameter is removed with
`history.replaceState`, so a reload does not re-run a fetch that was
asked for once.

A third cell, and the two-cell rule survives it: that rule is about per-row
*explanation* — the prose that kept growing back — and a control is not
prose. One action, so a bare control rather than a "…", the same threshold
the Manage downloads sheet applies.

**What it fetches, cheapest first:** the map shell if the report just said
it is not saved; the four overlay feeds, whole and unfiltered; then the
bulletins and weather sheets inside this area's boundary; then (SNOW-965)
the reader's own things in it, from `/api/area-items/` — each trip's page
and `route.geojson`, and the weather sheet each pin borrows its forecast
from, which can sit outside the boundary. The same core composes them as
on the map (`areaItemURLs`), weather sheets are dated with the SERVER's
day, the panel's `data-today` (`?date=`, the url the map's sheet asks for
and the only one the worker answers offline; the device clock would miss it
across a timezone or a midnight, so bulletins alone keep the press-time
rule below), and an items endpoint that was asked and did not answer
makes the run short. A signed-out reader is rendered no items endpoint
and asks for nothing.

**The days are the map's (SNOW-1312): today and forward only.** The
ceiling is `pwaCalendarCore.latestKnownDate` over the season ratings
(`data-ratings-url?country=ch`, the map's own read — `calendar_core.js` is
loaded on `/offline/` for it), and the window is the shared
`pwaBasemapDownloadCore.forwardContentDays`, so an Update saves the same
days as a map download: nothing from before today. For those days it also
warms each region's map sheet (`data-region-sheet-url`) and the dated
ratings feed (`/api/ratings/?d=<day>&country=ch`), plus each country's
season ratings — the scrubber's payload, which the map's download warms
with its feeds. A sheet or a feed that fails to warm is a failure in the
run's tally, so the area is not stamped complete over it. See
[a-download-looks-forward-and-carries-the-region-sheet.md](decisions/a-download-looks-forward-and-carries-the-region-sheet.md)
and
[an-area-download-carries-your-trips-and-borrowed-forecasts.md](decisions/an-area-download-carries-your-trips-and-borrowed-forecasts.md). Everything goes
through `self.pwaWarmCache` — the worker's own warm path — because the
worker stamps a same-origin HTML response with the principal its body
declares, and a `cache.put` from the page writes an entry the worker
refuses for ever.

**What it deliberately does not fetch is tiles**, and that is the boundary
of what this page can honestly offer. The tile half needs the loaded
basemap style — its sources, its sprite, its TileJSON — and that exists
only on the map. Re-deriving it here would be a second copy of the whole
basemap pipeline on a page with no map, which is exactly the drift
`basemap_downloaded_areas.js` was extracted to prevent. A row whose tiles
do not verify is not offered the control at all; it keeps the remedy
`note-area-incomplete` already names, on the Manage downloads sheet —
"Sync now" since SNOW-951 folded that sheet's Repair and Refresh into one
item.

The endpoints the plan is built from — `regions.geojson` per country,
`weather.geojson`, the weather-detail template, the four feeds,
`area-content` and (SNOW-965) `area-items` with the trip page and route
templates, (SNOW-1312) the ratings feed and the region-sheet template,
(SNOW-1318) the resort-sheet template — each resort `area-content` names
is warmed per forward day, and an answer without `resorts` is a short
plan — and today's date — are rendered onto the panel root by
`apps.public.views.offline_page`. The map reads the same endpoints off
`#map`'s own dataset; this page has no `#map`, and re-deriving them
client-side would be a second copy of routing only the server can answer
for. `static/offline.html` has none of them, which is also the right
answer there: the control is gated on their presence, and a page reached
with no connection cannot fetch anything anyway.

Every country is asked, not the ones some client state happens to hold —
SNOW-931's lesson, applied where there is no `pwaMapCountries` to ask. A
country whose feed fails leaves the plan short, and the run records
`contentIncomplete` (SNOW-932) rather than stamping a completion over it.

Three properties the run holds itself to, each of which the review of
SNOW-925 found missing from the first cut:

- **The bulletin day is resolved at press time**, from the client's own
  clock. The rendered `data-today` is the date the HTML was rendered on,
  and this page is warmed into the shell and reopened from cache — so on a
  tab left open across midnight, or a cached copy reconnecting the next
  morning, it names yesterday. Warming yesterday's bulletins and then
  stamping a completion is the false green the report exists to prevent,
  one layer down. The rendered date remains the fallback for a clock that
  will not answer.
- **A missing weather manifest is a shortfall, not a completion.** The
  manifest is what the weather-sheet URLs are *derived* from, so a request
  that fails or comes back malformed leaves the plan naming no sheets while
  the warm of everything else succeeds. It is held to the same standard as
  each region feed.
- **The manifest fetches are bounded.** `pwaWarmCache` settles on the
  worker's own budget; these do not go through it, and without a bound a
  connection that stalls without rejecting leaves the operation pending for
  the browser's full network timeout — the button disabled, the status line
  mid-sentence, and the verification re-run never reached. Same rule as
  every other read on this page (SNOW-918): a bound that expires reads as a
  feed that did not answer, which makes the plan short and the run report
  failure.

## It always finishes

The report shipped able to hang. Every reading was an unbounded `await`
on Cache Storage or IndexedDB, `run()` was called unawaited from a click
handler with no `catch`, and the two together have exactly one visible
symptom: the skeleton rows on screen, unanswered, under a status line
reading **"Checking…"**, for ever.

Which is what happened, on an iPad, to the one reader this panel was
written for — someone whose app had frozen after an update insisting it
was offline, and who had already had to reset local data to recover.
Below it in the same screenshot, the reset panel read "Loading…". The two
have no code in common; what they share is a store that had stopped
answering and a `catch` written against a rejection it never sent.

Three rules now hold, and each one is a test:

**Every reading is time-bounded.** `bounded()` wraps every call into
Cache Storage, IndexedDB and `navigator.storage`: `READ_BUDGET_MS` (4s)
each, `COLLECT_BUDGET_MS` (20s) for the run, and a latch at
`READ_LATCH_THRESHOLD` (3) consecutive overruns so a device with a wedged
store and twelve downloads says so in about twelve seconds rather than
paying the budget once per read. Any reading that lands resets the count.
This is `sw.js`'s rule for the network, applied to storage — see
[`docs/decisions/bounded-offline-read-paths.md`](decisions/bounded-offline-read-paths.md),
whose "Extended to storage reads" section is the reasoning.

**A reading that overran is `unknown`, never an absence.** The rule three
sections down, which the bound had to be built around rather than
through. `cacheNames()` returns `null` rather than `[]` for a Cache
Storage it could not list, a bucket reading carries `readable`, and
`cachesReadable: false` sends the five cache-derived rows — `app-opens`,
`app-looks-right`, `danger-ratings`, `region-shapes`, `bulletins` — to
`unknown`. A bound that fell back to an absence would print **"The app
will not open without a signal"** over an app that opens perfectly, and
tell a user with 200 MB of downloaded maps that nothing was stored and
they should download them again. Those are worse than the hang.

**A run that throws is a report.** The collector's failure is caught,
every row reads `unknown`, the verdict is "This check could not run on
this device", and **Copy is offered** — carrying the thrown message and
the list of readings that did not answer. A phone with no devtools is the
only place that evidence will ever exist, which is what makes the copied
report the deliverable of a failed run rather than a consolation.

What the panel will not do is guess. A crashed run with no readings would
otherwise answer "offline mode has not been set up on this device" — a
confident, wrong diagnosis of a worker that is running fine, from a check
that never ran.

## Three rules worth keeping

**A reading that could not be taken is `unknown`, never `yes`.** The
report is read by someone already let down once by a surface that said
everything was fine. An `unknown` row shows a dash and counts towards
neither half of the tally — a browser with no `storage.estimate()`, an
unreadable IndexedDB, an area whose record names no dependencies (one
downloaded before SNOW-844) each say so on their own row.

**It reads storage directly; it never asks another module.**
`pwaBasemapAreas`, `pwaBasemapDownloadCore` and `pwaDb` all expose
readers for most of this, and none is used. A report whose job is to
catch storage and the app disagreeing must not take the app's word for
what storage holds — SNOW-843 was three surfaces agreeing an area was
downloaded while the map drew nothing. It also has to run on
`offline.html`, where none of those modules exists.

The one consequence is a deliberate twelve-line restatement of
`missingRenderDependencies` inside `offline_audit_core.js`, against the
same contract. Importing it would mean precaching ~135 KB of tile
arithmetic for a recovery page.

**One exception, for arithmetic only (SNOW-1138).** An area downloaded
with terrain data is judged on its terrain-class tiles, exactly as the
Manage downloads sheet's `markIncompleteRows` judges it. Which tiles an
area's ground implies is not a storage reading, so the collector asks
`pwaBasemapDownloadCore.areaTerrainClassTileURLs` — the same pure function
the sheet and the region roundel go through — fed the template off
`[data-offline-audit][data-terrain-class-tile-url]` and the tileset's
rectangle and band off `pwaTerrainFilterCore`. SNOW-1728 adds the
steepest-ground-within-40-m tiles to the same reading, off
`data-terrain-msa-tile-url`, `pwaTerrainMsaCore` and the Swiss outline. `/offline/` loads both
cores; `offline.html` loads neither, and there (or with no template) the
reading is `terrainTiles: null` and the report makes no claim about class
tiles — the sheet's own answer when it has no template.

**It lists what the sheet lists (SNOW-1138).** A pinned bucket no record
accounts for is an area: an ORPHAN (a download that never finished) gets
a panel whose map stage reads No, with Remove — its only action, now on
the panel itself (SNOW-1308) — and no Sync control. An unrecorded `base-<basemapKey>` bucket reads as that
basemap's base layer, as the shared reader names it (SNOW-863). Before
this the orphans were collected and never shown, so a device holding one
read clean here and "Incomplete" on the sheet.

**It never writes** — the report. Every read is read-only, `caches.has` gates every
bucket read (`caches.open` *creates* on miss, which would turn "this
area is gone" into "this area is empty" for every run after the first),
and IndexedDB is opened with no version so it cannot trigger an upgrade.
The one action goes through the worker.

## The way out of the offline page

`static/offline.html` tells its reader, in its own body copy, that the
interactive map is the part of Snowdesk built to work offline — and for
its whole life it then offered **Retry**, the one control that cannot
succeed without a signal, and no link to the map. Someone whose map was
saved on the device the whole time was being shown a wall.

`pwaOfflineAudit.canOpenMap()` is the narrow version of the `app-opens`
row for a caller that needs one boolean on page load: the shell caches,
the map entry in one of them, its `X-SW-Principal` stamp, and the
account signed in now. Bounded like every other reading here, and false
on any doubt — a link that lands the reader straight back on this page
is worse than no link.

It deliberately does **not** check the page's scripts the way the report
does. This gates a link, not a claim: a page that half-loads still beats
a dead end, and the full report is one press away.

When it answers true the map becomes the page's primary action and Retry
steps back to outlined, because only one of the two can work right now.

## The one action

**Save the map page for offline** — `self.pwaWarmCache(['/map/'])`. Shown
only with a controlling worker, a connection, and a map page that is
actually missing for this account. It goes through the worker's own
`warm-cache` message rather than a `cache.put` from the page because
SNOW-624 made `_warmCache` stamp a same-origin HTML response with the
principal its body declares, and an unstamped entry is one the worker
refuses for ever. SNOW-912 made that same path pull the page's
same-origin scripts and stylesheets too, so what the button saves is a
map page that opens rather than one that paints a blank frame.

The gate reads the `app-opens` check's `status` from
`offline_audit_core.js`, and offers the control for **every** failing
state. It once read a row called `map-page` and a status of `ok`, neither
of which the core has ever produced, so the lookup found nothing and the
button was hidden on every device — including the one whose verdict was
telling its owner, in red, to go and open the map. Any future gate here
names ids and statuses the core actually emits
(`tests/js/test_offline_audit.js` holds the line).

It also briefly excluded `reason: 'scripts'`, on the reasoning that
warming fetched only HTML. It has not fetched only HTML since the commit
that introduced the gate — `_warmShellSubresources` fetches the modules
the page names and the cache is missing — so the exclusion left the one
state the repair was built for with no way to reach the repair. Every
failing state is offered the control; the re-run afterwards is what says
whether it worked.

**Copy report** puts the whole thing on the clipboard as text, for the
same reason `debug_log_panel.js` has a Copy: a phone with no devtools is
the only place this data exists.

SNOW-1487: the text ends with a `## sync steps that did not finish`
section, one line per step each area's last sync left in `verified.steps`
— the step, its reason, how far it got and the space it needed against the
space there was ("Verbier: basemap network 212/528 (needs 30 MB)"). The
collector carries each area's `verified` stamp into the readings for it,
and `buildReport` lists the areas with steps as `areaSteps`. The Downloads
sheet says these in plain words under the row; the report is where the
`budget` and `quota` reasons and the MB pair are spelt out
([`decisions/a-failed-addition-never-hides-a-working-map.md`](decisions/a-failed-addition-never-hides-a-working-map.md)).

SNOW-1582: it also carries a `## last download of each area` section
(`lastDownloads`, `runLines`): each area's newest run from
`log:download_runs`, its outcome and kind, each stage with its counts and
reason, and every failure as `stage path status kind`. Paths only; the
log never stored a query string.

### Copy report from the map (SNOW-1488)

The installed app has no address bar, so its reader cannot reach this page
at all, and Hugo ruled (10 Nov 2026) that the page stays unlinked. The
Downloads sheet's header "…" menu carries **Copy report** instead
(`public/partials/_map_downloads_header_actions.html`). It calls
`pwaOfflineAudit.copyReport(host)`, which takes the same readings, builds
the same report and assembles the same text as this page's Copy (one
helper, `reportTextFor`), then toasts the outcome.

`host` is the sheet's hidden `[data-offline-audit-host]`. It carries the
attributes this page's `[data-offline-audit]` does, from one partial
(`includes/_offline_audit_host_attrs.html`) over one context helper
(`apps.public.map_shared.offline_audit_context`), so the two reports run
the same checks. It is deliberately not `[data-offline-audit]`: `init()`
binds those, and the map has no panel to bind. The map gets the two audit
scripts from its `map_surfaces` bundle, which the shell re-warm caches with
the map, so Copy report works with no signal.

## The area panels

SNOW-1308. One panel per downloaded area, above the report, on both
hosts, answering *will this area work without a signal?* The rules, the
verdict table and why they are what they are are in
[an-area-is-answered-by-its-own-panel.md](decisions/an-area-is-answered-by-its-own-panel.md);
what follows is how they meet this module.

- **One collection.** The panels take no storage walk of their own.
  `bind` publishes each collection as `snowdesk:offline-readings` and
  answers `pwaOfflineAudit.latest()`; `offline_journey.js` asks for one
  read on load (`refresh`, which collects without painting the report)
  so the panels are answered before anyone presses Run the check.
- **What the collector keeps for them.** Each record's tile `template`,
  its `items` expectation — stamped with the principal of the session
  that synced it, which is what decides whose names may be shown — and
  its `principal`, beside the `z` / `bbox` / `band` SNOW-1138 already
  kept.
- **A refresh is never dropped.** One asked for while a run or a sync
  holds the panel is queued and runs after it, so a Remove always ends in
  a repaint from storage.
- **The one reading that is not storage.** Whether every basemap tile the
  ground implies is in the bucket — `blobFullyCached` over the bucket's
  listed entries, asked by `offline_journey_core.js`'s `tileReading` of
  `pwaBasemapDownloadCore`. `static/offline.html` loads it too since
  SNOW-1483. Before that its map stage read "Can't tell" on every area
  (Hugo's plane test, 8 Nov 2026).
- **The controls.** Sync now and a "tap to fix" verdict call
  `pwaOfflineAudit.syncArea` (or `syncAll` on a `?sync=all` page) —
  `fetchAreaContent` below, unchanged, which now also stamps the items
  expectation through `stampContentRecord`. Remove calls
  `pwaBasemapAreaRemoval.evict` — the map's own removal, after the
  sheet's own confirmation — and then `refresh`.
- **Located.** "User data" is the trips and pins `/api/area-items/`
  places inside the area's rectangle (see the glossary), as the last sync
  recorded them.

### Last download (SNOW-1582)

Each panel has a **Last download** block under its stages
(`offline_journey_core.js` `downloadLog`, painted by `renderLog` from
`#offline-journey-log-template` and its run and line templates). It shows
the newest run from the [download run log](offline-map.md#the-download-run-log-snow-1582)
— when, which kind, its outcome, each stage's "ok of planned" and every
failure by path and kind ("Not found on the server", "No connection",
"Server error 503", "Storage full") — and up to four earlier runs folded
under "Earlier downloads". A run the device stopped reads "Download
stopped by the device". **Copy** puts that area's log on the clipboard.

- **Every View log has a target.** An area with runs but no record (an
  orphan, or a download that failed before it was recorded) gets a
  log-only panel: verdict "failed", no stages, no Remove.
- **The hash opens it.** Each panel's id is `area-<id>`; a load or
  `hashchange` with `#area-<id>` opens and scrolls to that panel
  (`openHashed`).
- **The reading.** `offline_audit.js` reads the store with
  `bounded('store:log:download_runs')` (`readDownloadRuns`), reading a
  `running` entry whose heartbeat has been quiet for two minutes as
  `stopped` through the core's `readEntry`, or the same rule inline on `static/offline.html`, which does
  not load the run-log modules.

## Precaching

`sw.js` warms the modules onto the device on install, by their unhashed
`/static/` paths — the ones `offline.html` requests, since production
serves hashed static URLs and ordinary browsing never puts these in the
shell cache.

SNOW-1308 added the panels' two files and the shared removal to the
same list, so downloaded areas never vanish from the fallback page.
SNOW-1483 added `basemap_download_core.js`, so their map stage can be
read there.

They are in `AUDIT_SCRIPTS` and **not** in `PRECACHE_URLS`, which goes
through one atomic `cache.addAll` where a single failed entry fails
`install` and leaves the device with no worker at all. The audit is not
worth that risk: warmed individually through `Promise.allSettled`, a
missing file costs the panel and nothing else. Both hosts self-guard on
`window.pwaOfflineAudit` being present, the same way the reset panel
guards on `window.pwaResetLocalData`.

## Tests

| What | Where |
|---|---|
| The report model — verdicts, statuses, every degraded reading | `tests/js/test_offline_audit_core.js` |
| The collector and the rendered DOM | `tests/js/test_offline_audit.js` |
| The browsing-cache reading — `pageBasemaps` URLs, `tileTemplatesForStyle`, `browsedState`, the row and verdict (SNOW-1058) | `tests/js/test_offline_audit_core.js` ("the passive browsing cache"); the probe that never creates the cache is `tests/js/test_offline_audit.js` ("the browsing-cache probe") |
| Storage that hangs rather than rejecting — the bounds, the latch, the throw | `tests/js/test_offline_audit.js` ("a device whose storage stops answering") |
| The area panels — stages, verdicts, the tile reading, your things | `tests/js/test_offline_journey_core.js` |
| Last download — the panel's log, log-only panels, the hash, Copy; the report's downloads section (SNOW-1582) | `tests/js/test_offline_journey_core.js`, `tests/js/test_offline_journey.js`, `tests/js/test_offline_audit_core.js` |
| The panels' DOM on the fallback page's own templates, Sync now and Remove wiring | `tests/js/test_offline_journey.js`; Sync now's payload is still `tests/js/test_offline_audit.js` ("Sync now, on the area panels") |
| The shared removal | `tests/js/test_basemap_area_removal.js` |
| The items expectation stamped by the map's syncs | `tests/js/test_map_download_content.js` (SNOW-1308 block) |
| The panels' host, templates and precache on both pages | `tests/public/test_offline_journey.py` |
| Both hosts' markup, the strings-template drift check, the precache | `tests/public/test_offline_audit_panel.py` (SNOW-930 moved it out of `tests/accounts/test_settings_offline_audit.py`); the `/offline/` page itself, its endpoints and its activation warm are `tests/public/test_offline_page.py` |

No Playwright test. Everything here is either arithmetic or a DOM
assertion jsdom can make, and `tests/e2e/` is a dozen smoke tests
([client-side-tests.md](client-side-tests.md)).
