"""
tests/suunto/test_services.py — Connecting, disconnecting and sending (SNOW-1535).

The client is a mock throughout: what is asserted is what the service asks
it to do — the document it uploads, when it refreshes, how many times it
retries — and what happens to the stored connection after each outcome.

SNOW-1652: connect turns the workout import on and sets import_since; a
username another reader holds moves to the one connecting; the switch,
turned back on, counts from then; with_fresh_token runs any call under the
same refresh rules; a refresh never takes a username another connection
holds, but still saves its tokens.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.routes.services.gpx_export import build_gpx
from apps.suunto import services
from apps.suunto.client import (
    SuuntoAuthExpired,
    SuuntoClient,
    SuuntoError,
    SuuntoTokens,
)
from apps.suunto.models import SuuntoConnection
from tests.factories import RouteFactory, UserFactory
from tests.suunto.factories import SuuntoConnectionFactory


def _tokens(access: str = "new-access", username: str = "") -> SuuntoTokens:
    """Return tokens as a refresh would."""
    return SuuntoTokens(
        access_token=access,
        refresh_token="new-refresh",
        expires_at=timezone.now() + timedelta(hours=1),
        username=username,
    )


def _client() -> MagicMock:
    """Return a mock client whose import succeeds."""
    client = MagicMock(spec=SuuntoClient)
    client.import_route.return_value = {"id": "r1"}
    return client


@pytest.mark.django_db
class TestSuuntoEnabled:
    """The flag check the route menu and the views share."""

    def test_follows_the_flag(self, rf: Any) -> None:
        from waffle.testutils import override_flag

        request = rf.get("/")
        request.user = AnonymousUser()
        with override_flag("suunto_route_sync", active=True):
            assert services.suunto_enabled(request) is True
        with override_flag("suunto_route_sync", active=False):
            assert services.suunto_enabled(request) is False


@pytest.mark.django_db
class TestHasConnection:
    """The route menu's question."""

    def test_true_with_a_connection(self) -> None:
        assert services.has_connection(SuuntoConnectionFactory.create().user)

    def test_false_without(self) -> None:
        assert not services.has_connection(UserFactory.create())

    def test_false_for_anonymous(self) -> None:
        assert not services.has_connection(AnonymousUser())


@pytest.mark.django_db
class TestConnect:
    """The callback's write: one row per reader, replaced on reconnect."""

    def test_creates_a_connection(self) -> None:
        user = UserFactory.create()
        connection = services.connect(user, _tokens("acc", "hugo.rb"))
        connection.refresh_from_db()
        assert connection.user == user
        assert connection.access_token == "acc"
        assert connection.refresh_token == "new-refresh"
        assert connection.username == "hugo.rb"

    def test_reconnecting_replaces_the_tokens(self) -> None:
        existing = SuuntoConnectionFactory.create()
        services.connect(existing.user, _tokens("fresh", "other.name"))
        assert SuuntoConnection.objects.count() == 1
        existing.refresh_from_db()
        assert existing.access_token == "fresh"
        assert existing.username == "other.name"


@pytest.mark.django_db
class TestConnectTurnsTheImportOn:
    """SNOW-1652: the switch is on from connect, counting from then."""

    def test_the_switch_is_on_and_counts_from_now(self) -> None:
        before = timezone.now()
        connection = services.connect(UserFactory.create(), _tokens("a", "hugo"))
        connection.refresh_from_db()
        assert connection.import_enabled is True
        assert connection.import_since is not None
        assert before <= connection.import_since <= timezone.now()

    def test_a_username_another_reader_holds_moves_to_this_one(self) -> None:
        theirs = SuuntoConnectionFactory.create(username="hugo860611")
        reader = UserFactory.create()

        mine = services.connect(reader, _tokens("a", "hugo860611"))

        assert not SuuntoConnection.objects.filter(pk=theirs.pk).exists()
        assert list(
            SuuntoConnection.objects.filter(username="hugo860611").values_list(
                "pk", flat=True
            )
        ) == [mine.pk]

    def test_a_blank_username_takes_nothing(self) -> None:
        other = SuuntoConnectionFactory.create(username="")
        services.connect(UserFactory.create(), _tokens("a", ""))
        assert SuuntoConnection.objects.filter(pk=other.pk).exists()


@pytest.mark.django_db
class TestSetImportEnabled:
    """SNOW-1652: the "Bring in my tours" switch."""

    def test_off_keeps_import_since(self) -> None:
        since = timezone.now() - timedelta(days=3)
        connection = SuuntoConnectionFactory.create(
            import_enabled=True, import_since=since
        )
        services.set_import_enabled(connection, False)
        connection.refresh_from_db()
        assert connection.import_enabled is False
        assert connection.import_since == since

    def test_back_on_counts_from_now(self) -> None:
        since = timezone.now() - timedelta(days=3)
        connection = SuuntoConnectionFactory.create(
            import_enabled=False, import_since=since
        )
        services.set_import_enabled(connection, True)
        connection.refresh_from_db()
        assert connection.import_enabled is True
        assert connection.import_since is not None
        assert connection.import_since > since

    def test_on_while_on_keeps_import_since(self) -> None:
        since = timezone.now() - timedelta(days=3)
        connection = SuuntoConnectionFactory.create(
            import_enabled=True, import_since=since
        )
        services.set_import_enabled(connection, True)
        connection.refresh_from_db()
        assert connection.import_since == since


