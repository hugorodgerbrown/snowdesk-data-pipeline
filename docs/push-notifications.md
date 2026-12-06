---
name: push-notifications
description: Web Push — VAPID keypair, /_push-demo/, Declarative Web Push, inactive_at, delivery receipts, retired devices, alert icons by danger level
status: current
last-reviewed: 2026-12-06
---

# Web Push notifications

## Status

**Used by bulletin alerts (SNOW-937), dark-launched.** Any signed-in account
can register and unregister its own device (`accounts:push_register`,
`accounts:push_unregister`); the opt-in lives in the Alerts group on
`/account/settings/`, and `send_bulletin_alerts` fans out to every active
subscription. Both are behind the `bulletin_alerts` flag and the
`schedule_send_bulletin_alerts` switch — see [`alerts.md`](alerts.md). The
test send and subscription list stay staff-only on `/_push-demo/`.

---

## Declarative Web Push

Apple's Safari 18.4+ (iOS/iPadOS/macOS) supports **Declarative Web Push**: a
fixed JSON payload shape the OS renders directly into a notification,
without running the service worker's `push` event handler at all. This
matters because SW-based push on iOS is fragile — a background SW eviction
silently drops the notification — whereas a declarative payload is rendered
by the OS even if the SW is gone.

`apps/accounts/models.py::PushSubscription.mechanism` records which path a
given subscription uses:

- `SW` — the service-worker-parsed path (`{title, body, url}`), used by
  every browser today except Safari 18.4+.
- `DECLARATIVE` — Apple's fixed shape, used when the browser exposes
  `'declarativePush' in Notification` at subscribe time.

`static/js/push_demo.js::_supportsDeclarativePush()` does the feature
detection and sends the result as a `"mechanism"` field on the
`/account/push/register/` POST body.

`apps/accounts/push_service.py::dispatch_push` branches the *outgoing wire
payload* on `sub.mechanism` (see `_build_wire_payload`). For a `DECLARATIVE`
subscription, whatever `{title, body, url}`-shaped payload the caller
passes in is translated to:

```json
{
  "web_push": 8030,
  "notification": {
    "title": "New bulletin available",
    "body": "A fresh avalanche bulletin was published for your region.",
    "navigate": "/bulletins/CH-6-11/"
  }
}
```

`web_push: 8030` is Apple's declarative-push version tag (see
[the WebKit blog post](https://webkit.org/blog/16535/meet-declarative-web-push/)).
`notification.navigate` carries what the `SW` shape calls `url` — the page
opened when the notification is tapped. This is the documented **minimum**
subset of `notification` keys; Apple's accepted key set has drifted between
releases, so treat any future field addition (`app_badge`, `silent`,
`mutable`, …) as a schema change requiring a matching update to
`_build_wire_payload` and this section.

`SW` subscriptions are unaffected — they still get the plain
`{title, body, url}` shape the existing service worker `push` handler
parses.

### The release time in a declarative body

An alert's body names its release time — "Verbier. Released 17:00." — and
the server writes it in the Alps' clock. On an `SW` device `sw.js` rewrites
it in the phone's own zone from the payload's `body_template` (the body with
a `{time}` slot, SNOW-1622) and `issued_at` (SNOW-1550). A declarative push
never runs `sw.js`, so that rewrite cannot reach it. Instead
`_build_wire_payload` fills the template's `{time}` with the `issued_at`
instant in the account's saved zone, `apps.accounts.services.time_zone.account_zone(sub.account)`
(SNOW-1551): a 17:00 Zurich release reads 16:00 for a `Europe/London`
account, and 17:00 for an account with no zone saved. A subscription with no
account, or a payload without a template (or a `body_lead`, as queued
before SNOW-1622) and an aware `issued_at`, keeps `body` as the caller
wrote it. `SW` payloads are untouched.

### Browser support for Declarative Web Push

| Browser / Platform | Declarative Web Push |
|---------------------|----------------------|
| Safari 18.4+ (macOS, iOS, iPadOS) | Yes |
| Chrome, Firefox, Edge, Samsung Internet | No — always `SW` |
| Safari < 18.4 | No — always `SW` |

---

## `mechanism` field lifecycle

- Defaults to `"SW"` — both on the model (`PushSubscription.Mechanism.SW`)
  and when `push_register`'s POST body omits the field entirely, so old
  clients that predate SNOW-380 keep working unchanged.
- Set from the `"mechanism"` key in the `push_register` POST body, which
  `static/js/push_demo.js::enablePush` and `::reverifyPushSubscription` both
  populate via `_supportsDeclarativePush()`. The server upper-cases the
  incoming value before validating (SNOW-582) — a stale cached page or
  service worker still sending the pre-SNOW-582 lower-case wire value
  (`"sw"`, `"declarative"`) keeps working — then rejects anything outside
  `PushSubscription.Mechanism.values` with `400`.
- Flips only on a fresh `update_or_create` call against the same endpoint —
  it is not reconciled retroactively; a device only reports `DECLARATIVE`
  once it resubscribes after upgrading to a Declarative-Web-Push-capable
  browser.

---

## `inactive_at` lifecycle

- `null` on every freshly created or freshly resubscribed row.
- Set to `timezone.now()` by `dispatch_push` when the push service returns
  **410 Gone** (`retired_reason` `GONE_410`) — the confirmed-dead signal (permission revoked, PWA
  uninstalled, site data cleared). The row is **not** deleted; it stays
  around as the record `reverifyPushSubscription` reconciles against on the
  device's next launch (via the `meta:app` / `push.subscribed_before` flag
  — see [`indexeddb-scaffolding.md`](indexeddb-scaffolding.md)).
