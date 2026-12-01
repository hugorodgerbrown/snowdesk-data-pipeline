"""
tests/trips/test_share_views.py — Tests for the SNOW-821 sharing endpoints.

trip_share_create (POST, JSON):
  the organiser gets an absolute share URL back;
  minting twice rotates, so the first URL stops working;
  403 anonymous, 404 for another user's trip, 429 past the rate limit.

trip_share_revoke (POST, JSON, SNOW-1596):
  the organiser turns the link off and it answers as a dead link does;
  idempotent; a GET is 405; 403 anonymous, 404 for a participant or a
  stranger (the link stays live), 429 past the rate limit.

trip_share_page (GET/HEAD /trips/s/<token>/):
  200 for a live token, for an ANONYMOUS visitor — that is the point;
  404 for an unknown, rotated, revoked or expired token, all identically;
  SNOW-1584: trips/trip.html with ``public_view``: the meeting card, trip
    notes, observations and the review, with no "…", Edit, + Add or
    Download GPX, and no trip uuid anywhere for a reader not on the trip;
    Join this trip, a sign-in link when signed out; a saver pointed at
    their trips; no organiser controls, whoever is looking;
  the meeting note is escaped (invariant 1);
  Cache-Control: no-store;
  429 past the (token, IP) rate limit;
  the meeting point renders as a three word address behind the SNOW-840
    ``what3words`` flag — linked to the square on what3words' own map —
    and as the coordinate pair, unlinked, with the flag off or
    the conversion failing — the same three states
    ``tests/trips/test_views.py`` asserts on the organiser's page, because
    one context builder feeds both and the two must not diverge.

The example trip (SNOW-1604):
  its share page is 200 for an anonymous visitor, dated today rather than
  its stored day, with the meeting point's stored three words, and no save
  card or trips:join URL; trips:join and trips:save_route_shared for its token are 404;
  /trips/example/ 302s to its share page, and 404s with no example set.

The rate-limit tests patch ``is_ratelimited`` rather than spending a real
budget: ``RATELIMIT_ENABLE`` is False under the development settings the
suite runs on, so a loop of requests would never trip anything. What is
worth asserting is the VIEW's branch — that a limited request answers 429
and does no work — and that is what the patch reaches. The same technique
``tests/routes/test_share_views.py`` uses.
"""

from __future__ import annotations

import datetime
import re
from typing import Any
from unittest.mock import patch

import pytest
import requests
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.locations.models import Location
from apps.public.sitemaps import SITEMAP_FILES
from apps.routes.models import Route
from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from apps.trips.services.shares import mint_trip_share
from tests.factories import (
    FieldObservationFactory,
    LocationFactory,
    TripFactory,
    UserFactory,
)
from tests.trips.recordings import verbier_trip

# The dd the meeting point renders into, tag and contents. The twin of
# tests/trips/test_views.py's, matched for the same reason: the map
# payload carries the same coordinates, so a whole-page search cannot
# tell "the address replaced the pair" from "the pair is still somewhere".
_MEETING_POINT_ELEMENT = re.compile(
    r'<(?P<tag>a|span)[^>]*data-testid="trip-meeting-point".*?</(?P=tag)>',
    re.DOTALL,
)

