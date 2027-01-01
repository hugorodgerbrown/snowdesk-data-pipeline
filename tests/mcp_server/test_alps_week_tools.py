"""
tests/mcp_server/test_alps_week_tools.py — the Alps' week MCP App's tools (SNOW-1795).

* ``show_alps_week``: the same week and summary as ``get_alps_week``;
* ``get_alps_week_dots``: ``map_layers.dots`` unchanged, with ``bounds``,
  ``scale`` and ``key`` from ``map_layers`` (labels as ``BANDS``); a stale
  run, no run and a malformed run refused;
* both follow the weather page over HTTP: with the ``weather_page`` flag
  off a non-staff account is refused, and staff, a user the flag names and
  a flag on for everyone are served.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.core.cache import cache
from django.test import Client
from waffle.models import Flag
from waffle.testutils import override_flag

from apps.mcp_server import alps_week_tools, weather_tools
from apps.mcp_server.alps_week_tools import (
    ALPS_WEEK_TOOLS,
    get_alps_week_dots,
    show_alps_week,
)
from apps.mcp_server.tools import ToolError
from apps.mcp_server.weather_tools import get_alps_week
from apps.weather_site.services import map_layers
from apps.weather_site.services.story import Point, Story, Wind
from tests.factories import AccountFactory, OAuthAccessTokenFactory

RUN = dt.date(2027, 1, 1)
NEXT = RUN + dt.timedelta(days=1)
PAST = RUN - dt.timedelta(days=1)

POINTS = {
    1: Point(46.5, 8.5, 2250.0, "CH"),
    2: Point(46.6, 8.61234, 2250.0, "CH"),
    3: Point(45.9, 7.1, 2250.0, "FR"),
}


def _story() -> Story:
    """Return a run of two days after one past day, with snow, rain and wind."""
    return Story(
        run=RUN,
        runs=[RUN],
        days=[RUN, NEXT],
        points=POINTS,
        snow={RUN: {1: 35.0, 2: 3.0}, NEXT: {2: 12.0}, PAST: {3: 6.0}},
        rain={RUN: {3}},
        bands=[],
        wind={RUN: Wind(direction_deg=270.0, speed_kmh=62.0, over="snow")},
        past=[PAST],
        past_points={PAST: {3: POINTS[3]}},
    )


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Start each test with no cached week."""
    cache.clear()


@pytest.fixture
def served() -> Iterator[None]:
    """Serve ``_story`` as the latest complete run to both modules."""
    story = _story()
    with (
        mock.patch.object(weather_tools, "latest_complete_run", return_value=RUN),
        mock.patch.object(weather_tools, "story_cache_key", return_value="key-1"),
        mock.patch.object(weather_tools, "cached_story", return_value=story),
        mock.patch.object(alps_week_tools, "latest_complete_run", return_value=RUN),
        mock.patch.object(alps_week_tools, "cached_story", return_value=story),
    ):
        yield


# ---------------------------------------------------------------------------
# show_alps_week
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_the_week_matches_get_alps_week() -> None:
    """The view's tool answers the model exactly as get_alps_week does."""
    shown = show_alps_week(today=RUN)
    assert shown == get_alps_week(today=RUN)
    assert shown["run"] == "2027-01-01"
    assert shown["opening_day"] == "2027-01-01"
    assert shown["summary"].startswith("The Alps' week")


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_the_handler_shows_the_week() -> None:
    """The JSON-RPC adapter takes no arguments."""
    handler = ALPS_WEEK_TOOLS["show_alps_week"].handler
    assert handler({})["days"] == get_alps_week()["days"]


