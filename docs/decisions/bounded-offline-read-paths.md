---
name: bounded-offline-read-paths
description: sw.js read paths and the page's storage reads are time-bounded and latch — _boundedFetch, OFFLINE_LATCH_THRESHOLD, /livez, bounded()
status: current
last-reviewed: 2026-11-22
---

# Offline read paths are bounded, and latch

**Decision.** Every service-worker **read** path (`_networkFirst`,
`_staleWhileRevalidate`, `_basemapStaleWhileRevalidate`) fetches through
`_boundedFetch`, which aborts after a fixed budget. Three consecutive budget
expiries **latch** the worker into an offline mode in which read paths do not
call the network at all. The latch lifts on a bounded probe to `/livez`, on the
`online` event, or on the user's own control — the "Offline mode" row in the
network menu (the account menu until SNOW-921). `_warmCache` is exempt from both — from the **latch**, not from the
user's own offline mode (see below).

**Amended by SNOW-748.** The mode has three values, not two: `auto`, `offline`
(the worker latched itself) and `offline-forced` (the user asked). Everything
below about bounding applies to `offline`. `offline-forced` is bounded by the
user alone — see "The one exception".

## Why

The whole offline story was written as `catch` branches, which assume a failing
network **rejects**. That is true when the radio is off or the request is
refused, and it is what every test and every manual DevTools "offline" check
exercises.

It is not true on the London Underground, in a valley with no coverage, or
behind a captive portal that black-holes traffic. There the radio is *attached*
— `navigator.onLine` stays `true` — but there is no route, so `fetch` neither
resolves nor rejects. It hangs on TCP retries for tens of seconds to minutes.
The catch never runs. The fallback never engages. The app shows a blank page
for minutes while the data it needs sits on disk, and its own downloads panel
(reading IndexedDB, instantly) cheerfully lists 222 MB of downloaded regions
the map cannot show.

That is the bug this decision exists for, reported from an actual Tube journey.

## Why a timeout alone was not enough

The obvious fix is a per-request timeout, and it is necessary but not
sufficient. It converts one multi-minute hang into a 3–5 second hang **per
request, indefinitely**. A day of ski touring out of signal would mean paying
that on every navigation and every uncached tile — better than a blank screen,
and still an app that feels broken for as long as you are out.

So the two mechanisms have distinct jobs, and conflating them is the mistake to
avoid when editing this code:

- **The budgets are the detector.** They exist to convert a hang into the
  rejection the existing fallbacks were already written against, and to feed
  the latch. `NAVIGATION_FETCH_BUDGET_MS` and `SHELL_FETCH_BUDGET_MS` are 5s,
  `BASEMAP_FETCH_BUDGET_MS` is 3s.
- **The latch is the fix.** `OFFLINE_LATCH_THRESHOLD` (3) consecutive timeouts
  and the worker stops asking: a cache hit serves, a miss returns the
  synthesized 504 immediately, indefinitely, at no per-request cost. Any
  successful read resets the counter, so one slow request never latches alone,
  while a map view's burst of tile requests recognises a dead radio in about
  nine seconds.

A **refusal** deliberately does not count toward the latch. A refusal is also
what the browser gives for a blocked request, a CORS failure, or a DNS miss on
an otherwise healthy connection — latching on those would take the app offline
while the network is fine.

## The ordering fix that came with it

Both stale-while-revalidate paths started their `fetch` *before* reading the
cache, so every request — cache hits included — launched a network call. With
no route, a single map view left several hundred hanging requests holding
connection slots, and the requests that genuinely needed the network queued
behind them as sockets timed out one by one. That is what made the failure look
intermittent rather than clean. The cache is now read first; revalidation is
fired unawaited behind a hit, and skipped entirely when there is no route.

## Coming back is the safety-critical half

A latched app is serving **cached avalanche ratings**. Leaving it latched
longer than necessary is the one genuinely dangerous outcome here, and it is
worse than the slowness the latch removes. Three mechanisms bound it, and none
of them should be removed as "noise" without replacing it:

1. A bounded 2s probe to `/livez` on a 30s → 60s → 300s backoff. `/livez`
   (`apps/core/views.py`) does no work, never reads `request.user`, never
   touches the database, and no middleware reads the session for it, so it
   measures the route and nothing else. The last backoff step repeats rather
   than growing, so a device left latched overnight still notices signal within
   five minutes.
