"""
tests/favourites/test_views.py — Tests for apps.favourites.views.

Covers:
  favourite_create — anonymous → 403; non-HTMX → 400; rate-limited → 429;
                      invalid lat/lon → 400; name over max_length → 400;
                      valid submit → 200 + creates row;
                      cap reached → 409 with the limit-reached partial.
  favourite_create_from_resort (SNOW-499) — happy path (200 + resort FK
                      set); cap reached → 409 with the limit partial;
                      anonymous → 403; non-HTMX → 400; missing
                      resort_slug → 400; unknown resort_slug → 404;
                      ungeocoded resort → 422.
  favourite_resort_toggle (SNOW-504) — first POST creates, second POST
                      deletes the (user, resort) Favourite; cap reached →
                      409 with the limit partial; anonymous → 403;
                      non-HTMX → 400; unknown slug → 404; ungeocoded
                      resort → 422; rate-limited → 429.
  favourite_region_alerts (SNOW-1498) — anonymous → 403; non-HTMX → 400;
                      rate-limited POST → 429, GET never limited; flag
                      off, no Account or unknown region → 404; GET reads
                      the switch, no-store; on for an unfollowed region pins it and sends
                      HX-Trigger region-pin-changed; on/off for followed
                      places flips them and pins nothing; off deletes
                      nothing; the cap answers the switch, off, with the
                      limit line; account alerts off → the switch still
                      works, says so and leaves the account alone.
  favourite_rename — owner isolation (user A cannot rename user B's pin);
                      name over max_length → 400; updated_at advances.
  favourite_delete — owner isolation (user A cannot delete user B's pin);
                      row survives when a non-owner attempts deletion.
  favourite_card — owner GET 200; non-owner uuid → 404 (no existence
                    oracle); anon → 403; non-HTMX → 400; region-null →
                    no-coverage note; region + rating → danger tile +
                    bulletin link; unnamed favourite → coordinate
                    fallback.
  favourite_detail_redirect (SNOW-800) — owner GET 301 to the pin's weather
                    page; no location → 404; the old SNOW-507 page is gone.
                    Formerly: owner GET 200 full page with page chrome
                    plus the card content; non-owner uuid → 404; unknown
                    uuid → 404; anon → 403; response carries
                    Cache-Control: private, no-store.
  card heading rank — the card's title states its own level per caller
                    (``heading_tag``): ``h1`` on the retired detail page (the pin's
                    name IS that page, which carries no other heading), and
                    ``h2`` on /account/favourites/'s hx-get panel, whose
                    page ``h1`` is the only heading above it. It was ``h3``
                    there until SNOW-668, when the list was a ``<section>``
                    on the account hub headed by an ``h2`` eyebrow. The size
                    is ``text-lg`` in every case.
  favourite_card problems — elevation-aware avalanche-problem highlighting
                    (SNOW-422): a region + today's bulletin renders one
                    rating-block per problem card plus an altitude-relevance
                    chip; region=None renders no problems section; a
                    no-elevation-band problem renders unannotated; the
                    section never contains the word "safe" (safety-sensitive
                    — copy is altitude-relative only).
  the pin rows, through Places (favourite_list's until SNOW-1481 retired
                    it, and favourites:list no longer resolves) — owner
                    sees only their own favourites; anon → 403;
                    non-HTMX → 400; each row frames its pin, renames in
                    place and collapses its controls into a menu.
  favourites_geojson — returns only the requester's own pins, [lon, lat]
                        coordinate order, Cache-Control: private, no-store;
                        anonymous → 403; each feature carries resort_slug
                        (null for a plain pin, SNOW-499/796) and created_at
                        as ISO-8601 (SNOW-658).
  freshness (SNOW-418) — favourite_card / places stamp
                        X-Data-Generated-At / -Max-Age / -Unsafe-After;
                        the card's cache_payload json_script sidecar
                        carries the expected shape;
                        the card shows the freshness indicator when a
                        rating exists; the list's rating lookup is
                        batched into one query regardless of favourite
                        count; the card's generated_at is the OLDER of the
                        rating's updated_at and the weather row's
                        fetched_at, and falls back to whichever of the two
                        is present alone.

The Open-Meteo network call is avoided throughout by patching
``apps.favourites.services.fetch_elevation``.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any
from unittest.mock import patch

import pytest
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone as django_timezone
from freezegun import freeze_time
from waffle.testutils import override_flag

from apps.accounts.models import Account
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.favourites.models import Favourite
from apps.locations.models import Location
from apps.regions.models import Resort
from apps.weather.models import Weather
from tests.factories import (
    AccountFactory,
    BulletinFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    TripFactory,
    UserFactory,
    WeatherFactory,
)

CREATE_URL = "/favourites/partials/create/"
RESORT_CREATE_URL = "/favourites/partials/resort/create/"
GEOJSON_URL = "/favourites/favourites.geojson"
# SNOW-1481: favourites:list is retired; the pin rows are tested through
# Places, the favourites sheet's only list.
RETIRED_LIST_URL = "/favourites/partials/list/"

HTMX_HEADERS: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


def _rename_url(uuid: object) -> str:
    """Build the rename URL for a favourite's uuid."""
    return f"/favourites/partials/{uuid}/rename/"


def _delete_url(uuid: object) -> str:
    """Build the delete URL for a favourite's uuid."""
    return f"/favourites/partials/{uuid}/delete/"


def _card_url(uuid: object) -> str:
    """Build the detail-card URL for a favourite's uuid."""
    return f"/favourites/partials/{uuid}/card/"


def _detail_url(uuid: object) -> str:
    """Build the old detail URL for a favourite's uuid — a 301 since SNOW-800."""
    return f"/favourites/{uuid}/"


def _resort_toggle_url(slug: object) -> str:
    """Build the resort-favourite-toggle URL for a resort's slug (SNOW-504/796)."""
    return f"/favourites/partials/resort/{slug}/toggle/"


def _problem_card_render_model(elevation: dict[str, Any] | None) -> dict[str, Any]:
    """Build a minimal current-version render_model dict with one dry problem.

    Mirrors the helper pattern in ``tests/public/test_bulletin_page.py``,
    scoped down to what ``favourite_card``'s problems section needs.

    Args:
        elevation: A render-model elevation dict (``{"lower", "upper",
            "treeline"}``), or ``None`` for a problem with no band data.

    Returns:
        A render_model dict at the current ``RENDER_MODEL_VERSION``.

    """
    problem = {
        "problem_type": "wind_slab",
        "comment_html": "<p>Wind slab comment text.</p>",
        "aspects": ["N", "NE", "E"],
        "elevation": elevation,
        "time_period": "all_day",
        "core_zone_text": None,
        "danger_rating_value": "moderate",
    }
    return {
        "version": RENDER_MODEL_VERSION,
        "source": "slf",
        "danger": {
            "key": "moderate",
            "number": "2",
            "subdivision": None,
            "ratings": [],
        },
        "danger_patterns": [],
        "traits": [
            {
                "category": "dry",
                "time_period": "all_day",
                "title": "Dry avalanches",
                "geography": {"source": "problems"},
                "problems": [problem],
                "prose": None,
                "danger_level": 2,
            }
        ],
        "metadata": {
            "publication_time": "2026-03-15T06:00:00+00:00",
            "valid_from": "2026-03-15T06:00:00+00:00",
            "valid_until": "2026-03-15T15:00:00+00:00",
            "next_update": "2026-03-15T15:00:00+00:00",
            "unscheduled": False,
            "lang": "en",
        },
        "prose": {
            "snowpack_structure": "<p>The snowpack is generally stable.</p>",
            "weather_review": None,
            "weather_forecast": None,
            "tendency": [],
            "avalanche_activity": {"highlights": "", "comment": ""},
            "tendency_lead": None,
        },
    }


def _make_todays_bulletin(region: Any, elevation: dict[str, Any] | None = None) -> Any:
    """Create a Bulletin valid for the whole of today, linked to *region*.

    A full-day (00:00–00:00) validity window always spans "now", so
    ``_select_bulletin_for_date`` picks it as today's default regardless of
    the time the test happens to run.

    Args:
        region: The MicroRegion the bulletin covers.
        elevation: Elevation dict passed to the single problem's render
            model entry; ``None`` for a problem with no band data.

    Returns:
        The created Bulletin.

    """
    today = django_timezone.localdate()
    vf = datetime.datetime.combine(today, datetime.time.min, tzinfo=datetime.UTC)
    vt = vf + datetime.timedelta(days=1)
    bulletin = BulletinFactory.create(
        issued_at=vf,
        valid_from=vf,
        valid_to=vt,
        render_model=_problem_card_render_model(elevation),
        render_model_version=RENDER_MODEL_VERSION,
    )
    RegionBulletinFactory.create(
        bulletin=bulletin, region=region, region_name_at_time=region.name
    )
    return bulletin


def _create_via_service(
    user: Any, latitude: float = 46.1, longitude: float = 7.4
) -> Favourite:
    """Create a Favourite directly via the service, mocking the Open-Meteo call."""
    from apps.favourites.services import create_favourite  # noqa: PLC0415

    elevation = 1500.0
    with (
        patch("apps.favourites.services.fetch_elevation", return_value=elevation),
        patch("apps.favourites.services.region_for_point", return_value=None),
    ):
        return create_favourite(user, latitude, longitude)


# ---------------------------------------------------------------------------
# favourite_create — POST /favourites/partials/create/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCreateAuthGate:
    """Anonymous users are rejected with 403."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        response = client.post(
            CREATE_URL, {"lat": "46.1", "lon": "7.4"}, **HTMX_HEADERS
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestFavouriteCreateHtmxGate:
    """Non-HTMX requests are rejected with 400."""

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(CREATE_URL, {"lat": "46.1", "lon": "7.4"})
        assert response.status_code == 400


@pytest.mark.django_db
class TestFavouriteCreateValidation:
    """Missing/unparseable lat or lon returns 400."""

    def test_missing_lat_returns_400(self, client: Client) -> None:
        """No lat provided → 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(CREATE_URL, {"lon": "7.4"}, **HTMX_HEADERS)
        assert response.status_code == 400

    def test_unparseable_lat_returns_400(self, client: Client) -> None:
        """A non-float lat → 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(
            CREATE_URL, {"lat": "not-a-number", "lon": "7.4"}, **HTMX_HEADERS
        )
        assert response.status_code == 400

    def test_name_over_max_length_returns_400(self, client: Client) -> None:
        """A name longer than max_length is rejected with 400, not a DB error."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(
            CREATE_URL,
            {"lat": "46.1", "lon": "7.4", "name": "x" * 101},
            **HTMX_HEADERS,
        )
        assert response.status_code == 400
        assert not Favourite.objects.filter(user=user).exists()

    def test_invalid_coordinates_return_400_no_row_no_external_call(
        self, client: Client
    ) -> None:
        """SNOW-464: a non-finite coordinate is rejected before the Open-Meteo
        elevation lookup and any write.

        One bad value is enough here; the full bad-input matrix is covered
        by ``parse_coordinates``'s own tests in tests/core (SNOW-452).
        """
        user = UserFactory.create()
        client.force_login(user)
        with patch("apps.favourites.services.fetch_elevation") as mock_resolve:
            response = client.post(
                CREATE_URL, {"lat": "nan", "lon": "7.4"}, **HTMX_HEADERS
            )
        assert response.status_code == 400
        assert not Favourite.objects.filter(user=user).exists()
        mock_resolve.assert_not_called()


