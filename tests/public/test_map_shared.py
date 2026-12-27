"""
tests/public/test_map_shared.py — the map's shared gates (apps/public/map_shared.py).

``map_3d_view_enabled`` is the one rule for who gets the map's 3D view:
the map, the home page, ``/offline/`` and the nav's wordmark all read it.
Since SNOW-1451 it is the ``map_3d`` flag alone, for signed-in readers; a
signed-out request with no route share 3D grant (SNOW-1469) makes no query.
The grant's own rules are tested in tests/routes/test_map_3d_grant.py.
The winter map past the border (SNOW-1460) has no gate since SNOW-1615;
only its contour lines keep a kill switch. ``basemap_context`` (moved here
from apps/trips/views.py by SNOW-1627) is the catalogue a page's own small
map resolves the reader's basemap from.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory
from waffle.testutils import override_flag

from apps.public.map_shared import (
    basemap_context,
    beyond_switzerland_context,
    map_3d_view_enabled,
    map_beyond_switzerland_contours_enabled,
    map_modes_enabled,
    weather_page_open,
)
from apps.routes.services.map_3d_grant import GRANT_SESSION_KEY
from tests.factories import RouteShareFactory, UserFactory


def _request(rf: RequestFactory, *, signed_in: bool) -> HttpRequest:
    """Build a GET / with a session and a viewer.

    Args:
        rf: The RequestFactory building the request.
        signed_in: Whether the viewer is a signed-in user.

    Returns:
        The request.

    """
    request = rf.get("/")
    request.user = UserFactory.create() if signed_in else AnonymousUser()
    SessionMiddleware(lambda _req: HttpResponse()).process_request(request)
    return request


@pytest.mark.django_db
@pytest.mark.parametrize("map_modes", [True, False])
@pytest.mark.parametrize("map_3d", [True, False])
def test_map_3d_view_follows_map_3d_alone_when_signed_in(
    rf: RequestFactory, map_3d: bool, map_modes: bool
) -> None:
    """Signed in, the 3D view is map_3d's answer whatever map_modes says."""
    request = _request(rf, signed_in=True)
    with (
        override_flag("map_3d", active=map_3d),
        override_flag("map_modes", active=map_modes),
    ):
        assert map_3d_view_enabled(request) is map_3d
        assert map_modes_enabled(request) is map_modes


@pytest.mark.django_db
@pytest.mark.parametrize("map_modes", [True, False])
@pytest.mark.parametrize("map_3d", [True, False])
def test_map_3d_view_follows_the_flag_when_signed_out(
    rf: RequestFactory, map_3d: bool, map_modes: bool
) -> None:
    """Signed out it follows map_3d alone, since the launch opened 3D to all."""
    request = _request(rf, signed_in=False)
    with (
        override_flag("map_3d", active=map_3d),
        override_flag("map_modes", active=map_modes),
    ):
        assert map_3d_view_enabled(request) is map_3d


@pytest.mark.django_db
def test_a_signed_out_visitor_with_a_live_grant_gets_3d(rf: RequestFactory) -> None:
    """A route share's 3D grant opens 3D signed out (SNOW-1469)."""
    share = RouteShareFactory.create()
    request = _request(rf, signed_in=False)
    request.session[GRANT_SESSION_KEY] = share.token
    with override_flag("map_3d", active=True):
        assert map_3d_view_enabled(request) is True


@pytest.mark.django_db
def test_a_grant_whose_sharer_left_map_3d_is_flat(rf: RequestFactory) -> None:
    """The grant holds only while the sharer is inside the flag."""
    share = RouteShareFactory.create()
    request = _request(rf, signed_in=False)
    request.session[GRANT_SESSION_KEY] = share.token
    with override_flag("map_3d", active=False):
        assert map_3d_view_enabled(request) is False


@pytest.mark.django_db
def test_a_signed_in_reader_outside_the_flag_gets_3d_from_a_grant(
    rf: RequestFactory,
) -> None:
    """The grant is for anyone who followed the link, signed in or not.

    ``override_flag`` turns the flag on for everyone, so the reader is kept
    out of it by asking with a flag that covers the sharer only.
    """
    from waffle import get_waffle_flag_model

    share = RouteShareFactory.create()
    flag, _ = get_waffle_flag_model().objects.update_or_create(
        name="map_3d", defaults={"everyone": None, "superusers": False}
    )
    flag.users.set([share.created_by])
    flag.flush()
    request = _request(rf, signed_in=True)
    request.session[GRANT_SESSION_KEY] = share.token

    try:
        assert map_3d_view_enabled(request) is True
    finally:
        # Waffle caches the flag and its user pks outside the database, so
        # the rollback leaves them behind. Without this flush the next test
        # on the worker whose user reuses the sharer's pk sees map_3d on.
        flag.flush()


@pytest.mark.django_db
def test_the_answer_is_kept_on_the_request(
    rf: RequestFactory, django_assert_num_queries: Any
) -> None:
    """/map/ asks twice; a granted visitor's second ask costs nothing."""
    share = RouteShareFactory.create()
    request = _request(rf, signed_in=False)
    request.session[GRANT_SESSION_KEY] = share.token
    with override_flag("map_3d", active=True):
        assert map_3d_view_enabled(request) is True
        with django_assert_num_queries(0):
            assert map_3d_view_enabled(request) is True


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False])
@pytest.mark.parametrize("flag", [True, False])
def test_beyond_switzerland_contours_follow_their_flag(
    rf: RequestFactory, flag: bool, signed_in: bool
) -> None:
    """SNOW-1533: the contours' kill switch is the flag's answer for anyone."""
    request = _request(rf, signed_in=signed_in)
    with override_flag("map_beyond_switzerland_contours", active=flag):
        assert map_beyond_switzerland_contours_enabled(request) is flag


@pytest.mark.django_db
def test_beyond_switzerland_context_is_the_switch_and_the_urls(
    rf: RequestFactory,
) -> None:
    """The contours switch and the two tile URLs map_beyond_switzerland.js reads."""
    request = _request(rf, signed_in=False)
    with override_flag("map_beyond_switzerland_contours", active=True):
        context = beyond_switzerland_context(request)

    assert context == {
        "map_beyond_switzerland_contours": True,
        "osm_style_url": settings.OPENFREEMAP_STYLE_URL,
        "map_3d_dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
    }


def test_basemap_context_is_the_whole_catalogue_and_the_default() -> None:
    """The catalogue, not one resolved URL, plus the default's key."""
    context = basemap_context()

    assert context == {
        "basemaps": dict(settings.BASEMAP_STYLES),
        "default_basemap_key": settings.BASEMAP,
    }
    # A copy: a caller cannot change the settings through it.
    assert context["basemaps"] is not settings.BASEMAP_STYLES


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("staff", "flag", "opens"),
    [(False, False, False), (False, True, True), (True, False, True)],
)
def test_the_weather_page_opens_for_staff_or_the_flag(
    rf: RequestFactory, staff: bool, flag: bool, opens: bool
) -> None:
    """The page's own gate, for whoever links to it (SNOW-1750)."""
    request = _request(rf, signed_in=True)
    request.user = UserFactory.create(is_staff=staff)
    with override_flag("weather_page", active=flag):
        assert weather_page_open(request) is opens
