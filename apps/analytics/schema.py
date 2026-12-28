"""
apps/analytics/schema.py — Envelope validation for /api/telemetry payloads.

Spec §16 (offline-first PWA compliance) defines the eight-field event
envelope that the client-side telemetry buffer POSTs to
``/api/telemetry`` — batched or single. This module validates that shape
before the receiver routes it.

The validator is deliberately strict: unknown top-level keys are rejected
so a mistyped field never silently disappears into an analytics property
where it becomes an operational puzzle three weeks later. Unknown
``properties`` sub-keys pass through — the caller controls its own
event-specific payload shape.

Allowed event names are declared here as a frozenset so the receiver can
reject typos at the boundary without shipping garbage downstream. Add a
new event name here and in ``docs/telemetry-pipeline.md`` when
extending the catalogue.
"""

from __future__ import annotations

import re
from datetime import datetime

# The eight envelope keys per spec §16.1. ``event``, ``timestamp`` and
# ``client_version`` are always required; the remaining five may be
# ``None`` (spec §16.6 — critical events fire even when the user opts
# out of anonymous usage data, but ``user_id`` / ``session_id`` are
# stripped in that case).
REQUIRED_KEYS: frozenset[str] = frozenset({"event", "timestamp", "client_version"})
OPTIONAL_KEYS: frozenset[str] = frozenset(
    {
        "session_id",
        "user_id",
        "platform",
        "install_state",
        "sw_state",
        "connection",
        "properties",
    }
)
ALLOWED_KEYS: frozenset[str] = REQUIRED_KEYS | OPTIONAL_KEYS

