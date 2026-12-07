"""
apps/social/admin.py — Django admin registration for the social app (SNOW-1631).

The admin is the record, not the control panel: the day's post is steered
from the staff page at ``/_social/``, whose actions go through the claim in
``apps.social.services.briefing_post`` so the scheduler and a person can
never both post. Every field the pipeline writes is read-only here.
"""

import logging

from django.contrib import admin
from django.http import HttpRequest

from .models import SocialPost

logger = logging.getLogger(__name__)


@admin.register(SocialPost)
class SocialPostAdmin(admin.ModelAdmin):
    """The day's posts, newest first."""

    list_display = ["day", "resort", "status", "held", "error_stage", "published_at"]
    list_filter = ["status", "held", "error_stage"]
    search_fields = ["resort__name", "resort__slug", "caption"]
    date_hierarchy = "day"
    ordering = ["-day"]
    list_select_related = ["resort"]
    readonly_fields = [
        "day",
        "resort",
        "status",
        "held",
        "held_at",
        "caption",
        "image_urls",
        "ig_container_ids",
        "ig_carousel_id",
        "ig_media_id",
        "ig_permalink",
        "fb_photo_ids",
        "fb_post_id",
        "fb_permalink",
        "error",
        "error_stage",
        "published_at",
        "admins_notified_at",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: a day's post is prepared by ``prepare_social_briefing``."""
        return False
