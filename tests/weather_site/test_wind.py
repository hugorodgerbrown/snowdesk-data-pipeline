"""
tests/weather_site/test_wind.py — the Wind switch's 700 hPa wind (SNOW-1695).

``services/wind.py``: u/v from a meteorological "from" direction at the
four compass points, a missing hour kept null and in its place, a payload
with no wind at all, a point of another run left out, the points in
``hours.json``'s order and rounding, nothing under the coverage bar, and the
cache. The ``wind.json`` view: not-found for anyone but staff while the
``weather_page`` flag is off (SNOW-1707), for a
missing, malformed or older ``?run=`` and under coverage; 200 and its
shape, gzipped, for staff. The page: ``data-wind-url`` and the Wind switch
only where the timeline is offered. SNOW-1702: the same u/v after the rows
are copied through the ``grid-hourly`` data feed, as staging's are.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
from collections.abc import Iterator, Sequence

import pytest
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from waffle.testutils import override_flag

from apps.weather.models import GridHourly, GridPoint
from apps.weather_site.services import hours, wind
from tests.factories import (
    AccountFactory,
    GridHourlyFactory,
    GridPointFactory,
    UserFactory,
)
from tests.weather_site.conftest import (
    RUN,
    BuildRun,
    copy_hours_through_feed,
    storm,
)

START = dt.datetime(2026, 12, 10, tzinfo=dt.UTC)
WEEK = 7 * 24
HOST = "weather.example.test"


def _times(count: int = WEEK, start: dt.datetime = START) -> list[str]:
    """Return ``count`` hourly ISO times from ``start``, as rows store them."""
    return [(start + dt.timedelta(hours=n)).isoformat() for n in range(count)]


def _row(
    speed: Sequence[float | None],
    direction: Sequence[float | None],
    *,
    run: dt.date = RUN,
    times: list[str] | None = None,
    point: GridPoint | None = None,
) -> GridHourly:
    """Write one point's hours: its 700 hPa wind from the run's 00:00 UTC."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    return GridHourlyFactory.create(
        grid_point=point or GridPointFactory.create(),
        forecast_on=run,
        hours={
            "time": times if times is not None else _times(len(speed), start),
            "snowfall": [0.0] * len(speed),
            "wind_speed_700hpa": list(speed),
            "wind_direction_700hpa": list(direction),
        },
    )


@pytest.mark.django_db
class TestComponents:
    """``components``: the way the air moves, from where it blows from."""

    @pytest.mark.parametrize(
        ("direction", "expected"),
        [
            (0.0, (0, -40)),  # a north wind blows south
            (90.0, (-40, 0)),  # an east wind blows west
            (180.0, (0, 40)),  # a south wind blows north
            (270.0, (40, 0)),  # a west wind blows east
            (225.0, (28, 28)),  # a south-west wind blows north-east
        ],
    )
    def test_the_compass_points(
        self, direction: float, expected: tuple[int, int]
    ) -> None:
        """40 km/h from each compass point."""
        assert wind.components(40.0, direction) == expected

    def test_no_negative_zero(self) -> None:
        """A rounded -0 is written 0, so the JSON never says "-0"."""
        u, v = wind.components(40.0, 0.0)
        assert json.dumps([u, v]) == "[0, -40]"

    @pytest.mark.parametrize(("speed", "direction"), [(None, 90.0), (30.0, None)])
    def test_missing_is_none(
        self, speed: float | None, direction: float | None
    ) -> None:
        """No speed or no direction: no wind, not calm."""
        assert wind.components(speed, direction) == (None, None)

    def test_calm_is_zero(self) -> None:
        """A real calm stays 0."""
        assert wind.components(0.0, 120.0) == (0, 0)


