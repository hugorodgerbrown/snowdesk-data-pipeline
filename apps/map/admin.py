"""
apps/map/admin.py — Django admin registration for the map app.

``Map3dDeviceTest`` (SNOW-1456) is listed read-only, filtered by verdict
and probe, so the 3D frame budget can be read across the devices readers
sent results from. ``FeedBody`` (SNOW-1787), the stored map feeds, is
read-only too: deleting a row is safe, since it is built again.
"""

import logging

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from .models import FeedBody, Map3dDeviceTest

logger = logging.getLogger(__name__)


@admin.register(Map3dDeviceTest)
class Map3dDeviceTestAdmin(admin.ModelAdmin):
    """Admin for Map3dDeviceTest: the 3D test results, read-only."""

    list_display = [
        "created_at",
        "verdict",
        "gpu",
        "device_pixel_ratio",
        "pixel_ratio",
        "probe",
    ]
    list_filter = ["verdict", "probe"]
    search_fields = ["gpu", "user_agent"]
    readonly_fields = [
        "verdict",
        "gpu",
        "device_pixel_ratio",
        "pixel_ratio",
        "canvas_width",
        "canvas_height",
        "user_agent",
        "client_version",
        "probe",
        "overlays",
        "passes",
        "uuid",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Results come from devices, never by hand.

        Args:
            request: The admin request.

        Returns:
            False.

        """
        return False


@admin.register(FeedBody)
class FeedBodyAdmin(admin.ModelAdmin):
    """Admin for FeedBody: what is stored and when it was built, read-only."""

    list_display = ["feed", "day", "country", "built_at", "checked_at", "settled"]
    list_filter = ["feed", "country", "settled"]
    date_hierarchy = "day"
    # The body is gzipped bytes, so it is left out rather than printed.
    exclude = ["body"]
    readonly_fields = [
        "feed",
        "day",
        "country",
        "etag",
        "generated_at",
        "source_version",
        "built_at",
        "checked_at",
        "settled",
        "uuid",
        "created_at",
        "updated_at",
    ]

    def get_queryset(self, request: HttpRequest) -> QuerySet[FeedBody]:
        """Leave the bodies in the database: a page of them is megabytes.

        Args:
            request: The admin request.

        Returns:
            The rows, ``body`` deferred.

        """
        return super().get_queryset(request).defer("body")

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Rows are built from the feeds' source tables, never by hand.

        Args:
            request: The admin request.

        Returns:
            False.

        """
        return False
