"""
apps/locations/admin.py — Django admin registrations for the locations app.

Admin is the **only** surface ``Location`` has until SNOW-702, and it is the
curation surface the whole follow-on data ticket (SNOW-701) depends on, so
it is load-bearing rather than boilerplate.

Two registrations plus one inline:

* ``LocationAdmin`` — the estate, searchable by name and filterable by kind,
  with the resort links inline so a curator can see at a glance that Mont
  Fort is referenced by four resorts before trying to delete it.
* ``ResortLocationAdmin`` — the links in their own right, filterable by
  role, for auditing which resorts still have no top.
* ``PlaceCandidateAdmin`` — the place-candidate review queue (SNOW-1609),
  read-mostly: staff decide in chat through the ops tools, and the admin is
  where a decision is checked or undone by hand.
* ``PlaceSuggestionAdmin`` — the queue of facts readers suggested for places
  (SNOW-1610), with who sent each, and Check and Reject actions. Each action
  shows a preview first (``admin/locations/placesuggestion/confirm.html``):
  what the place's sheet will then show, and why any row would be refused.
  Both call ``apps.locations.services.place_suggestions``, as the ops tools do.
* ``ResortLocationInline`` — exported for ``apps/regions/admin.py`` to hang
  off ``ResortAdmin``, so a curator opens Verbier and adds its village and
  its top without leaving the page. It lives here, beside the model it
  edits, and is imported there rather than the other way round.

**Saving fills the height and forecast (SNOW-1226).** Saving a location
here, or linking one to a resort through either inline, enqueues
``enqueue_location_prime``: the height, then today's forecast, so a new
point waits for neither a hand-run command nor the next scheduled fetch.

**And the weather-coverage surface (SNOW-731).** ``LocationAdmin`` carries a
coverage column, a "has gaps" filter, and the estate's first admin action —
"Backfill missing weather". The three go together: an action that fills gaps
is a tool for a problem nobody can see until the changelist says which rows
are incomplete.

The action runs **inline in the request**, capped at
``backfill.ADMIN_MAX_LOCATIONS``. It is not enqueued, and that is a decision
rather than an omission — production runs one ``db_worker`` serving the
default queue, which is also where subscription email goes (invariant 3), so
a long backfill task would head-of-line block outbound mail for its whole
duration. See docs/decisions/weather-backfill-is-an-admin-action.md.
"""

import logging
from collections.abc import Callable
from typing import Any

from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.db.models import Count, Q, QuerySet
from django.forms import BaseInlineFormSet, ModelForm
from django.http import HttpRequest
from django.template.response import TemplateResponse

from apps.core.admin_urls import site_link
from apps.locations.services import place_suggestions
from apps.locations.services.prime import enqueue_location_prime
from apps.weather.services import backfill

from .models import Location, PlaceCandidate, PlaceSuggestion, ResortLocation

logger = logging.getLogger(__name__)

# The annotation the coverage column reads and the gaps filter compares
# against. Named once so the column, the filter and the ordering cannot
# drift apart.
WEATHER_DAYS = "weather_days"


class ResortLocationFormSet(BaseInlineFormSet):
    """Inline formset that fills a newly linked location's height and forecast.

    SNOW-1226. A link is what puts a location in ``Location.objects.active()``,
    so a location linked here may have neither yet. Hooked on the formset
    rather than on each admin, because both inlines below share it.
    """

    def save_new(self, form: ModelForm, commit: bool = True) -> ResortLocation:
        """Save a new link and enqueue its location's fill.

        Args:
            form: The bound inline form.
            commit: Whether to save the row.

        Returns:
            The new link.

        """
        link: ResortLocation = super().save_new(form, commit=commit)
        enqueue_location_prime(link.location)
        return link

    def save_existing(
        self, form: ModelForm, obj: ResortLocation, commit: bool = True
    ) -> ResortLocation:
        """Save an edited link, enqueueing the fill when it points elsewhere.

        Args:
            form: The bound inline form.
            obj: The link being edited.
            commit: Whether to save the row.

        Returns:
            The saved link.

        """
        link: ResortLocation = super().save_existing(form, obj, commit=commit)
        if "location" in form.changed_data:
            enqueue_location_prime(link.location)
        return link


