"""
tests/trips/test_panel_views.py — the Saved tab's Trips list (SNOW-1479).

Covers ``trips:panel_list``, ``trips:rename`` and ``trips:delete``'s panel
mode:
  - panel_list: 400 without HTMX, 403 for a visitor; scoped by
    participation; upcoming soonest first (today included), then past, most
    recent first;
  - an organiser's row has the "…" menu of View on the map, Add
    observation, Add trip notes, Upload GPX, Share, Rename, Delete in that
    order, on any day; a participant's plan has a "…" of View on the map
    and Add observation (SNOW-1570); every row's name links to the trip's
    page (``trips:detail``, SNOW-1570), and View on the map to the map on
    the trip (``/map/?trip=<uuid>``);
  - rename: 400 without HTMX, 403 for a visitor, 404 for another user's
    trip, and the row re-rendered with the new name;
  - delete with ``?panel=1``: an empty 200 with no ``HX-Redirect``;
  - SNOW-1568: Coming up (today included) then Earlier, each under its
    heading, plans and tours together; a tour's organiser menu is Add
    observation, Edit trip notes, Upload GPX, Save to my routes (or "Route
    saved"), Plan a trip, Share, Edit route, Rename, Delete, after View on
    the map; a participant's is a "…" of View on the map, Add observation
    and Plan a trip, with no Share even with a live link.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from tests.factories import RouteFactory, TripFactory, UserFactory

_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
LIST_URL = "/trips/partials/list/"


def _menu_words(content: str, uuid: object) -> list[str]:
    """Return the visible words of a trip row's "…" menu items, in order."""
    menu = re.search(
        r'<ul\s+id="trip-actions-menu-%s"\s+role="menu".*?</ul>' % uuid, content, re.S
    )
    assert menu
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for item in re.findall(
            r'<button\b[^>]*role="menuitem"[^>]*>(.*?)</button>', menu.group(0), re.S
        )
    ]


@pytest.mark.django_db
class TestTripPanelList:
    """GET /trips/partials/list/."""

    def test_htmx_only(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        assert client.get(LIST_URL).status_code == 400

    def test_a_visitor_is_refused(self, client: Client) -> None:
        assert client.get(LIST_URL, **_HTMX).status_code == 403

    def test_reverses_to_its_url(self) -> None:
        assert reverse("trips:panel_list") == LIST_URL

    def test_scoped_by_participation(self, client: Client) -> None:
        reader = UserFactory.create()
        TripFactory.create(created_by=reader, name="Mine")
        joined = TripFactory.create(name="Joined")
        join_trip(reader, joined)
        TripFactory.create(name="Someone else's")
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Mine" in content
        assert "Joined" in content
        assert "Someone else" not in content

    def test_upcoming_soonest_first_then_past_most_recent_first(
        self, client: Client
    ) -> None:
        reader = UserFactory.create()
        today = timezone.localdate()
        for name, days in (
            ("Later", 5),
            ("Yesterday", -1),
            ("Today", 0),
            ("Long ago", -30),
            ("Tomorrow", 1),
        ):
            TripFactory.create(
                created_by=reader,
                name=name,
                date=today + datetime.timedelta(days=days),
            )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        labels = [
            m.strip()
            for m in re.findall(
                r'data-testid="trip-panel-row-label"[^>]*>([^<]*)<', content
            )
        ]
        assert labels == ["Today", "Tomorrow", "Later", "Yesterday", "Long ago"]

    def test_an_organisers_row_has_every_action(self, client: Client) -> None:
        # A future plan: there is no date gate (Hugo, 2026-11-26).
        trip = TripFactory.create(
            name="Rosablanche", date=timezone.localdate() + datetime.timedelta(days=2)
        )
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _menu_words(content, trip.uuid) == [
            "Add observation",
            "Add trip notes",
            "Upload GPX",
            "Share",
            "Rename",
            "Delete",
        ]
        assert f'data-trip-panel-share="{trip.uuid}"' in content
        assert f'data-trip-rename="{trip.uuid}"' in content
        assert f'hx-post="/trips/partials/{trip.uuid}/delete/?panel=1"' in content
        assert "data-row-renameable" in content

    def test_a_participants_plan_is_a_menu_of_view_and_observe(
        self, client: Client
    ) -> None:
        """SNOW-1570: View on the map and Add observation, so a "…" (rule 5)."""
        trip = TripFactory.create(name="Mont Fort")
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "data-row-renameable" not in content
        assert _items(content, trip.uuid) == ["View on the map", "Add observation"]
        assert 'aria-label="Add an observation to Mont Fort"' in content

    @pytest.mark.parametrize(
        ("tour", "organiser"),
        [(False, True), (False, False), (True, True), (True, False)],
        ids=["organised-plan", "joined-plan", "organised-tour", "joined-tour"],
    )
    def test_every_rows_name_links_to_the_trip_page(
        self, client: Client, tour: bool, organiser: bool
    ) -> None:
        """SNOW-1570: a row opens its trip's page, plan or trip."""
        trip = TripFactory.create(tour=tour, name="Mont Fort")
        reader = trip.created_by
        if not organiser:
            reader = UserFactory.create()
            join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        label = re.search(
            r'<a\s+href="([^"]*)"\s+data-row-label\s+data-testid="trip-panel-row-label"',
            content,
        )
        assert label
        assert label.group(1) == reverse("trips:detail", kwargs={"uuid": trip.uuid})

    @pytest.mark.parametrize("organiser", [True, False], ids=["organiser", "joiner"])
    def test_every_rows_menu_has_view_on_the_map(
        self, client: Client, organiser: bool
    ) -> None:
        """SNOW-1570: the way to the trip on the map, first in the menu."""
        trip = TripFactory.create(name="Mont Fort")
        reader = trip.created_by
        if not organiser:
            reader = UserFactory.create()
            join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, trip.uuid)[0] == "View on the map"
        assert re.search(
            r'href="%s"\s+data-trip-panel-view="%s"'
            % (re.escape(f"{reverse('public:map')}?trip={trip.uuid}"), trip.uuid),
            content,
        )

    def test_no_trips_says_how_to_plan_one(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        content = client.get(LIST_URL, **_HTMX).content.decode()
        assert 'data-testid="trip-panel-empty"' in content


def _items(content: str, uuid: object) -> list[str]:
    """Return every menu item's words in a row's menu, links included."""
    menu = re.search(
        r'<ul\s+id="trip-actions-menu-%s"\s+role="menu".*?</ul>' % uuid, content, re.S
    )
    assert menu
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for item in re.findall(
            r'<(?:a|button)\b[^>]*role="menuitem"[^>]*>(.*?)</(?:a|button)>',
            menu.group(0),
            re.S,
        )
    ]


