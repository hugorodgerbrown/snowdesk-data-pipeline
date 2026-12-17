"""
tests/accounts/test_views.py — Tests for accounts views.

Covers:
  account_view        — valid token verifies an unverified account; redirects
                        to manage with ?just_confirmed=1; idempotent on
                        re-click; bad/expired token → 400; an inactive user
                        gets the link-expired 400 on GET and POST with no
                        session, no verify and no analytics (SNOW-1167).
  delete_account      — hard-deletes account; clears session; HX-Redirect to
                        /account/deleted/; no session → 403; non-HTMX → 400;
                        sweeps the Location a deleted favourite was the last
                        referent of, while leaving shared and curated
                        locations alone.
  account_deleted_view — GET renders the account-deleted page (SNOW-875).
  time_zone_view      — settings select shows the saved zone (Zurich when
                        blank), any valid zone; a POST saves and redirects,
                        invalid input is a 400 changing nothing; the fetch
                        contract's set/auto/decline 204s and 400s; anonymous
                        requests redirect (SNOW-1551).
  caplog regression   — plaintext emails never appear in log output; pk=/masked
                        forms appear instead; covers account_view,
                        sign_in_view POST and delete_account (SNOW-311).
"""

import re
import time
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any
from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from freezegun import freeze_time
from waffle.testutils import override_flag

from apps.accounts.models import Account
from apps.accounts.services.token import (
    SALT_ACCOUNT_ACCESS,
    SALT_EMAIL_VERIFICATION,
    generate_token,
)
from apps.favourites.models import Favourite
from apps.locations.models import Location
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    UserFactory,
)
from tests.suunto.factories import SuuntoConnectionFactory

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_HTMX_HEADERS: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


_TOKEN_BACKEND = "apps.accounts.backends.TokenBackend"


def _make_session_client(account: Account) -> Client:
    """Return a test client logged in as the account's User via Django auth."""
    client = Client()
    client.force_login(account.user, backend=_TOKEN_BACKEND)
    return client


def _valid_account_token(email: str) -> str:
    """Generate a fresh, valid account-access token."""
    return generate_token(email, salt=SALT_ACCOUNT_ACCESS)


# ---------------------------------------------------------------------------
# sign_in_view — RequestLog wiring (SNOW-277)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSignInViewRequestLog:
    """Tests for RequestLog capture in sign_in_view."""

    def test_sign_in_requested_includes_country_code(self) -> None:
        """sign_in_requested event includes country_code when non-empty."""
        from unittest.mock import patch

        from apps.bulletins.services.geoip import GeoLookup

        AccountFactory.create(user__email="signin@example.com")
        fake_geo = GeoLookup(
            country="IT",
            subdivision="",
            city="",
            latitude=None,
            longitude=None,
            accuracy_radius_km=None,
        )
        with (
            patch("apps.bulletins.services.geoip.geo_lookup", return_value=fake_geo),
            patch("apps.accounts.views.analytics.track") as mock_track,
        ):
            Client().post(
                reverse("accounts:sign_in"),
                data={"email": "signin@example.com"},
            )

        calls = {c.args[0]: c for c in mock_track.call_args_list}
        assert "sign_in_requested" in calls
        props = calls["sign_in_requested"].args[2]
        assert props.get("country_code") == "IT"

    def test_sign_in_requested_omits_country_code_when_empty(self) -> None:
        """sign_in_requested omits country_code when geo lookup returns None."""
        from unittest.mock import patch

        AccountFactory.create(user__email="signin2@example.com")
        with (
            patch("apps.bulletins.services.geoip.geo_lookup", return_value=None),
            patch("apps.accounts.views.analytics.track") as mock_track,
        ):
            Client().post(
                reverse("accounts:sign_in"),
                data={"email": "signin2@example.com"},
            )

        calls = {c.args[0]: c for c in mock_track.call_args_list}
        props = calls["sign_in_requested"].args[2]
        assert "country_code" not in props