2. The page's `online` listener, which asks for an immediate unlatch rather
   than waiting out the backoff.
3. The header connectivity symbol, which goes struck-through whenever the
   worker is latched — including while `navigator.onLine` is `true`, which is
   the case an `onLine`-only indicator cannot represent — and the toast behind
   it, which names the state and carries the user's own "Try reconnecting"
   control. (SNOW-748: this was the offline banner until that ticket replaced
   it with a permanent symbol plus a toast one press away.)

## The one exception: `offline-forced` (SNOW-748)

A user who switches "Offline mode" on gets **none of the three**. No probe is
scheduled, an `online` event does not lift it, and a read-path timeout cannot
convert it into an auto-latch. That is a deliberate hole in the rule above, so
it needs a reason.

**It is not a guess that can be wrong.** The three mechanisms exist because a
latch is the worker *inferring* there is no route, and an inference can outlive
the condition that produced it. `offline-forced` infers nothing. The user has a
route and has decided not to spend it — a metered roam, a battery to nurse, a
tunnel they are about to enter — so there is no discovery for a probe to make.
Probing it is not a safety measure but a countermand: SNOW-742 shipped exactly
that, routing the user's request into `_latchOffline()`, and the probe put them
back in `auto` within thirty seconds.

**The staleness is on screen the whole time.** The reason to bound a latch is
that a user may not know they are reading old ratings. Here they cannot not
know: the struck-through offline symbol is in the header of every page — the
model is a phone's aeroplane mode, where the status bar carries the glyph for
as long as the mode is on — the banner is up throughout with its own
explanation, and its "last synced" phrase counts up live on a 30s ticker. The danger the bounding answers — silent
staleness — is the one state this mode cannot be in.

**Auto-expiry would spend data the user chose not to spend.** Any bound short
enough to matter (an hour, a day) fires precisely when the user is least able
to notice, and the cost lands on the connection they were protecting.

The user's way back is present in both places at all times: the network menu's
"Offline mode" row and, in the same menu, the "Use the network again" button.

## Why `_warmCache` is exempt from the latch — and not from a forced mode

A download is a long operation the user explicitly asked for, on a connection
they believe they have, and its failures already reach them (SNOW-568). Cutting
tiles off at 3s would turn a slow download into a failed one. And the latch is
a *guess* drawn from three read timeouts: the guess can be wrong, so a download
the user asked for should still be attempted.

`offline-forced` inverts every clause of that. It is not a guess about the
network, it is an instruction about it; the connection the user "believes they
have" is one they have told the app not to spend. So the forced mode is the one
offline value `_warmCache` honours (SNOW-748): it refuses a new run, and
`_forceOffline()` cancels one already in flight. Both go through the existing
cancellation protocol — a refused or cancelled run reports `cancelled: true`
with `failed: 0`, so no control writes it up as a failed download.

The UI half is the same rule stated once: `snowdesk:connectivity-changed`
carries `navigator.onLine && networkMode === 'auto'` and fires on every mode
change, and `window.pwaConnectivity.isOnline()` answers the same question for
the controls that re-read it when they repaint. Before that the event carried
`navigator.onLine` alone, which is true throughout a forced mode — so the
layers menu kept its green dots and the download controls stayed enabled while
the header symbol said the app was offline.

## Durability

The mode is mirrored to `meta:app` under `network.mode`, and it is restored by
**two** paths — which one applies depends on which mode it is.

**The page re-asserts on boot.** `pwa_offline.js` reads the row and posts it to
the worker, carrying *which* offline mode it was: an `offline-forced` row
re-asserted as `offline` would hand the worker a latch, and the probe that
comes with it would end the user's choice on the next page load. This is the
fast path, and the only one that restores an auto-latch.

**The worker re-reads the row itself** (`_hydrateNetworkMode`, SNOW-748),
started at **script evaluation** and memoised in a single promise that every
consumer of the mode awaits: `_shouldUseNetwork()`, `_warmCache`'s refusal, and
the `network-mode` message handler's reply. The earlier
version of this document said the worker never read the row on its own, and
that was the bug: `_networkMode` is module scope, Chrome terminates an idle
worker after about thirty seconds, and a **user-forced** mode was therefore
silently lost. The restarted worker came back in `auto`, resumed using the
network, and fired no `online`/`offline` event at all — so nothing corrected
the header symbol, which went on showing the app offline over one that was back
on the wire. Reproduced twice in a browser and confirmed with an
instrumented run: `workerMode: "auto"`, `persistedUserChoice: "offline-forced"`,
`pageIsOnline: true`, no interface events. It survived review because polling
the worker to check on it is exactly what keeps it from being recycled.