@pytest.mark.django_db
class TestFavouriteCreateSuccess:
    """A valid submission creates a row and returns the saved-pin partial."""

    def test_valid_submit_creates_favourite(self, client: Client) -> None:
        """Valid lat/lon creates a Favourite and returns 200."""
        user = UserFactory.create()
        client.force_login(user)
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            response = client.post(
                CREATE_URL,
                {"lat": "46.1", "lon": "7.4", "name": "My spot"},
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        favourite = Favourite.objects.get(user=user)
        assert favourite.name == "My spot"


@pytest.mark.django_db
class TestFavouriteCreateCap:
    """Reaching the per-user cap renders the limit-reached partial at 409."""

    def test_cap_reached_returns_409_with_limit_partial(
        self, client: Client, settings: Any
    ) -> None:
        """When the cap is reached, the create endpoint returns 409 with the error.

        409 (not the transient 429 or a swap-friendly 200) is what the client
        mutation queue needs to classify the doomed create as a permanent
        failure and stop retrying it — see SNOW-479 and ``favourite_create``.
        """
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        elevation = 1500.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            response = client.post(
                CREATE_URL, {"lat": "47.0", "lon": "8.0"}, **HTMX_HEADERS
            )

        assert response.status_code == 409
        assert Favourite.objects.filter(user=user).count() == 1
        content = response.content.decode()
        assert "limit" in content.lower()


@pytest.mark.django_db
class TestFavouriteCreateRateLimit:
    """Rate limit returns 429 when exceeded."""

    def test_rate_limited_branch_returns_429(self, client: Client) -> None:
        """When request.limited is True (set by ratelimit decorator), view returns 429.

        Mirrors ``tests/observations/test_views.py::TestReportSubmitRateLimit`` —
        django-ratelimit ORs a pre-set ``request.limited=True`` with its own
        (unmet) check, so pre-setting it short-circuits into the 429 branch.
        """
        user = UserFactory.create()

        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415
        from django.test import RequestFactory  # noqa: PLC0415
        from django_htmx.middleware import HtmxMiddleware  # noqa: PLC0415

        rf = RequestFactory()
        request = rf.post(
            CREATE_URL,
            {"lat": "46.1", "lon": "7.4"},
            HTTP_HX_REQUEST="true",
        )
        request.limited = True  # type: ignore[attr-defined]
        request.user = user
        request.session = SessionStore()

        from django.http import HttpResponse as _HR  # noqa: PLC0415

        htmx_mw = HtmxMiddleware(lambda r: _HR())
        htmx_mw(request)

        from apps.favourites.views import favourite_create  # noqa: PLC0415

        resp = favourite_create(request)
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# favourite_create_from_resort — POST /favourites/partials/resort/create/ (SNOW-499)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCreateFromResortAuthGate:
    """Anonymous users are rejected with 403."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        response = client.post(
            RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestFavouriteCreateFromResortHtmxGate:
    """Non-HTMX requests are rejected with 400."""

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        response = client.post(RESORT_CREATE_URL, {"resort_slug": resort.slug})
        assert response.status_code == 400


@pytest.mark.django_db
class TestFavouriteCreateFromResortValidation:
    """Missing resort_slug → 400; unknown resort_slug → 404."""

    def test_missing_resort_slug_returns_400(self, client: Client) -> None:
        """No resort_slug provided → 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(RESORT_CREATE_URL, {}, **HTMX_HEADERS)
        assert response.status_code == 400

    def test_blank_resort_slug_returns_400(self, client: Client) -> None:
        """Whitespace is not a slug → 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(RESORT_CREATE_URL, {"resort_slug": "  "}, **HTMX_HEADERS)
        assert response.status_code == 400

    def test_pk_is_not_accepted_as_an_identifier(self, client: Client) -> None:
        """The old integer key no longer resolves a resort (SNOW-796)."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        response = client.post(
            RESORT_CREATE_URL, {"resort_slug": str(resort.pk)}, **HTMX_HEADERS
        )
        assert response.status_code == 404

    def test_unknown_resort_slug_returns_404(self, client: Client) -> None:
        """A resort_slug with no matching row → 404."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(
            RESORT_CREATE_URL, {"resort_slug": "nowhere"}, **HTMX_HEADERS
        )
        assert response.status_code == 404


@pytest.mark.django_db
class TestFavouriteCreateFromResortRateLimit:
    """Rate limit returns 429 when exceeded."""

    def test_rate_limited_branch_returns_429(self, client: Client) -> None:
        """When request.limited is True (set by ratelimit decorator), view returns 429.

        Mirrors ``TestFavouriteCreateRateLimit`` above for the resort-create
        view — django-ratelimit ORs a pre-set ``request.limited=True`` with
        its own (unmet) check, so pre-setting it short-circuits into the
        429 branch.
        """
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)

        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415
        from django.test import RequestFactory  # noqa: PLC0415
        from django_htmx.middleware import HtmxMiddleware  # noqa: PLC0415

        rf = RequestFactory()
        request = rf.post(
            RESORT_CREATE_URL,
            {"resort_slug": resort.slug},
            HTTP_HX_REQUEST="true",
        )
        request.limited = True  # type: ignore[attr-defined]
        request.user = user
        request.session = SessionStore()

        from django.http import HttpResponse as _HR  # noqa: PLC0415

        htmx_mw = HtmxMiddleware(lambda r: _HR())
        htmx_mw(request)

        from apps.favourites.views import favourite_create_from_resort  # noqa: PLC0415

        resp = favourite_create_from_resort(request)
        assert resp.status_code == 429


@pytest.mark.django_db
class TestFavouriteCreateFromResortUngeocoded:
    """An ungeocoded resort cannot be favourited — 422."""

    def test_ungeocoded_resort_returns_422(self, client: Client) -> None:
        """A resort with no latitude/longitude returns 422, no row created."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=None, longitude=None)

        response = client.post(
            RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
        )

        assert response.status_code == 422
        assert not Favourite.objects.filter(user=user).exists()


@pytest.mark.django_db
class TestFavouriteCreateFromResortSuccess:
    """A valid submission creates a resort-linked Favourite and returns 200."""

    def test_valid_submit_creates_resort_favourite(self, client: Client) -> None:
        """A geocoded resort_id creates a Favourite with the resort FK set."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            name="Verbier", region=region, latitude=46.1, longitude=7.4
        )
        elevation = 1500.0

        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            response = client.post(
                RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
            )

        assert response.status_code == 200
        favourite = Favourite.objects.get(user=user)
        assert favourite.resort == resort
        assert favourite.region == region
        assert favourite.name == "Verbier"

    def test_repeat_submit_is_idempotent(self, client: Client) -> None:
        """POSTing the same resort_id twice returns 200 both times, one row."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        elevation = 1500.0

        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            first = client.post(
                RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
            )
            second = client.post(
                RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
            )

        assert first.status_code == 200
        assert second.status_code == 200
        assert Favourite.objects.filter(user=user, resort=resort).count() == 1
        first_favourite = Favourite.objects.get(user=user, resort=resort)
        assert str(first_favourite.uuid) in second.content.decode()


@pytest.mark.django_db
class TestFavouriteCreateFromResortCap:
    """Reaching the per-user cap renders the limit-reached partial at 409."""

    def test_cap_reached_returns_409_with_limit_partial(
        self, client: Client, settings: Any
    ) -> None:
        """The resort-create endpoint shares the same 409-at-cap contract."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        resort = ResortFactory.create(latitude=47.0, longitude=8.0)
        elevation = 1500.0
        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            response = client.post(
                RESORT_CREATE_URL, {"resort_slug": resort.slug}, **HTMX_HEADERS
            )

        assert response.status_code == 409
        assert Favourite.objects.filter(user=user).count() == 1
        content = response.content.decode()
        assert "limit" in content.lower()


# ---------------------------------------------------------------------------
# favourite_resort_toggle — POST /favourites/partials/resort/<id>/toggle/ (SNOW-504)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteResortToggleAuthGate:
    """Anonymous users are rejected with 403."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        response = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)
        assert response.status_code == 403


@pytest.mark.django_db
class TestFavouriteResortToggleHtmxGate:
    """Non-HTMX requests are rejected with 400."""

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        response = client.post(_resort_toggle_url(resort.slug))
        assert response.status_code == 400


@pytest.mark.django_db
class TestFavouriteResortToggleValidation:
    """An unknown slug → 404."""

    def test_unknown_slug_returns_404(self, client: Client) -> None:
        """A slug with no matching row → 404."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(_resort_toggle_url("nowhere"), **HTMX_HEADERS)
        assert response.status_code == 404


@pytest.mark.django_db
class TestFavouriteResortToggleUngeocoded:
    """An ungeocoded resort cannot be favourited — 422."""

    def test_ungeocoded_resort_returns_422(self, client: Client) -> None:
        """A resort with no latitude/longitude returns 422, no row created."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=None, longitude=None)

        response = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)

        assert response.status_code == 422
        assert not Favourite.objects.filter(user=user).exists()


@pytest.mark.django_db
class TestFavouriteResortToggleRateLimit:
    """Rate limit returns 429 when exceeded."""

    def test_rate_limited_branch_returns_429(self, client: Client) -> None:
        """When request.limited is True (set by ratelimit decorator), view returns 429.

        Mirrors ``TestFavouriteCreateFromResortRateLimit`` above for the
        resort-toggle view — django-ratelimit ORs a pre-set
        ``request.limited=True`` with its own (unmet) check, so pre-setting
        it short-circuits into the 429 branch.
        """
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)

        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415
        from django.test import RequestFactory  # noqa: PLC0415
        from django_htmx.middleware import HtmxMiddleware  # noqa: PLC0415

        rf = RequestFactory()
        request = rf.post(
            _resort_toggle_url(resort.slug),
            HTTP_HX_REQUEST="true",
        )
        request.limited = True  # type: ignore[attr-defined]
        request.user = user
        request.session = SessionStore()

        from django.http import HttpResponse as _HR  # noqa: PLC0415

        htmx_mw = HtmxMiddleware(lambda r: _HR())
        htmx_mw(request)

        from apps.favourites.views import favourite_resort_toggle  # noqa: PLC0415

        resp = favourite_resort_toggle(request, resort.slug)
        assert resp.status_code == 429


@pytest.mark.django_db
class TestFavouriteResortToggleSuccess:
    """Toggling creates then deletes the (user, resort) Favourite."""

    def test_toggle_creates_then_deletes(self, client: Client) -> None:
        """First POST creates a Favourite; second POST deletes it."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            name="Verbier", region=region, latitude=46.1, longitude=7.4
        )
        elevation = 1500.0

        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            first = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)
            assert first.status_code == 200
            assert Favourite.objects.filter(user=user, resort=resort).exists()
            assert 'data-favourited="true"' in first.content.decode()

            second = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)
            assert second.status_code == 200
            assert not Favourite.objects.filter(user=user, resort=resort).exists()
            assert 'data-favourited="false"' in second.content.decode()


@pytest.mark.django_db
class TestFavouriteResortToggleButtonShape:
    """SNOW-1155: the swapped-in button is the shared secondary button."""

    def test_toggle_swaps_in_the_secondary_button_with_the_house_star(
        self, client: Client
    ) -> None:
        """Saved reads "Saved" with a filled star; unsaved, "Save resort" outlined."""
        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)

        with patch("apps.favourites.services.fetch_elevation", return_value=1500.0):
            saved = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)
            unsaved = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)

        saved_html = saved.content.decode()
        assert "Saved" in saved_html
        assert 'aria-pressed="true"' in saved_html
        assert 'fill="currentColor"' in saved_html  # includes/_icon_favourite.html
        assert "border-text-1" in saved_html  # button_classes secondary
        assert "☆" not in saved_html
        assert "★" not in saved_html

        unsaved_html = unsaved.content.decode()
        assert "Save resort" in unsaved_html
        assert 'aria-pressed="false"' in unsaved_html
        assert 'fill="none"' in unsaved_html
        assert 'hx-swap="outerHTML"' in unsaved_html


@pytest.mark.django_db
class TestFavouriteResortToggleCap:
    """Reaching the per-user cap renders the limit-reached partial at 409."""

    def test_cap_reached_returns_409_with_limit_partial(
        self, client: Client, settings: Any
    ) -> None:
        """The toggle endpoint shares the same 409-at-cap contract when creating."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        resort = ResortFactory.create(latitude=47.0, longitude=8.0)
        elevation = 1500.0
        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            response = client.post(_resort_toggle_url(resort.slug), **HTMX_HEADERS)

        assert response.status_code == 409
        assert Favourite.objects.filter(user=user).count() == 1
        content = response.content.decode()
        assert "limit" in content.lower()