# ---------------------------------------------------------------------------
# account_view
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestAccountView:
    """Tests for the account_view."""

    def test_get_renders_confirm_page_without_activating(self) -> None:
        """SNOW-439: GET renders the confirm page and does NOT verify on its own."""
        AccountFactory.create(user__email="pending@example.com", is_verified=False)
        token = _valid_account_token("pending@example.com")
        client = Client()
        response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 200
        # A POST form is present (the actual sign-in action).
        assert b"<form" in response.content
        assert b'method="post"' in response.content
        # No state change.
        acc = Account.objects.get(user__email="pending@example.com")
        assert not acc.is_verified
        assert acc.verified_at is None

    def test_get_does_not_log_in(self) -> None:
        """SNOW-439: no session is established on GET (no GET-verb account access)."""
        AccountFactory.create(user__email="pending@example.com", is_verified=False)
        token = _valid_account_token("pending@example.com")
        client = Client()
        client.get(reverse("accounts:account", kwargs={"token": token}))
        assert client.session.get("_auth_user_id") is None

    def test_get_confirm_page_sets_same_origin_referrer(self) -> None:
        """SNOW-438: the confirm page carries a same-origin policy so its POST passes CSRF."""
        AccountFactory.create(user__email="pending@example.com", is_verified=False)
        token = _valid_account_token("pending@example.com")
        client = Client()
        response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response["Referrer-Policy"] == "same-origin"

    def test_post_activates_pending_subscriber(self) -> None:
        """POST from the confirm page verifies the unverified account."""
        AccountFactory.create(user__email="pending@example.com", is_verified=False)
        token = _valid_account_token("pending@example.com")
        client = Client()
        client.post(reverse("accounts:account", kwargs={"token": token}))
        acc = Account.objects.get(user__email="pending@example.com")
        assert acc.is_verified
        assert acc.verified_at is not None

    def test_post_redirects_to_the_map_with_the_pins_sheet(self) -> None:
        """Successful POST lands on the map, pins sheet open (SNOW-802)."""
        AccountFactory.create(user__email="redirect@example.com", is_verified=False)
        token = _valid_account_token("redirect@example.com")
        client = Client()
        response = client.post(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 302
        assert response["Location"] == "/map/?panel=favourites"

    def test_post_sets_confirmed_at_with_timezone(self) -> None:
        """verified_at timestamp has tzinfo set."""
        AccountFactory.create(user__email="tz@example.com", is_verified=False)
        token = _valid_account_token("tz@example.com")
        client = Client()
        client.post(reverse("accounts:account", kwargs={"token": token}))
        acc = Account.objects.get(user__email="tz@example.com")
        assert acc.verified_at is not None
        assert acc.verified_at.tzinfo is not None

    def test_post_sets_session(self) -> None:
        """Django auth session is established after a successful POST."""
        AccountFactory.create(user__email="session@example.com", is_verified=False)
        token = _valid_account_token("session@example.com")
        client = Client()
        client.post(reverse("accounts:account", kwargs={"token": token}))
        acc = Account.objects.get(user__email="session@example.com")
        assert client.session.get("_auth_user_id") == str(acc.user_id)

    def test_post_idempotent_on_re_click_does_not_re_stamp_confirmed_at(self) -> None:
        """Re-POSTing for an already-verified account does not re-stamp verified_at."""
        acc = AccountFactory.create(user__email="active@example.com", is_verified=True)
        acc.verified_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
        acc.save(update_fields=["verified_at"])

        token = _valid_account_token("active@example.com")
        client = Client()
        response = client.post(reverse("accounts:account", kwargs={"token": token}))
        # Still redirects, not an error
        assert response.status_code == 302

        acc.refresh_from_db()
        assert acc.verified_at == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    def test_post_active_subscriber_re_click_also_redirects(self) -> None:
        """Verified account POSTing the link again still gets redirected to manage."""
        acc = AccountFactory.create(user__email="active2@example.com", is_verified=True)
        acc.verified_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
        acc.save(update_fields=["verified_at"])
        token = _valid_account_token("active2@example.com")
        client = Client()
        response = client.post(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 302
        assert response["Location"] == "/map/?panel=favourites"

    def test_get_expired_token_returns_400(self) -> None:
        """Expired token renders link_expired.html with status 400 on GET."""
        with freeze_time("2026-01-01T00:00:00Z"):
            token = _valid_account_token("expired@example.com")
        future = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC) + timedelta(
            seconds=settings.ACCOUNT_TOKEN_MAX_AGE + 1
        )
        with freeze_time(future):
            client = Client()
            response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400
        assert b"expired" in response.content.lower()

    def test_get_garbage_token_returns_400(self) -> None:
        """Garbage token string returns 400 on GET."""
        client = Client()
        response = client.get(
            reverse("accounts:account", kwargs={"token": "garbage-token"})
        )
        assert response.status_code == 400

    def test_post_garbage_token_returns_400(self) -> None:
        """Garbage token string returns 400 on POST — no activation path is reached."""
        client = Client()
        response = client.post(
            reverse("accounts:account", kwargs={"token": "garbage-token"})
        )
        assert response.status_code == 400

    def test_valid_token_unknown_email_returns_400(self) -> None:
        """Valid token for a deleted account returns 400."""
        token = _valid_account_token("ghost@example.com")
        client = Client()
        response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400

    def test_post_valid_token_unknown_email_returns_400(self) -> None:
        """A POST with a valid token for a deleted account also returns 400.

        The unknown-account branch runs before the GET/POST dispatch, so
        POST cannot reach an activation path for a token whose account no
        longer exists — this pins that guarantee against a future reordering.
        """
        token = _valid_account_token("ghost@example.com")
        client = Client()
        response = client.post(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400

    def test_verification_token_at_account_endpoint_returns_400(self) -> None:
        """An email-verification token must not be accepted at the account endpoint."""
        token = generate_token("ghost@example.com", salt=SALT_EMAIL_VERIFICATION)
        client = Client()
        response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400


@pytest.mark.django_db
class TestAccountViewInactiveUser:
    """SNOW-1167: a magic link never signs in an is_active=False user."""

    def _inactive_account(self) -> Account:
        """Create an unverified account whose user is deactivated."""
        return AccountFactory.create(
            user__email="disabled@example.com",
            user__is_active=False,
            is_verified=False,
        )

    def test_get_returns_link_expired(self) -> None:
        """GET answers the link-expired 400 instead of the confirm page."""
        self._inactive_account()
        token = _valid_account_token("disabled@example.com")
        client = Client()
        response = client.get(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400
        assert "accounts/link_expired.html" in [t.name for t in response.templates]
        assert client.session.get("_auth_user_id") is None

    def test_post_returns_link_expired_without_side_effects(self) -> None:
        """POST signs nobody in, leaves the Account unverified, tracks nothing."""
        account = self._inactive_account()
        token = _valid_account_token("disabled@example.com")
        client = Client()
        with patch("apps.accounts.views.analytics.track") as mock_track:
            response = client.post(reverse("accounts:account", kwargs={"token": token}))
        assert response.status_code == 400
        assert "accounts/link_expired.html" in [t.name for t in response.templates]
        assert client.session.get("_auth_user_id") is None
        account.refresh_from_db()
        assert account.is_verified is False
        assert account.verified_at is None
        mock_track.assert_not_called()


# ---------------------------------------------------------------------------
# hub_view (unauthenticated)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSignInView:
    """Tests for the dedicated sign_in_view."""

    def test_get_returns_200_with_email_form(self) -> None:
        """GET renders the email entry form."""
        client = Client()
        response = client.get(reverse("accounts:sign_in"))
        assert response.status_code == 200
        assert b"email" in response.content.lower()

    @override_settings(SITE_ENVIRONMENT="production")
    def test_is_never_indexed(self) -> None:
        """Even on production the sign-in page is noindex (SNOW-1587)."""
        response = Client().get(reverse("accounts:sign_in"))
        head = response.content.decode().split("</head>")[0]
        assert '<meta name="robots" content="noindex, nofollow">' in head

    @override_settings(SITE_ENVIRONMENT="production")
    def test_its_links_never_nest_the_page(self) -> None:
        """Sign-in and feedback links on the page name its ``next`` (SNOW-1587)."""
        response = Client().get(
            reverse("accounts:sign_in"), {"next": "/resorts/saas-fee/"}
        )
        html = response.content.decode()
        assert "next=/account/sign-in/" not in html
        assert "from=%2Faccount%2Fsign-in%2F" not in html
        assert "from=%2Fresorts%2Fsaas-fee%2F" in html

    def test_authenticated_get_redirects_to_the_map(self) -> None:
        """Authenticated account hitting sign-in is redirected to manage."""
        account = AccountFactory.create()
        client = _make_session_client(account)
        response = client.get(reverse("accounts:sign_in"))
        assert response.status_code == 302
        assert response["Location"] == reverse("public:map")

    def test_post_known_email_sends_account_access_email(self) -> None:
        """Known email on POST → account access email sent."""
        AccountFactory.create(user__email="known@example.com")
        client = Client()
        response = client.post(
            reverse("accounts:sign_in"),
            data={"email": "known@example.com"},
        )
        assert response.status_code == 200
        assert len(mail.outbox) == 1
        assert "Snowdesk" in mail.outbox[0].subject

    def test_post_unknown_email_creates_subscriber_and_sends_email(self) -> None:
        """Unknown email on POST → account created, email sent."""
        client = Client()
        response = client.post(
            reverse("accounts:sign_in"),
            data={"email": "brandnew@example.com"},
        )
        assert response.status_code == 200
        assert len(mail.outbox) == 1
        assert Account.objects.filter(user__email="brandnew@example.com").exists()

    def test_post_known_email_response_identical_to_unknown(self) -> None:
        """Responses for known and unknown emails must be byte-equal (anti-enumeration)."""
        AccountFactory.create(user__email="exists@example.com")
        client = Client()
        resp_known = client.post(
            reverse("accounts:sign_in"),
            data={"email": "exists@example.com"},
        )
        resp_unknown = client.post(
            reverse("accounts:sign_in"),
            data={"email": "nosuchuser@example.com"},
        )

        nonce_re = re.compile(rb'\s?nonce="[^"]+"')
        assert nonce_re.sub(b"", resp_known.content) == nonce_re.sub(
            b"", resp_unknown.content
        )

    def test_post_invalid_email_rerenders_form(self) -> None:
        """Invalid email on POST re-renders the form with validation errors."""
        client = Client()
        response = client.post(
            reverse("accounts:sign_in"),
            data={"email": "not-valid"},
        )
        assert response.status_code == 200
        assert b"valid email" in response.content.lower()

    def test_rate_limit_returns_429(self) -> None:
        """Exceeding rate limit on sign-in POST returns 429."""
        from django.contrib.auth.models import AnonymousUser

        from apps.accounts.views import sign_in_view

        rf = RequestFactory()
        request = rf.post(
            reverse("accounts:sign_in"),
            data={"email": "rl@example.com"},
        )
        request.user = AnonymousUser()  # noqa: B010 — set on test request object

        with patch(
            "apps.accounts.views.get_usage",
            return_value={"should_limit": True},
        ):
            response = sign_in_view(request)
        assert response.status_code == 429


@pytest.mark.django_db
class TestSignInPostTimingSideChannel:
    """SNOW-26: known vs unknown email POST on sign_in must not leak via response time."""

    @override_settings(
        TASKS={
            "default": {
                "BACKEND": "django_tasks_db.DatabaseBackend",
                "QUEUES": ["default"],
            }
        },
    )
    def test_known_and_unknown_response_time_within_bound(self) -> None:
        """With DatabaseBackend, both branches enqueue a task and return immediately.

        This validates that the production primitive (DB insert + return)
        maintains the timing-indistinguishability guarantee from SNOW-26.
        No worker is running so tasks accumulate in the DB without executing —
        the test only measures the enqueue-side timing, which is what the
        request handler observes.
        """
        AccountFactory.create(user__email="known@example.com")
        client = Client()
        # Warm-up — first request pays template-cache and DB-connection cost.
        client.post(
            reverse("accounts:sign_in"),
            data={"email": "warm@example.com"},
        )

        n = 5
        known_times: list[float] = []
        unknown_times: list[float] = []
        for i in range(n):
            t0 = time.perf_counter()
            client.post(
                reverse("accounts:sign_in"),
                data={"email": "known@example.com"},
            )
            known_times.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            client.post(
                reverse("accounts:sign_in"),
                data={"email": f"u{i}@example.com"},
            )
            unknown_times.append(time.perf_counter() - t0)

        delta = abs(median(known_times) - median(unknown_times))
        assert delta < 0.050, (
            f"Timing delta {delta * 1000:.1f}ms exceeds 50ms bound "
            f"(known median {median(known_times) * 1000:.1f}ms, "
            f"unknown median {median(unknown_times) * 1000:.1f}ms)"
        )


# ---------------------------------------------------------------------------
# settings_view — "Sync log" panel (SNOW-482)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSettingsViewSyncLogSection:
    """The flag-gated 'Sync log' panel is no longer on this page (SNOW-930).

    It went to ``/offline/`` with the offline audit and the reset control,
    because nothing in it is account-shaped — it reads
    ``window.pwaDb.getSyncLog()`` on the client. The flag is unchanged; only
    the page it gates is. Its presence there, with and without the flag, is
    tests/public/test_offline_page.py.
    """

    @override_flag("sync_log", active=True)
    def test_panel_absent_even_when_the_flag_is_active(self) -> None:
        """The strongest form of "it moved" — the flag cannot bring it back."""
        account = AccountFactory.create()
        client = _make_session_client(account)

        response = client.get(reverse("accounts:settings"))

        assert response.status_code == 200
        assert b'data-testid="sync-log-panel"' not in response.content

    @override_flag("sync_log", active=False)
    def test_panel_absent_when_flag_inactive(self) -> None:
        account = AccountFactory.create()
        client = _make_session_client(account)
        response = client.get(reverse("accounts:settings"))
        assert response.status_code == 200
        assert b'data-testid="sync-log-panel"' not in response.content


# ---------------------------------------------------------------------------
# delete_account
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestDeleteAccount:
    """Tests for the delete_account HTMX view."""

    def test_hard_deletes_account(self) -> None:
        """Session-authenticated POST hard-deletes the account."""
        account = AccountFactory.create()
        region = MicroRegionFactory.create()
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        account_pk = account.pk
        client = _make_session_client(account)
        client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert not Account.objects.filter(pk=account_pk).exists()

    def test_works_for_registered_only_account_with_no_subscriptions(self) -> None:
        """delete_account is the sole hard-delete path, available to ANY authenticated
        account — including a registered-only account (SNOW-430) with zero
        region pins.
        """
        account = AccountFactory.create()
        account_pk = account.pk
        user_pk = account.user_id
        client = _make_session_client(account)
        response = client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert response.status_code == 200
        assert not Account.objects.filter(pk=account_pk).exists()
        assert not User.objects.filter(pk=user_pk).exists()

    def test_cascades_region_pins(self) -> None:
        """Account deletion takes the user's region pins with it (SNOW-802)."""
        account = AccountFactory.create()
        region = MicroRegionFactory.create()
        pin = FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        pin_pk = pin.pk
        client = _make_session_client(account)
        client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert not Favourite.objects.filter(pk=pin_pk).exists()

    def test_clears_session(self) -> None:
        """Session is cleared after account deletion."""
        account = AccountFactory.create()
        client = _make_session_client(account)
        client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert "_auth_user_id" not in client.session

    def test_responds_with_hx_redirect(self) -> None:
        """Response includes HX-Redirect header pointing to the deleted page."""
        account = AccountFactory.create()
        client = _make_session_client(account)
        response = client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert response.status_code == 200
        assert "HX-Redirect" in response
        assert response["HX-Redirect"] == reverse("accounts:account_deleted")

    def test_no_session_returns_403(self) -> None:
        """Unauthenticated POST returns 403."""
        client = Client()
        response = client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        assert response.status_code == 403

    def test_non_htmx_returns_400(self) -> None:
        """Non-HTMX POST returns 400."""
        account = AccountFactory.create()
        client = _make_session_client(account)
        response = client.post(reverse("accounts:delete_account"))
        assert response.status_code == 400

    def test_deletes_the_location_only_the_favourite_referenced(self) -> None:
        """A favourite's minted Location is a saved item and goes with it.

        ``Favourite.user`` is CASCADE, so the bulk cascade removes the
        favourite rows without running any Python — which left the anonymous
        Location behind holding the person's real coordinates and elevation,
        referenced by nothing. Deletion now runs through the favourites
        service so the orphan sweep happens.
        """
        account = AccountFactory.create()
        location = LocationFactory.create(anonymous=True)
        favourite = FavouriteFactory.create(user=account.user, location=location)

        _make_session_client(account).post(
            reverse("accounts:delete_account"), **_HTMX_HEADERS
        )

        assert not Favourite.objects.filter(pk=favourite.pk).exists()
        assert not Location.objects.filter(pk=location.pk).exists()

    def test_keeps_a_location_something_else_still_references(self) -> None:
        """Erasure takes the person's rows, not everybody's.

        A location another account's favourite also pins, and a curated
        named location, both survive.
        """
        account = AccountFactory.create()
        shared = LocationFactory.create(anonymous=True)
        FavouriteFactory.create(user=account.user, location=shared)
        bystander = FavouriteFactory.create(location=shared)
        curated = LocationFactory.create(name="Mont Fort")
        FavouriteFactory.create(user=account.user, location=curated)

        _make_session_client(account).post(
            reverse("accounts:delete_account"), **_HTMX_HEADERS
        )

        assert Location.objects.filter(pk=shared.pk).exists()
        assert Location.objects.filter(pk=curated.pk).exists()
        assert Favourite.objects.filter(pk=bystander.pk).exists()

    def test_rate_limit_returns_429(self) -> None:
        """Exceeding rate limit returns 429."""
        rf = RequestFactory()
        request = rf.post(reverse("accounts:delete_account"))
        request.htmx = True  # type: ignore[attr-defined]  # noqa: B010 — django-htmx attr
        request.limited = True  # type: ignore[attr-defined]  # noqa: B010 — django-ratelimit attr

        from apps.accounts.views import delete_account

        response = delete_account(request)
        assert response.status_code == 429


# ---------------------------------------------------------------------------
# sign_out
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSignOut:
    """Tests for the sign_out view."""

    def test_clears_session_and_redirects(self) -> None:
        account = AccountFactory.create()
        client = _make_session_client(account)
        response = client.post(reverse("accounts:sign_out"))
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:sign_in")
        assert "_auth_user_id" not in client.session

    def test_get_not_allowed(self) -> None:
        client = Client()
        response = client.get(reverse("accounts:sign_out"))
        assert response.status_code == 405

    def test_works_when_not_signed_in(self) -> None:
        client = Client()
        response = client.post(reverse("accounts:sign_out"))
        assert response.status_code == 302


# ---------------------------------------------------------------------------
# account_deleted_view
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestAccountDeletedView:
    """Tests for the standalone account_deleted_view (SNOW-875)."""

    def test_get_renders_deleted_page(self) -> None:
        """GET /account/deleted/ renders the account-deleted page."""
        client = Client()
        response = client.get(reverse("accounts:account_deleted"))
        assert response.status_code == 200
        assert b"Your account has been deleted" in response.content

    def test_page_uses_the_status_shell(self) -> None:
        """The page renders through includes/_status_page.html."""
        client = Client()
        response = client.get(reverse("accounts:account_deleted"))
        assert "includes/_status_page.html" in [t.name for t in response.templates]

    def test_copy_does_not_mention_unsubscribing(self) -> None:
        """The wrong-copy bug SNOW-875 fixed must not come back."""
        client = Client()
        body = client.get(reverse("accounts:account_deleted")).content.lower()
        assert b"unsubscrib" not in body
        assert b"pinned regions" not in body


# ---------------------------------------------------------------------------
# Email normalisation
# ---------------------------------------------------------------------------


class TestEmailFormNormalisation:
    """Unit tests for EmailForm clean_email."""

    def test_email_form_lowercases_email(self) -> None:
        """EmailForm.clean_email returns a lowercased address."""
        from apps.accounts.forms import EmailForm

        form = EmailForm(data={"email": "TEST@EXAMPLE.COM"})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["email"] == "test@example.com"

    def test_email_form_strips_whitespace(self) -> None:
        """EmailForm.clean_email strips leading and trailing whitespace."""
        from apps.accounts.forms import EmailForm

        form = EmailForm(data={"email": "  user@example.com  "})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["email"] == "user@example.com"


# ---------------------------------------------------------------------------
# Analytics event firing — subscription flow
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestAnalyticsUnsubscribed:
    """analytics.track('unsubscribed') fires in delete_account."""

    def test_fires_in_delete_account(self) -> None:
        account = AccountFactory.create()
        distinct_id = str(account.uuid)
        client = _make_session_client(account)
        with patch("apps.accounts.views.analytics.track") as mock_track:
            client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)
        calls = [c for c in mock_track.call_args_list if c.args[0] == "unsubscribed"]
        assert len(calls) == 1
        assert calls[0].args[1] == distinct_id
        props = calls[0].args[2]
        assert props["reason"] == "account_deleted"
        assert "account_age_days" in props


@pytest.mark.django_db
class TestAnalyticsSignInRequested:
    """analytics.track('sign_in_requested') fires when sign_in_view POST succeeds."""

    def test_fires_for_known_email(self) -> None:
        """POST with a known email fires sign_in_requested with the existing PK."""
        account = AccountFactory.create(user__email="known@example.com")
        client = Client()
        with patch("apps.accounts.views.analytics.track") as mock_track:
            client.post(
                reverse("accounts:sign_in"),
                data={"email": "known@example.com"},
            )
        calls = [
            c for c in mock_track.call_args_list if c.args[0] == "sign_in_requested"
        ]
        assert len(calls) == 1
        assert calls[0].args[1] == str(account.uuid)

    def test_fires_for_unknown_email_after_account_created(self) -> None:
        """POST with a fresh email creates an Account and fires sign_in_requested with the new PK."""
        client = Client()
        with patch("apps.accounts.views.analytics.track") as mock_track:
            client.post(
                reverse("accounts:sign_in"),
                data={"email": "brandnew@example.com"},
            )
        new_account = Account.objects.get(user__email="brandnew@example.com")
        calls = [
            c for c in mock_track.call_args_list if c.args[0] == "sign_in_requested"
        ]
        assert len(calls) == 1
        assert calls[0].args[1] == str(new_account.uuid)

    def test_does_not_fire_on_invalid_email(self) -> None:
        """POST with an invalid email re-renders the form and does not fire the event."""
        client = Client()
        with patch("apps.accounts.views.analytics.track") as mock_track:
            client.post(
                reverse("accounts:sign_in"),
                data={"email": "not-valid"},
            )
        calls = [
            c for c in mock_track.call_args_list if c.args[0] == "sign_in_requested"
        ]
        assert calls == []


# ---------------------------------------------------------------------------
# SNOW-311 — caplog regression: no plaintext emails in log output
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestAccountViewLogging:
    """SNOW-311: account_view logs masked email for unknown-email path."""

    def test_unknown_email_path_logs_masked_not_plaintext(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A valid token for an email with no account row logs the masked form.

        The accounts logger has propagate=False in base.py; we flip it for
        the duration of this test so caplog can capture the records.
        """
        import logging

        monkeypatch.setattr(logging.getLogger("apps.accounts"), "propagate", True)

        email = "unknown-caplog@example.com"
        token = _valid_account_token(email)

        with caplog.at_level(logging.WARNING, logger="apps.accounts.views"):
            Client().get(f"/account/access/{token}/")

        all_messages = [r.getMessage() for r in caplog.records]

        # Plaintext email must not appear.
        for msg in all_messages:
            assert email not in msg, f"Plaintext email found in log: {msg!r}"

        # The masked form u***@example.com must appear in at least one record.
        assert any("u***@example.com" in msg for msg in all_messages), (
            f"Masked email not found in any log record; records: {all_messages}"
        )


@pytest.mark.django_db
class TestSignInViewLogging:
    """SNOW-311: sign_in_view POST logs pk=, never the plaintext email address."""

    def test_post_success_logs_pk_not_email(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """sign_in_view POST logs account pk=, not the full email address.

        The accounts logger has propagate=False in base.py; we flip it for
        the duration of this test so caplog can capture the records.
        """
        import logging

        monkeypatch.setattr(logging.getLogger("apps.accounts"), "propagate", True)

        email = "signin-caplog@example.com"

        with caplog.at_level(logging.INFO, logger="apps.accounts.views"):
            Client().post(
                reverse("accounts:sign_in"),
                data={"email": email},
            )

        account = Account.objects.get(user__email=email)
        all_messages = [r.getMessage() for r in caplog.records]

        # The plaintext email must not appear in any log record.
        for msg in all_messages:
            assert email not in msg, f"Plaintext email found in log: {msg!r}"

        # At least one record must mention the account's pk.
        assert any(str(account.pk) in msg for msg in all_messages), (
            f"No log record contains pk={account.pk}; records: {all_messages}"
        )


@pytest.mark.django_db
class TestDeleteAccountLogging:
    """SNOW-311: delete_account logs masked email, never the plaintext address."""

    def test_delete_account_logs_masked_not_plaintext(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """delete_account logs the masked email after hard-delete, not the plaintext.

        The accounts logger has propagate=False in base.py; we flip it for
        the duration of this test so caplog can capture the records.
        """
        import logging

        monkeypatch.setattr(logging.getLogger("apps.accounts"), "propagate", True)

        email = "delete-caplog@example.com"
        account = AccountFactory.create(user__email=email)
        client = _make_session_client(account)

        with caplog.at_level(logging.INFO, logger="apps.accounts.views"):
            client.post(reverse("accounts:delete_account"), **_HTMX_HEADERS)

        all_messages = [r.getMessage() for r in caplog.records]

        # The plaintext email must not appear in any log record.
        for msg in all_messages:
            assert email not in msg, f"Plaintext email found in log: {msg!r}"

        # The masked form d***@example.com must appear in at least one record.
        assert any("d***@example.com" in msg for msg in all_messages), (
            f"Masked email not found in any log record; records: {all_messages}"
        )


# ---------------------------------------------------------------------------
# time_zone_view and the settings select (SNOW-1551)
# ---------------------------------------------------------------------------

_FETCH_HEADERS: dict[str, Any] = {"HTTP_X_REQUESTED_WITH": "fetch"}


def _selected_zone(body: str) -> str | None:
    """Return the value of the selected option in the time-zone select."""
    match = re.search(r'<option value="([^"]+)" selected>', body)
    return match.group(1) if match else None


@pytest.mark.django_db
class TestSettingsTimeZoneSelect:
    """The settings page lists every zone with the saved one selected."""

    def test_saved_zone_is_selected(self, client: Client) -> None:
        """The account's saved zone is the selected option."""
        account = AccountFactory.create(time_zone="Europe/London")
        client.force_login(account.user)
        body = client.get(reverse("accounts:settings")).content.decode()
        assert 'data-testid="settings-time-zone"' in body
        assert _selected_zone(body) == "Europe/London"
        assert '<optgroup label="Europe">' in body

    def test_blank_zone_shows_zurich(self, client: Client) -> None:
        """An account with no zone is shown as Swiss time, as it is treated."""
        account = AccountFactory.create(time_zone="")
        client.force_login(account.user)
        body = client.get(reverse("accounts:settings")).content.decode()
        assert _selected_zone(body) == "Europe/Zurich"

    def test_unusual_zone_is_present_and_selected(self, client: Client) -> None:
        """No curated subset: an out-of-the-way zone is listed and selected."""
        account = AccountFactory.create(time_zone="Pacific/Chatham")
        client.force_login(account.user)
        body = client.get(reverse("accounts:settings")).content.decode()
        assert _selected_zone(body) == "Pacific/Chatham"
        assert '<option value="America/Argentina/Buenos_Aires">' in body

    def test_staff_without_account_has_no_row(self, client: Client) -> None:
        """A user with no Account has nowhere to keep a zone."""
        client.force_login(UserFactory.create(is_staff=True))
        response = client.get(reverse("accounts:settings"))
        assert response.status_code == 200
        assert 'data-testid="settings-time-zone"' not in response.content.decode()


@pytest.mark.django_db
class TestTimeZoneViewForm:
    """The settings form: redirect on success, 400 and re-render otherwise."""

    URL = "/account/settings/time-zone/"

    def test_post_changes_zone_and_redirects(self, client: Client) -> None:
        """A valid zone is saved, the decline cleared, and settings confirms."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Europe/London"
        )
        client.force_login(account.user)
        response = client.post(
            self.URL, {"action": "set", "time_zone": "America/New_York"}
        )
        assert response.status_code == 302
        assert response["Location"] == "/account/settings/?time_zone_saved=1"
        account.refresh_from_db()
        assert account.time_zone == "America/New_York"
        assert account.time_zone_declined == ""
        page = client.get(response["Location"]).content.decode()
        assert 'data-testid="time-zone-saved"' in page

    @pytest.mark.parametrize(
        "data",
        [
            {"action": "set", "time_zone": "Mars/Base"},
            {"action": "set"},
            {"action": "decline", "time_zone": "Europe/London"},
            {"time_zone": "Europe/London"},
        ],
    )
    def test_invalid_input_is_400_and_changes_nothing(
        self, client: Client, data: dict[str, str]
    ) -> None:
        """Bad input re-renders settings with an error and changes neither field."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Asia/Tokyo"
        )
        client.force_login(account.user)
        response = client.post(self.URL, data)
        assert response.status_code == 400
        body = response.content.decode()
        assert 'data-testid="settings-time-zone"' in body
        assert "text-form-error" in body
        account.refresh_from_db()
        assert account.time_zone == "Europe/Zurich"
        assert account.time_zone_declined == "Asia/Tokyo"

    def test_get_is_not_allowed(self, client: Client) -> None:
        """The view is POST only."""
        account = AccountFactory.create()
        client.force_login(account.user)
        assert client.get(self.URL).status_code == 405


@pytest.mark.django_db
class TestTimeZoneViewFetch:
    """The notice's fetch contract: 204s and 400s."""

    URL = "/account/settings/time-zone/"

    def _post(self, client: Client, data: dict[str, str]) -> Any:
        """POST ``data`` with the fetch header."""
        return client.post(self.URL, data, **_FETCH_HEADERS)

    def test_set_saves_and_clears_decline(self, client: Client) -> None:
        """Update: the zone is saved and any decline cleared."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Asia/Tokyo"
        )
        client.force_login(account.user)
        response = self._post(client, {"action": "set", "time_zone": "Europe/London"})
        assert response.status_code == 204
        account.refresh_from_db()
        assert account.time_zone == "Europe/London"
        assert account.time_zone_declined == ""

    def test_auto_fills_a_blank_zone(self, client: Client) -> None:
        """auto sets the browser's zone on an account with none."""
        account = AccountFactory.create(time_zone="")
        client.force_login(account.user)
        response = self._post(client, {"action": "auto", "time_zone": "Europe/London"})
        assert response.status_code == 204
        account.refresh_from_db()
        assert account.time_zone == "Europe/London"

    def test_auto_leaves_a_saved_zone_alone(self, client: Client) -> None:
        """auto is a 204 with no change when a zone is already saved."""
        account = AccountFactory.create(time_zone="Asia/Tokyo")
        client.force_login(account.user)
        response = self._post(client, {"action": "auto", "time_zone": "Europe/London"})
        assert response.status_code == 204
        account.refresh_from_db()
        assert account.time_zone == "Asia/Tokyo"

    def test_decline_records_the_zone(self, client: Client) -> None:
        """Keep: the declined zone is stored and the saved zone kept."""
        account = AccountFactory.create(time_zone="Europe/Zurich")
        client.force_login(account.user)
        response = self._post(
            client, {"action": "decline", "time_zone": "Europe/London"}
        )
        assert response.status_code == 204
        account.refresh_from_db()
        assert account.time_zone == "Europe/Zurich"
        assert account.time_zone_declined == "Europe/London"

    @pytest.mark.parametrize(
        "data",
        [
            {"action": "set", "time_zone": "Mars/Base"},
            {"action": "decline", "time_zone": ""},
            {"time_zone": "Europe/London"},
            {"action": "delete", "time_zone": "Europe/London"},
        ],
    )
    def test_invalid_zone_or_action_is_400(
        self, client: Client, data: dict[str, str]
    ) -> None:
        """Invalid zone, missing or unknown action: 400, nothing changed."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Asia/Tokyo"
        )
        client.force_login(account.user)
        assert self._post(client, data).status_code == 400
        account.refresh_from_db()
        assert account.time_zone == "Europe/Zurich"
        assert account.time_zone_declined == "Asia/Tokyo"

    def test_user_without_account_is_400(self, client: Client) -> None:
        """Staff with no Account have nowhere to keep a zone."""
        client.force_login(UserFactory.create(is_staff=True))
        response = self._post(client, {"action": "set", "time_zone": "Europe/London"})
        assert response.status_code == 400


@pytest.mark.django_db
class TestTimeZoneViewAccess:
    """Anonymous requests redirect to sign-in, whichever contract."""

    URL = "/account/settings/time-zone/"

    @pytest.mark.parametrize("headers", [{}, _FETCH_HEADERS])
    def test_anonymous_redirects_to_sign_in(
        self, client: Client, headers: dict[str, Any]
    ) -> None:
        """Nothing is saved for a visitor who is not signed in."""
        response = client.post(
            self.URL, {"action": "set", "time_zone": "Europe/London"}, **headers
        )
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:sign_in")


# ---------------------------------------------------------------------------
# settings_view — Connected devices (SNOW-1535)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSettingsConnectedDevices:
    """The Connected devices group, behind suunto_route_sync, in both states."""

    @staticmethod
    def _settings(client: Client) -> str:
        """Render the settings page."""
        return client.get(reverse("accounts:settings")).content.decode()

    def test_absent_without_the_flag(self, client: Client) -> None:
        account = AccountFactory.create()
        SuuntoConnectionFactory.create(user=account.user)
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=False):
            body = self._settings(client)
        assert 'id="devices"' not in body
        assert "Connected devices" not in body
        assert "suunto-device-row" not in body

    def test_not_connected_offers_connect(self, client: Client) -> None:
        account = AccountFactory.create()
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=True):
            body = self._settings(client)

        assert 'id="devices"' in body
        assert "Connected devices" in body
        row = body[body.index('data-testid="suunto-device-row"') :]
        row = row[: row.index("</section>")]
        assert "Suunto" in row
        assert "Not connected" in row
        assert f'href="{reverse("suunto:connect")}"' in row
        assert "suunto-disconnect" not in row

    def test_connected_shows_the_username_and_disconnect(self, client: Client) -> None:
        account = AccountFactory.create()
        SuuntoConnectionFactory.create(user=account.user, username="hugo.rb")
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=True):
            body = self._settings(client)

        row = body[body.index('data-testid="suunto-device-row"') :]
        row = row[: row.index("</section>")]
        assert "hugo.rb" in row
        assert "Not connected" not in row
        assert f'hx-post="{reverse("suunto:disconnect")}"' in row
        assert "hx-confirm=" in row
        # SNOW-1652: the answer replaces the account chip and the switch.
        assert 'hx-target="closest .suunto-devices"' in row

    def test_the_import_switch_shows_with_its_flag(self, client: Client) -> None:
        """SNOW-1652: the switch under the row, behind its flag (SNOW-1670 label)."""
        account = AccountFactory.create()
        SuuntoConnectionFactory.create(user=account.user, import_enabled=True)
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=True):
            with override_flag("suunto_workout_import", active=False):
                without = self._settings(client)
            with override_flag("suunto_workout_import", active=True):
                shown = self._settings(client)

        assert "Import new trips" not in without
        assert "Import new trips" in shown
        assert f'hx-post="{reverse("suunto:import_toggle")}"' in shown

    def test_the_last_import_time_renders_in_the_readers_zone(
        self, client: Client
    ) -> None:
        """A connection with a last import renders, not a 500.

        Settings' include passed ``only`` without ``suunto_zone``, so the
        ``timezone`` filter raised once a tour had arrived.
        """
        account = AccountFactory.create()
        SuuntoConnectionFactory.create(
            user=account.user,
            import_enabled=True,
            last_imported_at=datetime(2026, 12, 12, 12, 5, tzinfo=UTC),
        )
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=True):
            with override_flag("suunto_workout_import", active=True):
                body = self._settings(client)

        assert "Sat 12 Dec, 13:05" in body

    def test_the_group_sits_between_account_and_this_device(
        self, client: Client
    ) -> None:
        account = AccountFactory.create()
        client.force_login(account.user)
        with override_flag("suunto_route_sync", active=True):
            body = self._settings(client)

        account_group = body.index('data-testid="settings-group-account"')
        devices = body.index('data-testid="settings-group-devices"')
        this_device = body.index('data-testid="settings-group-device"')
        assert account_group < devices < this_device
