"""
tests/suunto/test_models.py — The SuuntoConnection model (SNOW-1535).

The model kit (queryset, ``to_string``, ordering) and the encryption round
trip: a token goes in through the property and is stored as ciphertext.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError
from django.utils import timezone

from apps.suunto.models import SuuntoConnection
from tests.factories import UserFactory
from tests.suunto.factories import SuuntoConnectionFactory


@pytest.mark.django_db
class TestTokens:
    """Tokens are encrypted at rest and readable through the properties."""

    def test_the_tokens_round_trip(self) -> None:
        connection = SuuntoConnectionFactory.create(access="acc", refresh="ref")
        connection.refresh_from_db()
        assert connection.access_token == "acc"
        assert connection.refresh_token == "ref"

    def test_the_stored_value_is_not_the_plain_token(self) -> None:
        connection = SuuntoConnectionFactory.create(access="acc-123", refresh="r-9")
        row = SuuntoConnection.objects.values(
            "access_token_encrypted", "refresh_token_encrypted"
        ).get(pk=connection.pk)
        assert "acc-123" not in row["access_token_encrypted"]
        assert "r-9" not in row["refresh_token_encrypted"]

    def test_the_setters_encrypt(self) -> None:
        connection = SuuntoConnectionFactory.create()
        connection.access_token = "new-access"
        connection.refresh_token = "new-refresh"
        assert connection.access_token_encrypted != "new-access"
        assert connection.access_token == "new-access"
        assert connection.refresh_token == "new-refresh"


@pytest.mark.django_db
class TestModelKit:
    """Queryset, string form, ordering and the one-per-user rule."""

    def test_for_user_returns_only_that_users_connection(self) -> None:
        mine = SuuntoConnectionFactory.create()
        SuuntoConnectionFactory.create()
        assert list(SuuntoConnection.objects.for_user(mine.user)) == [mine]

    def test_for_user_matches_nothing_for_an_anonymous_user(self) -> None:
        SuuntoConnectionFactory.create()
        assert not SuuntoConnection.objects.for_user(AnonymousUser()).exists()

    def test_to_string_names_the_user_and_username_and_no_token(self) -> None:
        connection = SuuntoConnectionFactory.create(
            username="hugo.rb", access="secret-access"
        )
        text = str(connection)
        assert text == connection.to_string()
        assert text == f"SuuntoConnection({connection.user_id}, hugo.rb)"
        assert "secret-access" not in text

    def test_to_string_without_a_username(self) -> None:
        connection = SuuntoConnectionFactory.create(username="")
        assert connection.to_string().endswith(", ?)")

    def test_ordering_is_newest_first(self) -> None:
        assert SuuntoConnection._meta.ordering == ["-created_at"]

    def test_a_user_has_at_most_one_connection(self) -> None:
        user = UserFactory.create()
        SuuntoConnectionFactory.create(user=user)
        with pytest.raises(IntegrityError):
            SuuntoConnectionFactory.create(user=user)

    def test_is_expired_follows_expires_at(self) -> None:
        live = SuuntoConnectionFactory.create()
        dead = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        assert not live.is_expired
        assert dead.is_expired

    def test_deleting_the_user_deletes_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create()
        connection.user.delete()
        assert not SuuntoConnection.objects.exists()