# ---------------------------------------------------------------------------
# favourite_rename — POST /favourites/partials/<uuid>/rename/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteRenameOwnerIsolation:
    """Owner isolation — user A cannot rename user B's pin."""

    def test_owner_can_rename(self, client: Client) -> None:
        """The owning user can rename their own favourite."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = _create_via_service(user)

        response = client.post(
            _rename_url(favourite.uuid), {"name": "New name"}, **HTMX_HEADERS
        )

        assert response.status_code == 200
        favourite.refresh_from_db()
        assert favourite.name == "New name"

    def test_other_user_cannot_rename(self, client: Client) -> None:
        """A different user attempting to rename gets 404, and the row is unchanged."""
        owner = UserFactory.create()
        other_user = UserFactory.create()
        favourite = _create_via_service(owner)

        client.force_login(other_user)
        response = client.post(
            _rename_url(favourite.uuid), {"name": "Hijacked"}, **HTMX_HEADERS
        )

        assert response.status_code == 404
        favourite.refresh_from_db()
        assert favourite.name != "Hijacked"

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        response = client.post(
            _rename_url("00000000-0000-0000-0000-000000000000"),
            {"name": "x"},
            **HTMX_HEADERS,
        )
        assert response.status_code == 403

    def test_name_over_max_length_returns_400(self, client: Client) -> None:
        """A name longer than max_length is rejected with 400, not a DB error."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = _create_via_service(user)

        response = client.post(
            _rename_url(favourite.uuid), {"name": "x" * 101}, **HTMX_HEADERS
        )

        assert response.status_code == 400
        favourite.refresh_from_db()
        assert favourite.name != "x" * 101

    def test_updated_at_advances_after_rename(self, client: Client) -> None:
        """updated_at is newer after a rename than at creation (regression)."""
        user = UserFactory.create()
        client.force_login(user)

        with freeze_time("2026-01-01T00:00:00Z"):
            favourite = _create_via_service(user)
        original_updated_at = favourite.updated_at

        with freeze_time("2026-01-01T01:00:00Z"):
            response = client.post(
                _rename_url(favourite.uuid), {"name": "New name"}, **HTMX_HEADERS
            )

        assert response.status_code == 200
        favourite.refresh_from_db()
        assert favourite.updated_at > original_updated_at


# ---------------------------------------------------------------------------
# favourite_delete — POST /favourites/partials/<uuid>/delete/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteDeleteOwnerIsolation:
    """Owner isolation — user A cannot delete user B's pin."""

    def test_owner_can_delete(self, client: Client) -> None:
        """The owning user can delete their own favourite."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = _create_via_service(user)

        response = client.post(_delete_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert not Favourite.objects.filter(pk=favourite.pk).exists()

    def test_other_user_cannot_delete(self, client: Client) -> None:
        """A different user attempting to delete gets 404, row survives."""
        owner = UserFactory.create()
        other_user = UserFactory.create()
        favourite = _create_via_service(owner)

        client.force_login(other_user)
        response = client.post(_delete_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 404
        assert Favourite.objects.filter(pk=favourite.pk).exists()

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        response = client.post(
            _delete_url("00000000-0000-0000-0000-000000000000"), **HTMX_HEADERS
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestFavouriteCardThreeWordAddress:
    """The saved pin's what3words address on the card (SNOW-882).

    BENEATH the locate link rather than replacing its text. That link goes
    to Snowdesk's own map and the address goes to what3words', so one
    element cannot carry both destinations — and the coordinate is the
    locate link's own label, so substituting it would leave a pin with no
    readable position when no address has resolved.
    """

    @override_flag("what3words", active=True)
    def test_the_address_is_rendered_when_the_pin_has_one(self, client: Client) -> None:
        """With the flag on and an address stored, the card shows it."""
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        favourite = FavouriteFactory.create(user=user, location=location)

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert "///filled.count.soap" in content
        # SNOW-887 moved the host to what3words' own short one.
        assert "https://w3w.co/filled.count.soap" in content

    @override_flag("what3words", active=True)
    def test_no_address_renders_no_line_rather_than_a_second_coordinate(
        self, client: Client
    ) -> None:
        """The partial's coordinate fallback is deliberately not used here.

        The locate link already prints the coordinate, so falling back to
        it would print the same numbers twice.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words=None)
        favourite = FavouriteFactory.create(user=user, location=location)

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert "favourite-card-w3w" not in content
        assert "favourite-card-locate-link" in content

    def test_the_flag_off_hides_the_address(self, client: Client) -> None:
        """A stored address is not shown while the feature is gated off."""
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        favourite = FavouriteFactory.create(user=user, location=location)

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert "filled.count.soap" not in content

    @override_flag("what3words", active=True)
    def test_a_region_pin_has_no_location_and_renders_without_one(
        self, client: Client
    ) -> None:
        """A region pin (SNOW-802) has no coordinate and no Location at all.

        This endpoint is scoped by ``for_user``, not ``placed()``, so a
        region pin's uuid reaches the card even though the map never draws
        one. ``_attach_three_word_address`` therefore cannot assume a
        location exists — a bare ``favourite.location.three_word_address``
        would raise ``AttributeError`` on None and 500 the panel.
        """
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        favourite = FavouriteFactory.create(user=user, region=region, region_pin=True)
        assert favourite.location is None

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert "favourite-card-w3w" not in response.content.decode()

    @override_flag("what3words", active=True)
    def test_rendering_the_card_makes_no_outbound_call(self, client: Client) -> None:
        """THE REGRESSION THAT MATTERS. A read path, never a conversion.

        The column is filled out of band, so a card render is a property
        read. If this ever converts, every card pays a five-second timeout
        on a pin nobody has swept yet.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words=None)
        favourite = FavouriteFactory.create(user=user, location=location)

        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        mock_get.assert_not_called()


# ---------------------------------------------------------------------------
# favourite_card — GET /favourites/partials/<uuid>/card/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCard:
    """favourite_card — owner-scoped detail card (SNOW-415)."""

    def test_owner_gets_200_with_name_and_altitude(self, client: Client) -> None:
        """Owner GET renders the card with the favourite's name and altitude."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="My spot", elevation=1834.0)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "My spot" in content
        assert "1834" in content

    def test_altitude_is_the_locations_height(self, client: Client) -> None:
        """The card reads the Location's height, not the legacy column.

        The pin was saved at 1500 m; its Location has since been re-measured
        at 2213 m. Both the altitude line and the offline cache record carry
        the Location's figure.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, elevation=1500.0)
        Location.objects.filter(favourites=favourite).update(elevation_m=2213.0)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "2213 m altitude" in content
        assert "1500 m altitude" not in content
        assert '"elevation": 2213.0' in content

    def test_no_altitude_line_without_a_height(self, client: Client) -> None:
        """A pin with no known height renders no empty " m altitude" line."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, elevation=None)

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert 'data-testid="favourite-card-altitude"' not in content

    def test_it_carries_no_row_of_its_own(self, client: Client) -> None:
        """The card shows a favourite; it does not manage one (SNOW-711).

        It rendered a copy of the list's row until SNOW-711 put the card
        UNDERNEATH that very row, at which point the copy read as the same
        row printed twice. Managing a pin belongs to the surface that
        lists it, so the card carries no row, no rename control and no
        Remove — the ones fourteen pixels above it already do that job.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="My spot")

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        # The card still names the pin — in its heading, not in a row.
        assert "My spot" in content
        assert "data-row-label" not in content
        assert "data-row-rename" not in content
        assert f"{favourite.uuid}/delete" not in content

    def test_unnamed_favourite_falls_back_to_coordinates(self, client: Client) -> None:
        """An unnamed favourite's title falls back to formatted coordinates."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(
            user=user, name="", latitude=46.10123, longitude=7.40456
        )

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "46.10123" in content
        assert "7.40456" in content

    def test_non_owner_uuid_returns_404(self, client: Client) -> None:
        """A different user's uuid returns 404, not 403 — no existence oracle."""
        owner = UserFactory.create()
        other_user = UserFactory.create()
        favourite = FavouriteFactory.create(user=owner)

        client.force_login(other_user)
        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 404

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous GET returns 403."""
        response = client.get(
            _card_url("00000000-0000-0000-0000-000000000000"), **HTMX_HEADERS
        )
        assert response.status_code == 403

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain GET without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user)

        response = client.get(_card_url(favourite.uuid))

        assert response.status_code == 400

    def test_region_null_shows_no_coverage_note(self, client: Client) -> None:
        """A favourite with region=None shows the no-coverage note, no rating."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, region=None)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "No bulletin coverage" in content
        assert "danger-tile" not in content

    def test_region_with_rating_shows_chip_and_bulletin_link(
        self, client: Client
    ) -> None:
        """A favourite with a region + today's rating shows the danger tile and link."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region, max_rating="considerable")
        favourite = FavouriteFactory.create(user=user, region=region)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "danger-tile" in content
        assert region.get_absolute_url() in content

    def test_no_weather_row_falls_back_to_the_ratings_timestamp(
        self, client: Client
    ) -> None:
        """A pin with a rating but no weather stamps the rating's own timestamp.

        The freshness pair takes the older of the rating's ``updated_at``
        and the weather row's ``fetched_at``. With one of the two absent
        there is nothing to compare against, so the present one stands
        alone rather than the header being dropped or the view raising.

        This test previously used a region-less favourite, which made
        ``day_rating`` None regardless of weather and left it asserting
        only that the header existed at all — it could not have failed.
        """
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        rating = RegionDayRatingFactory.create(region=region, max_rating="considerable")
        favourite = FavouriteFactory.create(user=user, region=region)
        assert not Weather.objects.exists()

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert response["X-Data-Generated-At"] == rating.updated_at.isoformat(
            timespec="seconds"
        )

    def test_freshness_reports_the_staler_of_rating_and_weather(
        self, client: Client
    ) -> None:
        """A card mixing both constituents is only as fresh as its stalest one.

        The rating is written now; the weather row was fetched six hours
        ago. The card renders both, so the header must carry the weather's
        ``fetched_at`` — reporting the rating's timestamp would tell the
        offline client the whole card is newer than half of it is.
        """
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region, max_rating="considerable")
        favourite = FavouriteFactory.create(user=user, region=region)
        stale_fetched_at = django_timezone.now() - datetime.timedelta(hours=6)
        _curated_point_near(favourite, fetched_at=stale_fetched_at)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert response["X-Data-Generated-At"] == stale_fetched_at.isoformat(
            timespec="seconds"
        )


def _curated_point_near(favourite: Favourite, **weather: Any) -> Location:
    """A curated forecast point 1.1 km north of a pin, with today's row.

    A pin buys no fetch of its own (2026-10-28), so the card borrows the
    nearest curated point; weather a test wants on the card goes HERE.
    """
    assert favourite.location is not None
    point = LocationFactory.create(
        name="Mont Fort",
        latitude=favourite.location.latitude + 0.01,
        longitude=favourite.location.longitude,
        elevation_m=3329.0,
    )
    ResortLocationFactory.create(location=point)
    weather.setdefault("observed_on", django_timezone.localdate())
    WeatherFactory.create(location=point, **weather)
    return point


@pytest.mark.django_db
class TestFavouriteCardWeather:
    """The card's weather is borrowed from the nearest curated point."""

    def test_the_borrowed_point_is_named_and_linked(self, client: Client) -> None:
        """Its name, height and distance, and its page for the week."""
        favourite = FavouriteFactory.create()
        client.force_login(favourite.user)
        point = _curated_point_near(favourite)

        html = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert 'data-testid="favourite-card-weather"' in html
        source = re.search(
            r'data-testid="favourite-card-forecast-source">(.*?)</p>', html, re.S
        )
        assert source is not None
        assert " ".join(source.group(1).split()) == (
            "Forecast for Mont Fort (3329 m), 1.1 km from this pin."
        )
        assert f'href="{point.get_absolute_url()}"' in html

    def test_the_pins_own_row_is_never_read(self, client: Client) -> None:
        """Rows fetched for a pin before 2026-10-28 are no longer shown."""
        favourite = FavouriteFactory.create()
        client.force_login(favourite.user)
        WeatherFactory.create(
            location=favourite.location, observed_on=django_timezone.localdate()
        )

        html = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert 'data-testid="favourite-card-weather"' not in html


