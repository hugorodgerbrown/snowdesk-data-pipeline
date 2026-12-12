"""tests/e2e/test_storm_map.py — A staff reader zooms the storm map and resets it (SNOW-1665).

The storm page draws its grid run with MapLibre on the winter basemap.
Everything a script does to the page is in tests/js/test_storm_map.js and
tests/js/test_storm_days.js against a stub; what needs a real browser is
the WebGL map itself: that the style loads with the dots layer on it, and
that a wheel really zooms it and the reset button really frames it again.

The winter style is answered with the one-layer e2e basemap, as every
other journey here does (``_offline_basemap``); the dots come from the
live server.

Scenario: W1
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from playwright.sync_api import Page
from pytest_django.live_server_helper import LiveServer

from tests.e2e.conftest import _session_login
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    StormCandidateFactory,
    UserFactory,
)

_STYLE = Path(__file__).resolve().parent / "fixtures" / "basemap" / "style.json"
_LOADED = (
    "() => { const m = self.pwaStormMap;"
    " return !!(m && m.isStyleLoaded() && m.getLayer('storm-dots')); }"
)


def _seed_run() -> None:
    """Write a small complete run: four grid points, three days of snow."""
    run = dt.date(2026, 12, 10)
    for n in range(4):
        point = GridPointFactory.create(
            latitude=46.2 + n * 0.2, longitude=7.2 + n * 0.6
        )
        for day in range(3):
            ForecastRecordFactory.create(
                location=None,
                grid_point=point,
                forecast_on=run,
                observed_on=run + dt.timedelta(days=day),
                snowfall_cm=10.0 * day,
            )
    StormCandidateFactory.create(forecast_on=run)


def test_storm_map_zooms_and_resets(
    live_server: LiveServer, page: Page, settings: Any, django_db_blocker: Any
) -> None:
    """The winter map draws the dots; a wheel zooms in; reset frames the grid again."""
    settings.WEATHER_SITE_AT_PATH = True
    with django_db_blocker.unblock():
        _seed_run()
        staff = UserFactory.create()
    page.context.route(
        settings.BASEMAP_STYLES["swisstopo_winter"],
        lambda route: route.fulfill(
            body=_STYLE.read_text(encoding="utf-8"), content_type="application/json"
        ),
    )
    _session_login(page.context, live_server.url, staff)
    page.goto(f"{live_server.url}/storms/")
    page.wait_for_function(_LOADED, timeout=30_000)
    assert page.evaluate("self.pwaStormMap.getStyle().name") == "e2e-basemap"
    # The canvas fills the frame (MapLibre's position: relative once cancelled inset-0).
    frame = page.get_by_test_id("storm-map").bounding_box()
    assert frame is not None
    canvas = page.evaluate("self.pwaStormMap.getCanvas().clientHeight")
    assert abs(canvas - frame["height"]) <= 3
    opening = page.evaluate("self.pwaStormMap.getZoom()")

    page.get_by_test_id("storm-map").hover()
    page.mouse.wheel(0, -800)
    page.wait_for_function(f"() => self.pwaStormMap.getZoom() > {opening} + 0.5")

    page.get_by_test_id("storm-map-reset").click()
    page.wait_for_function(
        f"() => Math.abs(self.pwaStormMap.getZoom() - {opening}) < 0.05"
    )