class ResortLocationInline(admin.TabularInline):
    """Inline for editing a resort's locations from the resort change form.

    Hung off both ``LocationAdmin`` (which resorts reference this place) and
    ``ResortAdmin`` in ``apps/regions/admin.py`` (which places this resort
    references) — the same rows read from either end.
    """

    model = ResortLocation
    formset = ResortLocationFormSet
    extra = 1
    fields = ["location", "role", "is_primary"]
    autocomplete_fields = ["location"]


class ResortLocationForLocationInline(ResortLocationInline):
    """The same inline read from the location's side.

    Shows which resorts reference this location, which is the sharing the
    model exists for — and the thing a curator needs to see before deleting
    a row that four resorts point at.
    """

    fields = ["resort", "role", "is_primary"]
    autocomplete_fields = ["resort"]


class WeatherGapFilter(admin.SimpleListFilter):
    """Filter the estate by whether its weather history is complete.

    "Complete" means a row for every day in the backfill window — the
    configured floor through yesterday — which is exactly the window the
    "Backfill missing weather" action works to. The two are derived from the
    same bounds so the filter cannot promise work the action will not do.
    """

    title = "weather coverage"
    parameter_name = "weather_gaps"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        """Return the filter's options.

        Args:
            request: The admin request.
            model_admin: The admin the filter is mounted on.

        Returns:
            The ``(value, label)`` pairs shown in the sidebar.

        """
        return [("gaps", "Has gaps"), ("complete", "Complete")]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Location]
    ) -> QuerySet[Location] | None:
        """Narrow the changelist to the chosen coverage state.

        Args:
            request: The admin request.
            queryset: The annotated changelist queryset.

        Returns:
            The filtered queryset, or None when no option is selected.

        """
        expected = backfill.expected_days()
        if self.value() == "gaps":
            return queryset.filter(**{f"{WEATHER_DAYS}__lt": expected})
        if self.value() == "complete":
            return queryset.filter(**{f"{WEATHER_DAYS}__gte": expected})
        return None


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    """Admin view for Location — the curation surface for the estate."""

    list_display = [
        "name",
        "kind",
        "listed",
        "latitude",
        "longitude",
        "elevation_m",
        "weather_coverage",
        "created_at",
    ]
    # SNOW-1608: ``listed`` marks a place — public, searchable, not fetched.
    list_filter = ["kind", "listed", WeatherGapFilter]
    actions = ["backfill_missing_weather"]
    # Empty-name rows are the anonymous ones minted from favourites and
    # observations; ordering by name puts the curated estate together.
    ordering = ["name", "-created_at"]
    search_fields = ["name", "osm_id"]
    inlines = [ResortLocationForLocationInline]
    readonly_fields = [
        "id",
        "uuid",
        "weather_requested_at",
        "created_at",
        "updated_at",
    ]
    fieldsets = (
        (None, {"fields": ("name", "kind", "listed", "alt_names", "osm_id")}),
        ("Position", {"fields": ("latitude", "longitude")}),
        (
            "Resolved out-of-band",
            {
                "fields": ("elevation_m",),
                "description": (
                    "Resolved from the coordinate in the background after "
                    "a save that leaves it blank or moves the pin "
                    "(SNOW-1226). Set it here only to override that."
                ),
            },
        ),
        (
            "Weather on demand",
            {
                "fields": ("weather_requested_at",),
                "description": (
                    "When a reader first opened the listed resort this point "
                    "serves; from then on its weather is fetched (SNOW-1628)."
                ),
            },
        ),
        ("Metadata", {"fields": ("id", "uuid", "created_at", "updated_at")}),
    )

    def view_on_site(self, obj: Location) -> str | None:
        """Return the location's weather page, for the admin's View on site.

        SNOW-1612: the stock link reverses ``get_absolute_url`` into a bare
        path, which on ``ADMIN_HOST`` would resolve against the admin's own
        URL conf, so this one is on ``SITE_BASE_URL``.

        Args:
            obj: The location being edited.

        Returns:
            The absolute URL, or None for a location with no short id, which
            has no page.

        """
        return site_link(obj.get_absolute_url()) or None

    def save_model(
        self, request: HttpRequest, obj: Location, form: ModelForm, change: bool
    ) -> None:
        """Save the row, then enqueue its height and today's forecast.

        A moved pin loses its height and its three word address first,
        through ``Location.move_to`` (SNOW-845), unless the same save sets a
        height by hand: values resolved at the old coordinate would make a
        mis-pinned place look right. Then ``enqueue_location_prime``
        (SNOW-1226) fills what is missing, on commit.

        Args:
            request: The admin request.
            obj: The location being saved.
            form: The bound change form.
            change: Whether this is an edit rather than an add.

        """
        moved = change and bool({"latitude", "longitude"} & set(form.changed_data))
        # The bound form has already written the new coordinate onto obj, so
        # move_to cannot compare it with itself; the form says whether it
        # moved. The full-row save below writes whatever move_to cleared.
        obj.move_to(
            obj.latitude,
            obj.longitude,
            moved=moved,
            keep_elevation="elevation_m" in form.changed_data,
        )
        super().save_model(request, obj, form, change)
        enqueue_location_prime(obj, moved=moved)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Location]:
        """Annotate each row with its weather-day count over the backfill window.

        Counting the whole ``weather`` relation would answer "does this have
        any rows", which is not the question — today's row alone would read
        as coverage. Bounding the count to the floor-to-yesterday window
        makes the number directly comparable with
        ``backfill.expected_days()``.

        Args:
            request: The admin request.

        Returns:
            The changelist queryset, annotated with ``weather_days``.

        """
        annotated: QuerySet[Location] = (
            super()
            .get_queryset(request)
            .annotate(
                **{
                    WEATHER_DAYS: Count(
                        "weather",
                        filter=Q(
                            weather__observed_on__gte=backfill.backfill_floor(),
                            weather__observed_on__lte=backfill.backfill_until(),
                        ),
                        distinct=True,
                    )
                }
            )
        )
        return annotated

    @admin.display(description="Weather", ordering=WEATHER_DAYS)
    def weather_coverage(self, obj: Location) -> str:
        """Return the row's weather coverage as ``held / expected``.

        Args:
            obj: The annotated location.

        Returns:
            A string like ``"203 / 203"``, or ``"—"`` when the backfill
            window is empty (which only happens if the floor is set to today
            or later).

        """
        expected = backfill.expected_days()
        if not expected:
            return "—"
        return f"{getattr(obj, WEATHER_DAYS, 0)} / {expected}"

    @admin.action(description="Backfill missing weather")
    def backfill_missing_weather(
        self, request: HttpRequest, queryset: QuerySet[Location]
    ) -> None:
        """Fill every missing day for the selected locations, inline.

        Capped at ``backfill.ADMIN_MAX_LOCATIONS`` per run: the work happens
        in the request, and a large selection would time the response out
        rather than doing more. What the cap dropped is reported, so the
        operator knows to select the rest rather than assuming it ran.

        Args:
            request: The admin request.
            queryset: The selected locations.

        """
        selected = list(queryset.order_by("name", "-created_at"))
        batch = selected[: backfill.ADMIN_MAX_LOCATIONS]
        skipped = selected[backfill.ADMIN_MAX_LOCATIONS :]

        lines: list[str] = []
        counts = backfill.backfill_locations(
            batch,
            commit=True,
            on_result=lambda location, result: lines.append(
                f"{location}: {result.filled} day(s) filled, "
                f"{result.already_present} already present, "
                f"{result.unresolved} unresolved"
            ),
        )

        for line in lines:
            self.message_user(request, line, level=messages.INFO)

        if counts["replayed"]:
            self.message_user(
                request,
                f"{counts['replayed']} day(s) copied from the weather service, "
                "which already held them.",
                level=messages.INFO,
            )
        if counts["failed"]:
            self.message_user(
                request,
                f"{counts['failed']} location(s) failed — see the logs.",
                level=messages.ERROR,
            )
        if counts["unheld"]:
            # SNOW-1275: the backfill is the weather service's, and the
            # service holds only the curated estate, mirrored hourly.
            self.message_user(
                request,
                f"{counts['unheld']} location(s) not backfilled: the weather "
                "service holds no station for them. A curated place is "
                "mirrored within the hour; a user's own point never is.",
                level=messages.WARNING,
            )
        if skipped:
            self.message_user(
                request,
                f"{len(skipped)} location(s) not processed: this action is "
                f"capped at {backfill.ADMIN_MAX_LOCATIONS} per run so the "
                f"request cannot time out. Select them and run it again.",
                level=messages.WARNING,
            )


