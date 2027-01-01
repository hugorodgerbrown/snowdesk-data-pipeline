"""
apps/accounts/push_service.py — Wrap pywebpush for the spike.

Single function ``dispatch_push(sub, payload, client_version="")`` that
encrypts and POSTs the payload to the push service URL stored on a
PushSubscription. Returns a small status dict; never raises — callers
iterate over many rows and want per-row outcomes, not a halt on the first
410 Gone. ``client_version`` is threaded through onto the server-side
``pwa.push.sent`` / ``pwa.push.gone_410`` telemetry signals so their log
lines can be filtered by client build (SNOW-384; logs since SNOW-1182);
the value comes from the ``X-Client-Version`` request header
in the caller's context.

404 vs 410 (SNOW-380, spec §8): a 404 means the endpoint URL itself is
wrong (a rare transport-layer error) and the row is hard-deleted. A 410
means the push service has confirmed the subscription is gone (permission
revoked, PWA uninstalled, site data cleared) — the row is *soft*-deleted
by setting ``inactive_at`` so the client-side re-verification loop
(``static/js/push_demo.js::reverifyPushSubscription``) has a record to
reconcile against on next launch; a successful resubscribe overwrites the
same endpoint (or creates a fresh row for a new one) via
``update_or_create`` in ``push_register``.

The outgoing wire payload also branches on ``sub.mechanism``: the ``SW``
path (every browser today) keeps the existing ``{title, body, url}`` shape
that the service worker's ``push`` event handler parses in JS. The
``DECLARATIVE`` path (Apple's Declarative Web Push, iOS 18.4+) requires a
fixed JSON shape the OS renders without running any JS — see
``_build_wire_payload`` and ``docs/push-notifications.md``.

Delivery receipts (SNOW-1494): every ``SW`` push carries ``receipt``, a
signed token the service worker posts back to ``accounts:push_receipt``
when it shows the notification. An alert push passes
``count_unconfirmed=True``, which counts it as unconfirmed until that
receipt comes (``apps/accounts/services/push_health.py``), and the result
says whether the push was *trusted* (the device had confirmed every
earlier one) and whether this push retired the device. FALLBACK email keys
off ``trusted``, not ``ok``.

``enqueue_push(sub, payload, client_version="")`` is the async entry
point: it enqueues a ``_worker_dispatch_push`` task via django-tasks so
the actual pywebpush HTTP round-trip runs off the request cycle
(SNOW-319). ``client_version`` is captured at enqueue time and passed
through to the worker so the dispatched telemetry carries the same
value regardless of when the task actually runs.
"""

from __future__ import annotations

import datetime
import json
import logging
from typing import TYPE_CHECKING, Any

import requests
from django.utils import timezone
from django_tasks import task
from pywebpush import WebPushException, webpush

from apps.accounts.models import PushSubscription
from apps.accounts.push_config import (
    VAPID_CLAIM_EMAIL,
    VAPID_PRIVATE_KEY,
)
from apps.accounts.services import push_health
from apps.accounts.services.time_zone import account_zone
from apps.analytics.signals import emit_server_signal

if TYPE_CHECKING:
    from apps.bulletins.services.push_delivery import Delivery

logger = logging.getLogger(__name__)

# How long a push service may take to answer. Without it ``webpush`` waits for
# ever, and a test alert is sent while its request waits.
PUSH_TIMEOUT_SECONDS = 10

# Apple's Declarative Web Push version tag — see
# https://webkit.org/blog/16535/meet-declarative-web-push/. Fixed value;
# not expected to change independently of a full payload-shape revision.
_DECLARATIVE_WEB_PUSH_VERSION = 8030

# How long a push service holds a test or demo push for a device it cannot
# reach: it is only worth seeing at once. A bulletin alert passes a
# ``Delivery`` instead, whose TTL, urgency and topic follow what the alert
# says (SNOW-1495, ``apps/bulletins/services/push_delivery.py``).
DEFAULT_TTL_SECONDS = 60