@pytest.mark.django_db
class TestTripPanelPlansAndTours:
    """SNOW-1568: Coming up then Earlier, and a recorded trip's menu."""

    def test_coming_up_then_earlier_each_under_its_heading(
        self, client: Client
    ) -> None:
        reader = UserFactory.create()
        today = timezone.localdate()
        TripFactory.create(created_by=reader, name="Today", date=today)
        TripFactory.create(
            created_by=reader,
            name="Next week",
            date=today + datetime.timedelta(7),
        )
        TripFactory.create(
            created_by=reader, name="Last week", date=today - datetime.timedelta(7)
        )
        TripFactory.create(
            created_by=reader,
            tour=True,
            name="Old tour",
            date=today - datetime.timedelta(30),
        )
        TripFactory.create(
            created_by=reader,
            tour=True,
            name="New tour",
            date=today - datetime.timedelta(2),
        )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        upcoming_at = content.index('data-testid="trip-panel-section-upcoming"')
        earlier_at = content.index('data-testid="trip-panel-section-earlier"')
        assert upcoming_at < earlier_at
        assert "Coming up" in content
        assert "Earlier" in content
        labels = re.findall(
            r'data-testid="trip-panel-row-label"[^>]*>([^<]*)<', content
        )
        assert [label.strip() for label in labels] == [
            "Today",
            "Next week",
            "New tour",
            "Last week",
            "Old tour",
        ]
        # SNOW-1568: the plan and tour colours went with the split.
        assert "text-status-info-text" not in content
        assert "text-status-success-text" not in content

    def test_nothing_earlier_no_earlier_heading(self, client: Client) -> None:
        trip = TripFactory.create(date=timezone.localdate())
        client.force_login(trip.created_by)
        content = client.get(LIST_URL, **_HTMX).content.decode()
        assert 'data-testid="trip-panel-section-earlier"' not in content

    def test_an_organisers_tour_menu(self, client: Client, settings: Settings) -> None:
        # No GPX Explorer, so Share is the one item (SNOW-1572).
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = False
        tour = TripFactory.create(tour=True, name="Pigne")
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, tour.uuid) == [
            # SNOW-1570: View on the map leads; the name opens the page.
            "View on the map",
            # Hugo, 2026-11-26: Add observation, then Trip notes.
            "Add observation",
            "Edit trip notes",
            "Upload GPX",
            # SNOW-1568: after Upload GPX, on a recorded trip.
            "Save to my routes",
            "Plan a trip",
            "Share",
            "Edit route",
            "Rename",
            "Delete",
        ]
        assert f"/trips/new/?trip={tour.uuid}" in content
        assert f'href="{reverse("public:map")}?trip={tour.uuid}"' in content
        assert reverse("trips:save_recorded_route", args=[tour.uuid]) in content

    def test_once_saved_the_menu_says_route_saved(self, client: Client) -> None:
        """SNOW-1568: never offered twice."""
        route = RouteFactory.create(skied=True)
        tour = route.skied_on_trip
        assert tour is not None
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Route saved" in content
        assert "Save to my routes" not in content
        assert reverse("trips:save_recorded_route", args=[tour.uuid]) not in content

    def test_an_unrecorded_trip_offers_no_save(self, client: Client) -> None:
        """SNOW-1568: only a recorded line can be saved."""
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Save to my routes" not in content
        assert "Route saved" not in content

    def test_the_list_is_one_query_per_trip_kind(self, client: Client) -> None:
        """The saved-route flag is an Exists, not a query per row."""
        reader = UserFactory.create()
        for _ in range(3):
            RouteFactory.create(skied=True, user=reader)
        client.force_login(reader)
        with CaptureQueriesContext(connection) as few:
            client.get(LIST_URL, **_HTMX)
        RouteFactory.create(skied=True, user=reader)
        with CaptureQueriesContext(connection) as more:
            client.get(LIST_URL, **_HTMX)
        assert len(more) == len(few)

    def test_a_participants_tour_row_is_a_menu_of_two(self, client: Client) -> None:
        """Add observation and Plan a trip: two, so a "…" menu (rule 5)."""
        tour = TripFactory.create(tour=True, name="Pigne")
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, tour.uuid) == [
            "View on the map",
            "Add observation",
            "Plan a trip",
        ]
        assert f'href="/trips/new/?trip={tour.uuid}"' in content
        assert "data-row-renameable" not in content

    def test_a_participant_has_no_share_even_with_a_live_link(
        self, client: Client
    ) -> None:
        """As a participant on a plan has none."""
        tour = TripFactory.create(
            tour=True,
            share_token="tok123",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "/trips/s/tok123/" not in content
        assert f'data-trip-panel-share="{tour.uuid}"' not in content


@pytest.mark.django_db
class TestTripRename:
    """POST /trips/partials/<uuid>/rename/."""

    def test_htmx_only(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "New"}
        )
        assert response.status_code == 400

    def test_a_visitor_is_refused(self, client: Client) -> None:
        trip = TripFactory.create()
        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "New"}, **_HTMX
        )
        assert response.status_code == 403

    def test_404_for_another_users_trip(self, client: Client) -> None:
        trip = TripFactory.create(name="Theirs")
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "Mine now"}, **_HTMX
        )

        assert response.status_code == 404
        trip.refresh_from_db()
        assert trip.name == "Theirs"

    def test_renames_and_answers_the_row(self, client: Client) -> None:
        trip = TripFactory.create(name="Old")
        client.force_login(trip.created_by)

        response = client.post(
            reverse("trips:rename", args=[trip.uuid]),
            {"name": "  Rosablanche  "},
            **_HTMX,
        )

        assert response.status_code == 200
        trip.refresh_from_db()
        assert trip.name == "Rosablanche"
        assert f'id="trip-{trip.uuid}"' in response.content.decode()

    def test_a_blank_name_falls_back_to_the_route(self, client: Client) -> None:
        trip = TripFactory.create(name="Old")
        client.force_login(trip.created_by)
        client.post(reverse("trips:rename", args=[trip.uuid]), {"name": ""}, **_HTMX)
        trip.refresh_from_db()
        assert trip.name == ""
        assert trip.display_name == trip.route_name