@admin.register(ResortLocation)
class ResortLocationAdmin(admin.ModelAdmin):
    """Admin view for ResortLocation — the resort-to-location links."""

    list_display = ["resort", "location", "role", "is_primary", "created_at"]
    list_filter = ["role", "is_primary"]
    search_fields = ["resort__name", "location__name"]
    ordering = ["resort__name", "role"]
    autocomplete_fields = ["resort", "location"]
    readonly_fields = ["id", "uuid", "created_at", "updated_at"]

    def save_model(
        self, request: HttpRequest, obj: ResortLocation, form: ModelForm, change: bool
    ) -> None:
        """Save the link, enqueueing the fill when it reaches a new location.

        The same rule as ``ResortLocationFormSet``, for a link added or
        re-pointed on its own page rather than inline (SNOW-1226).

        Args:
            request: The admin request.
            obj: The link being saved.
            form: The bound change form.
            change: Whether this is an edit rather than an add.

        """
        super().save_model(request, obj, form, change)
        if not change or "location" in form.changed_data:
            enqueue_location_prime(obj.location)


@admin.register(PlaceCandidate)
class PlaceCandidateAdmin(admin.ModelAdmin):
    """Admin view for PlaceCandidate — the place review queue (SNOW-1609)."""

    list_display = [
        "name",
        "osm_id",
        "settlement",
        "micro_region",
        "status",
        "match_score",
        "matched_resort",
        "nearest_lift_m",
    ]
    list_filter = ["status", "settlement"]
    search_fields = ["name", "osm_id", "micro_region__region_id"]
    ordering = ["micro_region__region_id", "name"]
    list_select_related = ["micro_region", "matched_resort"]
    autocomplete_fields = ["matched_resort", "location"]
    raw_id_fields = ["micro_region"]
    readonly_fields = ["id", "uuid", "created_at", "updated_at"]
    fieldsets = (
        (None, {"fields": ("name", "osm_id", "settlement", "alt_names", "status")}),
        ("Position", {"fields": ("latitude", "longitude", "micro_region")}),
        (
            "Why it is a candidate",
            {"fields": ("qualified_by", "nearest_lift_name", "nearest_lift_m")},
        ),
        ("Resort match", {"fields": ("match_score", "matched_resort", "match_reason")}),
        ("Listed as", {"fields": ("location",)}),
        ("Metadata", {"fields": ("id", "uuid", "created_at", "updated_at")}),
    )