def _build_wire_payload(
    sub: PushSubscription, payload: dict[str, Any], ttl: int
) -> dict[str, Any]:
    """Return the JSON payload to encrypt, shaped for ``sub.mechanism``.

    ``SW`` subscriptions keep the existing ``{title, body, url}`` shape
    that the service worker's ``push`` event handler expects, plus
    ``receipt``: the signed token, over the ``ttl`` actually sent, that the
    worker posts back once it has shown the notification (SNOW-1494).

    ``DECLARATIVE`` subscriptions get Apple's Declarative Web Push shape —
    the OS renders the notification directly from this JSON without
    running the service worker, so the keys are fixed by Apple's spec
    rather than by our own JS. Because no ``sw.js`` runs, the phone cannot
    rewrite the release time in its own zone as it does for ``SW``
    (SNOW-1550), so the body is written here in the account's saved zone
    (SNOW-1551) — see ``_declarative_body``.
    """
    if sub.mechanism == PushSubscription.Mechanism.DECLARATIVE:
        return {
            "web_push": _DECLARATIVE_WEB_PUSH_VERSION,
            "notification": {
                "title": payload.get("title", "Snowdesk"),
                "body": _declarative_body(sub, payload),
                "navigate": payload.get("url", "/map/"),
            },
        }
    return {**payload, "receipt": push_health.receipt_token(sub, ttl)}


def _declarative_body(sub: PushSubscription, payload: dict[str, Any]) -> str:
    """Return a declarative push's body, its time in the account's zone.

    ``body_template`` and ``issued_at`` (ISO 8601) are what an alert payload
    carries when its body names a release time
    (``apps.bulletins.services.alert_wording.AlertMessage``, SNOW-1622).
    With both, and an account to read the zone from, the body is the
    template with ``{time}`` written as HH:MM in ``account_zone``: Swiss
    time for an account with no zone saved, which is what the
    server-written ``body`` already says. A payload queued before SNOW-1622
    carries ``body_lead`` instead, and reads ``"{body_lead}, HH:MM"``.

    Args:
        sub: The subscription the push is for.
        payload: The caller's ``{title, body, url}``-shaped payload.

    Returns:
        The rewritten body, or ``payload["body"]`` unchanged when there is no
        account, no lead or release time, or the time does not parse.

    """
    body = str(payload.get("body", ""))
    template = payload.get("body_template")
    lead = payload.get("body_lead")
    issued_at = payload.get("issued_at")
    if sub.account is None or not (template or lead) or not issued_at:
        return body
    try:
        released = datetime.datetime.fromisoformat(str(issued_at))
    except ValueError:
        logger.warning("Declarative push: unparseable issued_at %r", issued_at)
        return body
    if released.tzinfo is None:
        return body
    local = released.astimezone(account_zone(sub.account))
    if template:
        return str(template).replace("{time}", f"{local:%H:%M}")
    return f"{lead}, {local:%H:%M}"


def _push_options(
    delivery: Delivery | None, now: datetime.datetime
) -> tuple[int, dict[str, str]]:
    """Return the TTL and the RFC 8030 headers a push goes with.

    Args:
        delivery: The alert's delivery, or None for a plain push.
        now: The time of the send.

    Returns:
        ``(ttl, headers)``: ``DEFAULT_TTL_SECONDS`` and no headers without
        a delivery.

    """
    if delivery is None:
        return DEFAULT_TTL_SECONDS, {}
    headers = {"Urgency": delivery.urgency}
    if delivery.topic:
        headers["Topic"] = delivery.topic
    return delivery.ttl(now), headers


