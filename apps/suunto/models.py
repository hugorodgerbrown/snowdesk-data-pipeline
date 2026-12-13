"""
apps/suunto/models.py — Database models for the suunto application (SNOW-1535).

Defines two models:

- ``SuuntoConnection``: a reader's link to their Suunto account, made when
  they connect in Settings → Connected devices and removed when they
  disconnect, or when Suunto stops accepting its tokens. One per user, and
  since SNOW-1652 one per Suunto account too: a non-blank ``username``
  is unique, so a workout webhook, which names only the Suunto username,
  finds one reader. It holds the OAuth access and refresh tokens Suunto
  issued, both encrypted at rest (``apps.suunto.crypto``), the access
  token's expiry, the Suunto username the Settings row shows, and the
  workout import's switch (``import_enabled``), the instant it counts
  from (``import_since``) and when a tour last arrived
  (``last_imported_at``).
- ``SuuntoImportedWorkout`` (SNOW-1652): the ledger of workouts already
  brought in, one row per (user, Suunto workout key), so the same workout
  never arrives twice. Its ``trip`` is the tour it became, set null when
  that trip is deleted: the row outlives the trip, so a deleted tour is
  not imported again. See
  docs/decisions/suunto-workouts-arrive-by-webhook-with-a-daily-catch-up.md.

The tokens are read and written only through the ``access_token`` and
``refresh_token`` properties, so no caller handles the ciphertext and no
caller can store a token in the clear by mistake.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel
from apps.suunto import crypto

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


class SuuntoConnectionQuerySet(models.QuerySet["SuuntoConnection"]):
    """Custom queryset for SuuntoConnection."""

    def for_user(self, user: "User | Any") -> "SuuntoConnectionQuerySet":
        """Return the connection belonging to ``user``, if any.

        Args:
            user: The user to filter by. An anonymous user matches nothing.

        Returns:
            Filtered queryset, of at most one row.

        """
        if not getattr(user, "is_authenticated", False):
            return self.none()
        return self.filter(user=user)


class SuuntoConnection(BaseModel):
    """A reader's connected Suunto account (SNOW-1535).

    ``access_token_encrypted`` and ``refresh_token_encrypted`` hold Fernet
    ciphertext; read and write them through ``access_token`` and
    ``refresh_token``. ``expires_at`` is when the access token stops
    working, always timezone-aware. ``username`` is the Suunto account's
    own name, shown on the Settings row so a reader can tell which account
    is connected, and the key a workout webhook names (SNOW-1652): a
    non-blank one belongs to one connection only.

    The workout import (SNOW-1652): ``import_enabled`` is the "Bring in my
    tours" switch, on from connect; ``import_since`` is the instant
    workouts count from, set at connect and whenever the switch is turned
    back on, so nothing older is brought in; ``last_imported_at`` is when
    a tour last arrived, the row's "Last: …".
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="suunto_connection",
        help_text="The Snowdesk user this Suunto account is connected to.",
    )
    username = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="The Suunto account's username, as Suunto reported it.",
    )
    access_token_encrypted = models.TextField(
        help_text="Suunto access token, Fernet-encrypted. Never shown.",
    )
    refresh_token_encrypted = models.TextField(
        help_text="Suunto refresh token, Fernet-encrypted. Never shown.",
    )
    expires_at = models.DateTimeField(
        help_text="When the access token expires.",
    )
    import_enabled = models.BooleanField(
        default=False,
        help_text="Bring in my tours: workouts recorded on the watch become trips.",
    )
    import_since = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Workouts that started before this are never brought in.",
    )
    last_imported_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When a workout last arrived as a trip.",
    )

    objects = SuuntoConnectionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "Suunto connection"
        constraints = [
            # SNOW-1652: a webhook names the Suunto account only, so one
            # account links to one reader. Blank is Suunto not saying.
            models.UniqueConstraint(
                fields=["username"],
                condition=~models.Q(username=""),
                name="suunto_connection_unique_username",
            ),
        ]

    @property
    def access_token(self) -> str:
        """Return the decrypted access token."""
        return crypto.decrypt(self.access_token_encrypted)

    @access_token.setter
    def access_token(self, value: str) -> None:
        """Encrypt and store an access token.

        Args:
            value: The plain access token.

        """
        self.access_token_encrypted = crypto.encrypt(value)

    @property
    def refresh_token(self) -> str:
        """Return the decrypted refresh token."""
        return crypto.decrypt(self.refresh_token_encrypted)

    @refresh_token.setter
    def refresh_token(self, value: str) -> None:
        """Encrypt and store a refresh token.

        Args:
            value: The plain refresh token.

        """
        self.refresh_token_encrypted = crypto.encrypt(value)

    @property
    def is_expired(self) -> bool:
        """Whether the access token's expiry has passed."""
        return self.expires_at <= timezone.now()

    def to_string(self) -> str:
        """Return a concise human-readable description of this connection.

        Format: ``SuuntoConnection(<user pk>, <username>)``. Never a token.
        """
        return f"SuuntoConnection({self.user_id}, {self.username or '?'})"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


class SuuntoImportedWorkoutQuerySet(models.QuerySet["SuuntoImportedWorkout"]):
    """Custom queryset for SuuntoImportedWorkout."""

    def for_user(self, user: "User | Any") -> "SuuntoImportedWorkoutQuerySet":
        """Return the workouts brought in for ``user``.

        Args:
            user: The user to filter by. An anonymous user matches nothing.

        Returns:
            Filtered queryset.

        """
        if not getattr(user, "is_authenticated", False):
            return self.none()
        return self.filter(user=user)


class SuuntoImportedWorkout(BaseModel):
    """One Suunto workout already brought in as a trip (SNOW-1652).

    The ledger that makes an import happen once. ``workout_key`` is
    Suunto's own key for the workout, unique per user. ``trip`` is the tour
    it became, re-pointed when Add to merges that tour into a plan, and set
    null when the trip is deleted, or never set when the FIT held no
    track. A row with no trip still stops the webhook and the daily
    catch-up, so neither brings a deleted workout back on its own; the
    reader may choose it again in "Import old trips" (SNOW-1670), and
    that import replaces the row inside its own transaction. A row with a
    trip stops every way in. The row is written inside the same
    transaction as its trip (``create_tour``'s ``after_create``), so a
    claim never outlives a failed import.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="suunto_imported_workouts",
        help_text="The reader whose watch recorded the workout.",
    )
    workout_key = models.CharField(
        max_length=100,
        help_text="Suunto's key for the workout.",
    )
    trip = models.ForeignKey(
        "trips.Trip",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="suunto_imports",
        help_text="The trip the workout became; empty once that trip is deleted.",
    )

    objects = SuuntoImportedWorkoutQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "Suunto imported workout"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "workout_key"],
                name="suunto_imported_workout_unique_key",
            ),
        ]

    def to_string(self) -> str:
        """Return a concise human-readable description of this row.

        Format: ``SuuntoImportedWorkout(<user pk>, <workout key>)``.
        """
        return f"SuuntoImportedWorkout({self.user_id}, {self.workout_key})"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
