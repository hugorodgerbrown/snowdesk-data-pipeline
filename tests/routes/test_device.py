"""
tests/routes/test_device.py — a guest's routes, moved into an account.

SNOW-1761, apps/routes/device.py. The route is kept on the device until its
reader signs in; static/js/device_routes.js then posts each one to
``routes:device_import``. A GPX file is read for them first, by
``routes:device_file`` (SNOW-1762). The device's half is
tests/js/test_device_routes.js.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth import get_user
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory
from django.urls import reverse
from waffle.testutils import override_flag

from apps.accounts.identity import user_identity
from apps.routes import views
from apps.routes.models import Route
from apps.routes.services import routes as route_services
from apps.routes.services.device_tracks import decode_track
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    stash_pending_upload,
)
from apps.trips.models import Trip
from apps.trips.services import trips as trip_services
from tests.factories import AccountFactory, SkiTourFactory, UserFactory

URL = reverse("routes:device_import")
PREVIEW_URL = reverse("routes:draw_preview")
FILE_URL = reverse("routes:device_file")
FIXTURES = Path(__file__).parent / "fixtures"
UNTIMED, TIMED = "single_track.gpx", "timed_track.gpx"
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
        {"kind": "file"},
        {"kind": "file", "track": "nope"},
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


# ---------------------------------------------------------------------------
# A GPX file (SNOW-1762)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _walk() -> Any:
    """Keep the terrain walk off the network."""
    with mock.patch.object(views, "build_slope_samples", return_value=None) as walk:
        yield walk


def _gpx(name: str) -> SimpleUploadedFile:
    """Return a fixture as an upload."""
    return SimpleUploadedFile(name, (FIXTURES / name).read_bytes())


def _read(client: Client, name: str) -> dict[str, Any]:
    """Have a file read for a guest."""
    response = client.post(FILE_URL, {"file": _gpx(name)})
    assert response.status_code == 200, response.content
    answer: dict[str, Any] = response.json()
    return answer


def _file(track: str, name: str = "") -> dict[str, Any]:
    """Return a device's row for a file, as posted."""
    return {"kind": "file", "track": track, "name": name}


def test_a_file_is_read_and_not_kept(client: Client) -> None:
    """The Feature to draw and the track to bring back; no row, no copy."""
    response = client.post(FILE_URL, {"file": _gpx(UNTIMED)})
    answer = response.json()
    assert answer["feature"]["geometry"]["type"] == "LineString"
    assert "uuid" not in answer["feature"]["properties"]
    assert decode_track(answer["track"]) == parse_gpx(_gpx(UNTIMED).read())
    assert answer["notice"] == ""
    assert "rows" not in answer
    assert "no-store" in response["Cache-Control"]
    assert not Route.objects.exists() and not Trip.objects.exists()
    assert not client.session.keys()


def test_a_file_that_names_nothing_goes_by_its_own_name(client: Client) -> None:
    """As its row in an account's list does."""
    with mock.patch.object(
        views,
        "parse_gpx",
        return_value=replace(parse_gpx(_gpx(UNTIMED).read()), name=""),
    ):
        answer = _read(client, UNTIMED)
    assert answer["feature"]["properties"]["name"] == UNTIMED


def test_what_a_guest_is_told(client: Client) -> None:
    """A file with times becomes a trip later; one of several says which."""
    assert _read(client, TIMED)["notice"].startswith(
        "Saved on this device as a route. When you sign in, it becomes your trip on "
    )
    assert _read(client, "multi_track.gpx")["notice"].startswith("Imported ")


def test_files_an_account_could_not_upload(client: Client, settings: Any) -> None:
    """The same refusals, in the same order."""
    assert client.post(FILE_URL).status_code == 400
    assert client.post(FILE_URL, {"file": _gpx("malformed.gpx")}).status_code == 400
    settings.ROUTE_UPLOAD_MAX_BYTES = 10
    assert client.post(FILE_URL, {"file": _gpx(UNTIMED)}).status_code == 413
    assert client.get(FILE_URL).status_code == 405


@pytest.mark.parametrize(
    ("body", "rate"),
    [
        ({"file": "x"}, "10/m"),
        ({"pending": "1"}, "10/m"),
        ({"track": "x"}, "60/m"),
        ({"drop": "1"}, "60/m"),
    ],
)
def test_the_budget_goes_by_what_is_asked(body: dict[str, Any], rate: str) -> None:
    """A release has a device ask about every track it holds."""
    if "file" in body:
        body = {"file": _gpx(UNTIMED)}
    request = RequestFactory().post(FILE_URL, body)
    assert views._device_file_rate("group", request) == rate


def test_a_file_past_the_rate_limit(client: Client) -> None:
    """A 429, and the file is not parsed."""
    with (
        mock.patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        mock.patch.object(views, "parse_gpx") as parse,
    ):
        assert client.post(FILE_URL, {"file": _gpx(UNTIMED)}).status_code == 429
    parse.assert_not_called()


def test_a_file_is_checked_for_csrf() -> None:
    """It reads the session's own route."""
    strict = Client(enforce_csrf_checks=True)
    assert strict.post(FILE_URL, {"pending": "1"}).status_code == 403


def test_a_very_long_track_is_not_walked(client: Client, _walk: Any) -> None:
    """Over the drawn route's limit it keeps the file's own heights."""
    _read(client, UNTIMED)
    assert _walk.call_count == 1
    with mock.patch.object(views, "walkable_in_request", return_value=False):
        _read(client, UNTIMED)
    assert _walk.call_count == 1