# Client-emitted event catalogue. Kept in one place so the receiver can
# reject unknown names at the boundary — every entry here must also be
# documented in ``docs/telemetry-pipeline.md``. Server-originated events
# use a separate namespace (``pwa.*`` emitted directly via
# ``apps.analytics.signals.emit_server_signal``) and are NOT in this
# allowlist.
ALLOWED_EVENTS: frozenset[str] = frozenset(
    {
        # Service-worker lifecycle (spec §5.10, §16.2).
        "pwa.sw.installed",
        "pwa.sw.activated",
        "pwa.sw.activation_failed",
        "pwa.sw.update_available",
        "pwa.sw.update_applied",
        "pwa.sw.fetch_undefined",
        # SNOW-1311: activate carried the user's downloaded content out of
        # the old shell caches. {cache_version, result, copied, failed};
        # result "incomplete" means the old caches were kept for the next
        # activation. Not emitted when there was no old cache to carry from.
        "pwa.sw.content_carried",
        # Kill switch + forced update (spec §6, §16.2).
        "pwa.kill_switch.activated",
        "pwa.forced_update.triggered",
        # Install funnel (spec §11, §16.4 dashboard 3).
        "pwa.install.prompted",
        "pwa.install.accepted",
        "pwa.install.dismissed",
        "pwa.install.completed",
        "pwa.install.notifications_granted",
        # Push delivery — client half of the funnel (server half emits
        # ``pwa.push.sent`` / ``pwa.push.gone_410`` directly via
        # ``apps.analytics.signals``).
        "pwa.push.received",
        "pwa.push.shown",
        "pwa.push.opened",
        "pwa.push.subscription_lost",
        # Mutation queue (spec §7, §16.4 dashboard 5).
        "pwa.mutation.enqueued",
        "pwa.mutation.drained",
        "pwa.mutation.failed_permanent",
        # SNOW-462: a queued row discarded, never replayed, because its
        # stamped principal no longer matches the current one — either an
        # account change (reason: account_change, whole-queue clear) or a
        # single row caught by the drain-guard (reason:
        # principal_mismatch).
        "pwa.mutation.discarded",
        # Reset flow (spec §3.10, §16.4 dashboard 8).
        "pwa.reset.user_initiated",
        "pwa.reset.forced",
        # Freshness classifier (spec §12.6, §16.4 dashboard 6).
        "pwa.freshness.fresh",
        "pwa.freshness.stale",
        "pwa.freshness.unsafe",
        # Storage-pressure signal (spec §16.4 dashboard 8 baseline).
        "pwa.storage.evicted_probable",
        # Map favourites (SNOW-414) — deliberately a `map.*` namespace, not
        # `pwa.*`, since these describe a map-surface interaction rather
        # than PWA shell lifecycle. Emitted by static/js/favourites.js and
        # by window.pwaFavouritesOverlay's own show/hide in
        # static/js/map.js, which the layers menu's row drives (SNOW-904).
        "map.favourite.created",
        "map.favourite.deleted",
        "map.favourite.overlay_toggled",
        # SNOW-1760: how many of a guest's places a sign-in moved into the
        # account (device_saves.js), and nothing about them.
        "map.favourite.device_saves_moved",
        # SNOW-887's share control on a favourite row (favourites.js) —
        # emitted since the row gained Share but never allowlisted, so the
        # receiver answered 400 and dropped every one.
        "map.favourite.shared",
        # Community reports overlay (SNOW-419) — anonymised, clustered
        # FieldObservation pins on /map/. Emitted by
        # window.pwaCommunityReportsOverlay's own show/hide in
        # static/js/map.js and the community-reports-point click handler.
        # Deliberately no location/identity data on the marker-tapped
        # event — see the geojson endpoint's anonymisation contract.
        "map.community_reports.overlay_toggled",
        "map.community_reports.marker_tapped",
        # SNOW-612: a completed basemap download whose `basemap.regions`
        # record could not be written. Emitted by static/js/map.js's
        # `_recordRegionDownload`, whose failure used to be swallowed
        # entirely — the run leaves a pinned Cache Storage bucket behind
        # with nothing recording it, which then reads as an orphan. The
        # bucket is now reconciled and deletable either way; this is how
        # often it happens.
        "map.basemap.record_write_failed",
        # Saved routes (SNOW-686) — the same `map.*` namespace and the same
        # created/deleted pair as favourites above, for the same reason.
        # Emitted by static/js/routes.js: `created` on a successful upload
        # to routes:create, `deleted` when a panel row's Remove form comes
        # back 2xx.
        #
        # SNOW-687 completes the set with `overlay_toggled`, the favourites
        # sibling this list noted was missing — emitted by
        # static/js/map.js's window.pwaRoutesOverlay on each edge, carrying
        # only `visible`.
        #
        # `created` carries no file name, size or geometry: the event says
        # that an upload succeeded, and the route itself is the user's own
        # private data (a GPX track is a record of where somebody went).
        "map.route.created",
        "map.route.deleted",
        # SNOW-1761: how many of a guest's routes a sign-in moved into the
        # account (device_routes.js), and nothing about them.
        "map.route.device_routes_moved",
        "map.route.overlay_toggled",
        # Sharing (SNOW-764) — the two ends of one exchange. `shared` fires
        # when a link is successfully MINTED, not when it is sent: what
        # happens after the payload reaches the platform's share sheet is
        # not observable from the page, and treating "the sheet opened" as
        # "a route was shared" would over-count every cancelled share.
        # `claimed` fires when a recipient's Save comes back 2xx.
        #
        # Neither carries a token, a uuid or any geometry, on the same rule
        # as `created` above: the events say that a share was offered and
        # that one was taken, and a share token is a capability — putting
        # one in an analytics payload would put a grant on somebody's route
        # into a third-party system.
        "map.route.shared",
        "map.route.claimed",
        # SNOW-1729: the first-launch intro (static/js/map_intro.js), which
        # replaced "What's the plan?" and its `map.welcome.chosen`.
        # `shown` carries `trigger` (auto / replay / link, or home: the
        # phone homepage, which is the intro, SNOW-1730,
        # static/js/home_intro.js); `card` the
        # 1-based `index` of the card snapped to and its `key`, once per
        # card per showing; `chosen` the `choice` (start / region / resort /
        # example / close, and routes where the phone's bar by subject is
        # drawn, SNOW-1756; the homepage sends start / region / resort /
        # example) and the `index` of the card it was made on.
        "map.intro.shown",
        "map.intro.card",
        "map.intro.chosen",
        # SNOW-1230: first-run onboarding. `help_menu.chosen` is the "?"
        # menu's item (map_help_menu.js), `choice` one of welcome /
        # help-mode / test-3d / pages (and demo until 18 Nov 2026), and
        # tour / controls with the phone's bar by subject (SNOW-1771; panels
        # / controls from SNOW-1756 until then). The
        # `example.*` four are the example route walkthrough
        # (map_example_guide.js): opened,
        # each step done (`step`: intro / drag / zoom / colours), left by
        # Exit (`step` it was on), and finished. None carries a token: the
        # example's share token is in the session, never in an event.
        # `map.route.created` above gains `after_example: true` on an
        # upload made after a walkthrough on the same device.
        "map.help_menu.chosen",
        # SNOW-1758: a tap on the installed app's tab bar
        # (static/js/app_tab_taps.js): `tab` (map / today / saved / help,
        # or avalanche / weather / terrain / routes / saved on SNOW-1754's
        # bar), `opens` (false when the tap only closes a panel), `on_map`,
        # and `bar` ("app" or "subject"). No day, place or object.
        "map.tab.tapped",
        # SNOW-1756: how to use the map with that bar. `shown` carries the
        # `card` and the `trigger`: `controls` (static/js/phone_guide.js,
        # from the "?": menu) or, since SNOW-1771, `tour`, the walkthrough
        # of the menus (static/js/map_help.js: auto / menu / replay).
        # `chosen` is how the walkthrough ended, `choice` done / close, and
        # the `step` it was on. The panels and moved cards, and `chosen`'s
        # tab choices, went with SNOW-1771.
        "map.phone_guide.shown",
        "map.phone_guide.chosen",
        "map.example.opened",
        "map.example.step_completed",
        "map.example.exited",
        "map.example.finished",
        # SNOW-1244: the zoom step's "Show me", which flies the camera in for
        # the visitor; a step completed after it was not zoomed by hand.
        "map.example.show_me",
        # SNOW-1244: Back to today from the pill, after the visitor chose to
        # keep exploring the example (`map.example.finished` {kept: true}).
        "map.example.left",
        # SNOW-1231: the "Find a resort" walkthrough (map_resort_guide.js):
        # opened (`offseason`: whether it moved the map to the example's
        # day), each step done (`step`: search / resort / region), left by
        # Exit (`step` it was on), finished, and the finish card's pin.
        "map.resort_guide.opened",
        "map.resort_guide.step_completed",
        "map.resort_guide.exited",
        "map.resort_guide.finished",
        "map.resort_guide.pinned",
        # SNOW-1244: Back to today from the pill after keeping exploring.
        "map.resort_guide.left",
        # SNOW-894: an uncaught exception or unhandled rejection in the
        # browser, from static/js/error_reporting.js. The first client-side
        # error signal the pipeline has carried — before it, every uncaught
        # throw was invisible in production.
        #
        # Properties differ by opt-in state, deliberately. An opted-in
        # report carries {kind, pathname, message, filename, lineno, colno,
        # stack}; an opted-out one carries {kind, pathname} and nothing
        # else. `js.error` is a CRITICAL event client-side, so it is sent
        # either way — the reduced payload is what makes that acceptable.
        #
        # NEVER a query string, on either branch: the map's URLs carry
        # ?route_share= and ?trip_share= tokens, and a share token is a
        # capability. Same rule as map.route.shared above.
        "js.error",
        # SNOW-1582: a map download that failed, or was stopped by the
        # device closing the page, from static/js/download_run_log.js. A
        # CRITICAL event client-side, so it is sent whatever the opt-in
        # preference says; it carries no identity, only
        # {run_kind, outcome, stage, reason, kind, planned, ok, failed,
        # failures}, where failures is at most five {path, status, kind}.
        # Forwarded to Sentry as one issue per (stage, reason, kind).
        #
        # NEVER a query string in a path: a tile or content URL can carry a
        # key or a share token. `_check_download_failure` refuses one.
        "pwa.download.failed",
        # SNOW-1624: /map/ had not started 10 s after the page began to
        # parse, from static/js/map_boot_watchdog.js, which beacons it
        # itself because telemetry.js may be among what never ran. Carries
        # no identity and only {path, elapsed_ms}: the path, never a query
        # string (a share token is a capability), and how long it waited.
        "map.boot_stalled",
    }
)

