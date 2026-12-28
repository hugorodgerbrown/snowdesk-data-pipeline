---
name: mutation-queue
description: window.pwaMutationQueue, queue:mutations, Idempotency-Key, backoff, Background Sync, principal, mutations.ack, offline route save
status: current
last-reviewed: 2026-10-30
---

# Client mutation queue

Client-side outbox for state-changing requests — spec §7 / §12.4. Sits
behind the `window.pwaMutationQueue` surface first stubbed in SNOW-384
(`static/js/mutation_queue.js`); this ticket (SNOW-376) fills in the real
queue with no call-site changes for any adopter.

**Scope**: this ticket ships the machinery only. The existing HTMX
(`hx-post`) subscription/push call sites are NOT converted to JS calls.

## Consumers

- **`static/js/report.js`** (SNOW-420) — the first real consumer.
  Field-report submission (`apps.observations.views.report_submit`) is routed
  through `window.pwaMutationQueue.enqueue()` instead of `hx-post`, so a
  report tapped offline is captured immediately, persisted, and replayed
  on reconnect. `report.js` stamps a hidden `observed_at` input with the
  tap-time instant (`new Date().toISOString()`) before enqueuing — this is
  what lets a report submitted offline record when the user actually
  observed the problem rather than whenever the queued mutation happens to
  replay; `report_submit` validates it (shape + plausibility window) and
  falls back to the model's `timezone.now` default when absent. The
  optimistic confirmation is rendered client-side immediately, cloned from
  a `<template>` embedded in the form partial (server-rendered so
  copy/i18n/design-tokens live in one place), and reveals a "will sync
  when you're back online" line when the tap happened offline. See
  `apps/observations/views.py`'s module docstring for the server-side
  `observed_at` validation contract, and `tests/js/test_report_panel.js` /
  `tests/js/test_report_forced_offline.js` for the submission path and the
  "will sync when you're back online" line under both kinds of offline.
  (SNOW-649 retired the Playwright journey that used to sit here.)