@pytest.mark.django_db
class TestTripDeletePanelMode:
    """POST /trips/partials/<uuid>/delete/?panel=1."""

    def test_empty_200_with_no_redirect(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.post(
            reverse("trips:delete", args=[trip.uuid]) + "?panel=1", **_HTMX
        )

        assert response.status_code == 200
        assert response.content == b""
        assert "HX-Redirect" not in response
        assert not Trip.objects.filter(pk=trip.pk).exists()

    def test_without_it_still_redirects(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.post(reverse("trips:delete", args=[trip.uuid]), **_HTMX)
        assert response["HX-Redirect"] == reverse("trips:list")


@pytest.mark.django_db
class TestTripPanelShareTrack:
    """SNOW-1572: a recorded trip's row menu offers Share trip and Share track."""

    @pytest.fixture(autouse=True)
    def _explorer(self, settings: Settings) -> None:
        """Serve the GPX Explorer, which Share track links to."""
        settings.EXPLORER_HOST = "gpx.example.test"

    def test_a_recorded_trip_offers_both(self, client: Client) -> None:
        """Share trip, then Share track, where Share was."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        words = _items(content, trip.uuid)
        assert "Share trip" in words
        assert words.index("Share track") == words.index("Share trip") + 1
        assert "Share" not in words
        assert f'data-trip-panel-track-share="{trip.uuid}"' in content

    def test_a_plan_keeps_the_single_share(self, client: Client) -> None:
        """A plan has no track to share."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        words = _items(content, trip.uuid)
        assert "Share" in words
        assert "Share trip" not in words
        assert "Share track" not in words
        assert "data-trip-panel-track-share" not in content

    def test_a_participant_has_neither(self, client: Client) -> None:
        """Sharing is the organiser's."""
        trip = TripFactory.create(tour=True)
        reader = UserFactory.create()
        join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "data-trip-panel-track-share" not in content