# The most failures one ``pwa.download.failed`` event may carry; the run log
# keeps every failure on the device and sends the first five
# (``TELEMETRY_FAILURES`` in static/js/download_run_log_core.js).
DOWNLOAD_FAILURES_SENT: int = 5

# The vocabularies of a ``pwa.download.failed`` event (SNOW-1582), from
# static/js/download_run_log_core.js. The endpoint is unauthenticated and
# ``stage``, ``reason`` and ``kind`` make the Sentry fingerprint, so each is
# held to what the client can send: anything else would let a caller mint
# Sentry issues at will.
DOWNLOAD_RUN_KINDS: frozenset[str] = frozenset({"region", "custom", "sync", "complete"})
# Sent only for a run that ended failed, or was found stopped.
DOWNLOAD_OUTCOMES: frozenset[str] = frozenset({"failed", "stopped"})
# ``STAGES``, plus "" for a run that ended before its first stage.
DOWNLOAD_STAGES: frozenset[str] = frozenset(
    {"", "plan", "documents", "content-plan", "warm", "base-layer", "verify", "record"}
)
# ``failureKind``'s answers.
DOWNLOAD_FAILURE_KINDS: frozenset[str] = frozenset(
    {"connection", "server", "not-found", "storage", "other"}
)
# The event's own kind: its first failure's, "stopped", or "" for neither.
DOWNLOAD_EVENT_KINDS: frozenset[str] = DOWNLOAD_FAILURE_KINDS | {"stopped", ""}
# A reason is a short slug ("blob-failed", "short", "failed").
DOWNLOAD_REASON_RE: re.Pattern[str] = re.compile(r"[a-z0-9-]{0,40}")
# A failed request's path: a path, never a URL, and never a long one.
DOWNLOAD_PATH_MAX: int = 300

