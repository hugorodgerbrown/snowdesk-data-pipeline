"""
apps/trips/admin.py — Django admin registration for the trips app.

Read-mostly admin views for ``Trip`` and ``TripParticipant``. Both are
user-generated content — somebody's plan and somebody's acceptance of it —
and should not be edited by staff except to delete test data. Mirrors
``RouteAdmin`` and ``DownloadAreaAdmin``.

``points`` and ``bounds`` are absent from ``list_display``: a JSON blob in a
changelist column identifies nothing a staff member could act on. The date,
the time and the organiser are what name a row.

EVERY FIELD IN ``_SNAPSHOT_FIELDS`` BELONGS IN ``readonly_fields``. The
snapshot is copied from the source route at creation and never re-read, so
an editable one could be saved to a value no track ever held — silently,
because nothing goes back to the route to notice. ``readonly_fields`` is an
explicit list and does not grow on its own; ``duration`` and
``slope_samples`` were each added to the snapshot without it.
``tests/trips/test_admin.py`` asserts the pairing against the tuple itself,
so the next one fails a test rather than shipping editable.

Both ``TripAdmin`` deletes go through ``delete_trip_instance`` so a deleted
trip's meeting-point ``Location`` goes with it (SNOW-1293).

A trip's recorded fields (SNOW-1562) are read-only on the same rule: they
are what was recorded. ``has_happened`` (SNOW-1569) is shown, read-only and
filterable, so a changelist tells a plan from a trip; it is derived, so
editing it by hand would only be undone by the next recompute.
``is_example`` (SNOW-1604) is read-only and filterable too: the sample trip
is set by ``set_example_trip`` alone, and the filter finds it.

``TrackShareAdmin`` (SNOW-1572) is read-only on the same rule: a track
share is the organiser's grant, and staff revoke nothing by hand.
"""

import logging

from django.contrib import admin
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest

from .models import TrackShare, Trip, TripParticipant
from .services.trips import delete_trip_instance

logger = logging.getLogger(__name__)


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    """Read-mostly admin view for Trip."""

    list_display = [
        "created_by",
        "name",
        "route_name",
        "date",
        "start_time",
        "point_count",
        "has_happened",
        "created_at",
    ]
    # ``created_by`` is in list_display and its __str__ is a query, so the
    # changelist would otherwise cost one per row.
    list_select_related = ["created_by"]
    # SNOW-1604: ``is_example`` finds the sample trip.
    list_filter = ["date", "has_happened", "is_example", "created_at"]
    search_fields = [
        "created_by__email",
        "name",
        "route_name",
    ]
    readonly_fields = [
        "created_by",
        "route",
        "meeting_point",
        "date",
        "start_time",
        "name",
        "description",
        # SNOW-1563: the trip notes.
        "notes",
        "points",
        # SNOW-1732: in the snapshot; written by an edit.
        "breaks",
        "crossed_regions",
        "bounds",
        "distance_m",
        "ascent_m",
        "descent_m",
        "duration",
        # SNOW-1570: the plan's estimate, copied from its source.
        "planned_duration",
        "planned_moving",
        "point_count",
        "route_name",
        "slope_samples",
        "track_render",
        # SNOW-1562 and SNOW-1569: the recording, and whether it happened.
        "has_happened",
        "timing",
        "started_at",
        "finished_at",
        "gpx_creator",
        "gpx_element",
        "source_point_count",
        "original",
        # SNOW-1650: rebuilt from the recording, never set by hand.
        "pace",
        # SNOW-1604: set only by set_example_trip, never by hand.
        "is_example",
        # SNOW-1733: the line's link, minted by Share line and never
        # replaced; turned off and on by its owner's Stop sharing.
        "line_token",
        "line_off_at",
        "uuid",
        "created_at",
        "updated_at",
    ]
    ordering = ["-created_at"]

    def delete_model(self, request: HttpRequest, obj: Trip) -> None:
        """Delete one trip through the service, sweeping its meeting point.

        Args:
            request: The admin request.
            obj: The trip being deleted.

        """
        delete_trip_instance(obj)

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[Trip]) -> None:
        """Delete the selected trips one at a time, sweeping each meeting point.

        Per-row rather than one SQL delete, so each anonymous location is
        probed as its last referent goes; all rows commit together.

        Args:
            request: The admin request.
            queryset: The trips selected for deletion.

        """
        with transaction.atomic():
            for trip in queryset.select_related("meeting_point"):
                delete_trip_instance(trip)


@admin.register(TripParticipant)
class TripParticipantAdmin(admin.ModelAdmin):
    """Read-mostly admin view for TripParticipant."""

    list_display = ["trip", "user", "joined_at"]
    list_filter = ["joined_at"]
    search_fields = ["user__email", "trip__name"]
    readonly_fields = [
        "trip",
        "user",
        "joined_at",
        "uuid",
        "created_at",
        "updated_at",
    ]
    ordering = ["-joined_at"]


@admin.register(TrackShare)
class TrackShareAdmin(admin.ModelAdmin):
    """Read-only admin view for TrackShare (SNOW-1572)."""

    list_display = ["trip", "created_by", "created_at", "revoked_at"]
    # ``trip`` and ``created_by`` are in list_display and each __str__ is a
    # query, so the changelist would otherwise cost two per row.
    list_select_related = ["trip", "created_by"]
    list_filter = ["created_at", "revoked_at"]
    search_fields = ["created_by__email", "trip__name", "trip__route_name"]
    readonly_fields = [
        "trip",
        "token",
        "created_by",
        "revoked_at",
        "uuid",
        "created_at",
        "updated_at",
    ]