- **`static/js/favourites.js`** (SNOW-479) — the second consumer.
  Favourite *creation* (`apps.favourites.views.favourite_create`) is routed
  through `window.pwaMutationQueue.enqueue()` instead of `hx-post`, so a
  pin saved offline is captured immediately and replayed on reconnect
  (rename/delete stay online-only `hx-post`). On enqueue `favourites.js`
  dispatches `snowdesk:favourite-pending {lat, lon, name}`; `static/js/map.js`
  draws a synthetic half-opacity `pending` marker (no uuid) so the save is
  visible at once. That pending pin becomes the authoritative server pin
  when the drain re-dispatches `snowdesk:favourites-changed` (see "Drain →
  favourites refresh" below). Because *all* creates now go through the
  queue via `fetch`, the favourites-cap case can no longer render its
  `_favourite_limit.html` inline: `favourite_create` returns **409** at the
  cap (a non-retry 4xx, so the queue treats it as an immediate permanent
  failure — see the state machine), which fires the standard failure toast
  + nav badge; `favourites.js`'s `pwa:mutation-failed-permanent` listener
  drops the now-doomed pending pin. See `tests/js/test_favourites.js` and
  `tests/js/test_favourites_forced_offline.js` for the optimistic pin, the
  cap failure and the queued-save copy. (SNOW-649 retired the Playwright
  journey that used to sit here.)

- **`static/js/route_draw.js`** (SNOW-1262) — the third consumer, and the
  first whose caller needs to know on a LATER load what became of the row.
  Saving a route drawn on the map (`apps.routes.views.route_create_drawn`,
  a JSON body) goes through `enqueue()` when there is no signal. See
  "Saving a drawn route offline" below.

### Drain → favourites refresh (SNOW-479)

`drain()` dispatches a `snowdesk:favourites-changed` DOM event whenever a
pass syncs ≥1 row. This is how an offline-created favourite's optimistic
`pending` pin is swapped for the real server pin: `map.js` re-fetches the
authoritative favourites collection (now online) and `setData`s it,
replacing the whole feature set. The event is deliberately queue-neutral —
it fires for *any* successful drain, not just favourite rows — so a
report-only drain harmlessly triggers one cheap, eligible-gated favourites
refetch rather than the queue needing to know which consumer owned each row.

## Saving a drawn route offline (SNOW-1262)

**Online stays the direct post.** The choice was between "enqueue, then
drain at once" and "post directly online, enqueue only when the post gets
no answer". The second keeps the online path exactly as it was — the same
response in hand, so the panel closes, the map frames `bounds` and the
toast says "Route saved." — and needs nothing from the queue but a key.
The first would have had the caller wait on a drain it does not own (the
in-flight guard can hand it a pass already running for other rows) and
then read its own row's fate back out of IndexedDB. So:

1. `route_draw.js` mints the key (`route_draw_core.js`'s `mintKey`) and
   **tags the stored draft with it before anything is sent**, so the
   draft and any row can never name different saves.
2. Online, it posts to `routes:create_drawn` with that key as the
   `Idempotency-Key` header. A 2xx clears the draft; any other answer
   clears the tag (the server caches a 4xx other than 429 against the key for 24 h, so the
   next save must not send it again) and toasts as before.
3. Offline, or when the post throws (no answer at all), it calls
   `enqueue({…, idempotencyKey: key, kind: 'route-create'})` — the same
   key, so a post that DID land is answered from the server's cache on
   replay rather than creating a second route. The panel closes, the
   routes panel lists "Waiting to sync" and the map draws the plain line.

**The key is the caller's.** `enqueue()` takes an optional
`idempotencyKey` (a non-empty string of at most 128 characters, the
server's `MAX_KEY_LENGTH`; anything else is ignored and a key minted as
before) and resolves to the row's key, or null when nothing was queued. A
row with that key already in the store is not queued twice.

**Durable completion, tab or no tab.** A row with a `kind` that replays
successfully leaves an acknowledgement in `meta:app` **before** the row is
deleted — written by both the page's `_processRow()` and the worker's
`_selfDrainMutations()`:

```js
{ key: 'mutations.ack:<idempotency_key>', value: { kind, uuid, at } }
```

`uuid` is the response's `uuid` (the new route's). Acknowledgements are
pruned after seven days (`ACK_TTL_MS`) by the page's load-time reconcile.
On every load, and on every `pwa:mutation-queue-changed`, `route_draw.js`
reads a tagged draft against the queue (`route_draw_core.js`'s
`draftState`): acknowledged → clear the draft; row queued → still waiting
(draw mode reopens locked, so no second copy can be queued); row failed →
move the key to `failed` and make the draft editable; neither → keep the
draft and its key, editable.

**A re-save reuses the key only for the same body.** Beside the key the
draft keeps `sent`, a fingerprint of the body sent under it
(`route_draw_core.js`'s `bodyFingerprint`: FNV-1a over the
`{points, name}` JSON). An unchanged draft re-saves under the same key, so
inside the server's 24 h window it returns the route already made. A draft
edited since — points or name — gets a new key at the next save, because
`IdempotencyMiddleware` answers an old key with a different body with its
reused-key 409. If the first post did land, the user ends up with the
edited version as a second route, which is accepted (decided 30 Oct 2026).
The panel's "This clashed with an earlier save" copy for that 409 stays as
a fallback only.

**The middleware's two 409s.** `apps/core/idempotency.py` answers a key it
cannot run the view for in two ways, and they used to be the same bare
`409`, so the client could not tell them apart:

| Body | When | Queue |
|------|------|-------|
| `{"error": "idempotency_in_flight"}` | The key is RESERVED — the original request is still in the view (or the claim could not be settled). A post that timed out on the device but reached the server, or the other drain's replay of the same row. | **Retry** — `classifyStatus(409, …, 'idempotency_in_flight')`, in both drains. The next replay gets the original's cached answer. |
| `{"error": "idempotency_key_reused"}` | The key was used for a different method, path, principal or body. | Permanent. |

Failing the in-flight 409 showed "Couldn't sync" for a save that was in
fact landing, and Edit's new key then saved it a second time. As a second
guard, Edit (`route_draw.js`) and the routes panel both check for an
acknowledgement before treating a failed row as failed: an acknowledged
key is a route that exists, so the row is cleared rather than re-saved.

**A drain never writes back a row that has gone.** The page's drain and
the worker's (or two tabs') can hold the same row at once. A `put` is an
upsert by id, so the loser's stale write-back used to re-create a row the
winner had replayed and deleted — a ghost "Couldn't sync" or "Waiting to
sync" for a route the server has. Both drains now check for an
acknowledgement first (the winner writes it before deleting), then re-read
the row and write it in ONE readwrite transaction (`pwaDb.readModifyWrite`
on the page, the same get-then-put in `sw.js`'s `_writeBackMutation`),
which the browser serialises across connections: absent means gone, and
nothing is written, toasted or reported.

**The 24 h window (accepted limit).** The server deduplicates a key for
24 hours (`IDEMPOTENCY_RECORD_TTL_SECONDS`); a replay after that runs the
view again. A duplicate is therefore possible only when an ONLINE post
timed out on the device but did land, and the device then stayed offline
for more than 24 hours before the queue replayed it. A save made entirely
offline never reached the server, so its first replay is its only
delivery and cannot duplicate. Accepted as a limit (30 Oct 2026); there is
no age cap or UI for it.

**Two more accepted edges.** A row whose key the server holds RESERVED
(`idempotency_in_flight`) is retried with the queue's ordinary backoff, up
to its attempt cap, before it fails — so such a row can read "Waiting to
sync" for a long while. And while a stamped draft is hidden (no one signed
in), a new line drawn in its place lives in memory only: it is lost if the
visitor leaves to sign in before saving, because writing it would overwrite
the hidden draft that belongs to someone else.

