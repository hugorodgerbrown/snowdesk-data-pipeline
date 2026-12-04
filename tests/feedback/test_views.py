"""
tests/feedback/test_views.py — The feedback page and thank-you (SNOW-1503).

Anyone can send; a signed-out reader must give an email and a signed-in
one is not asked; the page they came from is kept only when it is
same-site; a honeypot or forged timestamp stores nothing; a form sent too
fast comes back; a rate-limited POST gets a 429 with the form intact.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.http import HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from apps.feedback import views
from apps.feedback.models import FeedbackMessage
from tests.factories import AccountFactory
from tests.feedback.test_forms import aged_token

FEEDBACK = reverse("feedback:feedback")
THANKS = reverse("feedback:thanks")


def _post(client: Client, **data: Any) -> Any:
    """POST a signed-out submission at a person's pace, with ``data`` applied."""
    payload = {"message": "Hi", "email": "reader@example.com", "started": aged_token()}
    payload.update(data)
    return client.post(FEEDBACK, payload)


@pytest.mark.django_db
class TestFeedbackGet:
    """GET renders the form for everyone."""

    def test_anonymous_sees_the_email_field(self, client: Client) -> None:
        """A signed-out reader gets the box and the email, not marked optional."""
        response = client.get(FEEDBACK)
        html = response.content.decode()
        assert response.status_code == 200
        assert 'name="message"' in html
        assert 'name="email"' in html
        assert "(optional)" not in html
        assert 'name="started"' in html
        assert 'data-testid="feedback-reply-to"' not in html

    @override_settings(SITE_ENVIRONMENT="production")
    def test_is_never_indexed(self, client: Client) -> None:
        """Even on production the form is noindex (SNOW-1587)."""
        head = client.get(FEEDBACK).content.decode().split("</head>")[0]
        assert '<meta name="robots" content="noindex, nofollow">' in head

    @override_settings(SITE_ENVIRONMENT="production")
    def test_its_links_never_nest_the_page(self, client: Client) -> None:
        """Feedback and sign-in links on the page name its origin (SNOW-1587)."""
        html = client.get(FEEDBACK, {"from": "/resorts/saas-fee/"}).content.decode()
        assert "from=%2Ffeedback%2F" not in html
        assert "next=/feedback/" not in html
        assert "next=/resorts/saas-fee/" in html

    def test_signed_in_reader_is_not_asked_for_an_email(self, client: Client) -> None:
        """The page names the account's address instead of asking."""
        account = AccountFactory.create()
        client.force_login(account.user)
        html = client.get(FEEDBACK).content.decode()
        assert 'name="email"' not in html
        assert account.user.email.lower() in html

    def test_from_is_carried_into_the_form(self, client: Client) -> None:
        """A same-site ?from= rides the form as a hidden field only."""
        html = client.get(FEEDBACK, {"from": "/map/?d=2026-12-01"}).content.decode()
        assert 'name="from" value="/map/?d=2026-12-01"' in html
        assert "(/map/?d=2026-12-01)" not in html

    def test_has_no_sent_with_it_note(self, client: Client) -> None:
        """The form ends at Send: no note on what rides along (SNOW-1602)."""
        html = client.get(FEEDBACK, {"from": "/map/"}).content.decode()
        assert "Sent with it" not in html
        assert 'data-testid="feedback-context-note"' not in html

    def test_referer_stands_in_for_from(self, client: Client) -> None:
        """With no ?from=, the Referer's path is used."""
        html = client.get(
            FEEDBACK, HTTP_REFERER="http://testserver/help/"
        ).content.decode()
        assert 'name="from" value="/help/"' in html

    def test_service_worker_referer_is_ignored(self, client: Client) -> None:
        """A Referer of /sw.js (set by the worker) is not where the reader was."""
        html = client.get(
            FEEDBACK, HTTP_REFERER="http://testserver/sw.js"
        ).content.decode()
        assert "sw.js" not in html

    def test_an_old_chain_redirects_to_the_clean_url(self, client: Client) -> None:
        """A from naming sign-in or feedback answers 301 to the real page."""
        chain = "/account/sign-in/?next=%2Ffeedback%2F%3Ffrom%3D%252Fhelp%252F"
        response = client.get(FEEDBACK, {"from": chain})
        assert response.status_code == 301
        assert response["Location"] == f"{FEEDBACK}?from=%2Fhelp%2F"

    def test_never_says_beta(self, client: Client) -> None:
        """Beta is an internal word (Hugo, 15 Nov 2026)."""
        assert "beta" not in client.get(FEEDBACK).content.decode().lower()


