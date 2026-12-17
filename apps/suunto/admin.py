"""
apps/suunto/admin.py — Django admin registration for the suunto app (SNOW-1535).

``SuuntoConnectionAdmin`` lets staff see who has a Suunto account connected
and remove a connection, nothing more. The token columns are excluded from
every view — the change form, the list and search — because a token, even
encrypted, is a credential for somebody else's Suunto account and staff
have no use for it. There is no add: a connection is made only by the
reader's own OAuth consent.

``SuuntoImportedWorkoutAdmin`` (SNOW-1652) lists the ledger of workouts
brought in, read-only: each row is written by an import and is what keeps
the same workout from arriving twice, so staff may delete one (to let a
workout come in again) but not edit it.
"""

import logging

from django.contrib import admin
from django.http import HttpRequest

from .models import SuuntoConnection, SuuntoImportedWorkout

logger = logging.getLogger(__name__)


@admin.register(SuuntoConnection)
class SuuntoConnectionAdmin(admin.ModelAdmin):
    """Read-only admin view for SuuntoConnection that never shows a token."""

    list_display = [
        "user",
        "username",
        "import_enabled",
        "last_imported_at",
        "expires_at",
        "created_at",
    ]
    list_select_related = ["user"]
    list_filter = ["import_enabled"]
    search_fields = ["user__email", "username"]
    fields = [
        "user",
        "username",
        "expires_at",
        "import_enabled",
        "import_since",
        "last_imported_at",
        "uuid",
        "created_at",
        "updated_at",
    ]
    readonly_fields = [
        "user",
        "username",
        "expires_at",
        "import_enabled",
        "import_since",
        "last_imported_at",
        "uuid",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse add: only the reader's own consent makes a connection.

        Args:
            request: The admin request.

        Returns:
            Always False.

        """
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: SuuntoConnection | None = None
    ) -> bool:
        """Refuse change: every field is Suunto's or the reader's.

        Args:
            request: The admin request.
            obj: The connection, if any.

        Returns:
            Always False.

        """
        return False


@admin.register(SuuntoImportedWorkout)
class SuuntoImportedWorkoutAdmin(admin.ModelAdmin):
    """Read-only admin view for the Suunto workout ledger (SNOW-1652)."""

    list_display = ["workout_key", "user", "trip", "created_at"]
    list_select_related = ["user", "trip"]
    search_fields = ["user__email", "workout_key"]
    fields = ["user", "workout_key", "trip", "uuid", "created_at", "updated_at"]
    readonly_fields = [
        "user",
        "workout_key",
        "trip",
        "uuid",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse add: only an import writes a ledger row.

        Args:
            request: The admin request.

        Returns:
            Always False.

        """
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: SuuntoImportedWorkout | None = None
    ) -> bool:
        """Refuse change: the row records what Suunto sent.

        Args:
            request: The admin request.
            obj: The row, if any.

        Returns:
            Always False.

        """
        return False
