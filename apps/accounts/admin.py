"""
apps/accounts/admin.py — Django admin registrations for the accounts models.

Provides list and detail views for Account, PasskeyCredential and
PushSubscription records so that operators can inspect and manage registered
accounts, registered passkeys and Web Push subscriptions without direct
database access.

``Account`` is the single public-user identity keyed to ``auth.User``; it
appears both as a standalone admin and as an inline on the custom User admin.

``PasskeyCredential`` has a FK to ``auth.User``, so its inline appears on a
custom ``UserAdmin``.  This module unregisters the default ``User`` admin and
registers a custom subclass with ``PasskeyCredentialInline`` attached.

Deleting an ``Account`` or an ``auth.User`` here goes through
``apps.accounts.services.deletion.erase_account`` (SNOW-1174 for the User).
"""

import logging
from typing import TYPE_CHECKING

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as _BaseUserAdmin
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest

from .models import Account, PasskeyCredential, PushSubscription
from .services.deletion import erase_account

if TYPE_CHECKING:
    from django.contrib.auth.models import User as UserType

logger = logging.getLogger(__name__)

User = get_user_model()


class AccountInline(admin.StackedInline):
    """Inline display of the Account identity profile on the User admin page."""

    model = Account
    extra = 0
    max_num = 1
    can_delete = False
    readonly_fields = ["is_verified", "verified_at", "created_at", "updated_at"]
    fields = ["display_name", "is_verified", "verified_at", "created_at", "updated_at"]
    verbose_name = "Account"
    verbose_name_plural = "Account"


class PasskeyCredentialInline(admin.TabularInline):
    """Inline display of registered passkeys on the User admin page."""

    model = PasskeyCredential
    extra = 0
    readonly_fields = [
        "name",
        "device_type",
        "backed_up",
        "aaguid",
        "last_used_at",
        "created_at",
    ]
    fields = [
        "name",
        "device_type",
        "backed_up",
        "aaguid",
        "last_used_at",
        "created_at",
    ]
    verbose_name = "Passkey"
    can_delete = True


class SnowdeskUserAdmin(_BaseUserAdmin):
    """Custom UserAdmin that exposes passkeys and erases through the service.

    Passkeys and the Account identity profile are both keyed to auth.User,
    so both inlines belong here.

    Deleting a user from here erases the person exactly as ``AccountAdmin``
    and ``accounts.views.delete_account`` do: both delete hooks route through
    ``apps.accounts.services.deletion.erase_account`` (SNOW-1174). Without
    the overrides the inherited delete let the ``CASCADE`` take the user's
    favourites, trips and field reports in bulk and strand the anonymous
    ``Location`` each one minted — exact coordinates referenced by nothing —
    along with the sign-up ``RequestLog`` row.
    """

    inlines = [AccountInline, PasskeyCredentialInline]

    def delete_model(self, request: HttpRequest, obj: "UserType") -> None:
        """Erase the user through the shared deletion service.

        A user with no ``Account`` profile (a staff superuser) is erased
        too; ``getattr`` returns None because Django's
        ``RelatedObjectDoesNotExist`` subclasses ``AttributeError``.

        Args:
            request: The admin request performing the delete.
            obj: The User being deleted.

        """
        logger.info("Admin erasing user pk=%s", obj.pk)
        erase_account(obj, getattr(obj, "account", None))

    def delete_queryset(
        self, request: HttpRequest, queryset: "QuerySet[UserType]"
    ) -> None:
        """Erase each selected user through the shared deletion service.

        The admin's bulk delete action calls this instead of ``delete_model``,
        and a ``queryset.delete()`` here would skip the cleanup for every row
        at once — the same gap as the single-object path, multiplied. The
        loop runs in one transaction so a failure part-way leaves every
        selected user in place rather than some erased and some not.

        Args:
            request: The admin request performing the delete.
            queryset: The selected User rows.

        """
        with transaction.atomic():
            for user in queryset.select_related("account"):
                logger.info("Admin erasing user pk=%s (bulk)", user.pk)
                erase_account(user, getattr(user, "account", None))


