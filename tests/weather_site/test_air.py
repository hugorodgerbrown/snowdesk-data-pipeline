"""
tests/weather_site/test_air.py — the air-change wash's 850 hPa change (SNOW-1708).

``services/air.py``: each hour against the same hour the day before, the
first day from the day before the run, a missing hour kept null and in its
place, one pass of neighbour smoothing, the points in ``hours.json``'s order
and rounding, nothing under the coverage bar, and the cache. The
``air.json`` view: not-found for anyone but staff while the
``weather_page`` flag is off (SNOW-1707), for a missing, malformed
or older ``?run=`` and under coverage; 200 and its shape, gzipped, for
staff. The page: the "Warmer or colder air" switch, on by default,
``data-air-url``, its key and its script, only where the timeline is offered.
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
from apps.weather_site.services import air, hours
from tests.factories import (
    AccountFactory,
    GridHourlyFactory,
    GridPointFactory,
    UserFactory,
)
from tests.weather_site.conftest import RUN, BuildRun, storm

START = dt.datetime(2026, 12, 10, tzinfo=dt.UTC)
YESTERDAY = START - dt.timedelta(days=1)
WEEK = 7 * 24
HOST = "weather.example.test"

# Far enough apart (about 110 km) that no two are neighbours.
APART = 1.0


def _times(count: int, start: dt.datetime = YESTERDAY) -> list[str]:
    """Return ``count`` hourly ISO times from ``start``, as rows store them."""
    return [(start + dt.timedelta(hours=n)).isoformat() for n in range(count)]


def _row(
    temperature: Sequence[float | None],
    *,
    run: dt.date = RUN,
    start: dt.datetime = YESTERDAY,
    times: list[str] | None = None,
    point: GridPoint | None = None,
) -> GridHourly:
    """Write one point's hours: its 850 hPa temperature from ``start``."""
    return GridHourlyFactory.create(
        grid_point=point or GridPointFactory.create(),
        forecast_on=run,
        hours={
            "time": times if times is not None else _times(len(temperature), start),
            "snowfall": [0.0] * len(temperature),
            "temperature_850hpa": list(temperature),
        },
    )


def _apart(n: int) -> GridPoint:
    """Return a grid point with no neighbour among the others made so."""
    return GridPointFactory.create(latitude=45.0 + n * APART, longitude=7.0)


class TestPure:
    """``tenths`` and ``changes``."""

    def test_tenths_rounds_and_keeps_none(self) -> None:
        """Tenths of a degree, no "-0", None kept."""
        assert air.tenths(3.26) == 33
        assert air.tenths(-0.04) == 0
        assert json.dumps(air.tenths(-0.04)) == "0"
        assert air.tenths(None) is None

    def test_changes_from_step_hours_before(self) -> None:
        """Each hour less the one ``step`` before; None where either is missing."""
        temps: list[float | None] = [0.0, 1.0, None, 5.0, 7.0, 2.0]
        assert air.changes(temps, 2) == [None, 4.0, None, -3.0]

    def test_the_rule_is_three_to_six_degrees(self) -> None:
        """Hugo, 20 Dec 2026 (mockup): starts at 3 °C, full at 6 °C."""
        assert (air.AIR_START_C, air.AIR_FULL_C, air.AIR_STEP_HOURS) == (3.0, 6.0, 24)


