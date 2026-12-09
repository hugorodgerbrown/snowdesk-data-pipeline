"""
apps/suunto/models.py — Database models for the suunto application (SNOW-1535).

Defines one model:

- ``SuuntoConnection``: a reader's link to their Suunto account, made when
  they connect in Settings → Connected devices and removed when they
  disconnect, or when Suunto stops accepting its tokens. One per user. It
  holds the OAuth access and refresh tokens Suunto issued, both encrypted
  at rest (``apps.suunto.crypto``), the access token's expiry, and the
  Suunto username the Settings row shows.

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
    is connected.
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

    objects = SuuntoConnectionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "Suunto connection"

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
