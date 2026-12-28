"""
tests/routes/test_device.py — a guest's routes, moved into an account.

SNOW-1761, apps/routes/device.py. The route is kept on the device until its
reader signs in; static/js/device_routes.js then posts each one to
``routes:device_import``. The device's half is tests/js/test_device_routes.js.
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth import get_user
from django.test import Client, RequestFactory
from django.urls import reverse
from waffle.testutils import override_flag

from apps.accounts.identity import user_identity
from apps.routes import views
from apps.routes.models import Route
from apps.routes.services import routes as route_services
from tests.factories import AccountFactory, SkiTourFactory, UserFactory

URL = reverse("routes:device_import")
PREVIEW_URL = reverse("routes:draw_preview")
POINTS = [[7.0, 46.0], [7.0, 46.001]]
LINE = {"kind": "line", "points": POINTS, "name": "Col"}

pytestmark = pytest.mark.django_db


@pytest.fixture
def reader(client: Client) -> Client:
    """Return a client signed in to an account."""
    client.force_login(AccountFactory.create().user)
    return client


def _post(client: Client, body: Any, **extra: Any) -> Any:
    """Post one route as device_routes.js does."""
    if isinstance(body, dict):
        body = {"account": user_identity(get_user(client)), **body}
    return client.post(
        URL, data=json.dumps(body), content_type="application/json", **extra
    )


def _tour(tour: Any, name: str = "") -> dict[str, Any]:
    """Return a device's row for a tour, as posted."""
    return {"kind": "tour", "ref": str(tour.source_uuid), "name": name}


def test_a_line_and_a_tour(reader: Client) -> None:
    """Each is saved as the account's own button saves it."""
    tour = SkiTourFactory.create()
    line = Route.objects.get(uuid=_post(reader, LINE).json()["uuid"])
    copy = Route.objects.get(uuid=_post(reader, _tour(tour)).json()["uuid"])
    assert (line.name, line.source) == ("Col", Route.Source.DRAWN)
    assert line.user == get_user(reader)
    assert copy.ski_tour_uuid == tour.source_uuid
    assert copy.name


def test_each_once(reader: Client) -> None:
    """Sent twice, each is the route it already is."""
    tour = SkiTourFactory.create()
    for body in (LINE, _tour(tour)):
        first = _post(reader, body).json()
        assert _post(reader, body).json() == first
    assert Route.objects.count() == 2


def test_what_the_account_has(reader: Client) -> None:
    """The same tour or line under another name is not a second route."""
    tour = SkiTourFactory.create()
    _post(reader, _tour(tour, "Mine"))
    _post(reader, _tour(tour, "Theirs"))
    _post(reader, LINE)
    _post(reader, {**LINE, "name": "Again"})
    assert set(Route.objects.values_list("name", flat=True)) == {"Mine", "Col"}


def test_another_readers_routes_do_not_count(reader: Client) -> None:
    """Two people may save one tour."""
    tour = SkiTourFactory.create()
    _post(reader, _tour(tour))
    reader.force_login(AccountFactory.create().user)
    assert _post(reader, _tour(tour)).status_code == 200
    assert Route.objects.filter(ski_tour_uuid=tour.source_uuid).count() == 2


def test_the_check_holds_the_readers_row(reader: Client) -> None:
    """Two tabs at once: the second finds the first's route under the lock."""
    tour = SkiTourFactory.create()
    bodies = (LINE, _tour(tour))
    first = [_post(reader, body).json() for body in bodies]
    real = route_services._first_of
    # The look before the lock misses, as it would for the slower of two.
    for body, answer in zip(bodies, first, strict=True):
        calls: list[Any] = []

        def late(routes: Any, seen: list[Any] = calls) -> Any:
            """Miss once, then look."""
            seen.append(routes)
            return real(routes) if len(seen) > 1 else None

        with (
            mock.patch.object(route_services, "_first_of", late),
            mock.patch("apps.routes.services.shares._first_of", late),
        ):
            assert _post(reader, body).json() == answer
        assert len(calls) == 2
    assert Route.objects.count() == 2


def test_a_full_account(reader: Client, settings: Any) -> None:
    """The usual refusal, but not of a route it already has."""
    settings.ROUTES_MAX_PER_USER = 1
    _post(reader, LINE)
    response = _post(reader, _tour(SkiTourFactory.create()))
    assert (response.status_code, response.json()) == (
        409,
        {"error": "route_limit_reached"},
    )
    assert _post(reader, LINE).status_code == 200


def test_a_tour_that_is_gone(reader: Client) -> None:
    """A 404, on which the device drops it."""
    body = {"kind": "tour", "ref": str(uuid.uuid4())}
    assert _post(reader, body).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {"kind": "gpx"},
        {"kind": "tour", "ref": "nope"},
        {"kind": "tour"},
        {"kind": "line", "points": [[7.0, 46.0]]},
        {"kind": "line"},
    ],
)
def test_what_cannot_be_read(reader: Client, body: Any) -> None:
    """A 400, and nothing saved."""
    assert _post(reader, body).status_code == 400
    assert Route.objects.count() == 0


def test_who_may_ask(client: Client) -> None:
    """Nobody signed out, and nobody but the reader whose page it is."""
    assert _post(client, LINE).status_code == 403
    client.force_login(AccountFactory.create().user)
    assert _post(client, {**LINE, "account": str(uuid.uuid4())}).status_code == 403
    assert client.get(URL).status_code == 405
    assert Route.objects.count() == 0


def test_a_repeat_with_the_rows_id_replays(reader: Client) -> None:
    """A lost answer: the same key gives the first answer again."""
    key = {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}
    first = _post(reader, LINE, **key)
    assert _post(reader, LINE, **key).content == first.content
    assert Route.objects.count() == 1


def test_past_the_rate_limit() -> None:
    """Too many is a 429, which the device tries again."""
    request = RequestFactory().post(URL, "{}", content_type="application/json")
    request.user = UserFactory.create()
    with mock.patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
        assert views.route_device_import(request).status_code == 429


@override_flag("route_drawing", active=False)
def test_turning_drawing_off_strands_nothing(reader: Client) -> None:
    """The flag gates drawing a line, not keeping one."""
    assert _post(reader, LINE).status_code == 200


@override_flag("route_drawing", active=True)
def test_a_draft_gives_its_terrain_rows_when_asked(client: Client) -> None:
    """The point card's data for a line only the device knows."""
    rows = [{"slope": 31}]
    render = {
        **views.current_render(route_services.draft_route([[*p, None] for p in POINTS]))
    }
    with (
        mock.patch.object(views, "build_slope_samples", return_value=None),
        mock.patch.object(
            views, "current_render", return_value={**render, "rows": rows}
        ),
    ):
        plain, asked = (
            client.post(
                PREVIEW_URL,
                data=json.dumps({"points": POINTS, **extra}),
                content_type="application/json",
            ).json()
            for extra in ({}, {"rows": True})
        )
    assert "rows" not in plain
    assert asked["rows"] == rows
