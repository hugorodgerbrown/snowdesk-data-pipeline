"""
tests/public/test_privacy.py — Tests for the /privacy page (SNOW-153, SNOW-387).

Covers:

  * ``GET /privacy/`` returns HTTP 200 for an anonymous user.
  * The page contains its section ``data-testid`` markers.
  * SNOW-1568 follow-up: section 2d says observations, not reports.
  * SNOW-1733: section 2i says what a shared line shows (SNOW-1596's shared
    track), and the version line reads Version 1.9, effective 24 December
    2026.
  * SNOW-387: sections 5 and 8 no longer claim "no analytics platforms" /
    "no analytics ... cookies of any kind" — those claims were true before
    the SNOW-381/385 telemetry pipeline shipped but are misleading now.
    The page instead describes the anonymous ``pwa.*`` event stream,
    says where the events go, and links to the manage-page toggle.

No factories or database fixtures are required — the page is entirely
static and carries no model queries.
"""

from __future__ import annotations

import html as html_module
import re

import pytest
from django.test import Client
from django.urls import reverse

# `client` is pytest-django's built-in fixture (an anonymous ``Client()``);
# no local override needed.


@pytest.mark.django_db
class TestPrivacyPage:
    """The /privacy page satisfies the SNOW-153 acceptance criteria."""

    def test_returns_200_for_anonymous_user(self, client: Client) -> None:
        response = client.get(reverse("public:privacy"))
        assert response.status_code == 200

    def test_has_heading(self, client: Client) -> None:
        response = client.get(reverse("public:privacy"))
        assert b'data-testid="privacy-heading"' in response.content

    def test_url_reverses_correctly(self) -> None:
        assert reverse("public:privacy") == "/privacy/"


@pytest.mark.django_db
class TestPrivacyTelemetryCopy:
    """SNOW-387: the privacy page accurately describes first-party telemetry."""

    def test_sharing_section_no_longer_claims_no_analytics_platforms(
        self, client: Client
    ) -> None:
        """Section 5 no longer claims Snowdesk uses no analytics platforms."""
        response = client.get(reverse("public:privacy"))
        assert b"analytics platforms" not in response.content

    def test_cookies_section_no_longer_claims_no_analytics_cookies_of_any_kind(
        self, client: Client
    ) -> None:
        """Section 8 no longer claims no tracking/analytics cookies "of any kind"."""
        response = client.get(reverse("public:privacy"))
        assert b"cookies of any kind" not in response.content

    def test_posthog_no_longer_named(self, client: Client) -> None:
        """SNOW-1182: PostHog is no longer a processor."""
        response = client.get(reverse("public:privacy"))
        assert b"PostHog" not in response.content

    def test_sharing_section_names_fivebar(self, client: Client) -> None:
        """SNOW-1180: section 5 names fivebar, which the browser contacts directly."""
        response = client.get(reverse("public:privacy"))
        assert b"<strong>fivebar</strong> (fiveb.ar)" in response.content

    def test_sharing_section_names_sentry(self, client: Client) -> None:
        """SNOW-1181: section 5 names Sentry as the error-report processor."""
        response = client.get(reverse("public:privacy"))
        assert b"<strong>Sentry</strong> (sentry.io" in response.content

    def test_sharing_section_mentions_telemetry_events(self, client: Client) -> None:
        """Section 5 describes the anonymous pwa.* event stream."""
        response = client.get(reverse("public:privacy"))
        assert b"anonymous" in response.content.lower()
        assert b"pwa." in response.content

    def test_sharing_section_links_to_manage_page_toggle(self, client: Client) -> None:
        """Section 5 links to the manage-page toggle so users can opt out."""
        response = client.get(reverse("public:privacy"))
        manage_url = reverse("accounts:hub")
        assert manage_url.encode() in response.content


@pytest.mark.django_db
class TestPrivacyFeedback:
    """The policy says what a feedback message stores and keeps (SNOW-1503)."""

    def test_feedback_storage_is_disclosed(self, client: Client) -> None:
        """Message, email, page, version and user agent are all named."""
        html = client.get(reverse("public:privacy")).content.decode()
        start = html.index('data-testid="privacy-feedback"')
        section = html[start : html.index("</p>", start)]
        for term in (
            "what you wrote",
            "email address",
            "page",
            "version",
            "user agent",
        ):
            assert term in section, term

    def test_retention_matches_the_model(self, client: Client) -> None:
        """Kept after account deletion, as user's SET_NULL makes it."""
        from django.db import models

        from apps.feedback.models import FeedbackMessage

        html = client.get(reverse("public:privacy")).content.decode()
        assert "including after you delete your" in html
        field = FeedbackMessage._meta.get_field("user")
        assert field.remote_field.on_delete is models.SET_NULL


