---
name: an-update-carries-your-downloaded-content-across
description: sw.js carries downloads after activate — _carryShellContent, _settleShell, _openShellCache, SHELL_CARRY_BUDGET_MS, pwa.sw.content_carried
status: current
last-reviewed: 2026-12-01
---

# An update carries your downloaded content across

**Decision** (SNOW-1311). After an update, `_carryShellContent()` in
`static/js/sw.js` copies the user's content from every old
`snowdesk-shell-*` cache into the `CACHE_VERSION` cache, and no old shell
cache is reaped until it has. Since 1 Dec 2026 this runs **after** the
activation, not inside it (`_settleShell`, below):

* **What.** Every same-origin entry — bulletin pages, weather sheets
  (`public-json`), trip routes (`private-json`), `STATIC_PATHS` feeds such
  as `/api/ratings/`. The one exception is an old static asset (`'static'`
  by an extension in `STATIC_SHELL_EXTENSIONS`, not a `STATIC_PATHS` feed)
  that no carried HTML page references, found with `_shellSubresources`
  over each carried page. Since 30 Nov 2026 an old copy of a shell page
  saved under a query (`/map/?…`, `/offline/?…`;
  `_carryIsOldShellPageCopy`) is left too, when a bare copy stamped for the
  same principal survives the update.
* **As stored.** `cache.put(request, oldResponse)`, so an `X-SW-Principal`
  stamp survives and no read path changes. Another principal is refused a
  carried private entry exactly as before.
* **Never over the new install.** An entry the new cache already holds is
  skipped.
* **Date precedence.** For a url held by several old caches, the copy
  with the newest `Date` header wins; a missing or unparseable `Date`
  loses to a present one; a tie keeps the first seen. Never enumeration
  order.
* **Complete or keep.** The carry resolves to `{result, copied, skipped,
  failed, bytes}`. Old shell caches are reaped only on `complete`. A
  failed put, a `QuotaExceededError` or `SHELL_CARRY_BUDGET_MS` (30 s)
  expiring is `incomplete`, and **every** old shell cache is kept for the
  next activation to finish. `map-shell-*`, old basemap versions and the
  legacy pinned cache are reaped as before.
* **Reported.** `_debugLog('shell.carry', …)` and
  `pwa.sw.content_carried` (`cache_version`, `result`, `copied`, `failed`),
  only when there was an old shell cache to carry from.

* **Not on the activation's critical path** (1 Dec 2026). `activate`
  reaps only what is not a shell cache, claims, and starts `_settleShell`
  without awaiting it: the carry, then the reap of the old shell caches if
  the carry completed, then `_rewarmShell`. The fetch and message handlers
  pass the run to their own `waitUntil` while it lasts. Until it has
  finished, every read path opens the shell cache through
  `_openShellCache`, whose `match` and `matchAll` fall back to the old
  shell caches on a miss: the same entries the carry would copy, newest
  `Date` first, and an old query copy of a shell page only when no bare copy
  for its principal replaces it. Its `keys` lists the old entries too.
  Writes go to `CACHE_VERSION` only, and a delete removes the url from every
  shell cache. Either marks the url (`_shellTouched`): its old copy is never
  answered again, and the carry, which re-checks each url before it copies,
  never puts it back over a fresh route or a revoked one.
  `_heldForOffline` still counts `CACHE_VERSION` alone, so the next sync
  fetches an uncarried entry into it.

## Why

Every deploy changes `CACHE_VERSION`, and `activate` deleted every older
shell cache. That cache is where `_warmCache` writes everything an area
download saved, and every read path opens `CACHE_VERSION` only. Since
SNOW-1025 a routine update applies silently the next time the tab is
hidden — typically the evening before a tour, when the user has just
downloaded their area. They lost signal next morning with a map and no
conditions, and no surface said so.

A second, version-independent content cache would also have fixed it, but
it would change every read path and every principal check. Carrying the
entries as stored changes `activate` only.

**Hashed assets.** A carried page names its own `map.<hash>.js`; the new
install's assets have different names, so the page needs its old ones to
draw offline. Assets no carried page names are dead weight, and are left.

**Complete or keep.** An old shell cache is the only copy of whatever the
carry did not reach. Reaping it after a partial carry would be the bug this
fixes, made intermittent.

**Quota abort** (Hugo's decision). Once the origin is out of quota every
later put fails the same way, and the old caches are kept regardless. Stop
at the first one rather than spending the budget on certain failures.

**No expiry** (Hugo's decision). Content is carried whatever its age.
Downloads hold only today onward since SNOW-1312, so what a carry moves is
bounded by what the user downloaded, and a dated url is never served for
another day.

## Consequences

* The first cut awaited the carry inside `activate`, on the reasoning that
  a silent update applies while the page is hidden, so nobody watches it.
  That was wrong, and was corrected on 1 Dec 2026. Every fetch made while a worker is `activating` waits for the
  activation to finish, and the user who hid the app is the one who opens
  it again. An installed app launched during the carry sat on the iOS
  launch screen until the carry and the re-warm were done: one `/map/` load
  on release 85 waited about 29 s for its first byte, and a local replay
  with a slow carry held the launch for 12.4 s. The activation now settles
  at once, and the carry costs a launch nothing (`_settleShell`).
* A carry the worker is recycled through, or that runs out of budget,
  leaves the old shell caches on disk, and `_openShellCache` keeps reading
  them until the next activation finishes the job. One extra `match` per
  old cache is the price of a miss in the meantime.
* Disk briefly holds two copies of the carried content, which is also why
  quota can bite here and nowhere else.
* An old `/map/` page is carried with its old assets. Online, `_rewarmShell`
  replaces it straight away; offline it is the last page that worked, as it
  was before the update.
* **Query copies of a shell page are not carried** (30 Nov 2026). A shell
  page is the app, not content: `activate` re-warms it at its bare path and
  `_searchlessMatch` serves that copy for any query. A `/map/?…` copy saved
  under an old release names that release's scripts, and an exact match is
  served ahead of the bare page, so carrying it kept a page that could open
  blank. One saved before 5 Nov survived to 30 Nov on Hugo's phone and made
  `/offline/`'s "The app opens" row read No. A query copy with no bare copy for its
  principal is still carried: it may be that account's last page to open.
* A device that never completes a carry (permanently short of quota) keeps
  accumulating old shell caches. `pwa.sw.content_carried` with
  `result: incomplete` is the figure that would show it.
* Supplements
  [`the-shell-is-rewarmed-after-an-activation.md`](the-shell-is-rewarmed-after-an-activation.md):
  the carry runs first, so the re-warm's cache checks find the carried
  assets and skip them.
