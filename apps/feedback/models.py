"""
apps/feedback/models.py — Database models for the feedback application.

Defines ``FeedbackMessage``: one message a reader sent from ``/feedback/``
(SNOW-1503). Anyone can send one, signed in or not, so ``user`` is nullable
and ``email`` is optional: a signed-out reader who leaves it blank has sent
a message nobody can reply to, which is their choice.

``page`` and ``release`` are the context the reader did not have to type.
"The 3D view is wrong" means little without knowing which page it was said
about and which build that page came from, so the form carries both.

``status`` is Hugo's triage, New → Read → Done, set from the admin's
changelist. It is a working state, not an audit trail: nothing records who
moved it or when beyond ``updated_at``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel

logger = logging.getLogger(__name__)

# The longest message the form accepts. Generous for a paragraph or three,
# short enough that a pasted log file is refused rather than stored.
MESSAGE_MAX_LENGTH: int = 5000

# How much of the message ``to_string`` and the admin changelist show.
_EXCERPT_LENGTH: int = 60


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


class FeedbackMessageQuerySet(models.QuerySet["FeedbackMessage"]):
    """Custom queryset for FeedbackMessage."""

    def unread(self) -> "FeedbackMessageQuerySet":
        """Return the messages nobody has read yet.

        Returns:
            Filtered queryset.

        """
        return self.filter(status=FeedbackMessage.STATUS.NEW)


# ---------------------------------------------------------------------------
# FeedbackMessage
# ---------------------------------------------------------------------------


class FeedbackMessage(BaseModel):
    """One message a reader sent from the feedback page.

    ``email`` is stored lowercased (invariant 2), whether the reader typed
    it or it came from their account. ``page`` is a same-site path, never
    a full URL: the view drops anything else before it gets here.
    """

    class STATUS(models.TextChoices):
        """Where a message is in Hugo's triage."""

        NEW = "NEW", "New"
        READ = "READ", "Read"
        DONE = "DONE", "Done"

    message = models.TextField(
        max_length=MESSAGE_MAX_LENGTH,
        help_text="What the reader wrote.",
    )
    email = models.EmailField(
        blank=True,
        help_text=(
            "Where a reply goes, lowercased. The account's address for a "
            "signed-in reader; blank when a signed-out reader gave none."
        ),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="feedback_messages",
        help_text="The signed-in reader who sent it, if any.",
    )
    page = models.CharField(
        max_length=500,
        blank=True,
        help_text="The same-site path the reader came from, e.g. /map/?d=2026-12-01.",
    )
    release = models.CharField(
        max_length=20,
        blank=True,
        help_text="The release label the reader was on, e.g. v74.",
    )
    user_agent = models.CharField(
        max_length=300,
        blank=True,
        help_text="The browser's User-Agent, truncated.",
    )
    status = models.CharField(
        max_length=8,
        choices=STATUS.choices,
        default=STATUS.NEW,
        help_text="New, Read or Done: Hugo's triage.",
    )

    objects = FeedbackMessageQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "feedback message"
        verbose_name_plural = "feedback messages"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Lowercase the email before every save (invariant 2).

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.

        """
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    @property
    def excerpt(self) -> str:
        """Return the start of the message, on one line.

        Returns:
            At most ``_EXCERPT_LENGTH`` characters, with an ellipsis when cut.

        """
        flat = " ".join(self.message.split())
        if len(flat) <= _EXCERPT_LENGTH:
            return flat
        return flat[: _EXCERPT_LENGTH - 1].rstrip() + "…"

    def to_string(self) -> str:
        """Return who sent the message and how it starts.

        Returns:
            ``"dev@snowdesk.dev: The 3D view…"``, or ``"Anonymous: …"``.

        """
        return f"{self.email or 'Anonymous'}: {self.excerpt}"