**One draft slot.** Draw mode holds one draft, so while its save is queued
the drawer cannot start another route — the panel opens on the queued line
with every edit, Start over and Save disabled. Accepted (30 Oct 2026); a
second slot would mean moving the draft out of `localStorage`, which this
ticket left out of scope.

**Failure detail is kept.** `nextRowState(row, outcome, now, detail)` takes
the response's `{status, error}` (`failureDetail`: the endpoint's JSON
`error`, bounded to 200 characters) and stamps `last_status` /
`last_error` on a failed or rescheduled row, in both drains. The routes
panel's "Couldn't sync" row reads them to tell a 400, a 409 at the cap
(`route_limit_reached`), the reused-key 409 (`idempotency_key_reused`),
a 403 — and a CSRF 403 (`csrf_failed`, read as an expired session; the
save sends `Accept: application/json` so Django's failure view answers in
JSON) — and a 404 apart. Edit takes the
save back into the draft (`window.pwaRouteDraw.edit`, deleting the row);
Discard deletes the row and its draft (`…discard`). A failed row otherwise
waits for the user.

**Account.** The draft is stamped with the signed-in account
(`<meta name="pwa-user-id">`) and DESTROYED only when a different account
is signed in. Signed out, a session that expired, or an account not yet
known (IndexedDB missing or awaiting a reset, which `route_draw.js`'s
`principal()` reads as `undefined`) leaves it stored untouched and hidden
— not shown, not editable, not overwritten by a new drawing — and the
load-time reconcile does nothing until the account is known
(`draftState` → `'hidden'`). A draft stamped with no account (drawn signed
out, or stored before this ticket) is adopted. A queued row is still cleared by the reconcile below
on an account change; that reconcile now also **reports** a discarded
route-create row by writing "A route drawn offline under another account
was discarded." into `#mutation-queue-toast`. The worker's drain guard,
which has no page to tell, writes `meta:app`
`{key: 'mutations.discard-notice', value: {kinds, at}}` instead, and the
next page load shows the same line and deletes the notice.

## Reading the queue (SNOW-1262)

Four additions to the frozen surface, nothing removed or changed:

| Method | Returns |
|--------|---------|
| `list({kind})` | The CURRENT principal's rows (optionally of one `kind`), oldest first, as copies without `headers`: `{idempotency_key, kind, status, created_at, body, attempts, last_status, last_error}`. |
| `acknowledged(key)` | The acknowledgement for that key (`{kind, uuid, at}`), or null. |
| `discard(key)` | Deletes the current principal's row with that key; refreshes the badge. |
| `principal()` | The principal a row is stamped with now (`null` when anonymous). |

Every change to the set of rows — `enqueue`, a drain pass that touched a
row, `discard`, `clear` — dispatches `pwa:mutation-queue-changed` on
`document`. A drain that synced ≥1 row also dispatches
`snowdesk:routes-changed` beside the favourites and reports events, with
`{uploaded: true}` when a `route-create` row landed (map.js re-reads the
layer later for the terrain, as after an upload). The
`pwa:mutation-failed-permanent` event's detail gained `kind`,
`idempotency_key`, `status` and `error`. The `pwa.mutation.enqueued`
telemetry event no longer carries the operation's `body`, `headers` or
`idempotencyKey`: a drawn route's body runs to thousands of points, past
the telemetry receiver's 32 KiB batch cap, and the headers carry a CSRF
token.