# ---------------------------------------------------------------------------
# favourite_detail_redirect — GET /favourites/<uuid>/ (SNOW-800)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteDetailRedirect:
    """/favourites/<uuid>/ 301s to the pin's weather page — a favourite is not a page."""

    def test_owner_is_redirected_to_the_locations_weather_page(
        self, client: Client
    ) -> None:
        """A backfilled favourite 301s to /weather/<short_id>/, and that page opens."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="My spot")
        assert favourite.location is not None

        response = client.get(_detail_url(favourite.uuid))

        assert response.status_code == 301
        assert response["Location"] == favourite.location.get_absolute_url()
        assert client.get(response["Location"]).status_code == 200

    def test_redirect_carries_no_private_no_store(self, client: Client) -> None:
        """The old page's per-user header must not follow the redirect."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user)

        response = client.get(_detail_url(favourite.uuid))

        assert "no-store" not in response.get("Cache-Control", "")

    def test_favourite_without_a_location_is_404(self, client: Client) -> None:
        """A region pin has no page to reach — 404, never a broken redirect."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(
            user=user, region_pin=True, region=MicroRegionFactory.create()
        )

        response = client.get(_detail_url(favourite.uuid))

        assert response.status_code == 404

    def test_location_without_a_short_id_is_404(self, client: Client) -> None:
        """A location the short-id backfill has not reached has no page (SNOW-810).

        ``get_absolute_url`` answers "" for it, and redirecting to "" would
        send the browser back to this same URL — a redirect loop where a
        404 is the honest answer.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user)
        assert favourite.location is not None
        favourite.location.short_id = ""
        favourite.location.save(update_fields=["short_id"])

        response = client.get(_detail_url(favourite.uuid))

        assert response.status_code == 404

    def test_non_owner_uuid_returns_404(self, client: Client) -> None:
        """A different user's uuid returns 404, not 403 — no existence oracle."""
        owner = UserFactory.create()
        other_user = UserFactory.create()
        favourite = FavouriteFactory.create(user=owner)

        client.force_login(other_user)
        response = client.get(_detail_url(favourite.uuid))

        assert response.status_code == 404

    def test_unknown_uuid_returns_404(self, client: Client) -> None:
        """An unknown uuid returns 404."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.get(_detail_url("00000000-0000-0000-0000-000000000000"))

        assert response.status_code == 404

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous GET returns 403."""
        response = client.get(_detail_url("00000000-0000-0000-0000-000000000000"))
        assert response.status_code == 403

    def test_the_old_url_name_is_gone(self) -> None:
        """``favourites:detail`` no longer reverses — a missed call site fails loudly."""
        from django.urls import NoReverseMatch, reverse  # noqa: PLC0415

        with pytest.raises(NoReverseMatch):
            reverse("favourites:detail", args=["00000000-0000-0000-0000-000000000000"])


# ---------------------------------------------------------------------------
# _favourite_card.html — the title's heading rank, per caller
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCardHeadingRank:
    """The card's title ranks itself for the outline it lands in.

    One partial, and until SNOW-800 two callers at two depths, so the level
    is the caller's to state (``heading_tag``) and the size never moves —
    ``text-lg`` whatever the rank. The card was a fixed ``<h2>`` before
    SNOW-507: correct for neither caller then, since the full page had no
    ``<h1>`` at all and the account hub's panel put a single pin's title
    level with the "Favourites" section heading that contained it. The full
    page is gone; the mechanism stays because the rank is still the
    caller's to state.

    The panel's own rank has since moved from ``h3`` to ``h2``, and not
    because the card changed: SNOW-668 lifted the list out of that section
    onto /account/favourites/, where the page ``<h1>`` is the only heading
    above it. static/js/favourites_offline.js paints its offline stand-in
    into the same slot and matches, so the two are changed together.
    """

    def _title_tag(self, content: str) -> str:
        """Return the element name the card's title is rendered as.

        Args:
            content: The rendered HTML.

        Returns:
            The tag name, e.g. "h1".

        """
        match = re.search(r'<(h[1-6])[^>]*data-testid="favourite-card-title"', content)
        assert match is not None, "card title heading not found"
        return match.group(1)

    def test_account_page_panel_title_is_an_h2(self, client: Client) -> None:
        """The hx-get card is an h2 — the page's own h1 is all that outranks it.

        It was an h3 while this list was a section inside the account hub,
        ranking under that section's eyebrow heading. SNOW-668 gave the list
        a page, which removed the intervening heading — and the offline
        stand-in in static/js/favourites_offline.js moved with it, because a
        pin's outline depth must not depend on whether the request reached
        the server.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="My spot")

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert self._title_tag(content) == "h2"

    def test_the_rank_does_not_change_the_size(self, client: Client) -> None:
        """The title's size is fixed whatever rank the caller states."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="My spot")

        card = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert (
            'class="text-lg font-semibold text-text-1" '
            'data-testid="favourite-card-title"'
        ) in card

    def test_default_is_h2_for_a_caller_that_states_nothing(self) -> None:
        """A third caller that passes no heading_tag gets the h2 the partial had.

        The map's favourites panel is not such a caller — it renders rows
        with ``hide_disclosure``, so it never fetches a card — but the
        default is what any future surface inherits, and h2 is right for a
        card dropped into a page with an h1 and no section heading between.
        """
        favourite = FavouriteFactory.create(name="My spot")

        content = render_to_string(
            "favourites/partials/_favourite_card.html",
            {"favourite": favourite, "problem_cards": []},
        )

        assert self._title_tag(content) == "h2"


