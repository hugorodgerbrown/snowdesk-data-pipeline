"""
apps/feedback/admin.py — Django admin registration for the feedback app.

Where Hugo reads feedback (SNOW-1503). The changelist is the inbox: newest
first, unread filterable, and ``status`` editable in place so a page of
messages can be triaged without opening each one. Everything the reader
sent is read-only; only ``status`` is staff's to change.
"""

import logging

from django.contrib import admin
from django.http import HttpRequest

from .models import FeedbackMessage

logger = logging.getLogger(__name__)


@admin.register(FeedbackMessage)
class FeedbackMessageAdmin(admin.ModelAdmin):
    """The feedback inbox."""

    list_display = ["excerpt", "email", "page", "release", "status", "created_at"]
    list_display_links = ["excerpt"]
    list_editable = ["status"]
    list_filter = ["status", "release", "created_at"]
    search_fields = ["message", "email", "page"]
    date_hierarchy = "created_at"
    readonly_fields = [
        "message",
        "email",
        "user",
        "page",
        "release",
        "user_agent",
        "created_at",
        "updated_at",
    ]
    fields = [
        "status",
        "message",
        "email",
        "user",
        "page",
        "release",
        "user_agent",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: feedback is sent by readers, never typed in."""
        return False