def _handle_refusal(
    sub: PushSubscription, status: int | None, client_version: str
) -> None:
    """Retire a subscription on 410 Gone, or drop it on 404.

    Args:
        sub: The subscription the push service refused.
        status: The push service's HTTP status, if any.
        client_version: Threaded onto the ``pwa.push.gone_410`` signal.

    """
    if status == 410:
        # SNOW-380: soft-delete — the client-side re-verification loop
        # reconciles against this row on next launch.
        # SNOW-381 (spec §16.2): 410 Gone is the "subscription lost"
        # signal the observability dashboard reconciles against
        # client-side pwa.push.subscription_lost. Emit before the save
        # so sub.pk is unambiguous in the event payload.
        emit_server_signal(
            "pwa.push.gone_410",
            {"subscription_pk": sub.pk, "client_version": client_version},
        )
        logger.info(
            "marking push subscription pk=%s endpoint=%.30s… inactive (410)",
            sub.pk,
            sub.endpoint,
        )
        sub.inactive_at = timezone.now()
        sub.retired_reason = PushSubscription.RetiredReason.GONE_410
        sub.save(update_fields=["inactive_at", "retired_reason"])
    elif status == 404:
        logger.info(
            "dropping dead push subscription pk=%s endpoint=%.30s… (404)",
            sub.pk,
            sub.endpoint,
        )
        sub.delete()


