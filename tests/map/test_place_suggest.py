"""
tests/map/test_place_suggest.py — a reader's suggestion for a listed place
(apps.map.place_suggest.place_suggest_partial, SNOW-1610).

The sheet's inline form posts here. HTMX only (400 otherwise); 403 signed
out; 404 for a place that is not listed; 400 for a bad value or no source;
409 for a duplicate; 429 over the daily cap or the per-minute rate. A saved
suggestion appears in the sheet's next render.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from freezegun import freeze_time

from apps.locations.models import Location, PlaceSuggestion
from tests.factories import LocationFactory, PlaceSuggestionFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_rate_limit() -> None:
    """Start each test with an empty rate-limit cache."""
    cache.clear()


@pytest.fixture
def place() -> Location:
    """Return a listed village."""
    location: Location = LocationFactory.create(place=True, name="Bruson")
    return location


@pytest.fixture
def reader(client: Client) -> Any:
    """Return a signed-in reader."""
    user = UserFactory.create(is_staff=False)
    client.force_login(user)
    return user


def _post(client: Client, place: Location, htmx: bool = True, **data: str) -> Any:
    """POST a suggestion as the sheet script does."""
    payload = {"field": "LIFTS", "value": "12", "source": "Lift map", **data}
    url = reverse("public:place_suggest", kwargs={"short_id": place.short_id})
    return client.post(url, payload, headers={"HX-Request": "true"} if htmx else None)


def test_a_plain_request_is_a_400(client: Client, place: Location, reader: Any) -> None:
    """HTMX only (invariant 4)."""
    assert _post(client, place, htmx=False).status_code == 400
    assert not PlaceSuggestion.objects.exists()


def test_a_get_is_refused(client: Client, place: Location, reader: Any) -> None:
    """POST only."""
    url = reverse("public:place_suggest", kwargs={"short_id": place.short_id})
    assert client.get(url, HTTP_HX_REQUEST="true").status_code == 405


def test_signed_out_is_a_403(client: Client, place: Location) -> None:
    """A signed-out reader is asked to sign in, and nothing is saved."""
    response = _post(client, place)

    assert response.status_code == 403
    assert response.json()["error"] == "sign_in"
    assert not PlaceSuggestion.objects.exists()


def test_an_unlisted_place_is_a_404(client: Client, reader: Any) -> None:
    """A removed place takes no suggestions."""
    removed = LocationFactory.create(place=True, listed=False)

    assert _post(client, removed).status_code == 404


def test_a_saved_suggestion_is_a_201(
    client: Client, place: Location, reader: Any
) -> None:
    """The row is the reader's, open, with its value and source."""
    response = _post(client, place)

    assert response.status_code == 201
    suggestion = PlaceSuggestion.objects.get()
    assert suggestion.user == reader
    assert suggestion.location == place
    assert (suggestion.field, suggestion.value, suggestion.source) == (
        "LIFTS",
        "12",
        "Lift map",
    )


def test_a_bad_value_is_a_400_with_a_message(
    client: Client, place: Location, reader: Any
) -> None:
    """The message is the translated sentence the sheet toasts."""
    response = _post(client, place, value="lots")

    assert response.status_code == 400
    assert response.json() == {"error": "invalid", "message": "Enter a whole number."}


def test_a_missing_source_is_a_400(
    client: Client, place: Location, reader: Any
) -> None:
    """A source is required."""
    assert _post(client, place, source="").status_code == 400


def test_a_duplicate_is_a_409(client: Client, place: Location, reader: Any) -> None:
    """One open suggestion per fact per place."""
    _post(client, place)

    response = _post(client, place, value="14")

    assert response.status_code == 409
    assert response.json()["error"] == "conflict"


def test_over_the_daily_cap_is_a_429(
    client: Client, place: Location, reader: Any
) -> None:
    """Ten in 24 hours already: told so, nothing saved."""
    for _ in range(10):
        PlaceSuggestionFactory.create(user=reader)

    response = _post(client, place)

    assert response.status_code == 429
    assert response.json()["error"] == "limit"
    assert not PlaceSuggestion.objects.for_place(place).exists()


def test_over_the_minute_rate_is_a_429(
    client: Client, place: Location, reader: Any, settings: Any
) -> None:
    """More than ten posts a minute are refused before the service runs.

    The clock is held still: django-ratelimit counts in fixed one-minute
    windows, so eleven posts that straddle a window's edge on a slow runner
    land in two windows, neither over ten, and the eleventh is let through.
    """
    settings.RATELIMIT_ENABLE = True
    with freeze_time():
        for _ in range(10):
            _post(client, place, field="NOPE")

        response = _post(client, place)

    assert response.status_code == 429
    assert not PlaceSuggestion.objects.exists()


def test_the_suggestion_appears_in_the_next_render(
    client: Client, place: Location, reader: Any
) -> None:
    """The sheet the script re-reads shows it, as the reader's own."""
    _post(client, place, field="TOP_HEIGHT", value="2300")

    url = reverse("public:place_sheet_partial", kwargs={"short_id": place.short_id})
    content = client.get(url, HTTP_HX_REQUEST="true").content.decode()

    assert "2,300 m" in content
    assert "You · unchecked" in content