@admin.register(PlaceSuggestion)
class PlaceSuggestionAdmin(admin.ModelAdmin):
    """Admin view for PlaceSuggestion — readers' facts for places (SNOW-1610).

    The one public surface that names a suggestion's sender. Every field is
    read-only and nothing can be added here: a suggestion's payload is
    validated only by ``place_suggestions.suggest``, and only that module
    writes its status, so an admin edit cannot publish an unvalidated value.
    """

    list_display = [
        "location",
        "field",
        "value",
        "source",
        "user",
        "status",
        "created_at",
    ]
    list_filter = ["status", "field"]
    search_fields = ["location__name", "value", "source", "user__email"]
    list_select_related = ["location", "user"]
    readonly_fields = [
        "location",
        "user",
        "field",
        "value",
        "source",
        "status",
        "checked_by",
        "checked_at",
        "id",
        "uuid",
        "created_at",
        "updated_at",
    ]
    actions = ["check_suggestions", "reject_suggestions"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse adding: a suggestion comes only from a reader, through ``suggest``."""
        return False

    def _review(
        self,
        request: HttpRequest,
        queryset: QuerySet[PlaceSuggestion],
        *,
        action: str,
        verb: str,
        preview: Callable[[PlaceSuggestion], str],
        refusal: Callable[[PlaceSuggestion], str | None],
        apply: Callable[..., Any],
    ) -> TemplateResponse | None:
        """Preview a review of the selected suggestions, or make it once confirmed.

        Args:
            request: The admin request; ``confirm`` is set by the preview page.
            queryset: The selected suggestions.
            action: The action's name, posted back by the preview page.
            verb: "Check" or "Reject", for the page and the messages.
            preview: Says what one suggestion's decision will do.
            refusal: Says why one cannot be decided, or None.
            apply: ``place_suggestions.check`` or ``.reject``.

        Returns:
            The preview page, or None once applied (back to the changelist).

        """
        selected = list(
            queryset.select_related("location", "user").order_by("-created_at")
        )
        if request.POST.get("confirm") != "yes":
            rows = [
                {
                    "suggestion": suggestion,
                    "value": place_suggestions.display_value(
                        suggestion.field, suggestion.value
                    ),
                    "preview": preview(suggestion),
                    "refusal": refusal(suggestion),
                }
                for suggestion in selected
            ]
            context = {
                **self.admin_site.each_context(request),
                "title": f"{verb} {len(rows)} place suggestion(s)?",
                "verb": verb,
                "action": action,
                "rows": rows,
                "opts": self.model._meta,
                "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            }
            return TemplateResponse(
                request, "admin/locations/placesuggestion/confirm.html", context
            )
        done = 0
        for suggestion in selected:
            try:
                apply(suggestion, actor=request.user, note="Django admin")
            except place_suggestions.ReviewRefused as refused:
                self.message_user(request, str(refused), level=messages.WARNING)
            else:
                done += 1
        past = "Checked" if verb == "Check" else "Rejected"
        self.message_user(request, f"{past} {done} suggestion(s).", messages.SUCCESS)
        return None

    @admin.action(description="Check the selected suggestions")
    def check_suggestions(
        self, request: HttpRequest, queryset: QuerySet[PlaceSuggestion]
    ) -> TemplateResponse | None:
        """Check the selected suggestions, after a preview of the sheet."""
        return self._review(
            request,
            queryset,
            action="check_suggestions",
            verb="Check",
            preview=place_suggestions.preview_check,
            refusal=place_suggestions.check_refusal,
            apply=place_suggestions.check,
        )

    @admin.action(description="Reject the selected suggestions")
    def reject_suggestions(
        self, request: HttpRequest, queryset: QuerySet[PlaceSuggestion]
    ) -> TemplateResponse | None:
        """Reject the selected suggestions, after a preview; senders are emailed."""
        return self._review(
            request,
            queryset,
            action="reject_suggestions",
            verb="Reject",
            preview=place_suggestions.preview_reject,
            refusal=place_suggestions.reject_refusal,
            apply=place_suggestions.reject,
        )
