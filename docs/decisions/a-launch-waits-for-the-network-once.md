---
name: a-launch-waits-for-the-network-once
description: Launch wait on weak signal — NAVIGATION_SAVED_COPY_BUDGET_MS, NAVIGATION_FAILURE_GRACE_MS, _holdsSavedNavigation, _networkFirst
status: current
last-reviewed: 2026-11-15
---

# A launch waits for the network once, and briefly when a saved copy exists

**Decision.** `_networkFirst` in `static/js/sw.js` gives a navigation
`NAVIGATION_SAVED_COPY_BUDGET_MS` (2 s), not `NAVIGATION_FETCH_BUDGET_MS`
(5 s), when the worker holds a page it could serve instead
(`_holdsSavedNavigation`; for `/` that page is the map shell). A navigation
whose network attempt fails is remembered for `NAVIGATION_FAILURE_GRACE_MS`
(15 s), and a navigation inside that window answers from the cache without
trying the network. A navigation with nothing saved keeps the full 5 s.

## Why

On one bar with no data getting through, the installed app showed only its
launch screen for 10 s when it opened at `/` and for 5 s at `/map/`
(measured 15 November 2026, staging, a proxy that accepts and never answers).
`/` waited the full budget, `_networkFirstFallback` redirected it to `/map/`,
and that navigation waited the full budget again: the same dead route, proved
twice. One timeout does not latch the worker (`OFFLINE_LATCH_THRESHOLD` is 3),
so nothing stopped the second wait.

The launch screen cannot say what is happening. On iOS it is the fixed
`apple-touch-startup-image` (SNOW-878), held until the page first paints, so
a wait before the first paint looks like a hang. Cutting the wait was chosen
over drawing a progress screen of our own, which is a larger build and would
show on every launch, good signal included.

After the change the same launches paint in about 2.6 s at both `/` and
`/map/`. On good signal nothing changes: a healthy navigation answers well
inside 2 s.

## Trade-offs

- A connection that is live but slower than 2 s to first byte now gets the
  saved page instead of the live one. That page is the shell; its feeds still
  refresh, and `stale_day.js` reveals the stale-day notice when the saved
  page's day is not today (SNOW-920). That notice can show more often.
- The grace is a narrow memory, not a latch: it covers navigations only, any
  navigation the network answers clears it, and a navigation with nothing
  saved still tries the network.

SNOW-920 left "lowering the navigation budget" out of scope; this record is
where it was taken up.