Recovery cannot depend on a page being there to push the mode, so the worker
recovers it — and it must start that read at evaluation rather than on the
first read path. A worker wakes for four reasons (`fetch`, `message`, `push`,
`sync`) and only the first consults a read path, so a lazily-hydrating worker
asked for its mode by a bare `postMessage({type: 'network-mode'})` still
answered `'auto'` — and that answer is acted on, not merely observed:
`pwa_offline.js` treats any `network-mode` announcement as authoritative and
repainted the user's mode off. Hence also the handler awaiting hydration
before it replies. `activate` is not the hook for any of this: it fires on
install and update, not on the idle restart that loses the mode. This is the same worker-side IndexedDB read `_currentPrincipal()`
has always done on the navigation path, with the same shape: `try`/`finally`
`db.close()`, and fail-safe to `auto` on any error, so a DB the worker cannot
read never wedges it offline. Once hydration resolves, the recovered mode is
published to every client, so a page that was open across the restart resyncs
its symbol and its menu row rather than continuing to show a stale mode.

**Only `offline-forced` is recovered this way.** A persisted `offline` is the
worker's own inference from three read-path timeouts, and by the time a
recycled worker reads it back, the radio it was inferred from may have been
alive for hours. Restoring it would strand the user offline on expired
evidence, with nothing to clear it but a probe on a backoff that reaches five
minutes; declining to restore it costs a re-latch within about nine seconds if
the radio really is still dead. Detection is cheap and self-correcting here,
and restoration is not. A forced mode has no evidence to expire — it is the
user's standing instruction, and only the user ends it. Durability is also the
whole difference between a setting and a gesture: unlike a latch, nothing
re-establishes a forced mode if the row is lost.

**Declining a latch is announced.** Until 22 November 2026 the worker declined
a persisted latch silently. An open page that had heard the latch kept
`offline`: its symbol struck through, its Offline mode switch on, and its
recovery path (a successful same-origin response) unable to clear either,
because that path repaints only a page in `auto`. Meanwhile the restarted
worker used the network for every read. Hugo hit it on staging with weather
sheets coming from the network under a switch that said Offline mode. The
worker now publishes `auto` when it reads back an `offline` row, so the page
drops the latch it no longer has. Only the active worker announces: a new
worker installing beside it reads the row too, but the worker that controls
the page may still be latched, so the newcomer waits and announces from
`activate` (not awaited there, so a wedged IndexedDB cannot hold up
activation). A row it could not read announces nothing:
`auto` there is a default, and announcing it would switch off a forced mode
the worker could not see.

A live page's `network-mode` message outranks the row, exactly as an explicit
`register-basemap-origins` message outranks `_hydrateBasemapOrigins`. The row
is only as fresh as its last write, so a user pressing "use the network again"
while the read is in flight must not be forced offline again by it.

## Extended to storage reads

**The same rule now governs the page's own reads of Cache Storage and
IndexedDB**, in `offline_audit.js` (`bounded`, `READ_BUDGET_MS`,
`READ_LATCH_THRESHOLD`) and in `reset_data_summary.js`.

The reasoning transfers exactly, and it took a second incident to notice
that it does. Everything above is about a network that hangs instead of
rejecting; **storage does the same thing**, for the same reason — the
failure is a request accepted and never completed, not one refused. A
wedged WebKit IndexedDB hands back a request whose `onsuccess`, `onerror`
*and* `onblocked` never fire; `indexedDB.databases()` and the tee a
`Response.clone()` opens can each leave a promise pending for the life of
the page. Every `try`/`catch` in those two modules — and there are a
dozen, each carefully degrading its one reading — is written against a
rejection, so on such a device **not one of them runs**.

The report is the same shape as the Tube journey above. An iPad, an app
update, an app frozen insisting it was offline, local data reset to
recover. Then the offline-content panel reading "Checking…" over its
unanswered skeleton and — in the same screenshot, a few hundred pixels
below — the reset panel reading "Loading…". Two surfaces, two independent
implementations, one unbounded `await` each, neither with anything to
say. The one diagnostic the app has for "why is this device not working
offline" could not survive a device that was not working offline.

The differences from the worker's version all run the same way:

