"""
apps/core/admin.py — Django admin registrations for the core application.

Provides read-only inspection views for RequestLog so that operators can
diagnose request context captured at inflection points (sign-up, sign-in,
subscribe, share-click) without direct database access.

Also registers ``IdempotencyRecord`` — the cache table used by
``apps.core.idempotency.IdempotencyMiddleware`` to deduplicate PWA mutation
retries. Operators occasionally need to inspect (or manually purge) a
stuck key; the admin surface makes that possible without shell access.

And ``CommandRun`` — the management command run register (SNOW-1189). Read
only: a row is a record of what happened, written by the command itself.

And ``Lease`` (SNOW-1490) — the short database leases behind run_command's
one-at-a-time guard and the outside-call slot lock. Read only: a lease is
taken and given up by code and expires on its own within seconds.

And ``TunableValue`` (SNOW-1713) — its changelist is the "Defaults" page:
every tunable ``apps.core.tunables`` declares, by group, with its code
default, limits and a field to override it. Rows are written only there.
"""

import logging
from itertools import groupby
from typing import Any

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse

from . import tunables
from .models import CommandRun, IdempotencyRecord, Lease, RequestLog, TunableValue

logger = logging.getLogger(__name__)


@admin.register(RequestLog)
class RequestLogAdmin(admin.ModelAdmin):
    """Admin view for RequestLog — read-only diagnostic surface."""

    list_display = [
        "id",
        "method",
        "path",
        "ip_address",
        "country_code",
        "city",
        "language",
        "account",
        "created_at",
    ]
    list_filter = ["country_code", "method", "language"]
    search_fields = ["ip_address", "path", "account__user__email", "city"]
    list_select_related = ["account", "account__user"]
    ordering = ["-created_at"]
    readonly_fields = [
        "uuid",
        "account",
        "session_key",
        "method",
        "path",
        "referer",
        "user_agent",
        "ip_address",
        "country_code",
        "subdivision_code",
        "city",
        "latitude",
        "longitude",
        "accuracy_radius_km",
        "accept_language",
        "language",
        "created_at",
        "updated_at",
    ]
    raw_id_fields = ["account"]


@admin.register(IdempotencyRecord)
class IdempotencyRecordAdmin(admin.ModelAdmin):
    """Admin view for IdempotencyRecord — cached PWA mutation replies."""

    list_display = [
        "id",
        "method",
        "path",
        "status",
        "response_status",
        "expires_at",
        "created_at",
    ]
    list_filter = ["status", "method", "response_status"]
    search_fields = ["key", "path"]
    ordering = ["-created_at"]
    readonly_fields = [
        "uuid",
        "key",
        "method",
        "path",
        "status",
        "response_status",
        "response_content_type",
        "response_body",
        "expires_at",
        "created_at",
        "updated_at",
    ]


@admin.register(CommandRun)
class CommandRunAdmin(admin.ModelAdmin):
    """Admin view for CommandRun — the read-only command run register."""

    list_display = [
        "id",
        "command",
        "mode",
        "status",
        "invoked_via",
        "operator",
        "environment",
        "release",
        "started_at",
        "finished_at",
    ]
    list_filter = ["status", "mode", "invoked_via", "environment", "release", "command"]
    search_fields = ["command", "argv", "operator", "git_sha", "task_id"]
    date_hierarchy = "started_at"
    ordering = ["-started_at"]
    list_select_related = ["parent"]
    readonly_fields = [
        "uuid",
        "command",
        "app_label",
        "arguments",
        "argv",
        "mode",
        "status",
        "exit_code",
        "started_at",
        "finished_at",
        "counts",
        "output_tail",
        "error",
        "invoked_via",
        "operator",
        "reason",
        "task_id",
        "host",
        "service",
        "instance",
        "environment",
        "git_sha",
        "release",
        "parent",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: a run is recorded by the command, never typed in."""
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: CommandRun | None = None
    ) -> bool:
        """Refuse: a recorded run is never edited."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: CommandRun | None = None
    ) -> bool:
        """Refuse: the register is an audit trail; only prune_command_runs trims it."""
        return False


@admin.register(Lease)
class LeaseAdmin(admin.ModelAdmin):
    """Admin view for Lease — a read-only list of the leases held now."""

    list_display = ["key", "expires_at", "created_at"]
    search_fields = ["key"]
    ordering = ["-created_at"]
    readonly_fields = ["uuid", "key", "token", "expires_at", "created_at", "updated_at"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: a lease is taken by code, never typed in."""
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Lease | None = None
    ) -> bool:
        """Refuse: a lease is renewed only by ``Lease.objects.acquire``."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Lease | None = None
    ) -> bool:
        """Refuse: a lease is freed by its holder or expires on its own."""
        return False


def _field_name(tunable: tunables.Tunable) -> str:
    """Return the form field name for a tunable's value."""
    return tunable.key.replace(".", "__")


def _default_name(tunable: tunables.Tunable) -> str:
    """Return the form field name for a tunable's "Use code default" box."""
    return f"{_field_name(tunable)}__use_default"