- A **404** (rare transport-layer error, not a confirmed-gone signal) still
  hard-deletes the row — there's nothing useful to reconcile against a
  wrong URL.
- Also set when a device is retired for never confirming its alerts
  (`UNCONFIRMED`) or replaced by a new subscription (`REPLACED`): see
  [Delivery receipts and retirement](#delivery-receipts-and-retirement).
- Cleared back to `null` automatically the next time the same endpoint
  registers — `push_register`'s `update_or_create` always writes
  `inactive_at=None` into `defaults`, and with it clears `retired_reason`,
  the unconfirmed count and `retired_notice_sent_at`. In practice a resubscribe after 410
  usually produces a **new** endpoint (the push service issues a fresh
  token), so this typically manifests as a brand-new row rather than the
  old one flipping back to active — but the reset guards the same-endpoint
  edge case too.
- `PushSubscription.objects.active()` filters to `inactive_at__isnull=True`
  — use this instead of `.all()` wherever a caller only cares about
  deliverable subscriptions (e.g. a future bulk-dispatch command).

---

## Urgency, TTL and topic

`dispatch_push` takes a `Delivery` (`apps/bulletins/services/push_delivery.py`)
and sends its TTL and the RFC 8030 `Urgency` and `Topic` headers. With none,
as the push demo sends, it is a one-minute TTL and neither header.

A bulletin alert's delivery is set by what it says (SNOW-1495),
`delivery_for` over the message's places:

| The alert | Urgency |
|---|---|
| A place for today whose danger went up: the level rose, the sub-rating rose within it (3− to 3, 3 to 3+), or a problem was added | `high` |
| Any place for a day with a saved trip | `high` |
| Tomorrow's bulletin, or today's with the danger held or lower | `normal` |
| Every place a season start (bulletins started or resumed) | `low` |
| A powder place (new snow about to fall, SNOW-1575) on a saved trip's day | `high` |
| Any other powder place | `normal` |

- **Rows are read top down.** A `high` row wins over `low`, so a season
  start on a trip day, or today with the danger up, still wakes the phone.
- **A bundle** takes the most urgent of its places.
- **TTL** runs to the latest `valid_to` of the message's bulletins, never
  under an hour nor over 28 hours (`Delivery.ttl`). `Delivery.expired` is
  unclamped, so a bulletin that has ended reads as ended even while its
  TTL would still read an hour.
- **Topic** is `alert-<cc>-<YYYYMMDD>` of the message's country and the
  latest day it is for, or `season-<cc>` when every place is a season
  start (SNOW-1622; `alert_topic`): a newer alert for the same country and
  day replaces one the phone has not collected yet, and never another
  country's. The push's `tag` is the same topic, so the phone keeps one
  notification per country and day.
- **Powder** (SNOW-1575). A message of snow alone is held until the snow
  starts (the latest onset, within the same bounds) and takes the topic
  `snow-<YYYYMMDD>` of its snow day, so it never replaces a waiting
  bulletin alert. Snow joining a bulletin alert keeps that alert's topic
  and is held until the later of its bulletins' end and the onset.
- **Stored.** `deliver` writes `push_urgency` and `push_expires_at` on every
  row of the message and passes only primitives to `_worker_deliver_alert`
  (`Delivery.to_task` / `from_task`; a task queued before SNOW-1495 goes at
  `normal` for twelve hours, with no topic).
- **Resend.** `resend_bulletin_alert` reads them back from the message's
  rows: the highest urgency and the latest expiry. It refuses, non-zero and
  sending nothing, once the bulletin has ended. A row from before SNOW-1495
  goes at `normal` to its bulletin's `valid_to`. Trips are not re-read.
- **Test button.** `alert_test` sends `high` urgency, topic `test` and a
  60-second TTL that is not clamped (`Delivery.fixed_ttl`).

A 201 from the push service means only that it took the message. With a
one-minute TTL a phone asleep in Android Doze, or offline, never got the
alert: the service held it past its TTL and dropped it unseen. That is how
Thursday 12 Nov's first alert was accepted on every device and shown on
none. `Urgency: high` (RFC 8030 §5.3) asks the service to wake the device
rather than wait for its next maintenance window, which is why it is kept
for the alerts worth waking someone for.

---

## Delivery receipts and retirement

A 201 says the push service took a push, not that a device showed it. A
phone that was wiped, sold or had its browser data cleared can leave a
subscription the service still accepts for, and alerts then go nowhere
while the send log says `SENT` (SNOW-1494). Every `SW` device now answers
each push, and one that stops answering is retired.
`apps/accounts/services/push_health.py` holds the logic.

- **Receipt.** `dispatch_push` adds `receipt` to every `SW` payload: a
  `TimestampSigner` token (salt `push-receipt`) over `{"s": <uuid>,
  "ttl": <the TTL sent>}`. The service worker's `push` handler posts it to
  `accounts:push_receipt` (`/account/push/receipt/`) with `keepalive` and
  no cookies, beside `showNotification`, and swallows any failure. The view
  is CSRF-exempt and needs no session: the token is its only authority. It
  answers 204, or 400 for a bad token. A token is good for its TTL plus
  `RECEIPT_GRACE_SECONDS` (300): sixty seconds and five minutes for a test
  push, up to 28 hours and five minutes for an alert.
  A receipt proves the service worker ran, not that the notification
  showed: a browser that has revoked notification permission still
  confirms, and that case is the permission check's job, not this one's.
- **Confirm.** `push_health.confirm` sets `confirmed_at` and clears
  `unconfirmed_pushes` and `unconfirmed_since` in one UPDATE. It never
  touches `inactive_at`, so a late receipt does not bring a retired row
  back.
- **Counting.** Only alert pushes are counted: `_worker_deliver_alert` and
  `resend_bulletin_alert` pass `count_unconfirmed=True`, the test buttons
  do not. `count_send` increments the count under `select_for_update`
  before the send and stamps `unconfirmed_since` if it was empty;
  `uncount_send` takes it back if the push service refused the push.
  `DECLARATIVE` devices are never counted: the OS renders their
  notification without running the service worker, so no receipt can come.
- **Trusted push.** A push is *trusted* when it was accepted and the device
  had confirmed every counted push before it (`unconfirmed_pushes` was 0).
  `dispatch_push` returns `trusted` beside `ok`. `FALLBACK` email keys off
  a trusted push; `sent_push` and the `SENT` / `FAILED` settle still
  follow any accepted push.
- **Retirement.** After an accepted counted push, `retire_if_dead` retires
  a live `SW` device with at least `RETIRE_AFTER_PUSHES` (3) unconfirmed
  pushes, the first at least `RETIRE_AFTER` (2 days) ago. One conditional
  UPDATE sets `inactive_at` and `retired_reason` `UNCONFIRMED`; only the
  call that hit the row enqueues the email, in `on_commit`.
  `resend_bulletin_alert` reports each device as "accepted", "accepted
  (unconfirmed device)" or "accepted, device retired".
- **Replaced.** `alerts_optin.js` keeps the endpoint it registered in pwaDb
  `meta:app` (`push.endpoint`). When the browser hands out a different one
  it sends the old one as `replaces`, and `push_register` calls
  `retire_replaced`: the old row, if live and on the same account, is
  retired as `REPLACED`. No email goes.
- **The email** (`accounts/emails/device_retired.{txt,html}`, subject
  "Alerts stopped reaching one of your devices") gives the date the device
  was set up and a link to the settings page's alerts section. It goes
  **at least once**: `_worker_send_device_retired_email` claims the row
  under `select_for_update`, skips it if `retired_notice_sent_at` is set
  or it is no longer `UNCONFIRMED`, and sets `retired_notice_sent_at` only
  once `send_mail` has returned. A send that raises leaves the field null
  and the task fails. `send_bulletin_alerts --commit` calls
  `enqueue_outstanding_retired_notices` every hour outside the night hold
  (tallied `retired_notices_enqueued`), so the email goes again on the
  next run. A worker that dies between the send and the write sends it
  twice; that is the trade for never losing it. An unverified account or a
  row with no account is never emailed.

---

## VAPID subject requirement

`push_config.VAPID_CLAIM_EMAIL` is the JWT `sub` claim sent with every
Web Push dispatch (RFC 8292 §2). It **must** start with `mailto:` or
`https:` — push services (notably Apple's APNs, which backs Safari/iOS Web
Push) reject the JWT with a 403 for anything else, and the failure only
surfaces at dispatch time in production.

`apps/accounts/checks.py::check_vapid_claim_email` — registered via
`apps/accounts/apps.py::AccountsConfig.ready()` — fails
`manage.py check` (error code `apps.accounts.push_config.E001`) if
`VAPID_CLAIM_EMAIL` doesn't start with one of those two prefixes, catching
a misconfigured environment before it reaches production silently.

---

## Never `unsubscribe()` on logout

Per spec §8.2.5: `PushSubscription.unsubscribe()` (the browser API call,
distinct from the Django model) must only ever run from an explicit,
user-initiated "Disable push" action. Signing out of an account session
is **not** the same thing as opting out of push, and calling
`unsubscribe()` from a logout hook would silently break notifications for
a user who just wanted a fresh session on the same device.

`static/js/push_demo.js::disablePush` is the only call site of
`sub.unsubscribe()` in the codebase, and carries a `WHY` comment
documenting this rule directly above the call — enforcement here is
code-level (the comment plus code review), not a runtime guard, so keep it
in mind if you ever add a logout flow that touches push state.

---

## Minting the VAPID keypair

VAPID (Voluntary Application Server Identification) is the authentication
mechanism that proves to the browser's push service (Apple, Google, Mozilla)
that a push originates from your server. It requires a P-256 keypair:

- The **public key** is sent to the browser at subscribe time so the push
  service can verify the server's JWT.
- The **private key** lives on the server in a secret file. We store it as
  the raw 32-byte private scalar encoded as URL-safe-base64 (a single 43-char
  line) — **not** as a PEM. See [Why raw scalar and not PEM?](#why-raw-scalar-and-not-pem)
  below for the reason.

Generate the keypair with the management command:

```bash
# Dry-run first — shows what would be written, no disk changes:
python manage.py mint_vapid_keypair

# Generate and write the secret file:
python manage.py mint_vapid_keypair --commit
```

The `--commit` run:

1. Generates a fresh P-256 keypair.
2. Writes the raw private scalar to `<BASE_DIR>/.vapid-private.key`
   (or the path set by `VAPID_PRIVATE_KEY_PATH`).
3. Runs a self-test — loads the file back via `py_vapid.Vapid.from_string()`
   and confirms the derived public key matches the printed one. If the
   self-test fails, the command exits non-zero so you can't deploy a broken
   keypair.
4. Prints both the `VAPID_PUBLIC_KEY` env-var value and the raw-scalar
   secret-file contents, plus a Render wiring template.

**Rotation warning.** The command refuses to overwrite an existing secret
file. To rotate, delete the file manually first — but be aware that rotating
the keypair invalidates every live `PushSubscription` row. All subscribed
devices must re-register (re-click "Enable push" on `/_push-demo/`). There
is no automated re-subscription path in the current spike.

---

## Wiring on Render

After running `mint_vapid_keypair --commit` (locally or in a one-off
Render shell), do the following in the Render dashboard:

1. **Add environment variables** (Settings → Environment):

   | Key | Value |
   |-----|-------|
   | `VAPID_PUBLIC_KEY` | The 87-character URL-safe-base64 string printed by the command. |
   | `VAPID_CLAIM_EMAIL` | `mailto:ops@yourdomain.com` (your contact address for the push service). |
   | `VAPID_PRIVATE_KEY_PATH` | `.vapid-private.key` (relative to the app root; must match the secret-file name). |

2. **Upload the secret file** (Settings → Secret Files → Add Secret File):

   - **Filename:** `.vapid-private.key` (must match `VAPID_PRIVATE_KEY_PATH`).
   - **Contents:** the single-line raw scalar printed by the command. Do
     **not** paste the PEM — see [Why raw scalar and not PEM?](#why-raw-scalar-and-not-pem).

3. Trigger a new deploy so the environment variables and secret file take
   effect.

> **Important:** The public key in `VAPID_PUBLIC_KEY` and the private key in
> the secret file **must come from the same `mint_vapid_keypair` run.** If
> they don't match, browsers will subscribe successfully against the public
> key but every push dispatch will fail because the JWT signed by the private
> key won't verify against it. The command's self-test ensures the two halves
> match at generation time; the only way to ship a mismatch is to copy them
> from different runs by hand. Don't.

The repo-root `render.yaml` is the source of truth for the Render service
topology (Blueprint auto-sync is enabled). It does not include the VAPID env
vars or the secret file — those live only in the dashboard (in the
`Production` env group referenced via `fromGroup`, plus Secret Files —
Blueprint doesn't touch env-group contents or Secret Files).

---

## Why raw scalar and not PEM?

py_vapid 1.9's `Vapid.from_pem()` decodes the PEM body via a URL-safe-base64
decoder (`b64urldecode`) instead of the standard base64 decoder that PEM bodies
actually use. Whenever the DER body happens to contain a `+` or `/` character
— roughly 25% of generated keys, depending on the bit alignment of the
underlying numbers — parsing fails with:

```
ValueError: Could not deserialize key data. The data may be in an incorrect
format ... ASN.1 parsing error: unexpected tag
```

The same bug fires in pywebpush's dispatch path, so an unlucky keypair would
make every push delivery fail silently in production, even though the secret
"looks" loadable in local testing.

The raw private scalar form (the 32-byte EC scalar as URL-safe-base64) routes
through py_vapid's `Vapid.from_string()` instead — a completely separate code
path that's bug-free. By writing the secret in that form we sidestep the issue
entirely.

This means:

- The secret file extension is `.key`, not `.pem`.
- Its contents are a single ~43-char line, not a multi-line block with
  `-----BEGIN PRIVATE KEY-----` headers.
- The PEM is still printed (with `--verbosity 2`) for human inspection, but
  you should never upload it as the secret.

---

## Manual smoke test

### Desktop Chrome

1. Log in to `https://admin.snowdesk.info/` as a Django superuser (the
   production admin has its own host since SNOW-1612; locally it is
   `/admin/`).
2. Navigate to `/_push-demo/`.
3. Click **Enable push** → browser requests Notification permission → grant it.
4. The **Subscription** row should flip to `subscribed` and show an endpoint URL.
5. Fill in a title/body and click **Send test push to this device**.
6. A notification should appear on the desktop within a few seconds.

### iOS PWA (standalone mode)

Safari on iOS only delivers Web Push in standalone (installed PWA) mode.

1. On an iPhone, visit `https://snowdesk.info` in Safari.
2. Tap the Share button → **Add to Home Screen** → Add.
3. Launch Snowdesk from the home screen icon (must open in standalone mode,
   not in Safari).
4. Navigate to `/_push-demo/` within the PWA and follow steps 3–6 above.
5. Lock the screen — the notification should appear on the lock screen.

### Declarative Web Push (Safari 18.4+)

1. Follow the iOS PWA steps above on a device running Safari 18.4+ (or
   macOS Safari 18.4+, non-standalone is fine there).
2. Before clicking **Enable push**, open the browser console and confirm
   `'declarativePush' in Notification` returns `true` — this is the same
   check `_supportsDeclarativePush()` runs client-side.
3. Click **Enable push**, grant permission, and confirm the register POST
   in the network tab carries `"mechanism":"DECLARATIVE"`.
4. Check `/admin/accounts/pushsubscription/` — the new row's
   **Mechanism** column should read `DECLARATIVE`.
5. Send a test push. The OS renders the notification directly from the
   Declarative Web Push JSON shape — no service worker `push` handler
   runs for this delivery, so a broken/evicted SW does not prevent the
   notification appearing.

---

## Browser support matrix

| Browser / Platform | Support |
|--------------------|---------|
| Chrome (desktop, Android) | Full |
| Firefox (desktop) | Full |
| Edge (desktop) | Full |
| Safari 16.4+ (macOS) | Full |
| Safari on iOS 16.4+ (standalone PWA only) | Full (in standalone mode; blocked in Safari in-app) |
| Samsung Internet | Full |
| Safari < 16.4 | No |

---

## Troubleshooting

### `InvalidAccessError: applicationServerKey is not valid`

The browser couldn't decode the public key into a valid 65-byte P-256
point. Almost always means `VAPID_PUBLIC_KEY` isn't set (or is set to an
empty string) in the environment, so the page rendered an empty
`<meta name="vapid-public-key" content="">` tag. Check in the browser console:

```js
document.querySelector('meta[name="vapid-public-key"]').content.length
// should be 87
```

If it's 0, set the env var on Render and redeploy. If it's 87 but you still
get the error, the page may be cached — DevTools → Application → Service
Workers → Unregister, then Storage → Clear site data, reload.

### `Could not deserialize key data ... unexpected tag` from py_vapid

You uploaded a PEM as the secret file. See
[Why raw scalar and not PEM?](#why-raw-scalar-and-not-pem). Re-run
`mint_vapid_keypair --commit` (after deleting the old secret), upload the
**raw scalar** output instead, and update `VAPID_PUBLIC_KEY` to match.

### `binascii.Error: Invalid base64-encoded string` from py_vapid

The secret file does not hold the 43-character raw scalar: a pasted
fragment, two lines, or a key from somewhere else. Staging shipped this way
in October 2026 (57 characters), and every send failed before reaching the
push service. `dispatch_push` now returns it as `ok: False` rather than
raising, so the alert worker records the alert FAILED and retries it, and
the settings page's Send a test says "could not be sent". Re-mint and
upload both halves together, as below.

### Push notification doesn't arrive even though subscribe succeeded

Most common cause: the public key in `VAPID_PUBLIC_KEY` and the private key in
the secret file don't come from the same `mint_vapid_keypair` run. The browser
registered with one public key; the server is signing with a different private
key; the push service rejects the JWT.

Diagnose on Render with:

```python
from py_vapid import Vapid
from apps.accounts import push_config
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import base64

vapid = Vapid.from_string(push_config.VAPID_PRIVATE_KEY)
pub = vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
print("from secret:", base64.urlsafe_b64encode(pub).rstrip(b"=").decode())
print("from env:   ", push_config.VAPID_PUBLIC_KEY)
```

If those two lines differ, regenerate the keypair end-to-end and update both
halves together.

### The send reports success and still nothing appears

Work down the chain; each step has a signal you can read, and SNOW-874 added
the ones that were missing.

1. **Did the row exist?** `/_push-demo/`'s "All stored subscriptions" list is
   fetched live from `accounts:push_subscriptions` and marks the row matching
   this browser's endpoint "← this device". No mark means the browser is
   subscribed to something the server has never stored.
2. **Did the task run?** The worker logs
   `path=apps.accounts.push_service._worker_dispatch_push state=SUCCESSFUL`.
   Production dispatch happens on `snowdesk-background-tasks`, not the web
   dyno — a `"enqueued": 1` response only means the row was queued.
3. **Did the push service take it?** `dispatch_push` logs
   `webpush accepted for push subscription pk=… (201)`. `webpush()` raises for
   any status above 202, so a failure is a `webpush failed` warning plus, for
   410/404, a row that has just been marked inactive or deleted.
4. **If all three are green, it arrived and the device didn't show it.**
   Confirm the device can display anything at all — in the page's console,
   `(await navigator.serviceWorker.ready).showNotification('t', {body: 'x'})`.
   If that is silent too, it is the OS: on macOS a Focus routes banners
   straight to Notification Centre while `Notification.permission` stays
   `granted` and `showNotification()` still resolves.

Repeat sends share a tag, so a second notification replaces the first rather
than stacking: a bulletin alert's tag is its topic (one per country and day,
SNOW-1622), and anything else falls back to `'snowdesk-push'`. `renotify: true` makes the replacement alert
rather than swap in silently — without it, every test after the first looks
like a dead pipeline.

### Notification icons: `icon` and `badge` are not interchangeable

`icon` is the full-colour artwork in the notification body:
`/static/icons/pwa/icon-192.png`, or for a bulletin alert the danger level's
alert icon (below).

`badge` is the status-bar glyph on Android, and Android **discards its
colours entirely** — it keeps the alpha channel, tints what survives, and
draws that at 24dp. Passing a tile works everywhere it is displayed as an
image and fails only there: `icon-192.png` is opaque across its whole rounded
rect, so the silhouette Android extracts is the rect, and the status bar shows
a solid white square (SNOW-874).

The badge is therefore its own file, `/static/icons/pwa/badge-96.png` — the
mountain glyph, white on transparent, built by `bin/build-pwa-icons`
(`buildBadge`) from the plain peaks in `static/favicon.svg` (the launcher
artwork's snowline would be noise at 24dp). It has no staging variant: an
alpha mask cannot carry the amber tile colour.
`tests/public/test_pwa_icons.py` asserts the file keeps its alpha channel and
is a real silhouette (alpha extrema of exactly `(0, 255)`), because a
uniformly-opaque badge is indistinguishable from a working one until someone
looks at an Android status bar.

### Alert icons: the danger level in the EAWS colours

A bulletin alert's payload carries `level`, the highest danger level (1–5) of
every place and region it names (`AlertMessage.level` in
`apps/bulletins/services/alert_wording.py`; SNOW-1576). It is omitted when no
place is rated. `_pushIcon` in `static/js/sw.js` turns a whole number from 1
to 5 into `/static/icons/pwa/alert-level-<level>.png`; a push with no level
(a `/_push-demo/` test, a message sent before the key existed), 0 or anything
else shows `icon-192.png`. The badge does not change.

The five icons are built by `bin/build-pwa-icons` (`buildAlertIcons`) from the
launcher artwork, `static/icons/app-icon.svg`: the same rounded square, its
tile in the level's EAWS colour (`--color-eaws-low`, `-moderate`,
`-considerable`, `-high`), with the peaks in the `-fg` pairing, near-black on
1–3 and white on 4. Level 5 is the EAWS chequer of `--color-eaws-high` red and
the `-fg` ink `#1a1916` with white peaks, not `--color-eaws-very-high`.
`tests/public/test_pwa_icons.py` pins the script's colours to
`src/css/main.css` and samples each PNG. They are not precached: the browser
fetches a notification icon when it shows the notification.

Only browsers that draw a per-notification icon show them: Chrome on desktop
and Android. iOS and macOS Safari show the app icon for every web push, and a
declarative payload has no icon field, so `level` never reaches it
(`_build_wire_payload` in `apps/accounts/push_service.py`). The alert email
draws no icon: each row leads with a tile in the level's EAWS colour holding
the figure (`CHIP_COLOURS` in `apps/accounts/services/alert_email.py`).

---

## Rotation

Avoid rotating the keypair unless strictly necessary — rotation invalidates
every live `PushSubscription` row and requires all users to re-subscribe.

If you must rotate:

1. Run `python manage.py mint_vapid_keypair` (dry-run) to confirm the target
   path.
2. On Render, remove the existing secret file.
3. Delete the old secret locally: `rm .vapid-private.key`.
4. Run `python manage.py mint_vapid_keypair --commit` to generate a new keypair.
5. Update `VAPID_PUBLIC_KEY` in Render's environment variables with the new
   key the command printed.
6. Upload the new secret file on Render (raw scalar; same filename).
7. Deploy.
8. Every existing `PushSubscription` row is now invalid. A bulk-delete via the
   Django admin (`/admin/accounts/pushsubscription/`) cleans up the dead
   rows before the next push attempt does it one-by-one.