@pytest.mark.django_db
class TestPayload:
    """What ``wind_payload`` serves."""

    def test_the_payloads_shape_and_order(self) -> None:
        """One axis, every point's coordinates and u/v, in grid-point order."""
        first = GridPointFactory.create(latitude=46.123456, longitude=8.765432)
        second = GridPointFactory.create(latitude=47.0, longitude=9.0)
        _row([20.0] * WEEK, [270.0] * WEEK, point=second)
        _row([10.0] * WEEK, [0.0] * WEEK, point=first)
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert set(payload) == {"run", "times", "points", "u", "v"}
        assert payload["run"] == "2026-12-10"
        assert payload["times"] == [t.isoformat() for t in hours.time_axis(RUN)]
        assert payload["points"] == [[8.7654, 46.1235], [9.0, 47.0]]
        assert payload["points"] == hours.hours_payload(RUN)["points"]  # type: ignore[index]
        assert payload["u"][0] == [0] * WEEK
        assert payload["v"][0] == [-10] * WEEK
        assert payload["u"][1] == [20] * WEEK
        assert payload["v"][1] == [0] * WEEK

    def test_a_null_hour_stays_null_and_in_place(self) -> None:
        """A missing middle hour is null; the valid hour after it keeps its index."""
        times = _times()
        del times[2]  # the row lacks 02:00 altogether
        speed: list[float | None] = [30.0] * (WEEK - 1)
        speed[0] = None  # and holds a null speed at 00:00
        _row(speed, [90.0] * (WEEK - 1), times=times)
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert payload["u"][0][:4] == [None, -30, None, -30]
        assert payload["v"][0][:4] == [None, 0, None, 0]

    def test_an_hour_off_the_axis_is_ignored(self) -> None:
        """An hour before the run's 00:00 is not placed on the axis."""
        times = _times(WEEK + 1, START - dt.timedelta(hours=1))
        speed = [50.0] + [10.0] * WEEK
        _row(speed, [180.0] * (WEEK + 1), times=times)
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert payload["v"][0][0] == 10
        assert payload["v"][0][-1] == 10

    def test_a_windless_payload(self) -> None:
        """Rows with no wind columns: every point there, every hour null."""
        GridHourlyFactory.create(
            grid_point=GridPointFactory.create(),
            forecast_on=RUN,
            hours={"time": _times(), "snowfall": [0.0] * WEEK},
        )
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 1
        assert payload["u"] == [[None] * WEEK]
        assert payload["v"] == [[None] * WEEK]

    def test_a_point_of_another_run_is_left_out(self) -> None:
        """Only the run's rows are read; an older run's point is not drawn calm."""
        for _ in range(19):
            _row([10.0] * WEEK, [0.0] * WEEK)
        _row([10.0] * WEEK, [0.0] * WEEK, run=RUN - dt.timedelta(days=1))
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 19

    def test_a_row_without_times_is_left_out(self) -> None:
        """As in hours.json, a row with no time list has no point."""
        _row([10.0] * WEEK, [0.0] * WEEK)
        GridHourlyFactory.create(
            grid_point=GridPointFactory.create(), forecast_on=RUN, hours={}
        )
        payload = wind.wind_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 1

    def test_none_under_the_coverage_bar(self) -> None:
        """Fewer than COMPLETE_SHARE of the points hold the run: None."""
        _row([10.0] * WEEK, [0.0] * WEEK)
        GridPointFactory.create()
        assert wind.wind_payload(RUN) is None

    def test_none_without_a_grid(self) -> None:
        """No grid points at all: None."""
        assert wind.wind_payload(RUN) is None

    def test_cached_until_the_hours_change(self) -> None:
        """A second read is one query; a rewritten row builds afresh."""
        row = _row([10.0] * WEEK, [0.0] * WEEK)
        assert wind.wind_payload(RUN)["v"][0][0] == -10  # type: ignore[index]
        with CaptureQueriesContext(connection) as queries:
            wind.wind_payload(RUN)
        # The grid count and the run's row aggregate; nothing rebuilt.
        assert len(queries) == 2
        row.hours = {**row.hours, "wind_speed_700hpa": [20.0] * WEEK}
        row.save()
        assert wind.wind_payload(RUN)["v"][0][0] == -20  # type: ignore[index]


@pytest.mark.django_db
def test_the_wind_survives_the_feed(build_run: BuildRun) -> None:
    """SNOW-1702: every point's u and v, built from the copy, equal production's."""
    grid = build_run({1: [5.0] * 6})
    for n, point in enumerate(grid):
        speed: list[float | None] = [10.0 + n + (h % 13) for h in range(WEEK)]
        direction: list[float | None] = [(n * 40.0 + h * 7) % 360 for h in range(WEEK)]
        speed[50 + n] = None
        _row(speed, direction, point=point)
    before = wind.wind_payload(RUN)
    assert before is not None
    assert any(any(series) for series in before["u"])

    copy_hours_through_feed()

    after = wind.wind_payload(RUN)
    assert after is not None
    assert after["times"] == before["times"]

    def by_point(payload: dict) -> dict[tuple, tuple]:
        """Each point's u and v, keyed by its coordinates."""
        return {
            tuple(coords): (payload["u"][n], payload["v"][n])
            for n, coords in enumerate(payload["points"])
        }

    assert by_point(after) == by_point(before)


_ON_HOST = override_settings(
    WEATHER_HOST=HOST, ALLOWED_HOSTS=[HOST, "testserver", "snowdesk.example.test"]
)


@pytest.fixture(autouse=True)
def _weather_host() -> Iterator[None]:
    """Serve the weather page on a test host."""
    with _ON_HOST:
        yield


@pytest.fixture
def staff() -> Client:
    """Return a client on the weather host, signed in as staff."""
    client = Client(HTTP_HOST=HOST)
    client.force_login(UserFactory.create())
    return client


@pytest.fixture
def stormy_run(build_run: BuildRun) -> None:
    """Write a run with snow on Friday and one storm."""
    build_run({0: [2.0] * 4, 1: [10.0, 20.0, 30.0, 40.0], 2: [5.0] * 4})
    storm(runs_seen=2, countries=["CH"])