@pytest.mark.django_db
class TestFeedbackPost:
    """POST stores the message and redirects to the thank-you."""

    def test_anonymous_message_is_saved(self, client: Client) -> None:
        """The message and email are stored; the page only steers the redirect."""
        response = client.post(
            FEEDBACK,
            {
                "message": "Love it",
                "email": "Reader@Example.com",
                "from": "/map/",
                "started": aged_token(),
            },
            HTTP_USER_AGENT="TestBrowser",
        )
        assert response.status_code == 302
        assert response["Location"] == f"{THANKS}?from=%2Fmap%2F"
        feedback = FeedbackMessage.objects.get()
        assert feedback.message == "Love it"
        assert feedback.email == "reader@example.com"
        assert feedback.user is None
        assert not hasattr(feedback, "page")
        assert feedback.user_agent == "TestBrowser"

    def test_signed_in_message_uses_the_account(self, client: Client) -> None:
        """A typed email is ignored in favour of the account's."""
        account = AccountFactory.create()
        client.force_login(account.user)
        _post(client, email="other@example.com")
        feedback = FeedbackMessage.objects.get()
        assert feedback.user == account.user
        assert feedback.email == account.user.email.lower()

    def test_release_is_recorded(self, client: Client, settings: Any) -> None:
        """The running release label rides along."""
        settings.APP_RELEASE = "74"
        _post(client)
        assert FeedbackMessage.objects.get().release == "v74"

    @pytest.mark.parametrize(
        "unsafe",
        ["https://evil.example/", "//evil.example/x", "javascript:alert(1)", "map/"],
    )
    def test_unsafe_from_is_dropped(self, client: Client, unsafe: str) -> None:
        """Only a same-site path is kept, and the redirect stays on site."""
        response = _post(client, **{"from": unsafe})
        assert response["Location"] == THANKS
        assert FeedbackMessage.objects.exists()

    def test_empty_message_rerenders_with_error(self, client: Client) -> None:
        """A blank box comes back 400 with the plain error and nothing saved."""
        response = _post(client, message="", **{"from": "/map/"})
        assert response.status_code == 400
        assert "Write a few words first." in response.content.decode()
        assert 'name="from" value="/map/"' in response.content.decode()
        assert not FeedbackMessage.objects.exists()

    def test_honeypot_stores_nothing_but_looks_accepted(self, client: Client) -> None:
        """A bot gets the same redirect and leaves no row."""
        response = _post(client, message="Spam", website="x")
        assert response.status_code == 302
        assert not FeedbackMessage.objects.exists()

    def test_missing_email_rerenders_with_error(self, client: Client) -> None:
        """A signed-out reader without an email gets the plain error back."""
        response = _post(client, email="")
        assert response.status_code == 400
        assert "Add your email so I can reply." in response.content.decode()
        assert not FeedbackMessage.objects.exists()

    def test_without_a_started_token_nothing_is_stored(self, client: Client) -> None:
        """A script posting straight at the URL looks accepted, stores nothing."""
        response = _post(client, started="")
        assert response.status_code == 302
        assert not FeedbackMessage.objects.exists()

    def test_too_fast_comes_back_with_the_text_kept(self, client: Client) -> None:
        """Sent in under a second: 400, nothing saved, the words still there."""
        response = _post(client, message="Keep me", started=aged_token(0.1))
        html = response.content.decode()
        assert response.status_code == 400
        assert "That was quick." in html
        assert "Keep me" in html
        assert not FeedbackMessage.objects.exists()

    def test_rate_limited_returns_429_with_the_text_kept(
        self, rf: RequestFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Over the limit: 429, nothing saved, the message still in the box."""
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.middleware import SessionMiddleware

        request = rf.post(
            FEEDBACK,
            {"message": "Keep me", "email": "a@example.com", "started": aged_token()},
        )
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

    def test_an_old_chain_redirects_to_the_clean_url(self, client: Client) -> None:
        """The thank-you page retires a nested from the same way."""
        response = client.get(THANKS, {"from": "/feedback/?from=%2Fhelp%2F"})
        assert response.status_code == 301
        assert response["Location"] == f"{THANKS}?from=%2Fhelp%2F"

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

    @pytest.mark.parametrize(
        "candidate",
        [
            "http://testserver/sw.js",
            "/sw-kill.js",
            "/manifest.webmanifest",
            "/static/css/output.css",
            "/api/regions.geojson?country=CH",
            "/partials/region-sheet/CH-4115/",
        ],
    )
    def test_drops_what_is_not_a_page(self, rf: RequestFactory, candidate: str) -> None:
        """The service worker's Referer and other non-pages give empty."""
        request = rf.get("/")
        assert views.safe_from_path(request, candidate) == ""

    def test_drops_blank(self, rf: RequestFactory) -> None:
        """None and empty strings give empty."""
        request = rf.get("/")
        assert views.safe_from_path(request, None) == ""
