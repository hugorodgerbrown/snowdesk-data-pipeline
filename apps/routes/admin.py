"""
apps/routes/admin.py — Django admin registration for the routes app.

Provides read-mostly admin views for ``Route`` and ``RouteShare`` rows — an
imported route is user-generated content and should not be edited by staff
except to delete spam or test data. Mirrors ``FavouriteAdmin``.

``points`` is deliberately absent from ``list_display``: it is the whole
geometry, up to a couple of thousand coordinates, and rendering it in a
changelist column would be unreadable and slow. The derived columns
(``distance_m``, ``ascent_m``, ``point_count``) are what a staff member
actually needs to identify a row.

SNOW-988 adds the one action on either model: downloading a route back out
as a ``.gpx``. It is a READ, which is why it sits on an otherwise
read-mostly admin without contradicting it — nothing about the row changes.

SNOW-1276 adds ``SkiSegmentAdmin`` and ``SkiTourAdmin`` (and SNOW-1263
``RestZoneAdmin``, on the same read-only base): fully read-only
windows on the synced ski-touring reference data, which is swisstopo's to
correct and the reference-data service's to serve. ``geometry`` is left
out of the changelist for the same reason ``points`` is.

SNOW-1020 adds a link from a route to its per-segment terrain table on the
staff debug page, for the same reason: it reads the row and changes nothing.
"""

import logging

from django.conf import settings
from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.html import format_html

from apps.core.admin_urls import site_link

from .models import RestZone, Route, RouteShare, SkiSegment, SkiTour
from .services.gpx_export import build_gpx, gpx_filename

logger = logging.getLogger(__name__)


@admin.register(Route)
class RouteAdmin(admin.ModelAdmin):
    """Read-mostly admin view for Route.

    Staff can search and filter routes, but all meaningful fields are
    read-only to preserve the integrity of user-generated content.
    """

    list_display = [
        "user",
        "name",
        "source_filename",
        "distance_m",
        "ascent_m",
        "started_at",
        "point_count",
        "source_point_count",
        "is_edited",
        "created_at",
    ]
    list_filter = ["created_at"]
    search_fields = [
        "user__email",
        "name",
        "source_filename",
    ]
    ordering = ["-created_at"]
    readonly_fields = [
        "id",
        "uuid",
        "user",
        "name",
        "source_filename",
        # SNOW-1537: read off a file that is not kept, like timing.
        "gpx_element",
        "gpx_creator",
        "points",
        # SNOW-1732: where the kept line has a gap; written by an edit.
        "breaks",
        "crossed_regions",
        "distance_m",
        "ascent_m",
        # descent_m was added by SNOW-686's follow-up and never reached
        # this list, leaving one derived figure editable while its pair
        # was not — every field here is read-only for the same reason.
        "descent_m",
        "started_at",
        "finished_at",
        # SNOW-751: worked out from a file that is not kept, so an edit
        # here could never be checked against anything.
        "timing",
        "point_count",
        "source_point_count",
        "bounds",
        # SNOW-910. Read-only like the rest, though for a different
        # reason: this one is not the user's content but the sampler's
        # answer, and an edited copy would claim a steepness no terrain
        # tile ever reported.
        "slope_samples",
        # SNOW-1309: built from the two above, by the one writer; an edit
        # here would draw a line its terrain does not describe.
        "track_render",
        # SNOW-1536: the route before its owner's first edit. Read-only on
        # the rule every field here keeps; Restore original is the owner's.
        "original",
        # SNOW-1568: set by Save to my routes on a recorded trip (retired by
        # SNOW-1738; older copies keep it); provenance, read-only on the same
        # rule.
        "skied_on_trip",
        # SNOW-1733: the line's link, minted by Share line and never
        # replaced; turned off and on by its owner's Stop sharing.
        "line_token",
        "line_off_at",
        "terrain_detail_link",
        "created_at",
        "updated_at",
    ]
    date_hierarchy = "created_at"
    actions = ["download_as_gpx"]

    @admin.display(description="Edited", boolean=True)
    def is_edited(self, obj: Route) -> bool:
        """Return whether the owner has ever removed the route's start or end.

        True for a route since restored too: ``original`` is never cleared
        (SNOW-1536), and the owner can still Restore original or edit it
        again from it.

        Args:
            obj: The route being listed.

        Returns:
            True when ``original`` holds the pre-edit route.

        """
        return obj.original is not None

    @admin.display(description="Terrain per segment")
    def terrain_detail_link(self, obj: Route) -> str:
        """Link to the route's per-segment terrain table (SNOW-1020).

        Args:
            obj: The route being viewed.

        Returns:
            An HTML link, or a dash for a route not yet sampled — the page
            would only say so.

        """
        if obj.slope_samples is None:
            return "—"
        # SNOW-1612: a main-site page, so reversed against ROOT_URLCONF and
        # on SITE_BASE_URL — the admin may be on a host of its own.
        url = site_link(
            reverse(
                "public:route_terrain",
                kwargs={"route_uuid": obj.uuid},
                urlconf=settings.ROOT_URLCONF,
            )
        )
        return format_html('<a href="{}">Angle, aspect, bearing, gradient</a>', url)

    @admin.action(description="Download as GPX")
    def download_as_gpx(
        self, request: HttpRequest, queryset: QuerySet[Route]
    ) -> HttpResponse | None:
        """Stream one selected route back out as a ``.gpx`` file.

        ONE route, not a selection. An admin action that returns a response
        can return exactly one, and the alternatives — a zip, or silently
        taking the first row — are both worse than saying so: a zip is a
        second format to explain for a job that is almost always done one
        route at a time, and picking a row the operator did not choose is
        the kind of quiet guess this admin avoids everywhere else.

        What comes back is a reconstitution rather than the upload; see
        ``apps.routes.services.gpx_export`` for the three ways it differs
        and why the file states them itself.

        Args:
            request: The admin request.
            queryset: The selected routes.

        Returns:
            A GPX file response, or None when the selection was not a
            single route — in which case the operator is told why.

        """
        routes = list(queryset[:2])
        if len(routes) != 1:
            self.message_user(
                request,
                "Select exactly one route to download — a GPX file holds one "
                "track, and this action returns one file.",
                level=messages.WARNING,
            )
            return None

        route = routes[0]
        response = HttpResponse(
            build_gpx(route).encode("utf-8"),
            content_type="application/gpx+xml",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{gpx_filename(route)}"'
        )
        logger.info(
            "Route exported as GPX: uuid=%s points=%d by staff=%s",
            route.uuid,
            route.point_count,
            request.user.pk,
        )
        return response


