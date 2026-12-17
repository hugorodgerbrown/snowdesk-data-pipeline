"""
tests/suunto/test_admin.py — SuuntoConnectionAdmin never shows a token (SNOW-1535).

The token columns are absent from every admin view and every rendered page.
The workout ledger (SNOW-1652) is registered read-only and its pages render.
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.suunto.admin import SuuntoConnectionAdmin, SuuntoImportedWorkoutAdmin
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from tests.factories import UserFactory
from tests.suunto.factories import (
    SuuntoConnectionFactory,
    SuuntoImportedWorkoutFactory,
)

_TOKEN_FIELDS = {"access_token_encrypted", "refresh_token_encrypted"}


class TestRegistration:
    """The model is registered with its own admin class."""

    def test_registered_with_suunto_connection_admin(self) -> None:
        assert isinstance(admin.site._registry[SuuntoConnection], SuuntoConnectionAdmin)

    def test_no_view_names_a_token_field(self) -> None:
        registered = admin.site._registry[SuuntoConnection]
        for names in (
            registered.list_display,
            registered.fields,
            registered.readonly_fields,
            registered.search_fields,
        ):
            assert not _TOKEN_FIELDS & {str(name) for name in names or ()}

    def test_no_add_and_no_change(self) -> None:
        registered = admin.site._registry[SuuntoConnection]
        request = RequestFactory().get("/")
        assert registered.has_add_permission(request) is False
        assert registered.has_change_permission(request) is False


@pytest.mark.django_db
class TestPages:
    """The rendered pages carry no token, plain or encrypted."""

    def test_changelist_and_change_page_show_no_token(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(
            username="hugo.rb", access="plain-access", refresh="plain-refresh"
        )
        client.force_login(UserFactory.create(is_superuser=True))

        listing = client.get(
            reverse("admin:suunto_suuntoconnection_changelist")
        ).content.decode()
        change = client.get(
            reverse("admin:suunto_suuntoconnection_change", args=[connection.pk])
        ).content.decode()

        assert "hugo.rb" in listing
        for body in (listing, change):
            assert "plain-access" not in body
            assert "plain-refresh" not in body
            assert connection.access_token_encrypted not in body
            assert connection.refresh_token_encrypted not in body


class TestLedgerRegistration:
    """SNOW-1652: the ledger has its own read-only admin."""

    def test_registered_with_its_admin(self) -> None:
        assert isinstance(
            admin.site._registry[SuuntoImportedWorkout], SuuntoImportedWorkoutAdmin
        )

    def test_no_add_and_no_change(self) -> None:
        registered = admin.site._registry[SuuntoImportedWorkout]
        request = RequestFactory().get("/")
        assert registered.has_add_permission(request) is False
        assert registered.has_change_permission(request) is False


@pytest.mark.django_db
class TestLedgerPages:
    """SNOW-1652: the ledger's pages render for staff."""

    def test_changelist_and_change_page(self, client: Client) -> None:
        row = SuuntoImportedWorkoutFactory.create(workout_key="wk-1")
        client.force_login(UserFactory.create(is_superuser=True))

        listing = client.get(reverse("admin:suunto_suuntoimportedworkout_changelist"))
        change = client.get(
            reverse("admin:suunto_suuntoimportedworkout_change", args=[row.pk])
        )

        assert listing.status_code == 200
        assert "wk-1" in listing.content.decode()
        assert change.status_code == 200