def _wind_for_every_point(run: dt.date = RUN) -> None:
    """Give every grid point a week of the run's hours, a 30 km/h west wind."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    times = _times(WEEK, start)
    for point in GridPoint.objects.all():
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=run,
            hours={
                "time": times,
                "snowfall": [0.0] * WEEK,
                "wind_speed_700hpa": [30.0] * WEEK,
                "wind_direction_700hpa": [270.0] * WEEK,
            },
        )


def _wind_switch(html: str) -> str | None:
    """Return the Wind switch's root tag, or None when the page has none."""
    found = re.search(r"<div[^>]*data-storm-wind[^>]*>", html, re.DOTALL)
    return found.group(0) if found else None


@pytest.mark.django_db
class TestView:
    """``wind.json``: staff, or the flag (SNOW-1707); the latest covered run only."""

    URL = "/wind.json?run=2026-12-10"

    @override_flag("weather_page", active=False)
    def test_not_found_for_anyone_but_staff(self, stormy_run: None) -> None:
        """A signed-out or non-staff reader gets not-found while the flag is off."""
        _wind_for_every_point()
        assert Client(HTTP_HOST=HOST).get(self.URL).status_code == 404
        client = Client(HTTP_HOST=HOST)
        client.force_login(AccountFactory.create().user)
        assert client.get(self.URL).status_code == 404

    def test_staff_get_the_wind_gzipped(self, staff: Client, stormy_run: None) -> None:
        """200, JSON, gzipped, in the payload's shape."""
        _wind_for_every_point()
        response = staff.get(self.URL, HTTP_ACCEPT_ENCODING="gzip")
        assert response.status_code == 200
        assert response["Content-Type"] == "application/json"
        assert response["Content-Encoding"] == "gzip"
        payload = json.loads(gzip.decompress(response.content))
        assert set(payload) == {"run", "times", "points", "u", "v"}
        assert payload["run"] == "2026-12-10"
        assert len(payload["times"]) == WEEK
        assert len(payload["points"]) == 4
        assert payload["u"][0] == [30] * WEEK
        assert payload["v"][0] == [0] * WEEK

    def test_only_a_get(self, staff: Client, stormy_run: None) -> None:
        """A POST is refused."""
        _wind_for_every_point()
        assert staff.post(self.URL).status_code == 405

    @pytest.mark.parametrize("query", ["", "?run=", "?run=soon"])
    def test_a_run_is_required(
        self, staff: Client, stormy_run: None, query: str
    ) -> None:
        """No run, or not a date: not-found."""
        _wind_for_every_point()
        assert staff.get(f"/wind.json{query}").status_code == 404

    def test_an_older_run_is_not_found(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """An earlier forecast has no wind: not-found."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        _wind_for_every_point()
        assert staff.get("/wind.json?run=2026-12-09").status_code == 404
        assert staff.get(self.URL).status_code == 200

    def test_too_few_points_hold_the_hours(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Staging holds no hours: not-found."""
        assert staff.get(self.URL).status_code == 404

    def test_wind_url_on_the_host(self) -> None:
        """wind.json is at the weather host's root, beside hours.json."""
        assert reverse("weather_wind", urlconf="apps.weather_site.urls") == "/wind.json"


@pytest.mark.django_db
class TestSwitch:
    """The Wind switch under the map, only where the timeline is offered."""

    def test_the_switch_and_its_url_with_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Off by default, its URL, strings, canvas and script."""
        _wind_for_every_point()
        html = staff.get("/").content.decode()
        tag = _wind_switch(html)
        assert tag is not None
        assert 'data-wind-url="/wind.json?run=2026-12-10"' in tag
        assert 'data-string-unavailable="Wind not available"' in tag
        switch = re.search(r'<input[^>]*id="storm-wind-switch"[^>]*>', html, re.DOTALL)
        assert switch is not None
        assert 'role="switch"' in switch.group(0)
        assert "checked" not in switch.group(0)
        assert re.search(r'<label[^>]*for="storm-wind-switch"[^>]*>\s*Wind', html)
        canvas = re.search(r"<canvas[^>]*data-storm-wind-canvas[^>]*>", html)
        assert canvas is not None
        assert "pointer-events-none" in canvas.group(0)
        assert 'aria-hidden="true"' in canvas.group(0)
        # Over the MapLibre canvas, under the wind-arrow SVG.
        assert (
            html.index("data-storm-map-canvas")
            < canvas.start()
            < html.index('data-testid="wind-overlay"')
        )
        assert "js/storm_wind.js" in html

    def test_no_switch_without_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Too few points hold the hours: no switch, URL, canvas or script."""
        html = staff.get("/").content.decode()
        assert _wind_switch(html) is None
        assert "data-wind-url" not in html
        assert "storm-wind-switch" not in html
        assert "data-storm-wind-canvas" not in html
        assert "js/storm_wind.js" not in html

    def test_no_switch_on_an_earlier_forecast(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """An earlier run's page has no switch; the latest's has."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        _wind_for_every_point()
        assert _wind_switch(staff.get("/?run=2026-12-10").content.decode())
        older = staff.get("/?run=2026-12-09").content.decode()
        assert _wind_switch(older) is None
        assert "js/storm_wind.js" not in older