## Row shape (`queue:mutations`)

Declared in `static/js/db.js::STORES` (SNOW-375, keyPath `id`,
autoIncrement; no indexes — rows are filtered/ordered in memory over
`getAll('queue:mutations')`).

```js
{
  id,                 // autoIncrement primary key
  idempotency_key,     // minted once at enqueue (crypto.randomUUID()),
                        // sent on EVERY replay of this row, unchanged
  method,               // 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  url,
  headers,              // caller-supplied; Idempotency-Key is added at
                        // replay time, not stored in this object
  body,                 // caller-supplied — must be structured-cloneable
                        // (a JSON string is the expected shape; the
                        // caller is responsible for CSRF headers too —
                        // see "CSRF on replay" below)
  created_at,           // ISO 8601 timestamp, set at enqueue
  attempts,             // starts at 0; incremented for every attempt that
                        // did NOT get a 2xx — a retry OR a permanent 4xx
                        // (an attempt was made either way)
  status,               // 'queued' | 'retry-scheduled' | 'failed'
  next_attempt_at,       // epoch ms; row is eligible for replay once
                        // Date.now() >= next_attempt_at
  principal,             // <meta name="pwa-user-id"> value (or null for
                        // anonymous) at ENQUEUE time — see "Account-change
                        // partitioning" below (SNOW-462)
  done_statuses,         // SNOW-1132 — codes that mean "already applied"
  kind,                  // SNOW-1262 — a reader's name for the row
                        // ('route-create'), or null; a successful replay
                        // of a row with a kind leaves an acknowledgement
  last_status,           // SNOW-1262 — the last response's HTTP status
                        // (null for a network error); absent until the
                        // first attempt
  last_error,            // SNOW-1262 — the last response's JSON `error`,
                        // at most 200 characters, or null
}
```

## State machine

| Response                          | Outcome                                                          |
|------------------------------------|-------------------------------------------------------------------|
| 2xx                                | Success — row deleted; counts toward the drain's reported count. |
| `{408, 429}`, any 5xx, network error | Retry — `attempts += 1`, `next_attempt_at = now + backoff(attempts)`, `status = 'retry-scheduled'`. |
| 409 `{"error": "idempotency_in_flight"}` (SNOW-1262) | Retry, as above — `core/idempotency.py`'s original request with this key is still in the view. |
| Any other 4xx (400/401/403/404/409/410/422/…) | Permanent failure on the FIRST attempt — `attempts += 1` (the attempt that just failed), `status = 'failed'`, no further retry. |
| A code the mutation declared in `doneStatuses` (SNOW-1132) | Success — delete the row, ahead of every rule above. The downloads `forget` and `rename` writes declare 404: the account row is already gone, which is the outcome asked for. |
| Retry count reaches `MAX_ATTEMPTS` (20) without a 2xx | Permanent failure — `status = 'failed'`, same as above. |

`attempts` always counts attempts actually made, never attempts still
pending — a row marked `failed` on the first permanent-4xx response
carries `attempts: 1`, not `0`, and the `pwa.mutation.failed_permanent`
telemetry event's `attempts` property reflects the same value (so a
log search can distinguish "failed on the first attempt" from "never
attempted").

Classification lives in `static/js/mutation_queue_core.js::classifyStatus`
— shared, byte-for-byte, between the page drain loop and the service
worker's Background Sync self-drain path (see below), so a row is never
classified differently depending on which one processes it.

## Backoff schedule

`backoffDelayMs(attempts)` (`mutation_queue_core.js`): `2^attempts`
seconds, capped at 300s — 2s, 4s, 8s, 16s, 32s, 64s, 128s, 256s, then 300s
from attempt 9 onward. `MAX_ATTEMPTS = 20` (`mutation_queue_core.js`), so
a row that only ever classifies `retry` exhausts its budget after 63 minutes
of accumulated backoff.

## Permanent failure — toast + nav badge

A row that lands in `status: 'failed'` (either branch above):

