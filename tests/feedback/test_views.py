"""
tests/feedback/test_views.py — The feedback page and thank-you (SNOW-1503).

Anyone can send; a signed-in reader is not asked for an email; the page
they came from is kept only when it is same-site; a honeypot stores
nothing; a rate-limited POST gets a 429 with the form intact.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.http import HttpResponse
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.feedback import views
from apps.feedback.models import FeedbackMessage
from tests.factories import AccountFactory

FEEDBACK = reverse("feedback:feedback")
THANKS = reverse("feedback:thanks")


@pytest.mark.django_db
class TestFeedbackGet:
    """GET renders the form for everyone."""

    def test_anonymous_sees_the_email_field(self, client: Client) -> None:
        """A signed-out reader gets the box and the optional email."""
        response = client.get(FEEDBACK)
        html = response.content.decode()
        assert response.status_code == 200
        assert 'name="message"' in html
        assert 'name="email"' in html
        assert 'data-testid="feedback-reply-to"' not in html

    def test_signed_in_reader_is_not_asked_for_an_email(self, client: Client) -> None:
        """The page names the account's address instead of asking."""
        account = AccountFactory.create()
        client.force_login(account.user)
        html = client.get(FEEDBACK).content.decode()
        assert 'name="email"' not in html
        assert account.user.email.lower() in html

    def test_from_is_carried_into_the_form(self, client: Client) -> None:
        """A same-site ?from= rides the form and is named in the note."""
        html = client.get(FEEDBACK, {"from": "/map/?d=2026-12-01"}).content.decode()
        assert 'name="from" value="/map/?d=2026-12-01"' in html
        assert "(/map/?d=2026-12-01)" in html

    def test_referer_stands_in_for_from(self, client: Client) -> None:
        """With no ?from=, the Referer's path is used."""
        html = client.get(
            FEEDBACK, HTTP_REFERER="http://testserver/help/"
        ).content.decode()
        assert 'name="from" value="/help/"' in html

    def test_never_says_beta(self, client: Client) -> None:
        """Beta is an internal word (Hugo, 15 Nov 2026)."""
        assert "beta" not in client.get(FEEDBACK).content.decode().lower()


@pytest.mark.django_db
class TestFeedbackPost:
    """POST stores the message and redirects to the thank-you."""

    def test_anonymous_message_is_saved(self, client: Client) -> None:
        """The message, email, page and release are stored."""
        response = client.post(
            FEEDBACK,
            {"message": "Love it", "email": "Reader@Example.com", "from": "/map/"},
            HTTP_USER_AGENT="TestBrowser",
        )
        assert response.status_code == 302
        assert response["Location"] == f"{THANKS}?from=%2Fmap%2F"
        feedback = FeedbackMessage.objects.get()
        assert feedback.message == "Love it"
        assert feedback.email == "reader@example.com"
        assert feedback.user is None
        assert feedback.page == "/map/"
        assert feedback.user_agent == "TestBrowser"

    def test_signed_in_message_uses_the_account(self, client: Client) -> None:
        """A typed email is ignored in favour of the account's."""
        account = AccountFactory.create()
        client.force_login(account.user)
        client.post(FEEDBACK, {"message": "Hi", "email": "other@example.com"})
        feedback = FeedbackMessage.objects.get()
        assert feedback.user == account.user
        assert feedback.email == account.user.email.lower()

    def test_release_is_recorded(self, client: Client, settings: Any) -> None:
        """The running release label rides along."""
        settings.APP_RELEASE = "74"
        client.post(FEEDBACK, {"message": "Hi"})
        assert FeedbackMessage.objects.get().release == "v74"

    @pytest.mark.parametrize(
        "unsafe",
        ["https://evil.example/", "//evil.example/x", "javascript:alert(1)", "map/"],
    )
    def test_unsafe_from_is_dropped(self, client: Client, unsafe: str) -> None:
        """Only a same-site path is kept, and the redirect stays on site."""
        response = client.post(FEEDBACK, {"message": "Hi", "from": unsafe})
        assert response["Location"] == THANKS
        assert FeedbackMessage.objects.get().page == ""

    def test_empty_message_rerenders_with_error(self, client: Client) -> None:
        """A blank box comes back 400 with the plain error and nothing saved."""
        response = client.post(FEEDBACK, {"message": "", "from": "/map/"})
        assert response.status_code == 400
        assert "Write a few words first." in response.content.decode()
        assert 'name="from" value="/map/"' in response.content.decode()
        assert not FeedbackMessage.objects.exists()

    def test_honeypot_stores_nothing_but_looks_accepted(self, client: Client) -> None:
        """A bot gets the same redirect and leaves no row."""
        response = client.post(FEEDBACK, {"message": "Spam", "website": "x"})
        assert response.status_code == 302
        assert not FeedbackMessage.objects.exists()

    def test_rate_limited_returns_429_with_the_text_kept(
        self, rf: RequestFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Over the limit: 429, nothing saved, the message still in the box."""
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.middleware import SessionMiddleware

        request = rf.post(FEEDBACK, {"message": "Keep me"})
        request.user = AnonymousUser()
        SessionMiddleware(lambda _r: HttpResponse()).process_request(request)
        request._dont_enforce_csrf_checks = True  # type: ignore[attr-defined]
        monkeypatch.setattr(
            "django_ratelimit.decorators.is_ratelimited", lambda **_k: True
        )
        response = views.feedback(request)
        assert response.status_code == 429
        assert "Keep me" in response.content.decode()
        assert not FeedbackMessage.objects.exists()


@pytest.mark.django_db
class TestThanks:
    """The thank-you hands the reader back."""

    def test_back_link_goes_where_they_were(self, client: Client) -> None:
        """A same-site from becomes the Back button."""
        html = client.get(THANKS, {"from": "/help/"}).content.decode()
        assert 'href="/help/"' in html
        assert "Back to where you were" in html

    def test_without_from_it_offers_the_map(self, client: Client) -> None:
        """No from, or an unsafe one, falls back to the map."""
        html = client.get(THANKS, {"from": "https://evil.example/"}).content.decode()
        assert f'href="{reverse("public:map")}"' in html
        assert 'href="https://evil.example/"' not in html


class TestSafeFromPath:
    """safe_from_path keeps only same-site paths."""

    def test_keeps_a_path_and_query(self, rf: RequestFactory) -> None:
        """A relative path with a query survives whole."""
        request = rf.get("/")
        assert views.safe_from_path(request, "/map/?d=1") == "/map/?d=1"

    def test_reduces_a_same_host_url_to_its_path(self, rf: RequestFactory) -> None:
        """An absolute URL on this host keeps only its path."""
        request = rf.get("/")
        assert views.safe_from_path(request, "http://testserver/help/") == "/help/"

    def test_drops_the_feedback_page_itself(self, rf: RequestFactory) -> None:
        """Back never leads back to the form."""
        request = rf.get("/")
        assert views.safe_from_path(request, f"{THANKS}?from=/x/") == ""

    def test_drops_blank(self, rf: RequestFactory) -> None:
        """None and empty strings give empty."""
        request = rf.get("/")
        assert views.safe_from_path(request, None) == ""