@pytest.mark.django_db
class TestPayload:
    """What ``air_payload`` serves."""

    def test_the_payloads_shape_and_order(self) -> None:
        """One axis, every point's coordinates and change, in grid-point order."""
        first = GridPointFactory.create(latitude=46.123456, longitude=8.765432)
        second = GridPointFactory.create(latitude=47.0, longitude=9.0)
        # Warms by 0.25 °C an hour: every hour is 6 °C up on the day before.
        _row([h * 0.25 for h in range(WEEK + 24)], point=second)
        _row([0.0] * (WEEK + 24), point=first)
        payload = air.air_payload(RUN)
        assert payload is not None
        assert set(payload) == {"run", "times", "points", "change", "start_c", "full_c"}
        assert payload["run"] == "2026-12-10"
        assert payload["times"] == [t.isoformat() for t in hours.time_axis(RUN)]
        assert payload["points"] == [[8.7654, 46.1235], [9.0, 47.0]]
        assert payload["points"] == hours.hours_payload(RUN)["points"]  # type: ignore[index]
        assert payload["change"][0] == [0] * WEEK
        assert payload["change"][1] == [60] * WEEK
        assert (payload["start_c"], payload["full_c"]) == (3.0, 6.0)

    def test_the_first_day_reads_the_day_before_the_run(self) -> None:
        """00:00 on the run's day is compared with 00:00 the day before."""
        temps = [-10.0] * 24 + [-6.0] * WEEK
        _row(temps, point=_apart(0))
        payload = air.air_payload(RUN)
        assert payload is not None
        assert payload["change"][0][:24] == [40] * 24
        assert payload["change"][0][24:] == [0] * (WEEK - 24)

    def test_a_row_without_the_past_day_has_no_first_day(self) -> None:
        """A row stored before SNOW-1708 starts at the run: day one is null."""
        _row([1.0] * WEEK, start=START, point=_apart(0))
        payload = air.air_payload(RUN)
        assert payload is not None
        assert payload["change"][0][:24] == [None] * 24
        assert payload["change"][0][24:] == [0] * (WEEK - 24)

    def test_a_missing_hour_stays_null_and_in_place(self) -> None:
        """A missing hour nulls its own change and the one a day after it."""
        times = _times(WEEK + 24)
        del times[24 + 2]  # the row lacks 02:00 on the run's day
        temps: list[float | None] = [0.0] * (WEEK + 23)
        temps[0] = None  # and holds no temperature at 00:00 the day before
        _row(temps, times=times, point=_apart(0))
        change = air.air_payload(RUN)["change"][0]  # type: ignore[index]
        assert change[:4] == [None, 0, None, 0]
        assert change[26] is None
        assert change[27] == 0

    def test_one_pass_of_smoothing_over_neighbours(self) -> None:
        """A point's change is averaged with its neighbours'; a far one is not."""
        near = GridPointFactory.create(latitude=46.0, longitude=8.0)
        beside = GridPointFactory.create(latitude=46.1, longitude=8.0)
        far = GridPointFactory.create(latitude=48.0, longitude=8.0)
        _row([0.0] * 24 + [6.0] * WEEK, point=near)
        _row([0.0] * (WEEK + 24), point=beside)
        _row([0.0] * 24 + [4.0] * WEEK, point=far)
        change = air.air_payload(RUN)["change"]  # type: ignore[index]
        assert change[0][0] == 30
        assert change[1][0] == 30
        assert change[2][0] == 40

    def test_a_row_without_times_is_left_out(self) -> None:
        """As in hours.json, a row with no time list has no point."""
        _row([0.0] * (WEEK + 24), point=_apart(0))
        GridHourlyFactory.create(grid_point=_apart(1), forecast_on=RUN, hours={})
        payload = air.air_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 1

    def test_none_under_the_coverage_bar(self) -> None:
        """Fewer than COMPLETE_SHARE of the points hold the run: None."""
        _row([0.0] * (WEEK + 24))
        GridPointFactory.create()
        assert air.air_payload(RUN) is None

    def test_cached_until_the_hours_change(self) -> None:
        """A second read is two queries; a rewritten row builds afresh."""
        row = _row([0.0] * 24 + [4.0] * WEEK, point=_apart(0))
        assert air.air_payload(RUN)["change"][0][0] == 40  # type: ignore[index]
        with CaptureQueriesContext(connection) as queries:
            air.air_payload(RUN)
        assert len(queries) == 2
        row.hours = {**row.hours, "temperature_850hpa": [0.0] * 24 + [5.0] * WEEK}
        row.save()
        assert air.air_payload(RUN)["change"][0][0] == 50  # type: ignore[index]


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