# ---------------------------------------------------------------------------
# get_alps_week_dots
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_dots_are_map_layers_dots_with_bounds_scale_and_key() -> None:
    """Points and days unchanged; the camera, thresholds and labels the page's."""
    result = get_alps_week_dots(RUN)
    expected = map_layers.dots(_story())
    assert result["run"] == "2027-01-01"
    assert result["points"] == expected["points"]
    assert result["days"] == expected["days"]
    assert result["bounds"] == map_layers.bounds(_story())
    assert result["scale"] == map_layers.band_scale()
    assert result["key"] == [
        {"key": band.key, "label": band.label} for band in map_layers.BANDS
    ]
    assert [entry["label"] for entry in result["key"]][-1] == "30+ cm"
    # The rain flag and the past day's own points come through as the page has them.
    rows = {row[0]: row for row in result["days"]["2027-01-01"]}
    raining = [row for row in rows.values() if row[3] == 1]
    assert len(raining) == 1
    assert len(result["days"]["2026-12-31"]) == 1
    # The text the model would read is short, not the rows.
    assert result["summary"] == "Map dots for the 2027-01-01 run."


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_a_stale_run_is_refused() -> None:
    """A run that is no longer the latest complete one is not served."""
    with pytest.raises(ToolError, match="no longer the latest"):
        get_alps_week_dots(PAST)


@pytest.mark.django_db
def test_no_run_is_refused() -> None:
    """Before any run lands, every run is refused."""
    with (
        mock.patch.object(alps_week_tools, "latest_complete_run", return_value=None),
        pytest.raises(ToolError),
    ):
        get_alps_week_dots(RUN)


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_the_handler_parses_the_run() -> None:
    """The adapter wants an ISO date, and passes it on."""
    handler = ALPS_WEEK_TOOLS["get_alps_week_dots"].handler
    assert handler({"run": "2027-01-01"})["run"] == "2027-01-01"
    with pytest.raises(ToolError, match="ISO date"):
        handler({"run": "yesterday"})
    with pytest.raises(ToolError):
        handler({})


# ---------------------------------------------------------------------------
# Both tools follow the weather page (over HTTP)
# ---------------------------------------------------------------------------


def _token(**user: Any) -> tuple[Any, str]:
    """Return a verified account's user and a live ``/api/mcp/`` token."""
    account = AccountFactory.create(**{f"user__{k}": v for k, v in user.items()})
    token = OAuthAccessTokenFactory.create(
        user=account.user, resource=["http://testserver/api/mcp/"]
    )
    return account.user, token.raw_token


def _call(client: Client, token: str, name: str, arguments: dict) -> dict:
    """Call one tool over HTTP and return its CallToolResult."""
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    response = client.post(
        "/api/mcp/",
        data=json.dumps(body),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    result: dict = json.loads(response.content)["result"]
    return result


def _answers_both(client: Client, token: str) -> None:
    """Assert both tools answer: the week, then its run's dots."""
    week = _call(client, token, "show_alps_week", {})
    assert week["isError"] is False
    run = week["structuredContent"]["run"]
    dots = _call(client, token, "get_alps_week_dots", {"run": run})
    assert dots["isError"] is False
    assert dots["structuredContent"]["points"]


@pytest.mark.django_db
@override_flag("weather_page", active=False)
def test_both_tools_are_refused_with_the_flag_off(client: Client) -> None:
    """The flag off and not staff: neither tool is available."""
    _user, token = _token()
    for name, arguments in (
        ("show_alps_week", {}),
        ("get_alps_week_dots", {"run": "2027-01-01"}),
    ):
        result = _call(client, token, name, arguments)
        assert result["isError"] is True
        assert result["content"][0]["text"] == (
            f"{name} is not available on this account."
        )


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
@override_flag("weather_page", active=False)
def test_staff_are_served_with_the_flag_off(client: Client) -> None:
    """Staff always see the weather page, so both tools answer them."""
    _user, token = _token(is_staff=True)
    _answers_both(client, token)


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
def test_a_user_the_flag_names_is_served(client: Client) -> None:
    """The flag on for one account: that account is served, another is not."""
    user, token = _token()
    flag, _created = Flag.objects.update_or_create(
        name="weather_page", defaults={"everyone": None}
    )
    flag.users.add(user)
    _answers_both(client, token)
    _other, other_token = _token()
    refused = _call(client, other_token, "show_alps_week", {})
    assert refused["isError"] is True


@pytest.mark.django_db
@pytest.mark.usefixtures("served")
@override_flag("weather_page", active=True)
def test_everyone_is_served_with_the_flag_on_for_everyone(client: Client) -> None:
    """The flag on for everyone: any account is served."""
    _user, token = _token()
    _answers_both(client, token)