# Replace the default UserAdmin with our custom one so passkeys are visible.
admin.site.unregister(User)
admin.site.register(User, SnowdeskUserAdmin)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    """Admin view for Account (identity profile linked to auth.User).

    Deleting from here erases the person, not just the profile row: both
    delete hooks route through
    ``apps.accounts.services.deletion.erase_account``, the same service
    ``accounts.views.delete_account`` uses. Without the overrides an admin
    delete removed the ``Account`` and left the ``auth.User`` signed-in-able,
    the favourites' minted Locations orphaned, and the sign-up ``RequestLog``
    row — the one holding an IP address, city and coordinates — behind.
    """

    list_display = [
        "account_email",
        "display_name",
        "is_verified",
        "verified_at",
        "notify_when",
        "time_zone",
        "acquisition_request",
        "created_at",
    ]
    list_filter = ["is_verified", "notify_when", "alert_email"]
    list_select_related = ["user", "acquisition_request"]
    search_fields = ["user__email", "display_name"]
    ordering = ["-created_at"]
    readonly_fields = [
        "user",
        "uuid",
        "is_verified",
        "verified_at",
        "acquisition_request",
        "created_at",
        "updated_at",
    ]

    @admin.display(description="Email")
    def account_email(self, obj: Account) -> str:
        """Return the linked User's email address."""
        return obj.user.email

    def delete_model(self, request: HttpRequest, obj: Account) -> None:
        """Erase the account through the shared deletion service.

        Args:
            request: The admin request performing the delete.
            obj: The Account being deleted.

        """
        logger.info("Admin erasing account pk=%s", obj.pk)
        erase_account(obj.user, obj)

    def delete_queryset(
        self, request: HttpRequest, queryset: QuerySet[Account]
    ) -> None:
        """Erase each selected account through the shared deletion service.

        The admin's bulk delete action calls this instead of ``delete_model``,
        and a ``queryset.delete()`` here would skip the cleanup for every row
        at once — the same gap as the single-object path, multiplied.

        Args:
            request: The admin request performing the delete.
            queryset: The selected Account rows.

        """
        for account in queryset.select_related("user"):
            logger.info("Admin erasing account pk=%s (bulk)", account.pk)
            erase_account(account.user, account)


@admin.register(PasskeyCredential)
class PasskeyCredentialAdmin(admin.ModelAdmin):
    """Admin view for PasskeyCredential."""

    list_display = [
        "user",
        "name",
        "device_type",
        "backed_up",
        "last_used_at",
        "created_at",
    ]
    list_filter = ["device_type", "backed_up"]
    list_select_related = ["user"]
    search_fields = ["user__email", "name"]
    readonly_fields = [
        "uuid",
        "credential_id",
        "public_key",
        "aaguid",
        "created_at",
        "updated_at",
    ]


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    """Admin view for PushSubscription (Web Push).

    Read-only inspection view — rows are created by the JS register flow on
    the ``/_push-demo/`` staff page, not via the admin add form. All fields
    are readonly so the admin is purely a diagnostic surface.
    """

    list_display = ["endpoint", "account", "mechanism", "created_at", "last_used_at"]
    list_filter = ["created_at", "inactive_at", "retired_reason"]
    list_select_related = ["account", "account__user"]
    ordering = ["-created_at"]
    readonly_fields = [
        "uuid",
        "account",
        "endpoint",
        "p256dh",
        "auth",
        "user_agent",
        "last_used_at",
        "mechanism",
        "inactive_at",
        "retired_reason",
        "confirmed_at",
        "unconfirmed_pushes",
        "unconfirmed_since",
        "retired_notice_sent_at",
        "created_at",
        "updated_at",
    ]