def _hours_for_every_point(run: dt.date = RUN) -> None:
    """Give every grid point the run's hours and the day before, 4 °C warmer."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC) - dt.timedelta(days=1)
    for point in GridPoint.objects.all():
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=run,
            hours={
                "time": _times(WEEK + 24, start),
                "snowfall": [0.0] * (WEEK + 24),
                "temperature_850hpa": [-8.0] * 24 + [-4.0] * WEEK,
            },
        )


@pytest.mark.django_db
class TestView:
    """``air.json``: staff, or the flag (SNOW-1707); the latest covered run only."""

    URL = "/air.json?run=2026-12-10"

    @override_flag("weather_page", active=False)
    def test_not_found_for_anyone_but_staff(self, stormy_run: None) -> None:
        """A signed-out or non-staff reader gets not-found while the flag is off."""
        _hours_for_every_point()
        assert Client(HTTP_HOST=HOST).get(self.URL).status_code == 404
        client = Client(HTTP_HOST=HOST)
        client.force_login(AccountFactory.create().user)
        assert client.get(self.URL).status_code == 404

    def test_staff_get_the_change_gzipped(
        self, staff: Client, stormy_run: None
    ) -> None:
        """200, JSON, gzipped, in the payload's shape."""
        _hours_for_every_point()
        response = staff.get(self.URL, HTTP_ACCEPT_ENCODING="gzip")
        assert response.status_code == 200
        assert response["Content-Type"] == "application/json"
        assert response["Content-Encoding"] == "gzip"
        payload = json.loads(gzip.decompress(response.content))
        assert set(payload) == {"run", "times", "points", "change", "start_c", "full_c"}
        assert len(payload["times"]) == WEEK
        assert len(payload["points"]) == 4
        assert payload["change"][0][0] == 40
        assert payload["change"][0][-1] == 0

    def test_only_a_get(self, staff: Client, stormy_run: None) -> None:
        """A POST is refused."""
        _hours_for_every_point()
        assert staff.post(self.URL).status_code == 405

    @pytest.mark.parametrize("query", ["", "?run=", "?run=soon"])
    def test_a_run_is_required(
        self, staff: Client, stormy_run: None, query: str
    ) -> None:
        """No run, or not a date: not-found."""
        _hours_for_every_point()
        assert staff.get(f"/air.json{query}").status_code == 404

    def test_an_older_run_is_not_found(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """An earlier forecast has no wash: not-found."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        _hours_for_every_point()
        assert staff.get("/air.json?run=2026-12-09").status_code == 404
        assert staff.get(self.URL).status_code == 200

    def test_too_few_points_hold_the_hours(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Staging holds no hours: not-found."""
        assert staff.get(self.URL).status_code == 404

    def test_air_url_on_the_host(self) -> None:
        """air.json is at the weather host's root, beside wind.json."""
        assert reverse("weather_air", urlconf="apps.weather_site.urls") == "/air.json"


def _air_row(html: str) -> str | None:
    """Return the air switch's root tag, or None when the page has none."""
    found = re.search(r"<div[^>]*data-storm-air[^>]*>", html, re.DOTALL)
    return found.group(0) if found else None


@pytest.mark.django_db
class TestSwitch:
    """The switch, its key and its script, only where the timeline is offered."""

    def test_the_switch_key_and_url_with_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """On by default, its label and note, URL, strings, key and script."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        tag = _air_row(html)
        assert tag is not None
        assert 'data-air-url="/air.json?run=2026-12-10"' in tag
        assert 'data-string-unavailable="Warmer or colder air not available"' in tag
        switch = re.search(r'<input[^>]*id="storm-layer-air"[^>]*>', html, re.DOTALL)
        assert switch is not None
        assert 'role="switch"' in switch.group(0)
        assert "checked" in switch.group(0)
        assert re.search(
            r'<label[^>]*for="storm-layer-air"[^>]*>\s*Warmer or colder air', html
        )
        assert "Air at 1,500 m, against the same hour yesterday" in html
        assert 'data-testid="air-key"' in html
        assert "Air at 1,500 m vs this time yesterday" in html
        assert "js/storm_air.js" in html
        assert html.index("js/storm_map.js") < html.index("js/storm_air.js")

    def test_no_switch_without_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Too few points hold the hours: no switch, URL, key or script."""
        html = staff.get("/").content.decode()
        assert _air_row(html) is None
        assert "data-air-url" not in html
        assert "storm-layer-air" not in html
        assert 'data-testid="air-key"' not in html
        assert "js/storm_air.js" not in html