# Maximum payload size accepted at the receiver, in bytes. Chosen to fit
# a healthy batch of ~50 events with generous properties on each without
# opening the door to abuse. sendBeacon on modern browsers imposes a
# separate ~64 KB cap client-side, so anything larger than this is
# certainly not a real telemetry POST.
MAX_PAYLOAD_BYTES: int = 32 * 1024


class TelemetrySchemaError(ValueError):
    """Raised when an incoming telemetry envelope is malformed.

    Inherits from ``ValueError`` so callers that catch broad exception
    types in tests can assert the specific type without importing this
    class. The receiver maps this to HTTP 400.
    """


def _check_keys(event: dict[str, object], index: int) -> None:
    """Reject unknown or missing top-level keys on one event."""
    unknown = event.keys() - ALLOWED_KEYS
    if unknown:
        raise TelemetrySchemaError(f"event[{index}]: unknown key(s) {sorted(unknown)}")
    missing = REQUIRED_KEYS - event.keys()
    if missing:
        raise TelemetrySchemaError(
            f"event[{index}]: missing required key(s) {sorted(missing)}"
        )


def _check_timestamp(event: dict[str, object], index: int) -> None:
    """Reject a timestamp that isn't a parseable ISO-8601 string."""
    timestamp = event["timestamp"]
    if not isinstance(timestamp, str):
        raise TelemetrySchemaError(f"event[{index}]: timestamp must be a string")
    try:
        # ``fromisoformat`` accepts ``Z`` suffix in Python 3.11+ and every
        # supported production runtime here is 3.14. Reject strings that
        # aren't parseable so a bad clock isn't silently forwarded.
        datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise TelemetrySchemaError(
            f"event[{index}]: timestamp {timestamp!r} not ISO-8601"
        ) from exc


def _check_download_failure(properties: dict[str, object], index: int) -> None:
    """Refuse a malformed ``pwa.download.failed`` event (SNOW-1582).

    ``run_kind``, ``outcome``, ``stage`` and ``kind`` are each one of their
    vocabulary above; ``reason`` is a slug of at most 40 characters;
    ``planned``, ``ok`` and ``failed`` (and ``answered``, when sent) are
    non-negative integers; and
    ``failures`` is a list of at most ``DOWNLOAD_FAILURES_SENT`` failures
    (``_check_one_download_failure``).

    Args:
        properties: The event's ``properties``.
        index: Zero-based position in the batch, for error messages.

    Raises:
        TelemetrySchemaError: On any violation.

    """
    vocabularies = (
        ("run_kind", DOWNLOAD_RUN_KINDS),
        ("outcome", DOWNLOAD_OUTCOMES),
        ("stage", DOWNLOAD_STAGES),
        ("kind", DOWNLOAD_EVENT_KINDS),
    )
    for key, allowed in vocabularies:
        # A str check first: a list or dict is unhashable, and the
        # membership test would raise TypeError (a 500, not a 400).
        value = properties.get(key)
        if not isinstance(value, str) or value not in allowed:
            raise TelemetrySchemaError(f"event[{index}]: {key} is not a known value")
    reason = properties.get("reason")
    if not isinstance(reason, str) or not DOWNLOAD_REASON_RE.fullmatch(reason):
        raise TelemetrySchemaError(f"event[{index}]: reason must be a short slug")
    # ``answered`` is sent since 4 December 2026; an older client omits it.
    counts = ("planned", "ok", "failed", *(k for k in ("answered",) if k in properties))
    for key in counts:
        if not _is_count(properties.get(key)):
            raise TelemetrySchemaError(
                f"event[{index}]: {key} must be a non-negative integer"
            )
    failures = properties.get("failures", [])
    if not isinstance(failures, list) or len(failures) > DOWNLOAD_FAILURES_SENT:
        raise TelemetrySchemaError(
            f"event[{index}]: failures must be a list of at most "
            f"{DOWNLOAD_FAILURES_SENT}"
        )
    for failure in failures:
        _check_one_download_failure(failure, index)