# ---------------------------------------------------------------------------
# favourite_card — avalanche-problems section (SNOW-422)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCardProblems:
    """favourite_card — elevation-aware problem highlighting (SNOW-422)."""

    def test_region_with_bulletin_renders_one_rating_block_per_card(
        self, client: Client
    ) -> None:
        """A favourite with a today's bulletin renders the problems section."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        _make_todays_bulletin(
            region, elevation={"lower": 2000, "upper": None, "treeline": False}
        )
        favourite = FavouriteFactory.create(user=user, region=region, elevation=2500.0)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Avalanche problems" in content
        assert content.count('data-testid="rating-block"') == 1
        assert 'data-testid="altitude-relevance-chip"' in content
        assert 'data-relevance="APPLIES"' in content

    def test_verdict_is_judged_against_the_locations_height(
        self, client: Client
    ) -> None:
        """A problem above 2000 m applies to a pin re-measured at 2213 m.

        The legacy column still says 1500 m, which would read BELOW.
        """
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        _make_todays_bulletin(
            region, elevation={"lower": 2000, "upper": None, "treeline": False}
        )
        favourite = FavouriteFactory.create(user=user, region=region, elevation=1500.0)
        Location.objects.filter(favourites=favourite).update(elevation_m=2213.0)

        content = client.get(_card_url(favourite.uuid), **HTMX_HEADERS).content.decode()

        assert 'data-relevance="APPLIES"' in content

    def test_region_less_favourite_has_no_problems_section(
        self, client: Client
    ) -> None:
        """A favourite with region=None never renders the problems section."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, region=None)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Avalanche problems" not in content
        assert 'data-testid="rating-block"' not in content

    def test_problems_section_never_uses_the_word_safe(self, client: Client) -> None:
        """Copy is altitude-relative only — 'safe' must never appear (safety-sensitive).

        HTML comments are stripped before scanning and the match is on a word
        boundary, so neither the ``<!-- nosemgrep: ...-with-safe.-... -->``
        lint-suppression comment nor the unrelated ``unsafe_after_seconds``
        cache-payload JSON key false-positive the check.
        """
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        _make_todays_bulletin(
            region, elevation={"lower": 2000, "upper": None, "treeline": False}
        )
        favourite = FavouriteFactory.create(user=user, region=region, elevation=1500.0)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode().lower()
        content_without_comments = re.sub(r"<!--.*?-->", "", content, flags=re.DOTALL)
        assert re.search(r"\bsafe\b", content_without_comments) is None
        assert 'data-relevance="above"' in content

    def test_problem_with_no_elevation_band_renders_unannotated(
        self, client: Client
    ) -> None:
        """A problem with no elevation band renders its card with no relevance chip."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        _make_todays_bulletin(region, elevation=None)
        favourite = FavouriteFactory.create(user=user, region=region, elevation=1500.0)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert content.count('data-testid="rating-block"') == 1
        assert 'data-testid="altitude-relevance-chip"' not in content


# ---------------------------------------------------------------------------
# The pin rows, through Places — GET /favourites/partials/places/. They were
# favourite_list's (GET /favourites/partials/list/) until SNOW-1481 retired
# that list; Places renders the same row (_favourite.html).
# ---------------------------------------------------------------------------


def _row_meta(html: str) -> str:
    """Return the text of the first row's muted meta line.

    The map row renders it as the shared row partial's
    ``[data-row-meta]`` span (includes/_ugc_panel_row.html).

    Args:
        html: A rendered favourites list.

    Returns:
        The span's text content.

    """
    match = re.search(r"<span data-row-meta[^>]*>([^<]*)</span>", html)
    assert match is not None, "no [data-row-meta] in the rendered list"
    return match.group(1).strip()


@pytest.mark.django_db
class TestPlacesPinRows:
    """The pin rows in Places — owner-scoped (SNOW-415; Places since SNOW-1481)."""

    def test_the_pins_list_no_longer_resolves(self, client: Client) -> None:
        """favourites:list is retired: the sheet lists Places (SNOW-1481)."""
        from django.urls import NoReverseMatch, reverse  # noqa: PLC0415

        client.force_login(UserFactory.create())
        with pytest.raises(NoReverseMatch):
            reverse("favourites:list")
        assert client.get(RETIRED_LIST_URL, **HTMX_HEADERS).status_code == 404

    def test_owner_sees_only_own_favourites(self, client: Client) -> None:
        """Another user's favourites never appear in the requester's list."""
        user = UserFactory.create()
        other_user = UserFactory.create()
        mine = FavouriteFactory.create(user=user, name="Mine")
        FavouriteFactory.create(user=other_user, name="Theirs")

        client.force_login(user)
        response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Mine" in content
        assert "Theirs" not in content
        assert str(mine.uuid) in content

    def test_map_variant_renders_the_lean_template(self, client: Client) -> None:
        """```` drops the card panel and the map link (SNOW-658)."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Mine" in content
        assert 'data-testid="favourite-card-panel"' not in content
        assert f'hx-get="{_card_url(favourite.uuid)}"' not in content
        assert "View favourites on the map" not in content

    def test_map_variant_frames_the_pin(self, client: Client) -> None:
        """The row's name carries the pin's coordinates and is a button.

        Hugo: "For routes, resorts, and observations, clicking on the name
        of an item should zoom in to it." A favourite is both of the first
        two — a dropped pin and a saved resort are one model — so one
        control serves both.

        The ordinates are formatted through ``%f`` in Python rather than
        interpolated as floats: a template renders a float through the
        active locale, and a decimal comma in a comma-separated attribute
        cannot even be split apart again.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="Mine", latitude=46.1, longitude=7.5)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert 'data-row-focus="7.500000,46.100000"' in content
        assert 'aria-label="Zoom to Mine"' in content

    def test_map_variant_frames_a_pin_by_the_coordinates_the_layer_draws(
        self, client: Client
    ) -> None:
        """The row and favourites_geojson agree on where the pin is.

        Two sources for one coordinate is how a camera comes to rest beside
        a pin rather than on it, so this pins them to the same pair.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, latitude=45.9, longitude=6.87)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()
        feature = client.get(GEOJSON_URL).json()["features"][0]

        assert favourite.location is not None
        assert f'data-row-focus="{6.87:f},{45.9:f}"' in content
        assert feature["geometry"]["coordinates"] == [6.87, 45.9]

    def test_renders_when_a_location_has_no_short_id(self, client: Client) -> None:
        """The panel survives an environment the short-id backfill has not reached.

        SNOW-810, and the reason this ticket exists: ``short_id`` is
        nullable for a row from before the SNOW-797 column, and this
        endpoint reached
        ``Location.get_absolute_url()`` for every row's chevron target.
        Reversing on ``None`` raised ``NoReverseMatch``, so the whole
        partial 500'd — HTMX fired ``htmx:responseError`` and
        ``favourites_offline.js`` repainted the sheet from its IndexedDB
        cache, which is a list with no rename, no delete and no zoom.

        The row must render in full: an unaddressable location costs the
        pin its detail href, nothing else.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(
            user=user, name="Mine", latitude=46.1, longitude=7.5
        )
        assert favourite.location is not None
        favourite.location.short_id = ""
        favourite.location.save(update_fields=["short_id"])

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Mine" in content
        assert 'data-row-focus="7.500000,46.100000"' in content
        assert f'data-favourite-rename="{favourite.uuid}"' in content

    def test_map_variant_does_not_link_the_row_anywhere(self, client: Client) -> None:
        """The map row has no NAVIGATION (SNOW-658, Hugo's design).

        It had three, in turn, in three days: a "Details →" control beside
        the title, the title itself as a link, and the title as a
        click-to-rename target. None came back. A favourite's detail page is
        reached by tapping its pin on the map, which is where the user
        already is, and renaming is the pencil's job.

        The primary line is a control again — it frames the pin on the map —
        but that is not navigation: it leaves the user on the page they are
        on, which is the whole reason this row has no detail link.
        ``test_map_variant_frames_the_pin`` below covers it.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert _detail_url(favourite.uuid) not in content
        assert "Details" not in content

    def test_map_variant_meta_line_is_the_saved_date(self, client: Client) -> None:
        """The row's second line dates the pin — it used to give coordinates.

        SNOW-658, Hugo: "Replace the lat/lon on the favourite with the
        timestamp." A pair of four-decimal numbers is precise, unmemorable
        and impossible to place; the date is what orders a list of saved
        places and tells two similar pins apart.
        """
        user = UserFactory.create()
        client.force_login(user)
        with freeze_time("2026-02-03T09:00:00Z"):
            favourite = FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        # Places gives the pin's height before the date (SNOW-1479).
        assert _row_meta(response.content.decode()) == "1500m · saved 3 Feb 2026"
        # The coordinates are gone entirely, not merely demoted. Asserted
        # against the row's own meta line rather than the whole body.
        assert favourite.location is not None
        latitude = f"{favourite.location.latitude:.4f}"
        assert latitude not in _row_meta(response.content.decode())

    def test_map_variant_label_is_not_a_rename_trigger(self, client: Client) -> None:
        """The label carries no click affordance — the pencil is the trigger.

        SNOW-658, Hugo: "We have inline editing & the pencil - choose one."
        The label is a ``<span>``, so its click was mouse-only; the pencil
        is a real 44x44 button in the tab order. What went with it is the
        pair of classes that advertised the label as editable.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert "cursor-text" not in content
        assert "hover:border-border-strong" not in content
        # The pencil is still there — this is a choice between two, not a
        # removal of both.
        assert "data-row-rename" in content

    def test_map_variant_renames_in_place_on_the_label(self, client: Client) -> None:
        """The row carries its own inline editor, hidden until asked for.

        Not an always-visible field (that is the manage page's row, and a
        list of live inputs is not a list at rest) and not a
        ``window.prompt`` (which is what this row had for a day). The
        editor is server-rendered so its aria-label passes through a
        template, and static/js/inline_rename.js reveals it.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert "data-row-renameable" in content
        assert "data-row-rename-input" in content
        # Hidden at rest: the row reads as a row until the user asks.
        editor = content[content.index("data-row-rename-input") :]
        assert "hidden" in editor[: editor.index(">")]
        # It is not a form field — the commit is a fetch, not a submit —
        # so it carries no `name`, and the map variant still has none.
        assert 'name="name"' not in content

    def test_the_menu_offers_share_when_the_pin_has_an_address(
        self, client: Client
    ) -> None:
        """Share is first, then Rename, then Remove (SNOW-887).

        The routes menu's order — Plan, Share, Rename, Delete — minus the
        item that does not apply, so someone who has learned that menu can
        use this one without reading it.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        favourite = FavouriteFactory.create(user=user, name="Mine", location=location)

        with override_flag("what3words", active=True):
            content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        share = content.index(f'data-favourite-share="{favourite.uuid}"')
        rename = content.index(f'data-favourite-rename="{favourite.uuid}"')
        remove = content.index(_delete_url(favourite.uuid))
        assert share < rename < remove

    @override_flag("what3words", active=True)
    def test_the_share_payload_is_the_name_and_the_short_link(
        self, client: Client
    ) -> None:
        """The payload is "<name> - <link>", as what3words' own app shares.

        Composed server-side so Django escapes the name into the
        attribute, and so the format is assertable here rather than only
        in a jsdom test.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        FavouriteFactory.create(user=user, name="Mont Fort", location=location)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert (
            'data-favourite-share-text="Mont Fort - https://w3w.co/filled.count.soap"'
            in content
        )

    @override_flag("what3words", active=True)
    def test_an_unnamed_pin_shares_the_link_alone(self, client: Client) -> None:
        """An unnamed pin's placeholder label is not a claim about the place.

        It reads as a placeholder among named rows; pasted into somebody's
        messages with none of that context it reads as a name for the
        place, so it is left off.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        FavouriteFactory.create(user=user, name="", location=location)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert 'data-favourite-share-text="https://w3w.co/filled.count.soap"' in content
        assert "Unnamed pin - " not in content

    @override_flag("what3words", active=True)
    def test_no_address_means_no_share_item(self, client: Client) -> None:
        """Never a Share that falls back to the coordinate pair.

        The coordinate is the thing the address exists to replace, so a
        pin the fill_what3words sweep has not reached simply has no Share.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words=None)
        FavouriteFactory.create(user=user, name="Mine", location=location)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "data-favourite-share=" not in content
        # The menu survives — Rename and Remove are still two controls.
        assert 'role="menu"' in content

    def test_the_flag_off_hides_the_share_item(self, client: Client) -> None:
        """A stored address is not shared while the feature is gated off."""
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        FavouriteFactory.create(user=user, name="Mine", location=location)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "data-favourite-share=" not in content
        assert "filled.count.soap" not in content

    @override_flag("what3words", active=True)
    def test_rendering_the_list_makes_no_outbound_call(self, client: Client) -> None:
        """A read path, never a conversion — the column is filled out of band."""
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words=None)
        FavouriteFactory.create(user=user, location=location)

        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            client.get(PLACES_URL, **HTMX_HEADERS)

        mock_get.assert_not_called()

    def test_map_variant_collapses_rename_and_delete_into_a_menu(
        self, client: Client
    ) -> None:
        """Two controls, so a "…" rather than two icons (SNOW-887).

        In a restricted area one CTA is a bare icon and two or more
        collapse. This row carried two before Share existed, so it was
        already over that line — see docs/design-system.md. Trash stays
        last inside the menu, as on every list, and says Delete since
        SNOW-886 — favourites:delete destroys the Favourite row.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="Mine")

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert content.count('role="menu"') == 1
        rename = content.index(f'data-favourite-rename="{favourite.uuid}"')
        delete = content.index(_delete_url(favourite.uuid))
        assert rename < delete
        # Each names the row it acts on — "Rename" alone names nothing
        # with a list of pins on screen — and so does the trigger, which
        # is a bare glyph.
        assert 'aria-label="Rename Mine"' in content
        assert 'aria-label="Actions for Mine"' in content
        assert 'aria-label="Delete Mine"' in content

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous GET returns 403."""
        response = client.get(PLACES_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain GET without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.get(PLACES_URL)
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# The favourite row's overflow menu — SNOW-886
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteRowOverflowMenu:
    """One "…" trigger, two items behind it (SNOW-886).

    Modelled on tests/routes/test_views.py's TestRouteRowOverflowMenu,
    because this is the same move for the same reason: the route row went
    behind a trigger in SNOW-830 and the downloads row was already there,
    so a pin row still drawing a visible pencil beside a visible trash was
    the one panel making a user relearn the anatomy.

    What is asserted here is the SERVER's whole share of that: the
    trigger's ARIA wiring, that both controls moved INTO the menu rather
    than disappearing, that each keeps the exact hook its delegated reader
    resolves by, and that the destructive one asks first. The menu's
    behaviour — where it is placed, what closes it — is
    static/js/overflow_menu.js's and is covered in
    tests/js/test_overflow_menu.js.
    """

    def test_the_row_renders_one_trigger_naming_the_pin(self, client: Client) -> None:
        """The trigger names the row: "More actions" alone names nothing."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, name="Lac de Vaux")

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert body.count("data-overflow-trigger") == 1
        assert 'aria-label="Actions for Lac de Vaux"' in body
        assert 'aria-haspopup="menu"' in body
        assert f'aria-controls="favourite-actions-menu-{favourite.uuid}"' in body
        assert f'id="favourite-actions-menu-{favourite.uuid}"' in body

    def test_an_unnamed_pin_still_names_its_trigger(self, client: Client) -> None:
        """The label comes from the shared row, so the fallback rides with it.

        ``label`` is includes/_ugc_panel_row.html's own parameter and is
        already "Unnamed pin" by the time this partial sees it — reading
        ``favourite.name`` here instead would give a screen reader
        "Actions for ".
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="")

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert 'aria-label="Actions for Unnamed pin"' in body

    def test_the_trigger_and_menu_ids_are_per_row(self, client: Client) -> None:
        """``aria-controls`` has to name ONE element, and a panel lists many.

        The ids are keyed on the favourite's uuid. overflow_menu.js itself
        never reads them — it is scoped by ``closest()`` — so this is an
        assertion about ARIA correctness, not about the script.
        """
        user = UserFactory.create()
        client.force_login(user)
        first = FavouriteFactory.create(user=user)
        second = FavouriteFactory.create(user=user)

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert f'id="favourite-actions-{first.uuid}"' in body
        assert f'id="favourite-actions-{second.uuid}"' in body

    def test_both_controls_keep_the_hook_their_reader_resolves_by(
        self, client: Client
    ) -> None:
        """The move is invisible to all three delegated modules.

        inline_rename.js, row_rename_commit.js and row_removed.js each
        resolve by upward ``closest()`` or a row-scoped ``querySelector``,
        never by depth or sibling position. A hook renamed or dropped here
        breaks a click that still LOOKS wired, which is why each is
        asserted by name.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user)

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "data-row-rename" in body
        assert f'data-favourite-rename="{favourite.uuid}"' in body
        assert "data-row-remove" in body
        assert _delete_url(favourite.uuid) in body

    def test_the_items_are_menuitems_inside_the_role_menu(self, client: Client) -> None:
        """Each item carries the role — a wrapping ``<li>`` cannot.

        Two of them for a pin with no address: Rename and Delete. The rule
        that would separate them belongs to the Share block above
        (SNOW-887) and is absent with Share, so a menu of two is two items
        and nothing else — no separator sitting under the last one, where
        it would group nothing.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user)

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert body.count('role="menu"') == 1
        assert body.count('role="menuitem"') == 2
        assert '<li aria-hidden="true"' not in body

    @override_flag("what3words", active=True)
    def test_the_separator_arrives_with_share_and_takes_no_role(
        self, client: Client
    ) -> None:
        """Three items and one rule, which is ``aria-hidden`` (SNOW-887).

        It divides "do something with this pin" from "change or destroy
        it", exactly as the routes menu's does. Taking a role of its own
        would make it a stop between Share and Rename for anyone moving
        through the menu with a keyboard or a screen reader.
        """
        user = UserFactory.create()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        FavouriteFactory.create(user=user, location=location)

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert body.count('role="menuitem"') == 3
        assert '<li aria-hidden="true"' in body

    def test_the_deletes_visible_label_matches_its_accessible_name(
        self, client: Client
    ) -> None:
        """WCAG 2.5.3 — the pair moves together or voice control breaks.

        The visible label has to appear in the accessible name, so
        "Delete" on the item and "Delete <name>" on the aria-label are one
        decision. Hugo's rule is what picks the verb: favourites:delete
        destroys the Favourite row, so this is a Delete and not the
        downloads panel's Remove.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="Lac de Vaux")

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()
        items = re.findall(r"role=\"menuitem\"(.*?)</(?:button|a)>", body, re.S)
        labels = [re.sub(r"<[^>]+>", "", item).split()[-1] for item in items]

        assert labels[-1] == "Delete"
        assert 'aria-label="Delete Lac de Vaux"' in body
        assert "Remove" not in body

    def test_delete_asks_first_through_hx_confirm_naming_the_pin(
        self, client: Client
    ) -> None:
        """Delete carries an ``hx-confirm`` that names the pin.

        Behind a menu a mis-tap is likelier than it was on a 44x44 trash a
        user aimed at, and favourite_delete is immediate — the only way
        back is finding the spot on the map again, which the copy says.

        The attribute rather than a listener, for the reason
        routes/partials/_route_row_menu_items.html records at length: htmx
        binds its submit handling to the FORM, so a delegated
        ``preventDefault()`` on the sheet runs after the request is
        already away. ``hx-confirm`` has no ordering to get wrong, and
        Django renders it, so it carries the translated string.

        It names the pin because the menu that was open is closed by the
        time the dialogue is on screen, so "this pin" would leave the user
        guessing which one they are about to lose.
        """
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, name="Lac de Vaux")

        body = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "hx-confirm=" in body
        assert "Delete Lac de Vaux?" in body


# ---------------------------------------------------------------------------
# favourites_geojson — GET /favourites/favourites.geojson
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouritesGeojson:
    """favourites_geojson — per-user FeatureCollection, [lon, lat] order."""

    def test_returns_only_requesters_own_pins(self, client: Client) -> None:
        """Another user's favourites are never included in the response."""
        user = UserFactory.create()
        other_user = UserFactory.create()
        mine = _create_via_service(user, latitude=46.1, longitude=7.4)
        _create_via_service(other_user, latitude=47.0, longitude=8.0)

        client.force_login(user)
        response = client.get(GEOJSON_URL)

        assert response.status_code == 200
        data = response.json()
        uuids = [f["properties"]["uuid"] for f in data["features"]]
        assert uuids == [str(mine.uuid)]

    def test_coordinates_are_lon_lat_order(self, client: Client) -> None:
        """GeoJSON coordinates are [longitude, latitude] per RFC 7946."""
        user = UserFactory.create()
        favourite = _create_via_service(user, latitude=46.1, longitude=7.4)

        client.force_login(user)
        response = client.get(GEOJSON_URL)

        data = response.json()
        feature = data["features"][0]
        assert favourite.location is not None
        assert feature["geometry"]["coordinates"] == [7.4, 46.1]

    def test_cache_control_is_private_no_store(self, client: Client) -> None:
        """The response carries Cache-Control: private, no-store."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.get(GEOJSON_URL)
        assert response["Cache-Control"] == "private, no-store"

    def test_resort_slug_is_null_for_a_plain_pin(self, client: Client) -> None:
        """A dropped-pin favourite's resort_slug property is null (SNOW-499)."""
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        response = client.get(GEOJSON_URL)

        data = response.json()
        assert data["features"][0]["properties"]["resort_slug"] is None

    def test_resort_slug_is_set_for_a_resort_favourite(self, client: Client) -> None:
        """A resort favourite carries the Resort's slug, never its pk (SNOW-796)."""
        from apps.favourites.services import create_resort_favourite  # noqa: PLC0415

        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        elevation = 1500.0
        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            create_resort_favourite(user, resort)

        response = client.get(GEOJSON_URL)

        data = response.json()
        assert data["features"][0]["properties"]["resort_slug"] == resort.slug
        assert "resort_id" not in data["features"][0]["properties"]

    def test_resort_favourite_carries_its_resort_and_region(
        self, client: Client
    ) -> None:
        """A resort favourite names the resort and its region, for search.

        Search lists favourited resorts under "Pinned resorts" with an
        empty field. It names the RESORT, not the user's own label, so a
        renamed favourite still reads as the resort it opens.
        """
        from apps.favourites.services import create_resort_favourite  # noqa: PLC0415

        user = UserFactory.create()
        client.force_login(user)
        resort = ResortFactory.create(name="Wengen", latitude=46.6, longitude=7.9)
        with patch("apps.favourites.services.fetch_elevation", return_value=1300.0):
            favourite = create_resort_favourite(user, resort)
        favourite.name = "Our chalet"
        favourite.save()

        response = client.get(GEOJSON_URL)

        properties = response.json()["features"][0]["properties"]
        assert properties["resort_name"] == "Wengen"
        assert properties["resort_region_id"] == resort.region.region_id
        assert properties["resort_region_name"] == resort.region.name

    def test_plain_pin_carries_no_resort_fields(self, client: Client) -> None:
        """A dropped pin's resort name and region are null, as its slug is."""
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        response = client.get(GEOJSON_URL)

        properties = response.json()["features"][0]["properties"]
        assert properties["resort_name"] is None
        assert properties["resort_region_id"] is None
        assert properties["resort_region_name"] is None

    def test_pin_carries_its_own_region(self, client: Client) -> None:
        """A dropped pin names the region it sits in, for its search row (SNOW-1264)."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create(region_id="CH-4115", name="Martigny-Verbier")
        FavouriteFactory.create(user=user, name="Col", region=region)

        response = client.get(GEOJSON_URL)

        properties = response.json()["features"][0]["properties"]
        assert properties["region_id"] == "CH-4115"
        assert properties["region_name"] == "Martigny-Verbier"

    def test_pin_outside_every_region_carries_null_region(self, client: Client) -> None:
        """A pin no region contains says so with nulls, not an empty string."""
        user = UserFactory.create()
        client.force_login(user)
        _create_via_service(user)

        response = client.get(GEOJSON_URL)

        properties = response.json()["features"][0]["properties"]
        assert properties["region_id"] is None
        assert properties["region_name"] is None

    def test_resort_fields_cost_no_query_per_favourite(
        self, client: Client, django_assert_max_num_queries: Any
    ) -> None:
        """The resort and its region are joined, not fetched per row."""
        from apps.favourites.services import create_resort_favourite  # noqa: PLC0415

        user = UserFactory.create()
        client.force_login(user)
        with patch("apps.favourites.services.fetch_elevation", return_value=1300.0):
            for _ in range(3):
                create_resort_favourite(
                    user, ResortFactory.create(latitude=46.6, longitude=7.9)
                )

        with django_assert_max_num_queries(4):
            response = client.get(GEOJSON_URL)

        assert len(response.json()["features"]) == 3

    def test_created_at_is_an_iso_timestamp(self, client: Client) -> None:
        """Each feature carries the pin's save time as ISO-8601 (SNOW-658).

        The map's pin popup renders it as a relative "saved" subheader, and
        reads it off the feature so the popup still opens offline.
        """
        user = UserFactory.create()
        client.force_login(user)
        favourite = _create_via_service(user)

        response = client.get(GEOJSON_URL)

        data = response.json()
        created_at = data["features"][0]["properties"]["created_at"]
        assert created_at == favourite.created_at.isoformat()
        assert datetime.datetime.fromisoformat(created_at) == favourite.created_at

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous GET returns 403."""
        response = client.get(GEOJSON_URL)
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# SNOW-418 — freshness headers + offline-cache sidecars
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFavouriteCardFreshness:
    """favourite_card — freshness headers + cache_payload sidecar (SNOW-418)."""

    def test_emits_generated_at_and_unsafe_after_with_rating(
        self, client: Client
    ) -> None:
        """With a rating, headers carry its updated_at and the 48h horizon."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        with freeze_time("2026-01-01T12:00:00Z"):
            rating = RegionDayRatingFactory.create(
                region=region, max_rating="considerable"
            )
        favourite = FavouriteFactory.create(user=user, region=region)

        with freeze_time("2026-01-01T13:00:00Z"):
            response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert response["X-Data-Generated-At"] == rating.updated_at.isoformat(
            timespec="seconds"
        )
        assert response["X-Data-Unsafe-After"] == "172800"

    def test_no_region_omits_unsafe_after_header(self, client: Client) -> None:
        """A favourite with no region has no rating, so no unsafe-after header."""
        user = UserFactory.create()
        client.force_login(user)
        favourite = FavouriteFactory.create(user=user, region=None)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert "X-Data-Generated-At" in response
        assert "X-Data-Unsafe-After" not in response

    def test_cache_payload_sidecar_has_expected_keys(self, client: Client) -> None:
        """The rendered card carries a favourite-card-cache json_script sidecar."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(
            region=region, max_rating="considerable", max_subdivision="+"
        )
        favourite = FavouriteFactory.create(user=user, region=region, name="My spot")

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert 'id="favourite-card-cache"' in content

        payload = _extract_json_script(content, "favourite-card-cache")
        assert payload["uuid"] == str(favourite.uuid)
        assert payload["name"] == "My spot"
        assert payload["region"]["id"] == region.pk
        assert payload["rating"]["max_rating"] == "considerable"
        assert payload["rating"]["max_subdivision"] == "+"
        assert payload["rating"]["digit"] == "3"
        assert payload["unsafe_after_seconds"] == 172800
        assert "generated_at" in payload

    def test_freshness_indicator_shown_when_rating_exists(self, client: Client) -> None:
        """The card renders the freshness indicator partial when a rating exists."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region, max_rating="low")
        favourite = FavouriteFactory.create(user=user, region=region)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert 'data-testid="freshness-indicator"' in content

    def test_no_freshness_indicator_without_rating(self, client: Client) -> None:
        """No rating for today → no freshness indicator (nothing to date-stamp)."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        favourite = FavouriteFactory.create(user=user, region=region)

        response = client.get(_card_url(favourite.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert 'data-testid="freshness-indicator"' not in content


@pytest.mark.django_db
class TestPlacesFreshness:
    """Places — freshness headers (SNOW-418; favourite_list's until SNOW-1481)."""

    def test_no_ratings_omits_unsafe_after_header(self, client: Client) -> None:
        """With no ratings at all, the response has no unsafe-after header."""
        user = UserFactory.create()
        client.force_login(user)
        FavouriteFactory.create(user=user, region=None)

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert "X-Data-Generated-At" in response
        assert "X-Data-Unsafe-After" not in response

    def test_generated_at_is_the_oldest_present_rating(self, client: Client) -> None:
        """generated_at is the OLDEST rating's updated_at, not the newest."""
        user = UserFactory.create()
        client.force_login(user)
        region_old = MicroRegionFactory.create()
        region_new = MicroRegionFactory.create()

        with freeze_time("2026-01-01T00:00:00Z"):
            older = RegionDayRatingFactory.create(region=region_old, max_rating="low")
        with freeze_time("2026-01-01T06:00:00Z"):
            RegionDayRatingFactory.create(region=region_new, max_rating="high")

        FavouriteFactory.create(user=user, region=region_old)
        FavouriteFactory.create(user=user, region=region_new)

        with freeze_time("2026-01-01T12:00:00Z"):
            response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert response["X-Data-Generated-At"] == older.updated_at.isoformat(
            timespec="seconds"
        )
        assert response["X-Data-Unsafe-After"] == "172800"

    def test_rating_lookup_is_batched_not_n_plus_one(self, client: Client) -> None:
        """The rating lookup query count does not scale with favourite count.

        A "warm-up" GET runs uncounted before either capture — the waffle
        flag lookup and the CSP-rule lookup are each cached in-process
        after their first hit, so the very first request in a test run
        always costs a couple more queries than every subsequent one,
        independent of anything this test is trying to measure. Without
        the warm-up, that one-off cache-fill cost would be misread as
        this view's rating lookup scaling with the favourite count.
        """
        user = UserFactory.create()
        client.force_login(user)

        region_a = MicroRegionFactory.create()
        region_b = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region_a, max_rating="considerable")
        RegionDayRatingFactory.create(region=region_b, max_rating="high")
        FavouriteFactory.create(user=user, region=region_a)
        FavouriteFactory.create(user=user, region=region_b)

        # Uncounted warm-up — see docstring.
        client.get(PLACES_URL, **HTMX_HEADERS)

        with CaptureQueriesContext(connection) as ctx_small:
            response = client.get(PLACES_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        small_count = len(ctx_small.captured_queries)

        region_c = MicroRegionFactory.create()
        region_d = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region_c, max_rating="low")
        RegionDayRatingFactory.create(region=region_d, max_rating="moderate")
        FavouriteFactory.create(user=user, region=region_c)
        FavouriteFactory.create(user=user, region=region_d)

        with CaptureQueriesContext(connection) as ctx_large:
            response = client.get(PLACES_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        large_count = len(ctx_large.captured_queries)

        assert large_count == small_count, (
            "favourite_list's query count scaled with the favourite count — "
            "the RegionDayRating lookup is no longer batched into one query."
        )


def _extract_json_script(html: str, element_id: str) -> Any:
    """Parse the JSON body of a Django ``json_script``-rendered ``<script>`` tag.

    Args:
        html: The full rendered HTML response body.
        element_id: The ``id`` attribute of the target ``<script>`` tag.

    Returns:
        The parsed JSON value.

    """
    marker = f'id="{element_id}"'
    tag_start = html.index(marker)
    content_start = html.index(">", tag_start) + 1
    content_end = html.index("</script>", content_start)
    return json.loads(html[content_start:content_end])


TODAY_URL = "/favourites/partials/today/"


@pytest.mark.django_db
class TestTodayView:
    """SNOW-1366: the Today panel — pinned regions with their resorts nested."""

    def test_a_visitor_is_refused(self, client: Client) -> None:
        assert client.get(TODAY_URL, **HTMX_HEADERS).status_code == 403

    def test_htmx_only(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        assert client.get(TODAY_URL).status_code == 400

    def test_always_today_whatever_day_the_map_asks_for(self, client: Client) -> None:
        """A ``?d=`` from the map is ignored: the panel is today's, read off
        ``timezone.localdate()`` (Codex's scope review).
        """
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        today = django_timezone.localdate()
        RegionDayRatingFactory.create(region=region, date=today, max_rating="high")
        RegionDayRatingFactory.create(
            region=region, date=today - datetime.timedelta(days=3), max_rating="low"
        )
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)
        past = (today - datetime.timedelta(days=3)).isoformat()

        content = client.get(
            TODAY_URL, {"d": past, "date": past}, **HTMX_HEADERS
        ).content.decode()

        assert 'data-level="high"' in content
        assert 'data-level="low"' not in content
        assert today.strftime("%a %-d %b") in content

    def test_regions_carry_the_danger_and_resorts_nest_under_them(
        self, client: Client
    ) -> None:
        user = UserFactory.create()
        verbier_region = MicroRegionFactory.create(name="Martigny-Verbier")
        RegionDayRatingFactory.create(region=verbier_region, max_rating="considerable")
        FavouriteFactory.create(user=user, region=verbier_region, region_pin=True)
        resort = ResortFactory.create(name="Verbier", region=verbier_region)
        FavouriteFactory.create(user=user, region=verbier_region, resort=resort)
        FavouriteFactory.create(user=user, name="Car park", region=verbier_region)
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert content.count('data-testid="today-region"') == 1
        assert 'data-level="considerable"' in content
        region_link = re.search(
            r'<a\s+href="%s"\s+data-panel-open="region"\s+data-panel-id="%s"'
            % (re.escape(verbier_region.get_absolute_url()), verbier_region.region_id),
            content,
        )
        assert region_link
        resort_at = content.index('data-testid="today-resort"')
        assert resort_at > region_link.start()
        assert f'data-panel-id="{resort.slug}"' in content
        assert "Car park" not in content
        assert 'data-panel-key="today:now"' in content

    def test_a_screen_reader_hears_the_level(self, client: Client) -> None:
        """The tile is aria-hidden, so the level is said in words too."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region, max_rating="considerable")
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)
        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()
        announce = re.search(
            r'data-testid="today-region-announce"\s*>(.*?)</span>', content, re.S
        )
        assert announce
        assert " ".join(announce.group(1).split()) == "Danger today: Considerable"

    @staticmethod
    def _resort_with_forecast(user: Any, km_east: float) -> None:
        """Save a resort whose nearest curated forecast is ``km_east`` away."""
        point = LocationFactory.create(
            name="Les Ruinettes",
            latitude=46.10,
            longitude=7.40 + km_east / 77.0,
        )
        MicroRegionFactory.create(centroid_location=point)
        WeatherFactory.create(location=point, temperature_2m_max=-3.0, weather_code=71)
        FavouriteFactory.create(
            user=user,
            latitude=46.10,
            longitude=7.40,
            resort=ResortFactory.create(name="Verbier"),
        )

    def test_a_borrowed_forecast_names_where_it_is_from(self, client: Client) -> None:
        user = UserFactory.create()
        self._resort_with_forecast(user, km_east=4.0)
        client.force_login(user)
        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()
        assert 'data-testid="today-resort-forecast"' in content
        source = re.search(
            r'data-testid="today-resort-source"\s*>(.*?)</p>', content, re.S
        )
        assert source
        line = " ".join(source.group(1).split())
        assert "Les Ruinettes" in line
        assert "km from the resort" in line

    def test_a_forecast_at_the_resort_itself_says_nothing_more(
        self, client: Client
    ) -> None:
        user = UserFactory.create()
        self._resort_with_forecast(user, km_east=0.0)
        client.force_login(user)
        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()
        assert 'data-testid="today-resort-forecast"' in content
        assert 'data-testid="today-resort-source"' not in content

    def test_a_resorts_region_is_listed_even_unpinned(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create(name="Südliches Urseren")
        FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Andermatt", region=region)
        )
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert "Südliches Urseren" in content
        # Pinning is a setting, not a condition: the panel never says it.
        assert "pinned" not in content.lower()

    def test_a_region_carries_no_subtext(self, client: Client) -> None:
        """A snapshot of today (Hugo, 3 Nov 2026): the name and the level,
        no trend since yesterday; no bulletin is the muted tile, said in words
        only to a screen reader.
        """
        user = UserFactory.create()
        today = django_timezone.localdate()
        rated = MicroRegionFactory.create(name="Engelberg")
        RegionDayRatingFactory.create(region=rated, date=today, max_rating="high")
        RegionDayRatingFactory.create(
            region=rated,
            date=today - datetime.timedelta(days=1),
            max_rating="moderate",
        )
        unrated = MicroRegionFactory.create(name="Obergoms")
        for region in (rated, unrated):
            FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert "yesterday" not in content
        assert 'data-level="no_rating"' in content
        announced = [
            " ".join(m.split())
            for m in re.findall(
                r'data-testid="today-region-announce"\s*>(.*?)</span>', content, re.S
            )
        ]
        assert announced == ["Danger today: High", "No bulletin today"]

    def test_regions_are_alphabetical_not_by_danger(self, client: Client) -> None:
        user = UserFactory.create()
        for name, level in [("Zermatt", "high"), ("Arolla", "low"), ("Bex", None)]:
            region = MicroRegionFactory.create(name=name)
            if level:
                RegionDayRatingFactory.create(region=region, max_rating=level)
            FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert content.index("Arolla") < content.index("Bex") < content.index("Zermatt")

    def test_nothing_pinned_says_how_to_pin(self, client: Client) -> None:
        user = UserFactory.create()
        FavouriteFactory.create(user=user, name="Car park")
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="today-empty"' in content
        assert 'data-testid="today-region"' not in content

    def test_freshness_comes_from_the_ratings_shown(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(region=region, max_rating="high")
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)

        response = client.get(TODAY_URL, **HTMX_HEADERS)

        assert response["X-Data-Unsafe-After"] == "172800"

    def test_query_count_is_fixed_whatever_the_number_of_places(
        self, client: Client
    ) -> None:
        user = UserFactory.create()
        client.force_login(user)
        point = LocationFactory.create(latitude=46.1, longitude=7.2)
        MicroRegionFactory.create(centroid_location=point)
        WeatherFactory.create(location=point)

        def add_round() -> None:
            region = MicroRegionFactory.create(centroid_location=None)
            RegionDayRatingFactory.create(region=region, max_rating="moderate")
            FavouriteFactory.create(
                user=user, region=region, resort=ResortFactory.create(region=region)
            )
            FavouriteFactory.create(user=user, region=region, region_pin=True)

        add_round()
        client.get(TODAY_URL, **HTMX_HEADERS)  # warm the per-process caches
        with CaptureQueriesContext(connection) as small:
            client.get(TODAY_URL, **HTMX_HEADERS)
        for _ in range(3):
            add_round()
        with CaptureQueriesContext(connection) as large:
            response = client.get(TODAY_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert response.content.decode().count('data-testid="today-resort"') == 4
        assert len(large.captured_queries) == len(small.captured_queries)

    def test_the_next_trips_follow_soonest_first(self, client: Client) -> None:
        """SNOW-1476: up to three upcoming trips, past ones left out."""
        user = UserFactory.create()
        today = django_timezone.localdate()
        TripFactory.create(
            created_by=user, name="Gone", date=today - datetime.timedelta(days=1)
        )
        for offset, name in ((9, "Later"), (2, "Soon"), (0, "Dawn patrol")):
            TripFactory.create(
                created_by=user,
                name=name,
                date=today + datetime.timedelta(days=offset),
            )
        TripFactory.create(
            created_by=user, name="Too far", date=today + datetime.timedelta(days=20)
        )
        TripFactory.create(name="Someone else's", date=today)
        client.force_login(user)

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert content.count('data-testid="today-trip"') == 3
        assert "Gone" not in content
        assert "Too far" not in content
        assert "Someone else" not in content
        assert (
            content.index("Dawn patrol")
            < content.index("Soon")
            < content.index("Later")
        )

    def test_no_trips_no_trips_section(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        content = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="today-trips"' not in content


@pytest.mark.django_db
class TestRetiredResortFavourites:
    """SNOW-1404: a favourite of a retired resort is kept, and listed once."""

    def _setup(self, client: Client) -> tuple[Any, Favourite, Favourite]:
        """Sign a user in holding a live and a retired resort favourite."""
        user = UserFactory.create()
        client.force_login(user)
        live = ResortFactory.create(name="Live Hill", latitude=46.2, longitude=7.2)
        gone = ResortFactory.create(
            name="Gone Hill", latitude=46.3, longitude=7.3, retired=True
        )
        live_fav = FavouriteFactory.create(
            user=user, resort=live, name="Live Hill", region=live.region
        )
        gone_fav = FavouriteFactory.create(
            user=user, resort=gone, name="Gone Hill", region=gone.region
        )
        return user, live_fav, gone_fav

    def test_panel_lists_it_as_no_longer_listed(self, client: Client) -> None:
        """The Favourites panel shows the retired one, with Remove alone."""
        _user, _live, gone = self._setup(client)

        html = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "Gone Hill" in html
        assert "No longer listed" in html
        # A live saved resort is a resort row of its own in Places.
        # One control: the bare Remove form, no overflow menu.
        assert f"favourite-actions-{gone.uuid}" not in html
        assert _delete_url(gone.uuid) in html

    def test_left_out_of_the_map_feed(self, client: Client) -> None:
        """favourites.geojson draws and searches live resorts only."""
        self._setup(client)
        body = client.get(GEOJSON_URL).json()
        assert [f["properties"]["resort_name"] for f in body["features"]] == [
            "Live Hill"
        ]

    def test_left_out_of_today(self, client: Client) -> None:
        """The Today panel has no today for a retired resort."""
        self._setup(client)
        html = client.get(TODAY_URL, **HTMX_HEADERS).content.decode()
        assert "Live Hill" in html
        assert "Gone Hill" not in html

    def test_the_favourite_keeps_its_resort(self, client: Client) -> None:
        """The FK holds: nothing is lost by retiring."""
        _user, _live, gone = self._setup(client)
        assert Favourite.objects.get(pk=gone.pk).resort is not None


# ---------------------------------------------------------------------------
# SNOW-1479 — the installed phone app's Places list
# ---------------------------------------------------------------------------

PLACES_URL = "/favourites/partials/places/"


def _menu_items(content: str, menu_id: str) -> list[str]:
    """Return the visible words of a "…" menu's items, in order."""
    menu = re.search(
        r'<ul\s+id="%s"\s+role="menu".*?</ul>' % re.escape(menu_id), content, re.S
    )
    assert menu, menu_id
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for item in re.findall(
            r'<(?:button|a)\b[^>]*role="menuitem"[^>]*>(.*?)</(?:button|a)>',
            menu.group(0),
            re.S,
        )
    ]


@pytest.mark.django_db
class TestPlacesView:
    """favourites:places — Today's regions with the pins in each."""

    def test_a_visitor_is_refused(self, client: Client) -> None:
        assert client.get(PLACES_URL, **HTMX_HEADERS).status_code == 403

    def test_htmx_only(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        assert client.get(PLACES_URL).status_code == 400

    def test_danger_weather_and_pin_heights(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        RegionDayRatingFactory.create(region=region, max_rating="considerable")
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        point = LocationFactory.create(latitude=46.10, longitude=7.40)
        MicroRegionFactory.create(centroid_location=point)
        WeatherFactory.create(location=point, temperature_2m_max=-3.0, weather_code=71)
        FavouriteFactory.create(
            user=user,
            latitude=46.10,
            longitude=7.40,
            resort=ResortFactory.create(name="Verbier", region=region),
        )
        FavouriteFactory.create(
            user=user, name="Car park", region=region, elevation=2140.0
        )
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert content.count('data-testid="places-region"') == 1
        level = re.search(
            r'data-testid="places-region-level"\s*>([^<]*)<', content, re.S
        )
        assert level and level.group(1).strip() == "3"
        announce = re.search(
            r'data-testid="places-region-announce"\s*>(.*?)</span>', content, re.S
        )
        assert announce
        assert " ".join(announce.group(1).split()) == "Danger today: Considerable"
        forecast = re.search(
            r'data-testid="places-resort-forecast"\s*>(.*?)</span>', content, re.S
        )
        assert forecast and "<img" in forecast.group(1)
        assert "-3&deg;" in forecast.group(1)
        assert "Car park" in content
        assert "2140m · saved" in content
        assert 'data-panel-key="places:now"' in content

    def test_elsewhere_lists_the_pins_in_no_region_last(self, client: Client) -> None:
        user = UserFactory.create()
        FavouriteFactory.create(
            user=user,
            region=MicroRegionFactory.create(name="Engelberg"),
            region_pin=True,
        )
        FavouriteFactory.create(user=user, name="Hut", region=None)
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="places-elsewhere"' in content
        assert content.index("Engelberg") < content.index("Elsewhere")
        assert content.index("Elsewhere") < content.index("Hut")

    def test_a_region_listed_for_a_resort_alone_has_no_menu(
        self, client: Client
    ) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create(name="Südliches Urseren")
        FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Andermatt", region=region)
        )
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert "Südliches Urseren" in content
        assert 'data-testid="places-region-menu"' not in content
        assert 'data-testid="places-resort-menu"' in content

    def test_each_kind_of_row_has_its_menu_in_order(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        region_pin = FavouriteFactory.create(user=user, region=region, region_pin=True)
        resort_pin = FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Verbier", region=region)
        )
        pin = FavouriteFactory.create(user=user, name="Car park", region=region)
        location = pin.location
        assert location is not None
        location.what3words = "filled.count.soap"
        location.save()
        client.force_login(user)

        with override_flag("what3words", active=True):
            content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert _menu_items(content, f"place-actions-menu-{region_pin.uuid}") == [
            "Share",
            "Delete",
        ]
        assert _menu_items(content, f"place-actions-menu-{resort_pin.uuid}") == [
            "Share",
            "Delete",
        ]
        assert _menu_items(content, f"favourite-actions-menu-{pin.uuid}") == [
            "Share",
            "Rename",
            "Delete",
        ]
        assert f'data-place-share="{region.get_absolute_url()}"' in content
        assert f'hx-post="/favourites/partials/{region_pin.uuid}/delete/"' in content

    def test_a_region_delete_empties_its_own_row_not_the_group(
        self, client: Client
    ) -> None:
        """The resorts and pins under a pinned region outlive its Delete."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        region_pin = FavouriteFactory.create(user=user, region=region, region_pin=True)
        FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Verbier", region=region)
        )
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        head_id = f"place-region-head-{region.region_id}"
        assert f'id="{head_id}"' in content
        form = re.search(
            r'<form[^>]*hx-post="/favourites/partials/%s/delete/"[^>]*>'
            % region_pin.uuid,
            content,
            re.S,
        )
        assert form and f'hx-target="#{head_id}"' in form.group(0)
        head = content.index(f'id="{head_id}"')
        resorts = content.index('data-testid="places-resort"')
        # The resort rows sit outside the header row the Delete empties.
        assert (
            content.index("</div>", content.index("places-region-menu", head)) < resorts
        )

    def test_a_pin_row_lines_up_with_the_resort_rows(self, client: Client) -> None:
        """Same left inset, same "…" column and same name size (SNOW-1479)."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Verbier", region=region)
        )
        FavouriteFactory.create(user=user, name="Car park", region=region)
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        pins = re.search(r'<ul\s+class="([^"]*)"\s+data-testid="places-pins"', content)
        assert pins
        # Inset on the left only: the "…" sits on the card's edge, as the
        # resort rows' menus do.
        assert "pl-3" in pins.group(1).split()
        assert "px-3" not in pins.group(1).split()
        label = re.search(
            r'data-testid="favourite-list-row-label"\s+class="([^"]*)"', content
        )
        assert label and "text-sm" in label.group(1).split()
        assert "text-label" not in label.group(1).split()
        resort = re.search(r'<span\s+class="([^"]*)"\s*>Verbier</span>', content)
        assert resort and "text-sm" in resort.group(1).split()

    def test_a_resort_with_no_page_has_delete_alone(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(name="Verbier", region=region)
        resort_pin = FavouriteFactory.create(user=user, resort=resort)
        Resort.all_objects.filter(pk=resort.pk).update(slug="")
        client.force_login(user)

        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()

        assert _menu_items(content, f"place-actions-menu-{resort_pin.uuid}") == [
            "Delete"
        ]

    def test_nothing_pinned_says_how(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        content = client.get(PLACES_URL, **HTMX_HEADERS).content.decode()
        assert 'data-testid="places-empty"' in content

    def test_freshness_headers_follow_the_oldest_rating(self, client: Client) -> None:
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        rating = RegionDayRatingFactory.create(region=region, max_rating="low")
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.force_login(user)

        response = client.get(PLACES_URL, **HTMX_HEADERS)

        assert response["X-Data-Generated-At"] == rating.updated_at.isoformat(
            timespec="seconds"
        )
        assert response["X-Data-Unsafe-After"] == "172800"

    def test_no_rating_carries_no_unsafe_after(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        response = client.get(PLACES_URL, **HTMX_HEADERS)
        assert "X-Data-Generated-At" in response
        assert "X-Data-Unsafe-After" not in response


def _region_alerts_url(region_id: str) -> str:
    """Build the region alerts switch URL for a region id (SNOW-1498)."""
    return f"/favourites/partials/region/{region_id}/alerts/"


@pytest.mark.django_db
class TestFavouriteRegionAlerts:
    """SNOW-1498: the "Alerts for this region" switch's endpoint."""

    @pytest.fixture(autouse=True)
    def _flag_on(self) -> Any:
        """Turn bulletin_alerts on; a test that needs it off overrides it."""
        with override_flag("bulletin_alerts", active=True):
            yield

    def _signed_in(
        self, client: Client, notify_when: str = Account.NotifyWhen.CHANGES
    ) -> Any:
        """Sign in a user with an Account and return the user."""
        account = AccountFactory.create(notify_when=notify_when)
        client.force_login(account.user)
        return account.user

    def test_anonymous_gets_403(self, client: Client) -> None:
        """No user, no write."""
        region = MicroRegionFactory.create()
        resp = client.post(_region_alerts_url(region.region_id), **HTMX_HEADERS)
        assert resp.status_code == 403

    def test_non_htmx_gets_400(self, client: Client) -> None:
        """Invariant 4: require_htmx rejects a plain request."""
        self._signed_in(client)
        region = MicroRegionFactory.create()
        assert client.post(_region_alerts_url(region.region_id)).status_code == 400

    def test_get_reads_the_switch_never_kept(self, client: Client) -> None:
        """GET draws the reader's state, no-store, and writes nothing."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        FavouriteFactory.create(user=user, region=region, region_pin=True)
        resp = client.get(_region_alerts_url(region.region_id), **HTMX_HEADERS)
        assert resp.status_code == 200
        assert "no-store" in resp["Cache-Control"]
        assert re.search(
            r'id="region-alerts-toggle"[^>]*\bchecked\b', resp.content.decode()
        )
        assert Favourite.objects.for_user(user).count() == 1

    def test_switch_re_reads_itself_when_a_pin_changes(self, client: Client) -> None:
        """The outer wrapper GETs on region-pin-changed; the inner one POSTs.

        So the map star's toggle refreshes an open sheet's switch, and the
        POST swaps the wrapper rather than nesting a second one inside it.
        """
        self._signed_in(client)
        region = MicroRegionFactory.create()
        url = _region_alerts_url(region.region_id)
        content = client.get(url, **HTMX_HEADERS).content.decode()
        outer = re.search(r'<div[^>]*data-testid="region-alerts-switch"[^>]*>', content)
        assert outer
        tag = outer.group(0)
        assert f'hx-get="{url}"' in tag
        assert 'hx-trigger="region-pin-changed from:body"' in tag
        assert 'hx-target="this"' in tag
        assert 'hx-swap="outerHTML"' in tag
        inner = re.search(r'<div[^>]*hx-post="[^"]*"[^>]*>', content)
        assert inner
        tag = inner.group(0)
        assert f'hx-post="{url}"' in tag
        assert 'hx-trigger="change"' in tag
        assert 'hx-target="closest [data-region-alerts-switch]"' in tag
        assert 'hx-swap="outerHTML"' in tag
        assert content.index(outer.group(0)) < content.index(tag)

    def test_get_is_never_rate_limited(self, client: Client) -> None:
        """Reading region after region never trips the switch's limit."""
        self._signed_in(client)
        region = MicroRegionFactory.create()
        url = _region_alerts_url(region.region_id)
        for _ in range(12):
            assert client.get(url, **HTMX_HEADERS).status_code == 200

    def test_other_methods_are_refused(self, client: Client) -> None:
        """GET and POST only."""
        self._signed_in(client)
        region = MicroRegionFactory.create()
        resp = client.delete(_region_alerts_url(region.region_id), **HTMX_HEADERS)
        assert resp.status_code == 405

    def test_no_account_gets_404(self, client: Client) -> None:
        """A user with no Account has no alerts to switch."""
        user = UserFactory.create()
        client.force_login(user)
        region = MicroRegionFactory.create()
        resp = client.post(
            _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
        )
        assert resp.status_code == 404
        assert not Favourite.objects.for_user(user).exists()

    def test_flag_off_gets_404(self, client: Client) -> None:
        """The endpoint does not exist while bulletin_alerts is off."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        with override_flag("bulletin_alerts", active=False):
            resp = client.post(
                _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
            )
        assert resp.status_code == 404
        assert not Favourite.objects.for_user(user).exists()

    def test_unknown_region_gets_404(self, client: Client) -> None:
        """A well-formed id with no region behind it."""
        self._signed_in(client)
        resp = client.post(_region_alerts_url("CH-9999"), **HTMX_HEADERS)
        assert resp.status_code == 404

    def test_rate_limited_gets_429(self, client: Client) -> None:
        """Past 10 a minute, a 429 and no write."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            resp = client.post(
                _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
            )
        assert resp.status_code == 429
        assert not Favourite.objects.for_user(user).exists()

    def test_on_for_an_unfollowed_region_pins_it(self, client: Client) -> None:
        """A region pin with alerts on, the switch on, and the map told."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        with patch("apps.favourites.views.analytics.track") as track:
            resp = client.post(
                _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
            )
        assert resp.status_code == 200
        pin = Favourite.objects.for_user(user).region_pins().get()
        assert pin.region == region and pin.alerts
        assert json.loads(resp["HX-Trigger"]) == {
            "region-pin-changed": {"region_id": region.region_id}
        }
        content = resp.content.decode()
        assert 'data-testid="region-alerts-switch"' in content
        assert re.search(r'id="region-alerts-toggle"[^>]*\bchecked\b', content)
        assert track.call_args.args[0] == "region_alerts_on"

    def test_on_and_off_for_followed_places_pin_nothing(self, client: Client) -> None:
        """A saved resort in the region flips on, then off, and stays saved."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        saved = FavouriteFactory.create(
            user=user, resort=ResortFactory.create(region=region), alerts=False
        )
        url = _region_alerts_url(region.region_id)
        resp = client.post(url, {"alerts": "on"}, **HTMX_HEADERS)
        assert resp.status_code == 200
        assert "HX-Trigger" not in resp
        assert Favourite.objects.get(pk=saved.pk).alerts
        with patch("apps.favourites.views.analytics.track") as track:
            resp = client.post(url, {}, **HTMX_HEADERS)
        assert resp.status_code == 200
        assert not Favourite.objects.get(pk=saved.pk).alerts
        assert list(Favourite.objects.for_user(user)) == [saved]
        assert not re.search(
            r'id="region-alerts-toggle"[^>]*\bchecked\b', resp.content.decode()
        )
        assert track.call_args.args[0] == "region_alerts_off"

    def test_off_never_deletes_a_region_pin(self, client: Client) -> None:
        """Off keeps the star: the pin stays, with its alerts off."""
        user = self._signed_in(client)
        region = MicroRegionFactory.create()
        pin = FavouriteFactory.create(user=user, region=region, region_pin=True)
        client.post(_region_alerts_url(region.region_id), {}, **HTMX_HEADERS)
        pin.refresh_from_db()
        assert pin.alerts is False

    def test_cap_answers_the_switch_off_with_the_limit_line(
        self, client: Client, settings: Any
    ) -> None:
        """At the saved-pin limit the switch comes back off, saying why."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = self._signed_in(client)
        FavouriteFactory.create(user=user)
        region = MicroRegionFactory.create()
        resp = client.post(
            _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
        )
        assert resp.status_code == 200
        content = resp.content.decode()
        assert "saved-pin limit" in content
        assert not re.search(r'id="region-alerts-toggle"[^>]*\bchecked\b', content)
        assert not Favourite.objects.for_user(user).region_pins().exists()

    def test_account_alerts_off_still_switches_and_says_so(
        self, client: Client
    ) -> None:
        """notify_when OFF: the write happens, the line shows, OFF stays."""
        user = self._signed_in(client, Account.NotifyWhen.OFF)
        region = MicroRegionFactory.create()
        resp = client.post(
            _region_alerts_url(region.region_id), {"alerts": "on"}, **HTMX_HEADERS
        )
        assert resp.status_code == 200
        assert Favourite.objects.for_user(user).region_pins().get().alerts
        content = resp.content.decode()
        assert "Alerts are off for your account." in content
        assert "/account/settings/#settings-alerts" in content
        user.account.refresh_from_db()
        assert user.account.notify_when == Account.NotifyWhen.OFF