class DefaultsForm(forms.Form):
    """The Defaults page's form: a value and a "Use code default" box per tunable.

    Built from ``tunables.registered()``, so a new declaration needs no
    change here. Each value is checked by ``tunables.clean``, the same check
    every read makes.
    """

    def __init__(self, *args: Any, saved: dict[str, object], **kwargs: Any) -> None:
        """Add the fields, starting from the saved overrides.

        Args:
            *args: Passed to ``forms.Form``.
            saved: Every saved override, {key: raw value}.
            **kwargs: Passed to ``forms.Form``.

        """
        super().__init__(*args, **kwargs)
        for each in tunables.registered():
            has_row = each.key in saved
            start = saved[each.key] if has_row else each.default
            field: forms.Field
            if each.kind == "bool":
                field = forms.BooleanField(required=False, initial=start)
            else:
                # Not required: a row left on its code default may be empty.
                # clean() asks for a number only when the box is unticked.
                field = forms.IntegerField(
                    required=False,
                    initial=start,
                    widget=forms.NumberInput(
                        attrs={
                            "min": each.minimum,
                            "max": each.maximum,
                            "step": each.step,
                        }
                    ),
                )
            field.label = each.label
            self.fields[_field_name(each)] = field
            self.fields[_default_name(each)] = forms.BooleanField(
                required=False,
                initial=not has_row,
                label="Use code default",
            )

    def clean(self) -> dict[str, Any]:
        """Check each value that is not left on the code default.

        A row left on its code default is not checked at all: its value is
        ignored, so an empty or mistyped one must not block the save.
        """
        cleaned = super().clean() or {}
        for each in tunables.registered():
            name = _field_name(each)
            if cleaned.get(_default_name(each)):
                self.errors.pop(name, None)
                cleaned.pop(name, None)
                continue
            if name not in cleaned:
                continue
            if cleaned[name] is None:
                self.add_error(name, "Enter a value, or tick Use code default.")
                continue
            try:
                cleaned[name] = tunables.clean(each, cleaned[name])
            except ValidationError as error:
                self.add_error(name, error)
        return cleaned

    def changes(self) -> dict[str, tunables.Value | None]:
        """Return {key: value, or None for the code default} from a valid form."""
        return {
            each.key: (
                None
                if self.cleaned_data.get(_default_name(each))
                else self.cleaned_data[_field_name(each)]
            )
            for each in tunables.registered()
        }

    def rows(self) -> list[dict[str, Any]]:
        """Return the page's groups, each with its rows: tunable, field, default box."""
        return [
            {
                "group": group,
                "rows": [
                    {
                        "tunable": each,
                        "default": each.shown(each.default),
                        "field": self[_field_name(each)],
                        "use_default": self[_default_name(each)],
                    }
                    for each in members
                ],
            }
            for group, members in groupby(tunables.registered(), key=lambda t: t.group)
        ]


@admin.register(TunableValue)
class TunableValueAdmin(admin.ModelAdmin):
    """The admin's "Defaults" page, in place of a TunableValue changelist.

    Needs ``core.change_tunablevalue``: view-only staff are refused, not
    shown a read-only page. Rows are never added, edited or deleted one by
    one; the add and change views lead to the page.
    """

    def has_view_permission(
        self, request: HttpRequest, obj: TunableValue | None = None
    ) -> bool:
        """Show the page, and its admin index entry, only to staff who can change it."""
        return self.has_change_permission(request, obj)

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse: a row is written by the Defaults page, never added alone."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: TunableValue | None = None
    ) -> bool:
        """Refuse: "Use code default" on the Defaults page clears a row."""
        return False

    def _page(self) -> HttpResponseRedirect:
        """Redirect to the Defaults page."""
        return HttpResponseRedirect(reverse("admin:core_tunablevalue_changelist"))

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Show the Defaults page, and save it.

        Raises:
            PermissionDenied: The user cannot change tunable values.

        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        saved = tunables.overrides()
        if request.method == "POST":
            form = DefaultsForm(request.POST, saved=saved)
            if form.is_valid():
                written = tunables.store(form.changes())
                logger.info(
                    "Defaults page saved by user %s: %d change(s).",
                    request.user.pk,
                    written,
                )
                messages.success(
                    request,
                    "Defaults saved." if written else "No change: nothing was saved.",
                )
                return self._page()
            messages.error(
                request, "Nothing was saved. Correct the values marked below."
            )
        else:
            form = DefaultsForm(saved=saved)
        context = {
            **self.admin_site.each_context(request),
            "title": "Defaults",
            "subtitle": None,
            "opts": self.model._meta,
            "form": form,
            "groups": form.rows(),
            **(extra_context or {}),
        }
        return TemplateResponse(
            request, "admin/core/tunablevalue/defaults.html", context
        )

    def add_view(
        self,
        request: HttpRequest,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        """Lead to the Defaults page: a row is never added alone.

        Raises:
            PermissionDenied: The user cannot change tunable values.

        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        return self._page()

    def change_view(
        self,
        request: HttpRequest,
        object_id: str,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        """Lead to the Defaults page: a row is edited only there.

        Raises:
            PermissionDenied: The user cannot change tunable values.

        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        return self._page()