def test_a_held_track_is_described_again(client: Client) -> None:
    """With the point card's rows when asked, and a bad one is a 400."""
    answer = _read(client, UNTIMED)
    again = client.post(FILE_URL, {"track": answer["track"], "rows": "1"}).json()
    assert again["feature"]["geometry"] == answer["feature"]["geometry"]
    assert isinstance(again["rows"], list)
    assert client.post(FILE_URL, {"track": "nope"}).status_code == 400


def test_the_explorers_route(client: Client) -> None:
    """Read from the session, and there until the device says it has it."""
    assert client.post(FILE_URL, {"pending": "1"}).status_code == 404
    session = client.session
    stash_pending_upload(session, parse_gpx(_gpx(UNTIMED).read()), "tour.gpx")
    session.save()
    first = client.post(FILE_URL, {"pending": "1"}).json()
    assert client.post(FILE_URL, {"pending": "1"}).json()["track"] == first["track"]
    assert client.post(FILE_URL, {"drop": first["entry"]}).json() == {}
    assert PENDING_UPLOAD_SESSION_KEY not in client.session
    assert client.post(FILE_URL, {"pending": "1"}).status_code == 404


def test_a_second_route_carried_over_is_not_let_go(client: Client) -> None:
    """Another tab's, put there after the device read the first."""
    parsed = parse_gpx(_gpx(UNTIMED).read())
    session = client.session
    stash_pending_upload(session, parsed, "one.gpx")
    session.save()
    first = client.post(FILE_URL, {"pending": "1"}).json()
    session = client.session
    stash_pending_upload(session, parsed, "two.gpx")
    session.save()
    client.post(FILE_URL, {"drop": first["entry"]})
    second = client.post(FILE_URL, {"pending": "1"}).json()
    assert second["entry"] != first["entry"]


def test_nothing_personal_is_logged(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """No file name, no route name and no position."""
    with caplog.at_level(logging.DEBUG, logger="apps.routes"):
        answer = _read(client, UNTIMED)
        client.post(FILE_URL, {"track": answer["track"] + "x"})
    name = answer["feature"]["properties"]["name"]
    said = " ".join(record.getMessage() for record in caplog.records)
    assert said
    assert UNTIMED not in said and name not in said and answer["track"][:20] not in said


def test_a_file_becomes_a_route_once(reader: Client) -> None:
    """Under the guest's name for it, whatever its row's id."""
    track = _read(reader, UNTIMED)["track"]
    first = _post(reader, _file(track, "Sunday")).json()
    assert _post(reader, _file(track, "Again")).json() == first
    assert first["trip"] is False
    route = Route.objects.get()
    assert (route.name, route.source) == ("Sunday", Route.Source.GPX)
    assert route.points == decode_track(track).points


def test_a_file_with_times_becomes_a_trip_once(reader: Client, settings: Any) -> None:
    """The trip an account's upload makes, and no limit applies to it."""
    settings.ROUTES_MAX_PER_USER = 0
    track = _read(reader, TIMED)["track"]
    first = _post(reader, _file(track, "Sunday")).json()
    assert _post(reader, _file(track)).json() == first
    assert first["trip"] is True
    parsed, trip = decode_track(track), Trip.objects.get()
    assert (trip.started_at, trip.finished_at) == (
        parsed.started_at,
        parsed.finished_at,
    )
    assert trip.created_by == get_user(reader)
    assert trip.duration
    assert not Route.objects.exists()


def test_two_tabs_make_one_trip(reader: Client) -> None:
    """The look before the lock misses; the one under it finds the trip."""
    track = _read(reader, TIMED)["track"]
    first = _post(reader, _file(track)).json()
    real = trip_services.create_tour
    seen: list[Any] = []

    def late(user: Any, parsed: Any, **kwargs: Any) -> Any:
        """Note that the write was tried."""
        seen.append(parsed)
        return real(user, parsed, **kwargs)

    looks = iter([None])
    manager = Trip.objects
    real_filter = manager.filter

    def filtered(*args: Any, **kwargs: Any) -> Any:
        """Miss once, then look."""
        rows = real_filter(*args, **kwargs)
        look = mock.Mock(wraps=rows)
        look.first.side_effect = lambda: next(looks, rows.first())
        return look

    with (
        mock.patch.object(trip_services, "create_tour", late),
        mock.patch.object(manager, "filter", filtered),
    ):
        assert _post(reader, _file(track)).json() == first
    assert seen
    assert Trip.objects.count() == 1


def test_a_file_and_a_full_account(reader: Client, settings: Any) -> None:
    """The usual refusal, but not of a file it already has."""
    settings.ROUTES_MAX_PER_USER = 1
    track = _read(reader, UNTIMED)["track"]
    assert _post(reader, _file(track)).status_code == 200
    assert _post(reader, _file(track)).status_code == 200
    assert _post(reader, LINE).status_code == 409
    Route.objects.all().delete()
    _post(reader, LINE)
    assert _post(reader, _file(track)).status_code == 409


def test_another_readers_file_does_not_count(reader: Client) -> None:
    """Two people may keep one track."""
    for name in (UNTIMED, TIMED):
        _post(reader, _file(_read(reader, name)["track"]))
    reader.force_login(AccountFactory.create().user)
    for name in (UNTIMED, TIMED):
        _post(reader, _file(_read(reader, name)["track"]))
    assert (Route.objects.count(), Trip.objects.count()) == (2, 2)