# Well before TripFactory's default date, so a minted link is live.
_NOW = "2026-01-10T09:00:00+00:00"


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTripShareCreate:
    """POST /trips/<uuid>/share/."""

    def test_returns_an_absolute_url_for_the_organiser(self, client: Client) -> None:
        """The body goes straight to the native share sheet."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.post(reverse("trips:share_create", args=[trip.uuid]))

        assert response.status_code == 200
        trip.refresh_from_db()
        assert trip.share_token is not None
        assert response.json()["url"].endswith(f"/trips/s/{trip.share_token}/")

    def test_minting_twice_stops_the_first_link_working(self, client: Client) -> None:
        """Rotation is the organiser's only revoke-and-reshare."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        first = client.post(reverse("trips:share_create", args=[trip.uuid])).json()[
            "url"
        ]
        client.post(reverse("trips:share_create", args=[trip.uuid]))

        client.logout()
        assert client.get(first).status_code == 404

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """Minting a link is the organiser's, and needs an account."""
        trip = TripFactory.create()
        response = client.post(reverse("trips:share_create", args=[trip.uuid]))
        assert response.status_code == 403

    def test_404_for_another_users_trip(self, client: Client) -> None:
        """Never 403 — no existence oracle."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())
        response = client.post(reverse("trips:share_create", args=[trip.uuid]))
        assert response.status_code == 404

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """django-ratelimit sets request.limited; the view answers 429."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        with (
            patch("apps.trips.views.mint_trip_share") as mint,
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        ):
            response = client.post(reverse("trips:share_create", args=[trip.uuid]))

        assert response.status_code == 429
        mint.assert_not_called()


def _revoke(client: Client, trip: Trip) -> Any:
    """POST Stop sharing for a trip."""
    return client.post(reverse("trips:share_revoke", args=[trip.uuid]))


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTripShareRevoke:
    """POST /trips/<uuid>/share/revoke/ (SNOW-1596)."""

    def test_turns_the_link_off(self, client: Client) -> None:
        """The old link then answers as any dead trip link does."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        old_link = reverse("trips:share_page", args=[trip.share_token])
        client.force_login(trip.created_by)

        response = _revoke(client, trip)

        assert response.status_code == 200
        assert response.json() == {"revoked": True}
        trip.refresh_from_db()
        assert trip.share_token is None
        client.logout()
        assert client.get(old_link).status_code == 404

    def test_is_idempotent(self, client: Client) -> None:
        """Revoking an unshared trip is a 200, not an error."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        assert _revoke(client, trip).status_code == 200
        assert _revoke(client, trip).status_code == 200

    def test_405_for_a_get(self, client: Client) -> None:
        """A write: a GET changes nothing."""
        trip = _shared()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:share_revoke", args=[trip.uuid]))

        assert response.status_code == 405
        trip.refresh_from_db()
        assert trip.share_is_live

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """Stopping a link is the organiser's, and needs an account."""
        trip = _shared()

        assert _revoke(client, trip).status_code == 403
        trip.refresh_from_db()
        assert trip.share_is_live

    def test_404_for_anyone_but_the_organiser(self, client: Client) -> None:
        """A participant and a stranger alike; the link stays live."""
        trip = _shared()
        participant = UserFactory.create()
        join_trip(participant, trip)

        for user in (participant, UserFactory.create()):
            client.force_login(user)
            assert _revoke(client, trip).status_code == 404
        trip.refresh_from_db()
        assert trip.share_is_live

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """As the mint."""
        trip = _shared()
        client.force_login(trip.created_by)

        with (
            patch("apps.trips.views.revoke_trip_share") as revoke,
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        ):
            response = _revoke(client, trip)

        assert response.status_code == 429
        revoke.assert_not_called()


def _share_page(client: Client, trip: Trip) -> str:
    """Return the share page for a trip with a live link.

    Args:
        client: The test client, signed in or not.
        trip: The trip, already shared.

    Returns:
        The rendered page.

    """
    response = client.get(reverse("trips:share_page", args=[trip.share_token]))
    assert response.status_code == 200
    return response.content.decode()