def _is_count(value: object) -> bool:
    """Return whether ``value`` is a non-negative integer, and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_one_download_failure(failure: object, index: int) -> None:
    """Refuse one malformed entry of a ``pwa.download.failed`` failures list.

    Args:
        failure: One entry of ``properties["failures"]``.
        index: Zero-based position in the batch, for error messages.

    Raises:
        TelemetrySchemaError: Unless it is ``{path, status, kind}`` with a
            path that starts with ``/``, holds no ``?`` or ``#`` and is at
            most ``DOWNLOAD_PATH_MAX`` long, an integer or null status and
            a kind from ``DOWNLOAD_FAILURE_KINDS``.

    """
    if not isinstance(failure, dict):
        raise TelemetrySchemaError(f"event[{index}]: a failure must be an object")
    path = failure.get("path")
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or "?" in path
        or "#" in path
        or len(path) > DOWNLOAD_PATH_MAX
    ):
        raise TelemetrySchemaError(
            f"event[{index}]: a failure path must be a short path, no query"
        )
    status = failure.get("status")
    # ``bool`` is an ``int`` subclass; a true/false status is malformed.
    if status is not None and (not isinstance(status, int) or isinstance(status, bool)):
        raise TelemetrySchemaError(
            f"event[{index}]: a failure status must be an integer or null"
        )
    kind = failure.get("kind")
    if not isinstance(kind, str) or kind not in DOWNLOAD_FAILURE_KINDS:
        raise TelemetrySchemaError(f"event[{index}]: a failure kind is not known")


def _validate_event(event: object, index: int) -> dict[str, object]:
    """Validate one event dict from the incoming payload.

    Args:
        event: The candidate event object — must be a dict.
        index: Zero-based position in the batch, for error messages.

    Returns:
        The validated event dict (same object, unmodified).

    Raises:
        TelemetrySchemaError: On any schema violation.

    """
    if not isinstance(event, dict):
        raise TelemetrySchemaError(f"event[{index}]: not an object")

    _check_keys(event, index)
    _check_timestamp(event, index)

    name = event["event"]
    if not isinstance(name, str) or name not in ALLOWED_EVENTS:
        raise TelemetrySchemaError(f"event[{index}]: unknown event name {name!r}")

    client_version = event["client_version"]
    if not isinstance(client_version, str) or not client_version:
        raise TelemetrySchemaError(
            f"event[{index}]: client_version must be a non-empty string"
        )

    properties = event.get("properties", {})
    if not isinstance(properties, dict):
        raise TelemetrySchemaError(f"event[{index}]: properties must be an object")
    if name == "pwa.download.failed":
        _check_download_failure(properties, index)

    return event


def parse_payload(payload: object) -> list[dict[str, object]]:
    """Validate the top-level payload shape and return the event list.

    The receiver accepts two shapes:

    * ``{"events": [envelope, ...]}`` — batched, the normal case.
    * A single envelope dict — used by ``sendBeacon`` for critical
      events (spec §16.3) where the client doesn't want to buffer.

    Args:
        payload: The JSON-decoded request body.

    Returns:
        A list of validated event dicts, ready to route.

    Raises:
        TelemetrySchemaError: On any structural or per-event violation.

    """
    if isinstance(payload, dict) and "events" in payload:
        events = payload["events"]
        if not isinstance(events, list) or not events:
            raise TelemetrySchemaError("'events' must be a non-empty list")
        return [_validate_event(e, i) for i, e in enumerate(events)]

    if isinstance(payload, dict):
        # Single envelope — sendBeacon fast path.
        return [_validate_event(payload, 0)]

    raise TelemetrySchemaError("payload must be a JSON object")
