"""
tests/weather/services/test_station_tasks.py — the fetch task's outlook (SNOW-1575).

A live fetch writes one ``SnowOutlook`` for the station's location, in the
same transaction as the rows it applies. The command, the breaker and the
row writes are covered in ``tests/weather/management/test_fetch_weather.py``.
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any
from unittest import mock

import pytest
from django.core.management import call_command
from freezegun import freeze_time

from apps.weather.models import SnowOutlook
from apps.weather.services.snow_outlook import LOCAL_TZ
from tests.factories import ResortLocationFactory

DAY = datetime.date(2026, 1, 16)
# 10:00 in the Alps.
NOW = datetime.datetime(2026, 1, 16, 10, 0, tzinfo=LOCAL_TZ)


def _payload() -> dict[str, Any]:
    """Return a two-day forecast with 1 cm of snow every hour."""
    days = [DAY, DAY + datetime.timedelta(days=1)]
    times = [f"{d.isoformat()}T{h:02d}:00+01:00" for d in days for h in range(24)]
    return {
        "daily": {
            "time": [d.isoformat() for d in days],
            "weather_code": [71, 71],
            "sunrise": [f"{d.isoformat()}T07:30+01:00" for d in days],
            "sunset": [f"{d.isoformat()}T17:15+01:00" for d in days],
            "snowfall_sum": [24.0, 24.0],
        },
        "hourly": {"time": times, "snowfall": [1.0] * len(times)},
    }


@pytest.mark.django_db
def test_a_live_fetch_writes_an_outlook() -> None:
    """One outlook for the location, from the hours after the fetch."""
    link = ResortLocationFactory.create()
    response = mock.Mock()
    response.json.return_value = _payload()
    response.raise_for_status.return_value = None
    with (
        freeze_time(NOW),
        mock.patch("requests.get", return_value=response),
    ):
        call_command("fetch_weather", "--commit", stdout=StringIO())
    outlook = SnowOutlook.objects.get()
    assert outlook.location == link.location
    assert outlook.fetched_at == NOW
    # 10:00–23:00 today and all of tomorrow: 38 hours of 1 cm.
    assert outlook.total_48h_cm == 38.0
    assert outlook.onset_at == NOW