@pytest.mark.django_db
class TestWithFreshToken:
    """SNOW-1652: any call runs under the send's refresh rules."""

    def test_passes_the_live_token_and_returns_the_answer(self) -> None:
        connection = SuuntoConnectionFactory.create(access="live")
        client = MagicMock(spec=SuuntoClient)

        answer = services.with_fresh_token(
            connection, lambda access: f"called with {access}", client=client
        )

        assert answer == "called with live"
        client.refresh.assert_not_called()

    def test_a_401_refreshes_once_then_retries(self) -> None:
        connection = SuuntoConnectionFactory.create(access="old")
        client = MagicMock(spec=SuuntoClient)
        client.refresh.return_value = _tokens("new")
        seen: list[str] = []

        def call(access: str) -> str:
            seen.append(access)
            if access == "old":
                raise SuuntoAuthExpired("401", 401)
            return "ok"

        assert services.with_fresh_token(connection, call, client=client) == "ok"
        assert seen == ["old", "new"]

    def test_a_second_401_removes_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create()
        client = MagicMock(spec=SuuntoClient)
        client.refresh.return_value = _tokens("new")

        def call(access: str) -> str:
            raise SuuntoAuthExpired("401", 401)

        with pytest.raises(SuuntoAuthExpired):
            services.with_fresh_token(connection, call, client=client, what="export")
        assert not SuuntoConnection.objects.filter(pk=connection.pk).exists()


@pytest.mark.django_db
class TestDisconnect:
    """Revoke at Suunto, then delete — whatever Suunto says."""

    def test_deauthorizes_and_deletes(self) -> None:
        connection = SuuntoConnectionFactory.create(access="acc")
        client = _client()
        services.disconnect(connection, client)
        client.deauthorize.assert_called_once_with("acc")
        assert not SuuntoConnection.objects.exists()

    def test_an_unreadable_token_still_deletes(self, settings: Settings) -> None:
        connection = SuuntoConnectionFactory.create()
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "rotated"
        client = _client()
        services.disconnect(connection, client)
        client.deauthorize.assert_not_called()
        assert not SuuntoConnection.objects.exists()


@pytest.mark.django_db
class TestTheDocumentSent:
    """The body is Download GPX's file, under the route's own name."""

    def test_the_body_equals_build_gpx(self) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user, name="Schwarzhorn")
        client = _client()

        services.send_route(connection, route, client)

        sent = client.import_route.call_args.args[1]
        assert sent == build_gpx(route)
        assert "<name>Schwarzhorn</name>" in sent

    def test_the_metadata_name_is_the_routes_own(self) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user, name="Piz <Kesch> & co")
        client = _client()

        services.send_route(connection, route, client)

        sent = client.import_route.call_args.args[1]
        metadata = sent[sent.index("<metadata>") : sent.index("</metadata>")]
        assert "<name>Piz &lt;Kesch&gt; &amp; co</name>" in metadata

    def test_an_unnamed_upload_carries_its_file_name(self) -> None:
        route = RouteFactory.create(name="", source_filename="wildstrubel.gpx")
        assert "<name>wildstrubel.gpx</name>" in services.suunto_gpx(route)

    def test_an_untitled_route_is_named_as_snowdesk_shows_it(self) -> None:
        route = RouteFactory.create(name="", source_filename="")
        sent = services.suunto_gpx(route)
        assert sent.count("<name>Untitled route</name>") == 2
        assert f"route-{route.uuid}</name>" not in sent
        # Download GPX keeps its own fallback.
        assert f"<name>route-{route.uuid}</name>" in build_gpx(route)


