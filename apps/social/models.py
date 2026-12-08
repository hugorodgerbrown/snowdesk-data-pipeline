"""
apps/social/models.py — The social briefing's daily post (SNOW-1631).

Defines ``SocialPost``: one row per day, carrying that day's resort, caption
and slide images through the pipeline, and every id Meta has given back so a
retry resumes where the last attempt stopped.

``status`` is where the row is in the pipeline:

- ``PENDING`` — prepared, the images are not made yet;
- ``READY`` — the slide images (five, SNOW-1637) are uploaded;
- ``PUBLISHING`` — claimed by one publisher;
- ``PUBLISHED`` — live on Instagram and on the Facebook Page;
- ``PARTIAL`` — live on Instagram, Facebook failed ("Posted to Instagram
  only" on the staff page);
- ``FAILED`` — the deadline passed before the images were ready, or
  Instagram refused the post (a failed render leaves the row ``PENDING``
  with its error, for the next render run);
- ``SKIPPED`` — no resort in the rotation had a bulletin.

Holding is a separate flag, ``held``, so a held row keeps its place in the
pipeline and Release restores it exactly. The transitions themselves live in
``apps/social/services/briefing_post.py``; this module only stores them.
"""

from __future__ import annotations

import logging

from django.db import models

from apps.core.models import BaseModel

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


class SocialPostQuerySet(models.QuerySet["SocialPost"]):
    """Custom queryset for SocialPost."""

    def with_resort(self) -> "SocialPostQuerySet":
        """Return the rows with each resort's region and location loaded.

        What drawing a row's slides live needs (``build_briefing``).

        Returns:
            The queryset.

        """
        return self.select_related("resort__region", "resort__location")

    def recent(self, days: int) -> "SocialPostQuerySet":
        """Return the last ``days`` rows, newest day first.

        Args:
            days: How many rows to keep.

        Returns:
            The sliced queryset, with each row's resort, region and
            location loaded.

        """
        return self.with_resort().order_by("-day")[:days]


# ---------------------------------------------------------------------------
# SocialPost
# ---------------------------------------------------------------------------


class SocialPost(BaseModel):
    """The social briefing's post for one day.

    One row per ``day``. Each Meta step's id is saved as soon as Meta answers
    with it, so a retry skips every step that already happened and Instagram
    is never posted twice.
    """

    class STATUS(models.TextChoices):
        """Where the day's post is in the pipeline."""

        PENDING = "PENDING", "Pending"
        READY = "READY", "Ready"
        PUBLISHING = "PUBLISHING", "Publishing"
        PUBLISHED = "PUBLISHED", "Published"
        PARTIAL = "PARTIAL", "Posted to Instagram only"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped"

    class ERROR_STAGE(models.TextChoices):
        """Which step failed."""

        RENDER = "RENDER", "Render"
        INSTAGRAM = "INSTAGRAM", "Instagram"
        FACEBOOK = "FACEBOOK", "Facebook"
        DEADLINE = "DEADLINE", "Deadline"

    day = models.DateField(unique=True, help_text="The day the post is for.")
    resort = models.ForeignKey(
        "regions.Resort",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="social_posts",
        help_text="The day's resort; empty when the day was skipped.",
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS.choices,
        default=STATUS.PENDING,
        help_text="Where the post is in the pipeline.",
    )
    held = models.BooleanField(
        default=False,
        help_text="Held by staff: the scheduled publish leaves it alone.",
    )
    held_at = models.DateTimeField(
        null=True, blank=True, help_text="When it was last held."
    )
    caption = models.TextField(blank=True, help_text="The post's caption.")
    image_urls = models.JSONField(
        default=list,
        blank=True,
        help_text="The four slide images' public URLs, in order.",
    )
    ig_container_ids = models.JSONField(
        default=list,
        blank=True,
        help_text="Instagram's child container id per image, in order.",
    )
    ig_carousel_id = models.CharField(
        max_length=64, blank=True, help_text="Instagram's carousel container id."
    )
    ig_media_id = models.CharField(
        max_length=64, blank=True, help_text="The live Instagram post's media id."
    )
    ig_permalink = models.URLField(
        max_length=500, blank=True, help_text="The live Instagram post."
    )
    fb_photo_ids = models.JSONField(
        default=list,
        blank=True,
        help_text="The Page's unpublished photo id per image, in order.",
    )
    fb_post_id = models.CharField(
        max_length=64, blank=True, help_text="The live Facebook post's id."
    )
    fb_permalink = models.URLField(
        max_length=500, blank=True, help_text="The live Facebook post."
    )
    error = models.TextField(blank=True, help_text="What failed, as reported.")
    error_stage = models.CharField(
        max_length=10,
        choices=ERROR_STAGE.choices,
        blank=True,
        help_text="Which step failed.",
    )
    published_at = models.DateTimeField(
        null=True, blank=True, help_text="When it went live on both platforms."
    )
    admins_notified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When admins were emailed about a failure; once per row.",
    )

    objects = SocialPostQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "social post"
        verbose_name_plural = "social posts"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the day, the resort and the status.

        Returns:
            ``"2026-12-07 verbier READY"``, or ``"… — SKIPPED"`` with no resort.

        """
        slug = self.resort.slug if self.resort_id and self.resort else "—"
        return f"{self.day.isoformat()} {slug} {self.status}"