- **The latch lives for the run, and there is no probe.** The worker's
  latch is standing state that has to be recovered from. A report is one
  pass over storage, so `READ_LATCH_THRESHOLD` (3 consecutive overruns,
  the same number, chosen for the same reason) dies with the run and
  none of the three recovery mechanisms above is needed.
- **A fallback is `unknown`, never an absence.** This is the whole
  difference between a bound that helps and a bound that lies. `[]` from
  an unread Cache Storage answers "The app opens: **No**" — the loudest
  claim this panel can make, about a device whose app opens perfectly.
  So `cacheNames()` returns `null` rather than `[]`, a bucket reading
  carries `readable`, and `cachesReadable: false` makes the five
  cache-derived rows read `unknown`. Same rule for a download: a bucket
  that did not answer must never produce "nothing is stored, download it
  again" about 200 MB the user still has.
- **A run that throws is a report, not a silence.** `run()` is called
  unawaited from a click handler, so a throw anywhere in the collection
  was an unhandled rejection — invisible on a phone — and left the
  skeleton on screen for ever. It now paints a report whose every row is
  `unknown` and whose verdict says the check could not run, with Copy
  offered: a phone with no devtools is the only place that evidence
  exists.

## Consequences

- The 3s tile budget will abort some slow-but-alive fetches on a genuinely poor
  connection. MapLibre retries and overzooms on a failed tile, so the cost is a
  retry rather than a hole — but this and `OFFLINE_LATCH_THRESHOLD` are the two
  numbers most likely to need tuning against real-world use.
- `_boundedFetch` uses an explicit `AbortController` + `setTimeout` rather than
  `AbortSignal.timeout`. It is driveable by a test's fake clock (the latter's
  internal timer is not), and it works on every browser that has a service
  worker at all.
- DevTools' "Offline" checkbox **does not reproduce** the bug this fixes — it
  makes fetches reject, which is the case that always worked. Reproducing it
  needs a hang: request blocking plus a high-latency throttle, or a real tunnel.
- **Every path in `sw.js` that can reach the network has to consult
  `_shouldUseNetwork()`, and enumerating them is not obvious.** There are four,
  and they are not one per strategy: the shell, the basemap strategy, the
  network-only branch of the fetch handler, and the *unclassified*
  cross-origin branch — the last being SNOW-722's read-only probe, which
  falls through to `fetch` when no cache holds the request. That fourth one
  shipped unguarded and leaked half-megabyte basemap tiles under
  `offline-forced` (SNOW-854), because the first three are the ones anyone
  thinks of and the fourth only runs when classification fails. It is
  reached whenever the in-memory `_basemapOrigins` allowlist is empty, which
  an ordinary idle-worker recycle is enough to cause.

  A fifth was found by auditing the call sites rather than the strategies:
  `_guardedRespond`'s recovery re-fetch, which runs when a strategy resolves
  to something that is not a `Response` (SNOW-859). Nothing reaches it today
  — every wrapped strategy returns a real `Response` on every path — and it
  is guarded anyway, because a recovery path spends the network exactly when
  something else has already broken, which is the worst moment to discover
  it was the one exception. Adding a sixth path means adding a sixth guard;
  `tests/js/test_sw.js` covers all five.

  The two predicates that gate all five must agree, and for a while they did
  not. `_shouldUseNetwork()` is false under either offline mode **or** when
  `navigator.onLine === false`; `_mayPassThrough()` — its synchronous
  counterpart, needed because `respondWith` cannot be called after an `await`
  — checked only the mode until SNOW-862. The gap was exactly "the radio is
  off": read paths refused while API GETs, HTMX fragments and mutation POSTs
  were handed to the browser anyway. Nothing else covered it, because the
  latch is evidence from three read-path *timeouts* and a dead radio rejects
  rather than hangs. `onLine` is trusted in the negative only — `false` means
  there is no interface, `true` means nothing at all, which is why the latch
  exists alongside it rather than instead of it.

  Three network calls in the file are deliberately NOT guarded, and should
  stay that way: `_probeNetwork`'s `/livez` request (it runs only under an
  auto-latch, never a forced mode, and is how the app gets back online),
  `_warmCache`'s fetches (a download is a long operation the user explicitly
  asked for, so it ignores a latch — but it does refuse a forced mode), and
  the `DEV_SHELL_BYPASS` branch of `_staleWhileRevalidate`, which is off in
  production and enforced so by `apps.core.checks`.