def _shared(**kwargs: Any) -> Trip:
    """Return a trip with a live link, its row refreshed."""
    trip = TripFactory.create(**kwargs)
    mint_trip_share(trip.created_by, trip.uuid)
    trip.refresh_from_db()
    return trip


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTripSharePage:
    """GET /trips/s/<token>/ — the page a recipient opens."""

    def test_200_for_an_anonymous_visitor_holding_a_live_link(
        self, client: Client
    ) -> None:
        """The whole point: they see what they were sent, before signing in."""
        trip = _shared(name="Rosablanche")

        html = _share_page(client, trip)

        assert "Rosablanche" in html
        assert 'data-testid="trip-summary"' in html
        assert 'id="trip-map-payload"' in html

    def test_404_for_unknown_rotated_and_expired_alike(self, client: Client) -> None:
        """One answer, so a guesser learns nothing from the difference.

        All three dead states, each reached the way it really is: a token
        that never existed, one replaced by sharing again, and one whose
        window has closed against the frozen clock.
        """
        rotated = _shared()
        old_token = rotated.share_token
        mint_trip_share(rotated.created_by, rotated.uuid)
        TripFactory.create(
            share_token="expired0001",
            share_expires_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        )

        for token in ("neverexisted", old_token, "expired0001"):
            url = reverse("trips:share_page", args=[token])
            assert client.get(url).status_code == 404, token

    def test_renders_the_trip_page(self, client: Client) -> None:
        """SNOW-1584: trips/trip.html, not the old thin share page."""
        trip = _shared()

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert [t.name for t in response.templates][0] == "trips/trip.html"
        assert response.context["public_view"] is True
        assert response.context["can_edit"] is False

    def test_carries_the_notes_observations_and_the_review(
        self, client: Client
    ) -> None:
        """The meeting card, trip notes, observations and the timeline."""
        trip = verbier_trip(
            notes="Great snow off the Col de la Chaux.",
            description="Meet at Médran.",
        )
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        FieldObservationFactory.create(trip=trip)

        html = _share_page(client, trip)

        order = [
            html.index(marker)
            for marker in (
                'data-testid="trip-recap"',
                'data-testid="trip-description"',
                'data-testid="trip-notes"',
                'data-testid="trip-page-observations"',
                'data-testid="explorer-review"',
            )
        ]
        assert order == sorted(order)
        assert 'data-testid="explorer-timeline"' in html
        assert 'data-testid="explorer-day"' not in html
        actions = html[html.index('data-testid="trip-review-actions"') :]
        assert "View on the map" in actions
        assert "Download GPX" not in actions
        assert f'href="/map/?trip_share={trip.share_token}"' in actions

    def test_empty_cards_are_left_out(self, client: Client) -> None:
        """No notes and no observations: neither card, and no + Add."""
        html = _share_page(client, _shared(notes=""))

        assert 'data-testid="trip-page-notes-cards"' not in html

    @pytest.mark.parametrize("signed_in", [False, True])
    def test_a_non_member_is_handed_no_uuid_and_no_action(
        self, client: Client, signed_in: bool
    ) -> None:
        """No uuid anywhere in the HTML, no "…", no Edit, no + Add, no GPX.

        Anonymous and signed in but not on the trip alike: every action is
        uuid-addressed, and the uuid is the savers' identifier.
        """
        trip = verbier_trip(notes="Good corn.")
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        FieldObservationFactory.create(trip=trip)
        if signed_in:
            client.force_login(UserFactory.create())

        html = _share_page(client, trip)

        assert str(trip.uuid) not in html
        assert reverse("trips:gpx", args=[trip.uuid]) not in html
        for absent in (
            'id="trip-page-actions-menu"',
            "data-overflow-menu",
            'data-testid="trip-edit"',
            'data-testid="trip-notes-action"',
            'data-testid="trip-observe-action"',
            'data-testid="trip-actions"',
            'data-testid="trip-remove-form"',
            "Download GPX",
            "Add observation",
            "Add notes",
            "Stop sharing",
            'data-testid="trip-share-note"',
        ):
            assert absent not in html, absent

    def test_an_anonymous_reader_is_asked_to_sign_in(self, client: Client) -> None:
        """Join this trip, as a sign-in link carrying ?next=."""
        trip = _shared()

        html = _share_page(client, trip)

        save = html[html.index('id="trip-save"') :]
        assert "Join this trip" in save
        assert "next=" in save
        assert 'data-testid="trip-save-form"' not in html

    def test_a_signed_in_non_member_can_save_it(self, client: Client) -> None:
        """The token-addressed join."""
        trip = _shared()
        client.force_login(UserFactory.create())

        html = _share_page(client, trip)

        assert 'data-testid="trip-save-form"' in html
        assert f'hx-post="{reverse("trips:join", args=[trip.share_token])}"' in html

    def test_a_participant_is_taken_to_the_trip_page(self, client: Client) -> None:
        """Someone on the trip lands on its own page, with their controls."""
        trip = _shared()
        saver = UserFactory.create()
        join_trip(saver, trip)
        client.force_login(saver)

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 302
        assert response["Location"] == reverse("trips:detail", args=[trip.uuid])
        assert response["Cache-Control"] == "no-store"
        page = client.get(response["Location"]).content.decode()
        assert "Add observation" in page
        assert 'id="trip-page-actions-menu"' in page
        assert "Plan again" in page
        assert "Leave this trip" in page

    def test_the_organiser_is_taken_to_the_trip_page(self, client: Client) -> None:
        """The organiser is on the trip too, so the link opens their page."""
        trip = _shared()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 302
        assert response["Location"] == reverse("trips:detail", args=[trip.uuid])

    def test_the_meeting_note_is_escaped(self, client: Client) -> None:
        """Invariant 1 — no mark_safe on user-supplied content."""
        trip = _shared(description="<script>alert(1)</script>")

        html = _share_page(client, trip)

        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html

    def test_is_never_stored_by_an_intermediate_cache(self, client: Client) -> None:
        """The page varies with who is signed in, so it must not be shared."""
        trip = _shared()

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response["Cache-Control"] == "no-store"

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """30/h per (token, IP) — the token-guessing surface's bound.

        Answered BEFORE the lookup, so a scanner past its budget cannot
        even learn whether the token it guessed exists.
        """
        trip = _shared()

        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 429

    def test_head_is_allowed(self, client: Client) -> None:
        """Unfurlers HEAD a link before they GET it."""
        trip = _shared()

        response = client.head(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 200


@freeze_time(_NOW)
@pytest.mark.django_db
class TestOrganiserShareControls:
    """The organiser's own page carries Share trip in its "…" menu."""

    def test_share_trip_is_in_the_menu(self, client: Client) -> None:
        """SNOW-1584: a menu item, not a button in a row."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        menu = html[html.index('id="trip-page-actions-menu"') :]
        assert f'data-trip-share="{trip.uuid}"' in menu
        assert 'data-testid="trip-share-action"' not in html

    def test_the_root_carries_the_revoke_url_template(self, client: Client) -> None:
        """SNOW-1596: the band's Stop sharing posts to trips:share_revoke."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-trip-share-revoke-url="/trips/__UUID__/share/revoke/"' in html


@freeze_time(_NOW)
@pytest.mark.django_db
class TestSharePageMetadata:
    """The card the link unfurls as, and the robots directive beside it."""

    def _html(self, client: Client) -> str:
        """Return the rendered share page for a freshly shared trip."""
        trip = TripFactory.create(name="Rosablanche", date=datetime.date(2026, 3, 14))
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        return client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

    def test_emits_the_full_sharing_set(self, client: Client) -> None:
        """Unfurling as a card in a message is the point of the link."""
        html = self._html(client)
        for tag in (
            '<meta property="og:title"',
            '<meta property="og:description"',
            '<meta name="twitter:title"',
            '<meta name="twitter:description"',
            '<meta property="og:url"',
        ):
            assert tag in html, tag

    def test_the_card_names_the_trip_and_its_day(self, client: Client) -> None:
        """A card reading "Snowdesk" tells a recipient nothing."""
        html = self._html(client)
        assert "Rosablanche" in html
        assert "14 March 2026" in html

    def test_is_noindex(self, client: Client) -> None:
        """An unguessable URL in a search result would defeat the token."""
        assert '<meta name="robots" content="noindex, nofollow">' in self._html(client)

    def test_the_object_page_is_not_noindex_by_accident(self, client: Client) -> None:
        """`noindex` is opt-in — an omitted parameter must not set it.

        The reason the partial tests ``noindex is True`` rather than
        truthiness: an unpassed variable resolves to the empty string, and
        a page that acquired a robots directive by accident is a page that
        silently left the index.
        """
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        assert 'name="robots"' not in html


@pytest.mark.django_db
def test_the_sitemap_lists_no_trip_url(client: Client) -> None:
    """Per-user and token-bearing pages stay out of the sitemap.

    Asserted rather than assumed because the exclusion is by omission —
    ``SITEMAP_FILES`` lists sections rather than excluding routes — so nothing
    else would notice a trips section being added.
    """
    TripFactory.create()
    body = "".join(
        client.get(reverse("sitemap_file", kwargs={"name": name})).content.decode()
        for name in SITEMAP_FILES
    )
    assert "/trips/" not in body


@freeze_time(_NOW)
@pytest.mark.django_db
class TestSharePageMeetingPoint:
    """The meeting point on the PUBLIC page (SNOW-840).

    The surface that matters most: the recipient of a link is exactly the
    person who cannot ask the organiser where 46.080012, 7.318197 is. The
    assertions mirror the organiser page's, because ``_trip_context``
    builds both and a divergence would mean two people on one trip
    reading the meeting point two different ways.
    """

    def _shared_trip(self, cached: bool = False) -> Trip:
        """Return a shared trip whose meeting point is at a known square.

        Args:
            cached: When True, the meeting point carries a FRESH cached
                three word address, which needs no conversion call.

        Returns:
            The trip, with a live share token.

        """
        meeting_point: Location = LocationFactory.create(
            anonymous=True,
            latitude=46.080012,
            longitude=7.318197,
            what3words="filled.count.soap" if cached else None,
            what3words_fetched_at=timezone.now() if cached else None,
        )
        trip = TripFactory.create(meeting_point=meeting_point)
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        return trip

    def _meeting_point_element(self, client: Client, trip: Trip) -> str:
        """Return the meeting-point ``<dd>`` from the rendered share page.

        Args:
            client: The test client, signed out — a link-holder need not
                have an account.
            trip: The shared trip.

        Returns:
            The element's source, tag and contents.

        """
        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()
        match = _MEETING_POINT_ELEMENT.search(html)
        assert match is not None, "the page rendered no meeting point"
        return match.group(0)

    def test_the_route_sentence_renders_with_the_flag_off(self, client: Client) -> None:
        """Flag off: the route sentence and a maps link, never the numbers.

        SNOW-1214. A meeting point never shows its latitude and longitude;
        and the flag-off page makes no conversion call.
        """
        trip = self._shared_trip()

        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            rendered = self._meeting_point_element(client, trip)

        assert "6.7 km west of the route&#x27;s start" in rendered
        # SNOW-1584: no "Open in maps" on the meeting card.
        assert "Open in maps" not in rendered
        assert "46.080012, 7.318197" not in rendered
        assert "///" not in rendered
        mock_get.assert_not_called()

    @override_flag("what3words", active=True)
    def test_the_address_renders_with_the_flag_on(self, client: Client) -> None:
        """An anonymous link-holder gets the address, and no coordinate even
        in the title (SNOW-1214).
        """
        trip = self._shared_trip(cached=True)

        rendered = self._meeting_point_element(client, trip)

        assert "///filled.count.soap" in rendered
        assert "46.080012" not in rendered

    @override_flag("what3words", active=True)
    @override_settings(WHAT3WORDS_MAP_BASE_URL="https://w3w.example")
    def test_the_address_links_to_the_square_for_a_link_holder(
        self, client: Client
    ) -> None:
        """The recipient can see the square, not just read three words.

        This is the surface the link is FOR: somebody who was sent the
        trip and is working out whether they can find the meeting point.
        Off-site, so it opens away and hands what3words no handle on this
        page.
        """
        trip = self._shared_trip(cached=True)

        rendered = self._meeting_point_element(client, trip)

        assert 'href="https://w3w.example/filled.count.soap"' in rendered
        assert 'target="_blank"' in rendered
        assert 'rel="noopener noreferrer"' in rendered

    def test_the_fallback_carries_no_link(self, client: Client) -> None:
        """SNOW-1584: the route sentence alone, no maps link, no coordinate."""
        rendered = self._meeting_point_element(client, self._shared_trip())

        assert "href=" not in rendered
        assert "46.080012" not in rendered

    @override_flag("what3words", active=True)
    def test_a_failing_conversion_falls_back_to_the_route_sentence(
        self, client: Client, settings: Settings
    ) -> None:
        """A what3words outage must not take the public page with it, and
        must not put the coordinate on it (SNOW-1214).
        """
        settings.WHAT3WORDS_API_KEY = "test-key"
        trip = self._shared_trip()

        with patch(
            "apps.ingest.sources.what3words.requests.get",
            side_effect=requests.Timeout("too slow"),
        ):
            response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 200
        html = response.content.decode()
        assert "6.7 km west of the route&#x27;s start" in html
        assert "46.080012, 7.318197" not in html


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheExampleTrip:
    """The sample shared trip the homepage opens (SNOW-1604)."""

    def _example(self) -> Trip:
        """Return the example trip, stored on an old day, at Médran.

        Returns:
            The example trip, shared and marked.

        """
        meeting_point: Location = LocationFactory.create(
            anonymous=True,
            latitude=46.0939,
            longitude=7.2341,
            what3words="bead.shout.tailwind",
            what3words_fetched_at=timezone.now(),
        )
        return TripFactory.create(
            example=True,
            name="Backside Mont Fort",
            date=datetime.date(2025, 3, 14),
            meeting_point=meeting_point,
        )

    @override_flag("what3words", active=True)
    def test_an_anonymous_visitor_sees_it_dated_today(self, client: Client) -> None:
        """Today's day, not the stored one, and the stored three words."""
        trip = self._example()

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        assert response.status_code == 200
        html = response.content.decode()
        assert "Backside Mont Fort" in html
        assert 'data-testid="trip-date">Sat 10 Jan 2026<' in html
        assert "14 Mar 2025" not in html
        assert response.context["trip"].date == datetime.date(2026, 1, 10)
        assert "///bead.shout.tailwind" in html
        trip.refresh_from_db()
        assert trip.date == datetime.date(2025, 3, 14)

    def test_it_has_no_save_card_and_no_join_url(self, client: Client) -> None:
        """Nobody joins the example, so the page offers nothing to save."""
        trip = self._example()
        client.force_login(UserFactory.create())

        html = _share_page(client, trip)

        assert 'data-testid="trip-save"' not in html
        assert reverse("trips:join", args=[trip.share_token]) not in html
        assert "View on the map" in html

    def test_join_is_404_for_its_token(self, client: Client) -> None:
        """Even a signed-in visitor holding the link cannot join it."""
        trip = self._example()
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            reverse("trips:join", args=[trip.share_token]), HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 404
        assert not trip.participants.filter(user=user).exists()

    def test_its_route_cannot_be_saved_from_its_token(self, client: Client) -> None:
        """The route-save endpoint answers the example's token with a 404."""
        trip = self._example()
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            reverse("trips:save_route_shared", args=[trip.share_token]),
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 404
        assert not Route.objects.for_user(user).exists()

    def test_the_fixed_address_redirects_to_its_share_page(
        self, client: Client
    ) -> None:
        """/trips/example/ opens the share page, with no sign-in."""
        trip = self._example()

        response = client.get("/trips/example/")

        assert response.status_code == 302
        assert response["Location"] == reverse(
            "trips:share_page", args=[trip.share_token]
        )
        assert response["Cache-Control"] == "no-store"
        assert client.get(response["Location"]).status_code == 200

    def test_the_fixed_address_is_404_with_no_example(self, client: Client) -> None:
        """Like routes:example, nothing to open is a 404, not a guess."""
        _shared()

        assert client.get(reverse("trips:example")).status_code == 404