def dispatch_push(
    sub: PushSubscription,
    payload: dict[str, Any],
    client_version: str = "",
    *,
    delivery: Delivery | None = None,
    count_unconfirmed: bool = False,
) -> dict[str, Any]:
    """Send one Web Push and return a per-row outcome dict.

    Args:
        sub: The subscription to deliver to.
        payload: Push payload dict (``title``, ``body``, ``url``).
        client_version: SNOW-384 — threaded in from the caller rather than
            read off a request, because dispatch runs inside a background
            task (``_worker_dispatch_push``) with no request in scope.
            Defaults to ``""`` when the caller has no value to pass (e.g.
            a future non-request-triggered push send).
        delivery: How urgently and for how long the push service should
            deliver it: its TTL and the RFC 8030 ``Urgency`` and ``Topic``
            headers (SNOW-1495). ``None`` sends ``DEFAULT_TTL_SECONDS`` and
            neither header, as the push demo does.
        count_unconfirmed: Count the push as unconfirmed until the device
            sends its receipt, and retire the device once too many went
            unconfirmed (SNOW-1494). The alert worker and the resend
            command set it; the test buttons do not. Only ``SW`` rows are
            counted: a declarative push never runs the service worker.

    Returns:
        ``ok`` (the push service accepted it), ``status``, ``trusted``
        (accepted, and the device had confirmed every earlier counted
        push; for a push not counted, the same as ``ok``) and ``retired``
        (this push retired the device). A failure adds ``error``.

    """
    now = timezone.now()
    ttl, headers = _push_options(delivery, now)
    wire_payload = _build_wire_payload(sub, payload, ttl)
    counted = count_unconfirmed and sub.mechanism == PushSubscription.Mechanism.SW
    sub_pk = sub.pk  # a 404 deletes the row, and clears sub.pk with it
    trusted_before: bool | None = True
    if counted:
        trusted_before = push_health.count_send(sub.pk, now)
    try:
        response = webpush(
            subscription_info=sub.to_dict(),
            data=json.dumps(wire_payload),
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims={"sub": VAPID_CLAIM_EMAIL},
            ttl=ttl,
            headers=headers or None,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
    except WebPushException as exc:
        status = exc.response.status_code if exc.response is not None else None
        _handle_refusal(sub, status, client_version)
        logger.warning(
            "webpush failed for push subscription pk=%s endpoint=%.30s…: %s",
            sub.pk,
            sub.endpoint,
            exc,
        )
        if counted:
            push_health.uncount_send(sub_pk)
        return {
            "ok": False,
            "status": status,
            "trusted": False,
            "retired": False,
            "error": str(exc),
        }
    except requests.RequestException as exc:
        # No answer: a timeout or a refused connection. The push may still
        # have arrived.
        logger.warning(
            "webpush got no answer for push subscription pk=%s endpoint=%.30s…: %s",
            sub.pk,
            sub.endpoint,
            type(exc).__name__,
        )
        if counted:
            push_health.uncount_send(sub_pk)
        return {
            "ok": False,
            "status": None,
            "trusted": False,
            "retired": False,
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001 — a bad VAPID key or a malformed
        # subscription raises from inside pywebpush before any request is made
        # (staging's misread secret file raised binascii.Error on every send).
        # The caller needs an outcome, not a traceback: the alert worker
        # settles its rows on it, and the test button reports it.
        logger.exception(
            "webpush could not be attempted for push subscription pk=%s",
            sub.pk,
        )
        if counted:
            push_health.uncount_send(sub_pk)
        return {
            "ok": False,
            "status": None,
            "trusted": False,
            "retired": False,
            "error": str(exc),
        }
    # SNOW-874: say so on the way out. ``webpush`` raises for any status
    # above 202, so reaching this line already means the push service
    # accepted the message — but "no warning was logged" is a much harder
    # thing to read off a production log than one line that says which
    # subscription went where and what came back. Carries pk, never the
    # account email (SNOW-311).
    logger.info(
        "webpush accepted for push subscription pk=%s endpoint=%.30s… (%s)",
        sub.pk,
        sub.endpoint,
        response.status_code,
    )
    # SNOW-381 (spec §16.2): server-side half of the push funnel; the
    # client emits pwa.push.received / .shown / .opened as the message
    # progresses.
    emit_server_signal(
        "pwa.push.sent",
        {
            "subscription_pk": sub.pk,
            "status": response.status_code,
            "client_version": client_version,
        },
    )
    retired = counted and push_health.retire_if_dead(sub.pk, now)
    return {
        "ok": True,
        "status": response.status_code,
        "trusted": bool(trusted_before),
        "retired": retired,
    }


# ---------------------------------------------------------------------------
# Worker functions — decorated with @task so django-tasks can enqueue and
# replay them.  Each accepts only JSON-serialisable primitives.
# ---------------------------------------------------------------------------


@task()
def _worker_dispatch_push(
    sub_pk: int, payload: dict[str, Any], client_version: str = ""
) -> None:
    """
    Background worker: load a PushSubscription by PK and dispatch the push.

    Accepts only JSON-serialisable primitives so the task can be serialised
    into the DB and replayed on retry.

    If the subscription row no longer exists (e.g. deleted by a prior 410
    handler between enqueue and execution), the worker exits silently after
    logging at INFO — this is an expected race and not a failure.

    ``dispatch_push`` handles every send error internally and never
    raises; a failure is logged and returned as ``ok: False``.

    Args:
        sub_pk: Primary key of the ``PushSubscription`` to deliver to.
        payload: Push payload dict (``title``, ``body``, ``url``).
        client_version: SNOW-384 — carried through from ``enqueue_push``
            (which reads it off the triggering request) since this worker
            has no request of its own.

    """
    try:
        sub = PushSubscription.objects.get(pk=sub_pk)
    except PushSubscription.DoesNotExist:
        logger.info(
            "push subscription pk=%s no longer exists — skipping worker",
            sub_pk,
        )
        return
    dispatch_push(sub, payload, client_version)


# ---------------------------------------------------------------------------
# Public API — thin wrappers that enqueue a worker task.
# ---------------------------------------------------------------------------


def enqueue_push(
    sub: PushSubscription, payload: dict[str, Any], client_version: str = ""
) -> None:
    """
    Enqueue a Web Push delivery for ``sub`` to run off the request cycle.

    The actual pywebpush HTTP round-trip runs inside ``_worker_dispatch_push``
    via django-tasks (``ImmediateBackend`` in dev/test;
    ``django_tasks_db.DatabaseBackend`` in production).

    Args:
        sub: The ``PushSubscription`` to deliver to.
        payload: Push payload dict (``title``, ``body``, ``url``).
        client_version: SNOW-384 — the ``X-Client-Version`` header off the
            request that triggered this send, if any. Defaults to ``""``
            for callers with no request in scope.

    """
    _worker_dispatch_push.enqueue(sub.pk, payload, client_version)