@pytest.mark.django_db
class TestSendOutcomes:
    """Refresh when due, refresh once on a 401, and what each failure costs."""

    def test_a_live_token_is_used_as_is(self) -> None:
        connection = SuuntoConnectionFactory.create(access="live")
        client = _client()

        assert services.send_route(connection, RouteFactory.create(), client) == {
            "id": "r1"
        }

        client.refresh.assert_not_called()
        assert client.import_route.call_args.args[0] == "live"

    def test_an_expired_token_is_refreshed_first_and_saved(self) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1), refresh="old-refresh"
        )
        client = _client()
        client.refresh.return_value = _tokens("refreshed", "renamed")

        services.send_route(connection, RouteFactory.create(), client)

        client.refresh.assert_called_once_with("old-refresh")
        assert client.import_route.call_args.args[0] == "refreshed"
        connection.refresh_from_db()
        assert connection.access_token == "refreshed"
        assert connection.refresh_token == "new-refresh"
        assert connection.username == "renamed"
        assert not connection.is_expired

    def test_a_refresh_naming_another_readers_username_keeps_this_one(
        self,
    ) -> None:
        """The tokens are saved; the name stays, so no IntegrityError."""
        theirs = SuuntoConnectionFactory.create(username="hugo860611")
        connection = SuuntoConnectionFactory.create(
            username="mine",
            expires_at=timezone.now() - timedelta(minutes=1),
            refresh="old-refresh",
        )
        client = _client()
        client.refresh.return_value = _tokens("refreshed", "hugo860611")

        services.send_route(connection, RouteFactory.create(), client)

        connection.refresh_from_db()
        theirs.refresh_from_db()
        assert connection.access_token == "refreshed"
        assert connection.refresh_token == "new-refresh"
        assert connection.username == "mine"
        assert theirs.username == "hugo860611"

    def test_a_refresh_with_no_username_keeps_the_old_one(self) -> None:
        connection = SuuntoConnectionFactory.create(
            username="mine", expires_at=timezone.now() - timedelta(minutes=1)
        )
        client = _client()
        client.refresh.return_value = _tokens("refreshed", "")

        services.send_route(connection, RouteFactory.create(), client)

        connection.refresh_from_db()
        assert connection.access_token == "refreshed"
        assert connection.username == "mine"

    def test_a_401_refreshes_once_and_retries_once(self) -> None:
        connection = SuuntoConnectionFactory.create(access="stale")
        client = _client()
        client.import_route.side_effect = [SuuntoAuthExpired("401"), {"id": "r2"}]
        client.refresh.return_value = _tokens("fresh")

        assert services.send_route(connection, RouteFactory.create(), client) == {
            "id": "r2"
        }

        assert client.refresh.call_count == 1
        assert [c.args[0] for c in client.import_route.call_args_list] == [
            "stale",
            "fresh",
        ]
        connection.refresh_from_db()
        assert connection.access_token == "fresh"

    def test_a_second_401_deletes_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create()
        client = _client()
        client.import_route.side_effect = SuuntoAuthExpired("401")
        client.refresh.return_value = _tokens()

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), client)

        assert client.refresh.call_count == 1
        assert client.import_route.call_count == 2
        assert not SuuntoConnection.objects.exists()

    def test_a_401_after_a_refresh_does_not_refresh_again(self) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        client = _client()
        client.refresh.return_value = _tokens()
        client.import_route.side_effect = SuuntoAuthExpired("401")

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), client)

        assert client.refresh.call_count == 1
        assert client.import_route.call_count == 1
        assert not SuuntoConnection.objects.exists()

    def test_a_refresh_done_meanwhile_is_reused(self) -> None:
        # Another send refreshed the row after this one loaded it: the
        # stored refresh token differs, so this send uses the new access
        # token rather than spend the rotated refresh token again.
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        other = SuuntoConnection.objects.get(pk=connection.pk)
        other.access_token = "theirs"
        other.refresh_token = "rotated"
        other.expires_at = timezone.now() + timedelta(hours=1)
        other.save()
        client = _client()

        services.send_route(connection, RouteFactory.create(), client)

        client.refresh.assert_not_called()
        assert client.import_route.call_args.args[0] == "theirs"
        assert SuuntoConnection.objects.exists()

    def test_a_connection_removed_meanwhile_is_expired(self) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        SuuntoConnection.objects.filter(pk=connection.pk).delete()
        client = _client()

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), client)

        client.refresh.assert_not_called()

    def test_a_refused_refresh_deletes_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        client = _client()
        client.refresh.side_effect = SuuntoAuthExpired("invalid_grant", 400)

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), client)

        client.import_route.assert_not_called()
        assert not SuuntoConnection.objects.exists()

    def test_an_unreachable_refresh_keeps_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        client = _client()
        client.refresh.side_effect = SuuntoError("timeout")

        with pytest.raises(SuuntoError) as caught:
            services.send_route(connection, RouteFactory.create(), client)

        assert not isinstance(caught.value, SuuntoAuthExpired)
        assert SuuntoConnection.objects.exists()

    def test_a_refused_upload_keeps_the_connection(self) -> None:
        connection = SuuntoConnectionFactory.create()
        client = _client()
        client.import_route.side_effect = SuuntoError("500", 500)

        with pytest.raises(SuuntoError):
            services.send_route(connection, RouteFactory.create(), client)

        client.refresh.assert_not_called()
        assert SuuntoConnection.objects.exists()

    def test_an_unreadable_access_token_deletes_the_connection(
        self, settings: Settings
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "rotated"

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), _client())

        assert not SuuntoConnection.objects.exists()

    def test_an_unreadable_refresh_token_deletes_the_connection(
        self, settings: Settings
    ) -> None:
        connection = SuuntoConnectionFactory.create(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "rotated"
        client = _client()

        with pytest.raises(SuuntoAuthExpired):
            services.send_route(connection, RouteFactory.create(), client)

        client.refresh.assert_not_called()
        assert not SuuntoConnection.objects.exists()