1. Emits the critical `pwa.mutation.failed_permanent` telemetry event
   (`static/js/telemetry.js`'s `CRITICAL_EVENTS` — fires
   `navigator.sendBeacon` immediately regardless of the opt-in state).
2. Reveals `templates/includes/_toast_banner.html` (`#mutation-queue-toast`)
   — a full-width toast pinned to the TOP of the page (not an overlay,
   distinct from the bottom-centred `_toast.html`). Auto-dismisses after
   10s; the "×" button dismisses immediately. The reveal is a pure
   Tailwind-utility class toggle (`hidden` / `-translate-y-full opacity-0`
   → `translate-y-0 opacity-100`) — no custom CSS.
3. Refreshes the nav sync badge (`templates/includes/nav.html`,
   `[data-sync-badge]`) — text shows the live non-`failed` row count
   (singular/plural), hidden entirely when that count is zero, and swaps
   to the `bg-status-error-bg` / `text-status-error-text` tokens when any
   row in the store has `status: 'failed'`.
4. Dispatches a queue-neutral `pwa:mutation-failed-permanent` DOM event
   (`{method, url, reason}`) so a consumer can undo its optimistic UI for
   the failed mutation (SNOW-479: `favourites.js` filters on the create
   URL and drops the pending pin when a queued favourite-create is
   permanently rejected — notably the 409 at the favourites cap).

`window.pwaMutationQueue.markFailed(operation, reason)` is the same
surface for a caller-driven report (a mutation attempted outside the
queue) — it fires the same telemetry event and reveals the same
toast/badge state without needing a stored row.

## Account-change partitioning (SNOW-462)

Offline mutations carry no principal binding by default: if user A
queues a mutation offline, signs out, and user B signs in on the same
browser before reconnect, a naive replay would attribute A's mutation to
B. Every row is stamped `principal` at enqueue time
(`<meta name="pwa-user-id">`, `null` for anonymous — see the row shape
above), and two defence-in-depth layers keep a stale principal from ever
replaying:

1. **Reconcile on load** — `_reconcilePrincipal()` runs first thing in
   `_wireLifecycle()` (fire-and-forget, so it never blocks wiring the
   rest of the lifecycle). It compares the current principal against the
   last-seen one persisted in the `meta:app` store under the key
   `mutations.principal` (`{key: 'mutations.principal', value: <pk-or-
   null>}`). On a mismatch it calls `clear()` — wiping the ENTIRE queue,
   not just rows belonging to the old principal, since a queue with no
   principal binding predates this ticket and any leftover row is
   untrustworthy — and persists the new principal.