@admin.register(RouteShare)
class RouteShareAdmin(admin.ModelAdmin):
    """Read-mostly admin view for RouteShare (SNOW-764).

    Read-mostly for the same reason ``RouteAdmin`` is: a share row records
    a grant a user made over their own data, and editing one after the fact
    would rewrite that record rather than correct it. Revoking a link is
    already expressible without a writable field — delete the row, or let
    it expire.

    ``claim_count`` and ``last_claimed_at`` are the columns a staff member
    reads when a user asks how far a link travelled, so both are on the
    changelist rather than only on the detail page.
    """

    list_display = [
        "token",
        "route",
        "created_by",
        "expires_at",
        "is_example",
        "claim_count",
        "last_claimed_at",
        "created_at",
    ]
    # SNOW-1230: the example route is one flagged share; set it with the
    # set_example_route command, never by hand here.
    list_filter = ["is_example", "expires_at", "created_at"]
    search_fields = [
        "token",
        "created_by__email",
        "route__name",
    ]
    ordering = ["-created_at"]
    # Every field, as on RouteAdmin. ``route`` and ``created_by`` are here
    # rather than raw_id_fields because nothing on this page is editable —
    # a picker widget for a read-only value would offer an action that
    # cannot be taken.
    readonly_fields = [
        "id",
        "uuid",
        "token",
        "route",
        "created_by",
        "expires_at",
        "is_example",
        "example_date",
        "claim_count",
        "last_claimed_at",
        "created_at",
        "updated_at",
    ]
    date_hierarchy = "created_at"


class _ReadOnlySkiLineAdmin(admin.ModelAdmin):
    """Read-only admin shared by the synced ski-touring tables (SNOW-1276)."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: rows arrive from the reference-data service only."""
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: object | None = None
    ) -> bool:
        """Refuse: a hand edit would be undone by the next sync."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: object | None = None
    ) -> bool:
        """Refuse: a deleted row is recreated by the next full sync."""
        return False


@admin.register(SkiSegment)
class SkiSegmentAdmin(_ReadOnlySkiLineAdmin):
    """Read-only admin for swisstopo's ski-touring segments."""

    list_display = ["segment_id", "discipline", "direction", "access", "updated_at"]
    list_filter = ["discipline", "direction", "access"]
    search_fields = ["segment_id", "source_uuid"]
    ordering = ["segment_id"]


@admin.register(SkiTour)
class SkiTourAdmin(_ReadOnlySkiLineAdmin):
    """Read-only admin for SAC's ski tours."""

    list_display = ["name", "grade", "ascent_m", "target_name", "updated_at"]
    list_filter = ["grade", "source"]
    search_fields = ["name", "target_name", "sac_id", "source_uuid"]
    ordering = ["name"]


@admin.register(RestZone)
class RestZoneAdmin(_ReadOnlySkiLineAdmin):
    """Read-only admin for FOEN's wildlife rest zones (SNOW-1263)."""

    list_display = ["name", "canton", "binding", "period", "updated_at"]
    list_filter = ["binding", "canton"]
    search_fields = ["name", "feature_id", "source_uuid"]
    ordering = ["name"]
