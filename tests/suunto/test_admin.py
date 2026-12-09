"""
tests/suunto/test_admin.py — SuuntoConnectionAdmin never shows a token (SNOW-1535).

The token columns are absent from every admin view and every rendered page.
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.suunto.admin import SuuntoConnectionAdmin
from apps.suunto.models import SuuntoConnection
from tests.factories import UserFactory
from tests.suunto.factories import SuuntoConnectionFactory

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