2. **Drain-guard** — `_processRow()` re-checks each row's stamped
   `principal` against the CURRENT principal immediately before replay.
   A mismatch deletes the row without a network request. This is the
   race backstop for the window between an account change and the next
   reconcile — notably a Background Sync firing from the service worker
   with no tab open, where `static/js/sw.js`'s `_selfDrainMutations()`
   applies the same guard best-effort (it reads the `mutations.principal`
   `meta:app` row directly, since a worker has no `<meta>` tag to read;
   skipped entirely if that store is unavailable on a worker-created DB
   rather than guessing). The SW-side guard runs ONLY when no tab is
   open (that's the whole point of Background Sync's self-drain path —
   see `static/js/sw.js`'s header docstring), so it never emits
   `pwa.mutation.discarded`: `_postTelemetry` posts to
   `self.clients.matchAll(...)`, which is a guaranteed no-op with zero
   open clients. It silently deletes the mismatched row instead.

The page-side drain-guard and the reconcile-on-load clear both emit the
`pwa.mutation.discarded` telemetry event; the SW-side guard does not,
for the reason above. Three `reason` values:

| `reason`                  | Emitted from     | Meaning                                                                 |
|----------------------------|------------------|--------------------------------------------------------------------------|
| `principal_uninitialised`  | Reconcile on load | The `mutations.principal` `meta:app` row didn't exist yet (first load after this ticket shipped, or a fresh DB) — any pre-existing, principal-less row is untrustworthy and cleared on general principle, not because an account change was actually observed. |
| `account_change`           | Reconcile on load | A `mutations.principal` row DID exist and its value differs from the current principal — a genuine account change. |
| `principal_mismatch`       | Drain-guard       | A single row's own stamped `principal` doesn't match the current one at replay time (the race backstop). |

Both reconcile-path reasons carry a `count` of rows cleared; the
drain-guard reason carries the row's `method`/`url`/`idempotency_key`.

`window.pwaMutationQueue.clear()` empties `queue:mutations` and
refreshes the nav badge — used internally by the reconcile above, and
available to any other caller that needs to discard the whole queue.

This client-side partitioning is a best-effort layer that reduces the
attack surface for a shared-device account change; SNOW-463
(`apps/core/idempotency.py`'s method/path/principal/body fingerprint) is the
airtight server-side backstop that holds regardless of client state.

## Idempotency-Key

Server contract: `apps/core/idempotency.py::IdempotencyMiddleware`. Every
enqueued row mints its key once, at enqueue time
(`crypto.randomUUID()`), and sends the IDENTICAL value on every replay
via the `Idempotency-Key` header — this is what lets the server
deduplicate a retried mutation rather than re-executing it. See
[`offline-first.md`](offline-first.md#idempotency-snow-371) for the
server-side cache/TTL contract. The MCP and OAuth machine endpoints
(`/api/mcp/`, `/api/mcp`, `/oauth/token/`, `/oauth/register/`,
`/oauth/revoke/`) are exempt and ignore the header (SNOW-1169).

### CSRF on replay

The queue does not add a CSRF token automatically — each caller is
responsible for including whatever the target view requires in its own
`operation.headers` or `operation.body`; the queue only ever adds
`Idempotency-Key` at replay time. `report.js` (SNOW-420) carries CSRF in
the urlencoded `operation.body` (`csrfmiddlewaretoken`, read off the
rendered form by `FormData`) rather than a header — `fetch`'s default
`credentials: 'same-origin'` sends the session cookie alongside it, which
is what `report_submit`'s `CsrfViewMiddleware` check needs.

## Drain triggers

`_wireLifecycle()` wires four, mirroring the function of the same name in
`static/js/telemetry.js`: `online`, `visibilitychange` → visible, a 30s
timer that runs only while the tab is visible (`DRAIN_INTERVAL_MS`), and
`pagehide`. `enqueue()` is the fifth — it drains inline once the row is
persisted, when the app is using the network.

**Load is the sixth (SNOW-860), and it was missing.** `_wireLifecycle()`
ends by chaining a `drain()` onto the reconcile promise. Without it, a row
left over from a previous session was painted onto the badge and never
attempted: `online` fires only on an offline→online *transition* and never
for a tab that opened online, `visibilitychange` needs a tab switch, and
the 30s timer is created fresh on every load — so refreshing restarted the
only clock that would have sent the row. The badge read "1 change queued"
indefinitely while nothing was ever tried. It is chained onto the reconcile
rather than fired beside it because a mismatched principal clears the whole
queue, and replaying rows about to be discarded is wasted work.

All six funnel through one in-flight guard (`_drainInFlight`) so concurrent
triggers can never double-POST the same row, and one pass replays at most
`BATCH_SIZE` (50) rows.

**Which 50** matters (SNOW-617). `drain()` reads the whole store and hands
it to `pwaMutationQueueCore.selectDrainBatch(rows, now, BATCH_SIZE)`, which
selects eligible rows *first* and caps *after*. It used to read the oldest
`BATCH_SIZE` rows and filter those for eligibility — and because a row that
lands in `status: 'failed'` is deliberately never deleted (the nav badge's
error state is defined on its presence, above), 50 failed rows at the head
of the store occupied every slot in every pass. Every eligible row behind
them starved indefinitely: the badge showed a count, the queue drained
nothing, and there was no error and no telemetry to say why.

`pagehide` is the only trigger that fires regardless of visibility. Unlike
telemetry.js's mirror of it, the replay fetch carries no `keepalive` flag: a
replay sends a body and an `Idempotency-Key`, so a fetch cut short by the
teardown leaves the row queued for the next load or for the Background Sync
registration made at enqueue time, and the server deduplicates a replay that
did reach the view.

### Offline guard

`drain()` returns an already-resolved promise when the app is not using the
network — ahead of the in-flight guard, so no row is read and no request is
made. It is the same guard `telemetry.js`'s `flush()` carries.

"Not using the network" is `_networkInUse()`, not `navigator.onLine`
(SNOW-748). The interface being up is only half the question: the network
menu's "Offline mode" switch (the account menu's until SNOW-921) can put the
app in a forced offline mode while the radio stays up, and replaying a queued mutation under it spends one of the row's
20 attempts on a connection the user asked the app not to use. Both modules
consult `window.pwaConnectivity.isOnline()` (`pwa_offline.js`), falling back
to `navigator.onLine` on a page where that module has not run. A forced mode
leaves the row queued, which is the state the queue is built around — nothing
is dropped, and the next drain after the toggle returns to `auto` replays it.

The service worker cannot absorb an offline replay. Classification returns
`'network'` for every non-GET request — `basemap_cache_core.js`'s
`classifySync`, and the inline fallback in `sw.js`'s `_classifySync` —
and the `'network'` branch of the `fetch` listener makes no
`event.respondWith()` call, so a replay POST is never seen by the SW's
caching layer. The browser handles it, and `fetch` rejects while offline.
`_processRow()` treats a thrown `fetch()` as `'retry'`, which increments
`attempts` and pushes
`next_attempt_at` out by the backoff above. Without the guard, the
visible-tab timer re-triggering every 30s spends that budget against a
network that isn't there: at `MAX_ATTEMPTS` of 20 and a 300s backoff cap, a
row queued offline reaches `status: 'failed'` after about 70 minutes of
foregrounded offline use — 63 minutes of accumulated backoff plus the
timer's granularity — before the user reconnects. With it, rows hold their
current `attempts` until the `online` trigger drains them.

## Background Sync (Android Chromium)

A single shared tag, `mutation_queue_core.js::SYNC_TAG` (`'mutation-queue'`)
— every mutation uses the same tag rather than one per operation type.
`enqueue()` feature-detects and registers it:

```js
navigator.serviceWorker.ready.then((registration) => {
  if ('sync' in registration) return registration.sync.register(SYNC_TAG);
});
```

Wrapped end-to-end in a swallowed rejection — browsers without
`SyncManager` (notably **iOS Safari**) skip this silently, with no error,
relying entirely on the page-lifecycle drain triggers above instead.

`static/js/sw.js`'s `sync` event listener handles the tag two ways:

- **A tab is open** — `postMessage({type: 'drain-mutations'})` to every
  open client; `sw_register.js`'s message bridge calls the real
  `window.pwaMutationQueue.drain()`, reusing its already-wired
  `window.pwaDb` / `window.pwaTelemetry`.
- **No tab is open** (the actual Background Sync case) — the worker
  self-drains directly against IndexedDB (`sw.js::_openMutationsDb`, no
  `window.pwaDb` available in a worker). It opens `snowdesk-pwa-v1` with no
  version number, so it attaches to whatever schema version a page last
  migrated to — `db.js` owns `DB_VERSION` (7 today) and a hardcoded version here
  would throw `VersionError` the moment `db.js` moved ahead. Its
  `onupgradeneeded` branch fires only when a sync beats every page to the
  DB, creating a v1 database holding `queue:mutations` alone; the next page
  load upgrades it to the full schema. The drain itself reuses the same
  classification/backoff helpers via `importScripts('/static/js/mutation_queue_core.js')`.
  If any row still needs a further retry after the pass, the handler
  throws so `event.waitUntil` rejects — a fulfilled `waitUntil` tells the
  browser the sync succeeded and it stops retrying, which would silently
  strand a row still in backoff.

## Files

| File | Role |
|------|------|
| `static/js/mutation_queue_core.js` | Pure backoff/classification/eligibility helpers, shared by the page and the SW (`self.pwaMutationQueueCore`). |
| `static/js/mutation_queue.js` | `window.pwaMutationQueue` — enqueue/drain/markFailed/clear, principal reconcile-on-load + drain-guard, lifecycle triggers, toast + badge wiring, Background Sync registration. |
| `static/js/sw.js` | `sync` event listener — delegate-to-tab or self-drain, plus the best-effort principal discard guard; writes the acknowledgement and the discard notice (SNOW-1262). |
| `static/js/route_draw.js` / `route_draw_core.js` | SNOW-1262 — the drawn-route save, the draft's key tag and account stamp, the load-time reconcile. |
| `static/js/routes.js` | SNOW-1262 — the "Waiting to sync" / "Couldn't sync" rows (`paintPending`). |
| `static/js/map.js` | SNOW-1262 — the queued route's plain line, merged into the `routes` source. |
| `static/js/sw_register.js` | `drain-mutations` message bridge (tab-open fast path). |
| `templates/includes/_toast_banner.html` | Full-width top-of-page permanent-failure toast. |
| `templates/includes/nav.html` | `[data-sync-badge]` pill. |
| `apps/core/idempotency.py` | Server-side `Idempotency-Key` dedup contract. |

## Tests

`tests/js/test_mutation_queue.js` (SNOW-496, Vitest — see
[`client-side-tests.md`](client-side-tests.md)) covers the queue's own
logic: offline enqueue → online replay, identical Idempotency-Key across
retries, permanent-4xx immediate failure (toast + telemetry), backoff
scheduling and the 20-attempt ceiling, the nav badge, feature-detected
Background Sync registration, the offline guard (`attempts` holds across
repeated drains while the app is not using the network — both with the
interface down and under SNOW-748's forced offline mode, with a matching
`auto` case so a guard that never drained at all would be caught) and the
`pagehide` trigger. `test_mutation_queue_core.js` unit-tests `backoffDelayMs` /
`classifyStatus` / `isRowEligible` against the shared core directly, with no
IndexedDB row or HTTP round trip. The SNOW-462 principal-stamping and
reconcile-on-load scenarios (account change / uninitialised baseline)
live in their own files —
`test_mutation_queue_principal.js` / `_reconcile_account_change.js` /
`_reconcile_uninitialised.js` — because `db.js`'s `context()` memoises
`<meta name="pwa-user-id">` once per module instance; see
`test_mutation_queue.js`'s own docstring.
`test_mutation_queue_toast_dismiss.js` is split off for a parallel reason:
`_wireToast()` binds the "×" click listener once, at module load, to
whichever `#mutation-queue-toast` element is in the DOM at that moment, so
the fixture has to be built before the import.
`tests/templates/includes/test_toast_banner.py`
covers the toast partial's render contract.
SNOW-1262's additions: `test_mutation_queue_route_create.js` (caller key,
`list`, the page drain's acknowledgement, persisted status/error, `discard`,
the events), `test_mutation_queue_route_discarded.js` and
`test_mutation_queue_route_discard_notice.js` (the discard toast, from the
reconcile and from the worker's notice), `test_sw.js` (the worker drain's
acknowledgement, status/error and notice), `test_route_draw_offline.js`
(the draft tag and the row sharing one key, one enqueue, re-entry locked,
the reconciles, Edit/Discard, the online path), `test_routes_panel_pending.js`
and `test_map_routes_queued_line.js`; server-side,
`tests/routes/test_drawn_views.py::TestCreateDrawnReplay`. `tests/js/test_report_panel.js` +
`test_report_forced_offline.js` (SNOW-420) and `tests/js/test_favourites.js` +
`test_favourites_forced_offline.js` (SNOW-479) cover the
real consumers: an offline tap enqueues with no network
round-trip, the optimistic confirmation + sync-pending line + nav badge
render immediately, a reconnect drains the queue against the real
`report_submit` / `favourite_create` view (the latter with the tap-time
`observed_at` preserved for observations), and a replayed duplicate does
not create a second row (`apps.core.idempotency.IdempotencyMiddleware`).
`tests/js/test_observations_offline_reset_required.js` additionally covers
report.js's Reset-Required guard (a report tap must not show the optimistic
confirmation when IndexedDB is in the terminal Reset Required state); it is
where that assertion landed when SNOW-649 retired the Playwright module
`test_offline_observation_submit.py` that used to hold it. The
SNOW-462 account-change headline regression against a real
`report_submit` mutation is folded into
`tests/js/test_mutation_queue_reconcile_account_change.js` (a synthetic
mutation exercises the same reconcile-on-load path; the queue's own logic
is what's under test either way).

## See also

- [`offline-first.md`](offline-first.md) — the umbrella non-negotiables
  index (§12.4 row points here).
- [`indexeddb-scaffolding.md`](indexeddb-scaffolding.md) — the
  `queue:mutations` store definition and the shared `window.pwaDb` API.
- [`telemetry-pipeline.md`](telemetry-pipeline.md) — the
  `pwa.mutation.*` event family.
