"""
apps/core/models.py — Shared abstract and concrete Django models.

Holds ``BaseModel`` so concrete-model apps (``regions``, ``bulletins``,
``accounts``, …) share a single source of truth for the standard
fields without depending on each other.

Also provides:

* ``RequestLog`` — a concrete model that captures request context
  (IP, geo, locale, UA, referer, session) at explicit inflection
  points (sign-up, sign-in, subscribe, share-click). Other domain
  models attach to it via FK so historical geo/language data is
  available for all downstream analytical work.
* ``IdempotencyRecord`` — cache table backing
  ``apps.core.idempotency.IdempotencyMiddleware`` (SNOW-371). One row per
  ``Idempotency-Key`` seen on a state-changing request, storing the
  original response so a replay within the 24h retention window
  returns the same result without re-invoking the view. The row is
  written *before* the view runs (SNOW-545) — see ``reserve()``.
* ``CommandRun`` — the management command run register (SNOW-1189). One
  row per invocation of a project command, dry run or ``--commit``,
  written by ``apps.core.command_register.RegisteredCommand`` and stamped
  with the build it ran on.
* ``Lease`` — a short, self-expiring, token-checked claim on a named
  resource (SNOW-1490), held in the database so every process sees it
  whatever cache it has. ``LeaseManager.acquire()`` takes one;
  ``Lease.release()`` gives it up.
* ``TunableValue`` — a saved override of one tunable's code default
  (SNOW-1713), set on the admin's "Defaults" page; ``apps.core.tunables``
  declares the tunables and reads these rows.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

from django.db import IntegrityError, models, transaction
from django.http import HttpResponse
from django.utils import timezone

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

# How many times ``IdempotencyRecordManager.reserve()`` retries when the
# row it collided with is deleted before it can be read back. Each retry
# needs a competing request to release its reservation in the same
# microsecond window, so anything above a couple of attempts is a
# runaway guard rather than a realistic path.
_RESERVE_ATTEMPTS: int = 3


class BaseModel(models.Model):
    """
    Abstract base model providing standard fields for all concrete models.

    Provides a BigAutoField primary key, a mutable uuid4 field, and
    created_at / updated_at timestamps.
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model metadata."""

        abstract = True
        ordering = ["-created_at"]

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return f"{self.__class__.__name__}({self.pk})"


# ---------------------------------------------------------------------------
# RequestLog
# ---------------------------------------------------------------------------


class RequestLogQuerySet(models.QuerySet["RequestLog"]):
    """Custom queryset for RequestLog."""


class RequestLogManager(models.Manager["RequestLog"]):
    """Manager for RequestLog with a from_request factory method."""

    def get_queryset(self) -> RequestLogQuerySet:
        """Return the custom queryset."""
        return RequestLogQuerySet(self.model, using=self._db)

    def from_request(self, request: "HttpRequest") -> "RequestLog":
        """Capture request context and persist a new RequestLog row.

        Extracts IP (leftmost XFF or REMOTE_ADDR), resolves geo fields via
        ``apps.bulletins.services.geoip.geo_lookup``, parses the primary language
        tag from ``Accept-Language``, and saves the row in one call.

        The account FK is set when ``request.user`` is authenticated.
        Anonymous requests (before sign-up / sign-in) leave it null.

        Args:
            request: The current Django HTTP request.

        Returns:
            The newly saved RequestLog instance.

        """
        # Import here to avoid circular dependencies at module load time.
        from apps.bulletins.services.geoip import geo_lookup  # noqa: PLC0415
        from apps.core.http import client_ip  # noqa: PLC0415
        from apps.core.locale import primary_language  # noqa: PLC0415

        ip = client_ip(request)
        geo = geo_lookup(ip) if ip else None

        accept_language: str = request.META.get("HTTP_ACCEPT_LANGUAGE", "")
        language = primary_language(accept_language)

        # Resolve the Account profile for the authenticated user.  A plain
        # staff User (created via createsuperuser) has no Account profile;
        # guard the reverse accessor so anonymous requests and staff-only
        # sessions both yield account=None.
        account = None
        if request.user.is_authenticated:
            from apps.accounts.models import Account  # noqa: PLC0415

            try:
                account = request.user.account
            except Account.DoesNotExist:
                account = None

        sec_purpose_raw = request.headers.get("Sec-Purpose", "")
        sec_purpose = sec_purpose_raw[:64]

        return self.create(
            account=account,
            session_key=(request.session.session_key or ""),
            method=request.method or "",
            path=request.path,
            referer=request.headers.get("Referer", ""),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            ip_address=ip or None,
            country_code=(geo.country if geo else ""),
            subdivision_code=(geo.subdivision if geo else ""),
            city=(geo.city if geo else ""),
            latitude=(geo.latitude if geo else None),
            longitude=(geo.longitude if geo else None),
            accuracy_radius_km=(geo.accuracy_radius_km if geo else None),
            accept_language=accept_language,
            language=language,
            sec_purpose=sec_purpose,
        )


class RequestLog(BaseModel):
    """A snapshot of request context captured at an explicit inflection point.

    Written once at sign-up, sign-in, subscribe, add-region, and share-click.
    Other domain models attach via FK (``acquisition_request``,
    ``subscribed_via``, ``request``) so geo/language data is available for
    downstream analytics without duplicating fields on every model.

    A row is personal data: it carries ``ip_address``, ``city``, ``latitude``,
    ``longitude``, ``user_agent`` and ``session_key``. Two mechanisms bound
    how long it lives, and both are deliberate (SNOW-774, SNOW-775):

    * ``account`` is ``on_delete=CASCADE``, so deleting an account takes the
      rows written while it was signed in. It does **not** reach the sign-up
      row, which was written before the account existed and so has
      ``account=None``; ``apps.accounts.views.delete_account`` deletes those
      explicitly via the ``acquisition_request`` / ``subscribed_via`` FKs
      that point at them. Changing either half without the other reopens the
      erasure gap SNOW-774 closed.
    * ``purge_request_logs`` deletes every row past the retention window,
      whether or not it was ever linked to an account. That is what bounds
      the anonymous rows nothing else refers to.

    A previous ``anonymise()`` helper nulled the identifying columns in
    place. It was covered by six tests and called by nothing outside them,
    so the behaviour it guaranteed was never reached in production — the
    erasure path it was written for went straight past it. SNOW-774 removed
    it rather than leave a tested method that reads as though deletion is
    handled somewhere.
    """

    account = models.ForeignKey(
        "accounts.Account",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="request_logs",
        help_text=(
            "Authenticated account at request time, if any. "
            "Null for anonymous requests (e.g. sign-up before the row exists)."
        ),
    )
    session_key = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Django session key at request time.",
    )
    method = models.CharField(
        max_length=16,
        blank=True,
        default="",
        help_text="HTTP method (e.g. GET, POST).",
    )
    path = models.CharField(
        max_length=2048,
        blank=True,
        default="",
        help_text="Request path (without query string).",
    )
    referer = models.TextField(
        blank=True,
        default="",
        help_text="HTTP Referer header.",
    )
    user_agent = models.TextField(
        blank=True,
        default="",
        help_text="HTTP User-Agent header.",
    )

    # IP address
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="Client IP (leftmost XFF or REMOTE_ADDR). Null when indeterminate.",
    )

    # Geo fields from MaxMind GeoLite2-City
    country_code = models.CharField(
        max_length=2,
        blank=True,
        default="",
        db_index=True,
        help_text=(
            "ISO 3166-1 alpha-2 country code (e.g. 'CH'). Empty on lookup failure."
        ),
    )
    subdivision_code = models.CharField(
        max_length=10,
        blank=True,
        default="",
        help_text=(
            "ISO 3166-2 subdivision code without the country prefix (e.g. 'VS'). "
            "Empty when not in the database."
        ),
    )
    city = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="City name in English. Empty when not in the database.",
    )
    latitude = models.FloatField(
        null=True,
        blank=True,
        help_text="WGS-84 latitude. Null when not in the database.",
    )
    longitude = models.FloatField(
        null=True,
        blank=True,
        help_text="WGS-84 longitude. Null when not in the database.",
    )
    accuracy_radius_km = models.IntegerField(
        null=True,
        blank=True,
        help_text=(
            "MaxMind accuracy radius in kilometres. Null when not in the database."
        ),
    )

    # Misc request headers
    sec_purpose = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Sec-Purpose header — non-empty for prefetch/prerender requests.",
    )

    # Locale fields
    accept_language = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Raw HTTP Accept-Language header value.",
    )
    language = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text=(
            "Primary language subtag parsed from Accept-Language "
            "(e.g. 'en', 'de', 'fr'). Empty when header is absent or unparseable."
        ),
    )

    objects = RequestLogManager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]

    def to_string(self) -> str:
        """Return a concise human-readable description of this log entry.

        Format: ``"{method} {path} from {ip} ({country_code})"``
        """
        return f"{self.method} {self.path} from {self.ip_address} ({self.country_code})"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# IdempotencyRecord (SNOW-371 — spec §5.5 / §12.3)
# ---------------------------------------------------------------------------


class IdempotencyRecordQuerySet(models.QuerySet["IdempotencyRecord"]):
    """Custom queryset for IdempotencyRecord."""

    def live(self) -> "IdempotencyRecordQuerySet":
        """Return only records whose retention window has not expired."""
        return self.filter(expires_at__gt=timezone.now())

    def completed(self) -> "IdempotencyRecordQuerySet":
        """Return only records holding a captured response."""
        return self.filter(status=IdempotencyRecord.STATUS.COMPLETED)

    def reserved(self) -> "IdempotencyRecordQuerySet":
        """Return only in-flight reservations with no response yet."""
        return self.filter(status=IdempotencyRecord.STATUS.RESERVED)


class IdempotencyRecordManager(models.Manager["IdempotencyRecord"]):
    """Manager for IdempotencyRecord with the ``reserve()`` primitive."""

    def get_queryset(self) -> IdempotencyRecordQuerySet:
        """Return the custom queryset."""
        return IdempotencyRecordQuerySet(self.model, using=self._db)

    def live(self) -> IdempotencyRecordQuerySet:
        """Shortcut for ``get_queryset().live()``."""
        return self.get_queryset().live()

    def get_live(self, key: str) -> "IdempotencyRecord | None":
        """Return the unexpired record for ``key`` or None if missing.

        A single indexed lookup — ``key`` is unique so ``get()`` is safe.
        The row may be either ``RESERVED`` (a concurrent request is
        running the view right now) or ``COMPLETED`` (a response is
        cached and replayable); callers must check ``status``.
        """
        try:
            return self.live().get(key=key)
        except self.model.DoesNotExist:
            return None

    def reserve(
        self,
        *,
        key: str,
        method: str,
        path: str,
        principal: str,
        body_hash: str,
        ttl: timedelta,
    ) -> tuple["IdempotencyRecord | None", bool]:
        """Claim ``key`` for execution, or report who already holds it.

        The at-most-once guarantee depends on this claim happening
        *before* the view runs (SNOW-545). Three cases are handled as one
        atomic operation so there is no read-then-write gap:

        * **Fresh key** — an ``INSERT`` succeeds and the caller owns the
          reservation.
        * **Expired key** — a conditional ``UPDATE ... WHERE expires_at
          <= now`` takes the row over, resetting the fingerprint,
          clearing the stale response, and renewing ``expires_at``. Only
          one of several concurrent claimants can win: the losers
          re-evaluate the predicate against the already-renewed row and
          match zero rows.
        * **Live key** — somebody else owns it. The existing row is
          returned unchanged.

        Args:
            key: The Idempotency-Key header value from the request.
            method: HTTP method (POST/PATCH/PUT/DELETE).
            path: Request path — used both diagnostically and as part of
                the replay fingerprint (see ``matches_fingerprint``).
            principal: server-derived identity of the requester, or
                ``""`` for anonymous.
            body_hash: sha256 hex digest of the raw request body.
            ttl: Retention window applied to the reservation.

        Returns:
            ``(record, claimed)``. When ``claimed`` is True the caller
            owns the reservation and must finish it with ``complete()``
            or drop it with ``release()``. When False, ``record`` is the
            row held by whoever got there first — or ``None`` in the
            pathological case where a competing request kept releasing
            the row out from under every attempt, which the caller must
            treat as a failed claim rather than permission to run.

        """
        defaults = {
            "method": method,
            "path": path[:2048],
            "principal": principal,
            "body_hash": body_hash,
        }

        for _ in range(_RESERVE_ATTEMPTS):
            now = timezone.now()

            # A savepoint isolates the INSERT so a unique-key collision
            # with a concurrent duplicate request doesn't poison the outer
            # request-level transaction.
            try:
                with transaction.atomic(using=self._db):
                    return (
                        self.create(
                            key=key,
                            status=self.model.STATUS.RESERVED,
                            response_status=None,
                            response_body=b"",
                            response_content_type="",
                            expires_at=now + ttl,
                            **defaults,
                        ),
                        True,
                    )
            except IntegrityError:
                pass

            claimed = self.filter(key=key, expires_at__lte=now).update(
                status=self.model.STATUS.RESERVED,
                response_status=None,
                response_body=b"",
                response_content_type="",
                expires_at=now + ttl,
                updated_at=now,
                **defaults,
            )

            try:
                return self.get(key=key), bool(claimed)
            except self.model.DoesNotExist:
                # The holder released its reservation (5xx, streaming, or
                # an exception) between our INSERT collision and this
                # read. The key is free again — retry the INSERT.
                continue

        logger.warning(
            "pwa.idempotency.reserve_exhausted attempts=%d", _RESERVE_ATTEMPTS
        )
        return None, False


class IdempotencyRecord(BaseModel):
    """One cached response per ``Idempotency-Key`` value.

    Written by ``apps.core.idempotency.IdempotencyMiddleware`` in two steps
    (SNOW-545): a ``RESERVED`` row is claimed *before* the view runs, and
    is promoted to ``COMPLETED`` once a cacheable response comes back. A
    replay of the same key within the retention window is served verbatim
    from a ``COMPLETED`` row without re-invoking the view — so the PWA
    mutation queue can retry after a connectivity blip without
    duplicating side effects.

    Reserving first is what makes the at-most-once guarantee hold under
    concurrency: a second request arriving while the first is still in
    the view cannot claim the key, so it never reaches the mutation.

    Rows are queryable via ``objects.live()``; expired rows are
    intentionally left in place for now — a purge job is a follow-up.
    """

    class STATUS(models.TextChoices):
        """Lifecycle of a reservation."""

        RESERVED = "RESERVED", "Reserved"
        COMPLETED = "COMPLETED", "Completed"

    key = models.CharField(
        max_length=128,
        unique=True,
        db_index=True,
        help_text=(
            "The client-supplied Idempotency-Key header value. Opaque to "
            "the server; typically a uuid4. Unique — a replay hits the "
            "same row."
        ),
    )
    method = models.CharField(
        max_length=16,
        blank=True,
        default="",
        help_text="HTTP method of the original request (POST/PATCH/PUT/DELETE).",
    )
    path = models.CharField(
        max_length=2048,
        blank=True,
        default="",
        help_text="Request path of the original request, for diagnostic use.",
    )
    principal = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "str(request.user.pk) of the original requester, or '' for an "
            "anonymous request. Server-derived — never taken from client "
            "input — so it cannot be spoofed. Part of the replay fingerprint."
        ),
    )
    body_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "sha256 hex digest of the original request's raw body. Part of "
            "the replay fingerprint."
        ),
    )
    status = models.CharField(
        max_length=16,
        choices=STATUS.choices,
        default=STATUS.RESERVED,
        db_index=True,
        help_text=(
            "RESERVED while the view is executing, COMPLETED once a "
            "cacheable response has been captured. Only COMPLETED rows "
            "are replayable."
        ),
    )
    response_status = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "HTTP status code of the cached response, or NULL while the "
            "row is still a RESERVED placeholder."
        ),
    )
    response_body = models.BinaryField(
        default=b"",
        help_text="Raw response body bytes, replayed verbatim on cache hit.",
    )
    response_content_type = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Content-Type header of the cached response.",
    )
    expires_at = models.DateTimeField(
        db_index=True,
        help_text=(
            "When the cached response stops being served. After this "
            "timestamp a replay with the same key re-executes the view."
        ),
    )

    objects = IdempotencyRecordManager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["expires_at"]),
        ]

    def to_string(self) -> str:
        """Return a concise human-readable description of this record."""
        redacted = self.key[:8] + "…" if len(self.key) > 8 else self.key
        return f"{self.method} {self.path} key={redacted} status={self.response_status}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def is_live(self) -> bool:
        """Return True when the record has not yet expired."""
        return self.expires_at > timezone.now()

    def is_completed(self) -> bool:
        """Return True when a response has been captured and is replayable."""
        return self.status == self.STATUS.COMPLETED

    def complete(self, *, response: HttpResponse, ttl: timedelta) -> None:
        """Promote this reservation to a replayable cached response.

        Called by the middleware once the view it reserved for has
        returned something cacheable. The retention window is measured
        from completion — the same semantics the pre-SNOW-545 single-step
        write had, where the row was only created after the view ran.

        Args:
            response: The completed response to cache. Non-streaming
                only; the middleware filters streaming responses out
                upstream.
            ttl: Retention window applied from now.

        """
        content_type: str = str(response.get("Content-Type", ""))
        self.status = self.STATUS.COMPLETED
        self.response_status = response.status_code
        self.response_body = bytes(response.content)
        self.response_content_type = content_type[:255]
        self.expires_at = timezone.now() + ttl
        self.save(
            update_fields=[
                "status",
                "response_status",
                "response_body",
                "response_content_type",
                "expires_at",
                "updated_at",
            ]
        )

    def release(self) -> None:
        """Drop this reservation so the key is immediately reclaimable.

        Used when the reserved view produced nothing worth caching — a
        5xx, a streaming response, or an unhandled exception. Deleting
        rather than expiring keeps the "uncacheable responses leave no
        trace" property the 5xx exemption has always had. Guarded on
        ``status`` so a row that somehow reached COMPLETED is never
        removed by a late release.
        """
        type(self).objects.filter(pk=self.pk, status=self.STATUS.RESERVED).delete()

    def matches_fingerprint(
        self,
        *,
        method: str,
        path: str,
        principal: str,
        body_hash: str,
    ) -> bool:
        """Return True when the passed fingerprint matches this record.

        Compares ``method``, ``path``, ``principal``, and ``body_hash``
        against the values stored on this row. The middleware calls this
        on a cache hit to distinguish a
        legitimate replay (same request, retried) from a reused key
        (different method, path, requester, or payload) — the latter
        must be rejected rather than served the wrong cached response.
        """
        return (
            self.method == method
            and self.path == path
            and self.principal == principal
            and self.body_hash == body_hash
        )

    def build_response(self) -> HttpResponse:
        """Return a fresh HttpResponse reconstructed from the cached row.

        The response carries the original status, Content-Type, and body.
        Other headers (Set-Cookie, cache headers, HX-Redirect…) are NOT
        replayed — those are typically session-scoped or one-shot and
        replaying them can produce surprises. A cached POST that logged
        the user in the first time will not re-log them in on a replay.
        The client's mutation queue reconciles state via a subsequent
        GET, so this is the safer default.

        Raises:
            ValueError: If called on a row with no captured response — a
                RESERVED row has nothing to replay, and the middleware
                must answer 409 rather than invent a status code.

        """
        if self.response_status is None:
            raise ValueError(
                f"Cannot build a response from a {self.status} record — "
                "no response has been captured for this key yet."
            )
        body: bytes = bytes(self.response_body)
        response = HttpResponse(
            content=body,
            status=int(self.response_status),
            content_type=self.response_content_type or None,
        )
        return response


# ---------------------------------------------------------------------------
# CommandRun
# ---------------------------------------------------------------------------


class CommandRunQuerySet(models.QuerySet["CommandRun"]):
    """Custom queryset for CommandRun."""

    def for_command(self, name: str) -> CommandRunQuerySet:
        """Return the runs of one command, by its name."""
        return self.filter(command=name)

    def committed(self) -> CommandRunQuerySet:
        """Return only the runs made with ``--commit``."""
        return self.filter(mode=CommandRun.MODE.COMMIT)

    def dry_runs(self) -> CommandRunQuerySet:
        """Return only the runs of a ``--commit`` command made without it."""
        return self.filter(mode=CommandRun.MODE.DRY_RUN)

    def running(self) -> CommandRunQuerySet:
        """Return the runs that have started and not yet been closed."""
        return self.filter(status=CommandRun.STATUS.RUNNING)

    def stale(self, *, older_than: timedelta) -> CommandRunQuerySet:
        """Return ``RUNNING`` rows started longer ago than ``older_than``.

        A process killed by a deploy restart, a ``SIGKILL`` or the OOM killer
        never reaches the code that closes its row, so the row stays
        ``RUNNING`` for ever unless something sweeps it.
        """
        return self.running().filter(started_at__lt=timezone.now() - older_than)


class CommandRun(BaseModel):
    """One invocation of a project management command (SNOW-1189).

    Opened as ``RUNNING`` before the command's ``handle()`` runs and closed
    after it returns or raises, by ``RegisteredCommand.execute``. A dry run
    is recorded as well as a ``--commit`` run: comparing the counts of the
    two is half of what the register is for.

    The row identifies the build by ``git_sha`` and ``release`` (the
    ``VERSION`` ordinal). The CalVer tag is not stored because it does not
    exist yet when a deploy's commands run — ``release.yml`` creates it
    after the deploy starts — and a SHA maps to its tag through GitHub.
    """

    class MODE(models.TextChoices):
        """Whether the run could write."""

        COMMIT = "COMMIT", "Commit"
        DRY_RUN = "DRY_RUN", "Dry run"
        READ_ONLY = "READ_ONLY", "Read only"

    class STATUS(models.TextChoices):
        """Lifecycle and outcome of a run."""

        RUNNING = "RUNNING", "Running"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        PARTIAL = "PARTIAL", "Partial"
        FAILED = "FAILED", "Failed"
        INTERRUPTED = "INTERRUPTED", "Interrupted"

    class INVOKED_VIA(models.TextChoices):
        """What started the run."""

        SHELL = "SHELL", "Shell"
        SCHEDULER = "SCHEDULER", "Scheduler"
        BUILD = "BUILD", "Build"
        CALL_COMMAND = "CALL_COMMAND", "call_command"
        MCP = "MCP", "Ops MCP server"

    command = models.CharField(
        max_length=100,
        db_index=True,
        help_text="The command's name, e.g. relink_bulletin_regions.",
    )
    app_label = models.CharField(
        max_length=100,
        help_text="The label of the app the command belongs to.",
    )
    arguments = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "The parsed options and positional arguments, minus Django's own "
            "plumbing options, with secret-looking values redacted."
        ),
    )
    argv = models.TextField(
        blank=True,
        default="",
        help_text="The command line as typed, when run from manage.py.",
    )
    mode = models.CharField(
        max_length=16,
        choices=MODE.choices,
        db_index=True,
        help_text=(
            "COMMIT or DRY_RUN for a command with a --commit flag, READ_ONLY "
            "for one without."
        ),
    )
    status = models.CharField(
        max_length=16,
        choices=STATUS.choices,
        default=STATUS.RUNNING,
        db_index=True,
    )
    exit_code = models.SmallIntegerField(
        null=True,
        blank=True,
        help_text="The process exit code the run produced; NULL while running.",
    )
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Named record counts the command tallied, e.g. {'relinked': 412}. "
            "In a dry run they are what WOULD have changed."
        ),
    )
    output_tail = models.TextField(
        blank=True,
        default="",
        help_text="The last part of the run's stdout and stderr.",
    )
    error = models.TextField(
        blank=True,
        default="",
        help_text="The exception and traceback of a failed run.",
    )
    invoked_via = models.CharField(
        max_length=16,
        choices=INVOKED_VIA.choices,
        db_index=True,
    )
    operator = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="SNOWDESK_OPERATOR when set, else the OS user.",
    )
    host = models.CharField(max_length=255, blank=True, default="")
    service = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="RENDER_SERVICE_NAME, e.g. snowdesk-website.",
    )
    instance = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="RENDER_INSTANCE_ID.",
    )
    environment = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_index=True,
        help_text="The settings overlay, e.g. production or staging.",
    )
    git_sha = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text="settings.RELEASE_VERSION — RENDER_GIT_COMMIT, or 'dev'.",
    )
    release = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_index=True,
        help_text="settings.APP_RELEASE — the VERSION file's ordinal.",
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
        help_text="The run that started this one through call_command, if any.",
    )
    reason = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Why the run was started, as the operator gave it — set for a run "
            "started from the ops MCP server's run_command."
        ),
    )
    task_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text=(
            "The background task that ran the command, for a run started from "
            "the ops MCP server's run_command."
        ),
    )

    objects = CommandRunQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]

    def to_string(self) -> str:
        """Return the command, its mode, status and start time."""
        started = self.started_at.strftime("%Y-%m-%d %H:%M") if self.started_at else ""
        return f"{self.command} [{self.mode}] {self.status} {started}".strip()

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    @property
    def duration(self) -> timedelta | None:
        """Return how long the run took, or None while it is still open."""
        if self.finished_at is None:
            return None
        return self.finished_at - self.started_at


# ---------------------------------------------------------------------------
# Lease (SNOW-1490)
# ---------------------------------------------------------------------------


class LeaseQuerySet(models.QuerySet["Lease"]):
    """Custom queryset for Lease."""

    def live(self) -> LeaseQuerySet:
        """Return the leases that have not yet expired."""
        return self.filter(expires_at__gt=timezone.now())

    def expired(self) -> LeaseQuerySet:
        """Return the leases whose time is up, free for the next claimant."""
        return self.filter(expires_at__lte=timezone.now())


class LeaseManager(models.Manager["Lease"]):
    """Manager for Lease with the ``acquire()`` primitive."""

    def get_queryset(self) -> LeaseQuerySet:
        """Return the custom queryset."""
        return LeaseQuerySet(self.model, using=self._db)

    def live(self) -> LeaseQuerySet:
        """Shortcut for ``get_queryset().live()``."""
        return self.get_queryset().live()

    def expired(self) -> LeaseQuerySet:
        """Shortcut for ``get_queryset().expired()``."""
        return self.get_queryset().expired()

    def acquire(self, key: str, ttl: timedelta) -> Lease | None:
        """Take the lease on ``key`` for ``ttl``, or return None if it is held.

        Follows ``IdempotencyRecordManager.reserve()``: each case is one
        atomic statement, so there is no read-then-write gap.

        * **Free key** — an ``INSERT`` succeeds and the caller holds it.
        * **Expired lease** — a conditional ``UPDATE ... WHERE expires_at
          <= now`` takes the row over with a new token. Of several
          claimants that all saw it expired, only the first matches; the
          rest re-evaluate the predicate against the renewed row and match
          nothing.
        * **Live lease** — somebody else holds it, and None is returned.

        Args:
            key: What the lease guards, e.g. ``"remote-command:backfill"``.
            ttl: How long it is held before another claimant may take it
                over, so a holder that crashed frees it on its own.

        Returns:
            The lease, carrying the token that ``release()`` checks, or
            None when another holder has it.

        """
        now = timezone.now()
        token = uuid.uuid4()
        # A savepoint isolates the INSERT so a unique-key collision does
        # not poison the caller's transaction.
        try:
            with transaction.atomic(using=self._db):
                return self.create(key=key, token=token, expires_at=now + ttl)
        except IntegrityError:
            pass

        taken = self.filter(key=key, expires_at__lte=now).update(
            token=token, expires_at=now + ttl, updated_at=now
        )
        if taken != 1:
            return None
        lease = self.filter(key=key).first()
        if lease is None:
            # Released between the takeover and this read: nothing to hold.
            return None
        # The token this call wrote, not whatever the row holds by now: if
        # another claimant has taken it over since, release() must miss.
        lease.token = token
        return lease


class Lease(BaseModel):
    """A short, self-expiring claim on a named resource (SNOW-1490).

    One row per key, held by whoever inserted it or took it over after it
    expired. Each claim writes a fresh ``token``, and ``release()`` deletes
    the row only while it still carries that token, so a holder that
    overran its ``expires_at`` cannot free a lease somebody else now holds.

    Unlike a ``cache.add`` lock it needs no shared cache: production's web
    and worker processes see the same database whatever cache each has.
    Used by ``apps.core.remote_commands.enqueue_command`` (one run_command
    at a time per command) and ``apps.core.command_tasks.wait_for_slot``
    (the per-service slot lock).
    """

    key = models.CharField(
        max_length=200,
        unique=True,
        help_text="What the lease guards, e.g. remote-command:backfill.",
    )
    token = models.UUIDField(
        default=uuid.uuid4,
        help_text=(
            "Written afresh by every claim; release() deletes the row only "
            "while it still carries the holder's token."
        ),
    )
    expires_at = models.DateTimeField(
        db_index=True,
        help_text="When another claimant may take the lease over.",
    )

    objects = LeaseManager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]

    def to_string(self) -> str:
        """Return the key and when the lease expires."""
        return f"{self.key} until {self.expires_at:%Y-%m-%d %H:%M:%S}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def release(self) -> bool:
        """Give the lease up, unless another claimant has taken it over.

        Returns:
            Whether a row was deleted.

        """
        deleted, _ = Lease.objects.filter(pk=self.pk, token=self.token).delete()
        return bool(deleted)


# ---------------------------------------------------------------------------
# TunableValue
# ---------------------------------------------------------------------------


class TunableValueQuerySet(models.QuerySet["TunableValue"]):
    """Custom queryset for TunableValue."""

    def under(self, prefix: str) -> TunableValueQuerySet:
        """Return the overrides whose key starts with ``prefix``."""
        return self.filter(key__startswith=prefix)


class TunableValue(BaseModel):
    """A saved override of one tunable's code default (SNOW-1713).

    ``apps.core.tunables`` declares each tunable (its key, default and
    limits) in code; this row holds the value staff set on the admin's
    "Defaults" page instead. No row means the code default. Rows are
    written only through ``apps.core.tunables.store``, which checks the
    value against its tunable and drops the cached overrides.
    """

    key = models.CharField(
        max_length=200,
        unique=True,
        help_text="The tunable's dotted key, e.g. weather.map.fade.",
    )
    value = models.JSONField(
        help_text=(
            "The override: true/false or a whole number, within the tunable's limits."
        ),
    )

    objects = TunableValueQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        # A lookup table read by key, not a feed: key order, not newest first.
        ordering = ["key"]
        verbose_name = "default"
        verbose_name_plural = "Defaults"

    def to_string(self) -> str:
        """Return the key and the saved value."""
        return f"{self.key} = {self.value!r}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