@pytest.mark.django_db
class TestPrivacyGpxExplorer:
    """SNOW-1540: the policy says what the GPX Explorer keeps — nothing."""

    def test_has_the_explorer_section(self, client: Client) -> None:
        """The section is there, anchored for the explorer's footer link."""
        html = client.get(reverse("public:privacy")).content.decode()

        assert 'data-testid="privacy-gpx-explorer"' in html
        assert 'id="gpx-explorer"' in html

    def test_says_the_file_is_discarded_and_an_opened_route_is_held(
        self, client: Client
    ) -> None:
        """The file is discarded; a route opened in Snowdesk waits in the session.

        The 29 November 2026 page audit (N22): "Open this route in Snowdesk"
        holds the parsed route in the session, savable for an hour but kept
        until the session expires (``apps/routes/services/pending_uploads.py``),
        so §2h no longer says nothing is stored.
        """
        html = client.get(reverse("public:privacy")).content.decode()

        assert "analysed when you upload it and then discarded" in html
        assert "held with your session so you can save it within the hour" in html
        assert "stays in that session record until the session expires" in html
        assert "Nothing from it is stored" not in html


@pytest.mark.django_db
class TestPrivacyObservationsCopy:
    """SNOW-1568 follow-up: field observations are called observations, not reports."""

    def test_section_2d_is_headed_field_observations(self, client: Client) -> None:
        """Section 2d is headed "Field observations"."""
        response = client.get(reverse("public:privacy"))
        assert b"2d. Field observations<" in response.content

    def test_page_does_not_call_an_observation_a_report(self, client: Client) -> None:
        """No sentence names an observation a "report" or quotes a Report button."""
        content = client.get(reverse("public:privacy")).content.decode()
        for phrase in (
            "Field observation reports",
            'tap "Report"',
            'tapped "Report"',
            "Reports appear publicly",
            "remove a report you made",
        ):
            assert phrase not in content


def _plain(html: str) -> str:
    """Return ``html`` with its tags dropped and its whitespace collapsed."""
    return " ".join(html_module.unescape(re.sub(r"<[^>]+>", " ", html)).split())


@pytest.mark.django_db
class TestPrivacySharedLines:
    """SNOW-1733: §2i, on shared lines (SNOW-1596's shared tracks), and the
    version it arrives in.
    """

    def test_has_section_2i_word_for_word(self, client: Client) -> None:
        """The signed-off sentence, after §2h."""
        html = client.get(reverse("public:privacy")).content.decode()

        assert html.index("2h. GPX Explorer") < html.index("2i. Shared lines")
        assert "Shared tracks" not in html
        section = html[html.index('data-testid="privacy-shared-lines"') :]
        section = section[section.index(">") + 1 : section.index("</p>")]
        assert _plain(section) == (
            "If you share a line, anyone with the link sees it on the map with "
            "its name. A trip's line also shows its date and, once recorded, its "
            "times and the organiser's display name. Trip notes, observations, "
            "the meeting point, the people on the trip and your email address "
            "are never shared. The link works until you stop sharing it or "
            "delete the line."
        )

    def test_is_version_1_9_effective_24_december(self, client: Client) -> None:
        """The version line moves with the policy."""
        text = _plain(client.get(reverse("public:privacy")).content.decode())

        assert "Effective 24 December 2026 · Version 1.9" in text


@pytest.mark.django_db
class TestPrivacyProviderCoverage:
    """SNOW-1458: the policy names ALBINA's whole coverage."""

    def test_albina_covers_austria_and_northern_italy(self, client: Client) -> None:
        """Sections 1 and 5 name Austria and northern Italy, not the EUREGIO three."""
        text = _plain(client.get(reverse("public:privacy")).content.decode())

        assert "by ALBINA (avalanche.report) for Austria and northern Italy" in text
        assert "bulletin data for Austria and northern Italy" in text
        assert "Tyrol, South Tyrol and Trentino" not in text
