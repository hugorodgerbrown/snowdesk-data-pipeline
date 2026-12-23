"""
tests/ingest/test_tendencies.py — Tests for apps.ingest.tendencies (SNOW-999).

SLF's tendency bulletin, fetched from the single-bulletin endpoint (mocked:
nothing here reaches the network) and stored in ``SourceTendency``:

  - only bulletins ``is_slf_tendency`` accepts are stored;
  - created, updated and unchanged by content hash, with ``updated_at``
    left alone on an unchanged one;
  - ``commit=False`` counts and writes nothing;
  - the target day is the publication day + 2;
  - no ``SourceBulletin`` or ``SourceDayRating`` row is written;
  - the legacy pin makes no request;
  - an unreadable entry fails itself, not the rest, and an HTTP error
    is raised.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.test import override_settings

from apps.ingest.models import SourceBulletin, SourceDayRating, SourceTendency
from apps.ingest.normalise.slf import resolve_issued_at
from apps.ingest.tendencies import ingest_slf_tendencies, store_tendency

pytestmark = pytest.mark.django_db

_SAMPLE = (
    Path(__file__).resolve().parents[1] / "sentinels" / "slf" / "tendency-sample.ndjson"
)
_NOW = dt.datetime(2026, 12, 23, 20, 5, tzinfo=dt.UTC)
_GET = "apps.ingest.sources.slf.requests.get"


def _sample() -> list[dict[str, Any]]:
    """Return the tendency fixture's three bulletins."""
    return [json.loads(line) for line in _SAMPLE.read_text().splitlines() if line]


def _day_bulletin() -> dict[str, Any]:
    """Return a day bulletin: a fixture entry valid from its publication."""
    raw = copy.deepcopy(_sample()[0])
    raw["bulletinID"] = "day-bulletin"
    raw["validTime"]["startTime"] = raw["publicationTime"]
    return raw


def _answer(bulletins: list[dict[str, Any]]) -> MagicMock:
    """Return a mocked ``requests.get`` response carrying ``bulletins``."""
    response = MagicMock()
    response.json.return_value = {"bulletins": bulletins}
    return response


def _ingest(bulletins: list[dict[str, Any]], *, commit: bool = True) -> dict[str, int]:
    """Run ``ingest_slf_tendencies`` against a mocked answer."""
    with patch(_GET, return_value=_answer(bulletins)):
        return ingest_slf_tendencies(_NOW, commit=commit)


def test_asks_for_the_bulletins_in_force_a_day_ahead() -> None:
    """``activeAt`` is now + 24 h, which lands inside the newest tendency."""
    with patch(_GET, return_value=_answer([])) as mock_get:
        ingest_slf_tendencies(_NOW, commit=True)
    assert mock_get.call_args.kwargs["params"] == {"activeAt": "2026-12-24T20:05:00Z"}


def test_only_tendency_bulletins_are_stored() -> None:
    """A day bulletin in the answer is passed over, uncounted."""
    counts = _ingest([*_sample(), _day_bulletin()])
    assert counts == {"created": 3, "updated": 0, "unchanged": 0, "failed": 0}
    assert not SourceTendency.objects.filter(bulletin_id="day-bulletin").exists()
    assert SourceTendency.objects.count() == 3


def test_a_stored_row_carries_the_reading() -> None:
    """Region, day, level, hazard text, timestamps and the CAAML itself."""
    one = _sample()[0]
    _ingest([one])
    row = SourceTendency.objects.get(bulletin_id=one["bulletinID"])
    assert row.region_codes == ["CH-5122"]
    assert row.rating == "considerable"
    assert row.subdivision == "+"
    assert row.hazard_text == one["avalancheProblems"][0]["comment"]
    assert row.issued_at == dt.datetime(2026, 12, 23, 16, 0, tzinfo=dt.UTC)
    assert row.valid_from == dt.datetime(2026, 12, 24, 16, 0, tzinfo=dt.UTC)
    assert row.caaml == one


def test_the_target_day_is_the_publication_day_plus_two() -> None:
    """Published the 23rd, valid from 16:00 the 24th: it forecasts the 25th."""
    _ingest(_sample())
    for row in SourceTendency.objects.all():
        published = resolve_issued_at(row.caaml).date()
        assert row.target_date == published + dt.timedelta(days=2)
        assert row.target_date == dt.date(2026, 12, 25)


def test_an_unrated_tendency_is_stored_as_no_rating() -> None:
    """No dangerRatings: no_rating, no subdivision, no hazard text."""
    unrated = _sample()[2]
    _ingest([unrated])
    row = SourceTendency.objects.get(bulletin_id=unrated["bulletinID"])
    assert (row.rating, row.subdivision, row.hazard_text) == ("no_rating", "", "")


def test_a_refetch_with_no_change_writes_nothing() -> None:
    """Same hash: unchanged, and ``updated_at`` stays put."""
    _ingest(_sample())
    before = dict(SourceTendency.objects.values_list("bulletin_id", "updated_at"))
    counts = _ingest(_sample())
    assert counts == {"created": 0, "updated": 0, "unchanged": 3, "failed": 0}
    after = dict(SourceTendency.objects.values_list("bulletin_id", "updated_at"))
    assert after == before


def test_a_correction_is_updated_in_place() -> None:
    """A changed hash rewrites the same row."""
    one = _sample()[0]
    _ingest([one])
    row = SourceTendency.objects.get(bulletin_id=one["bulletinID"])
    corrected = copy.deepcopy(one)
    corrected["dangerRatings"][0]["mainValue"] = "high"
    counts = _ingest([corrected])
    assert counts["updated"] == 1
    row.refresh_from_db()
    assert row.rating == "high"
    assert SourceTendency.objects.count() == 1


def test_a_dry_run_counts_and_writes_nothing() -> None:
    """``commit=False``: what would be created, nothing written."""
    counts = _ingest(_sample(), commit=False)
    assert counts == {"created": 3, "updated": 0, "unchanged": 0, "failed": 0}
    assert not SourceTendency.objects.exists()


def test_a_dry_run_counts_a_correction_as_updated() -> None:
    """A known id with a new hash would be updated; the row stays as it was."""
    one = _sample()[0]
    _ingest([one])
    corrected = copy.deepcopy(one)
    corrected["avalancheProblems"] = []
    assert store_tendency(corrected, commit=False) == "updated"
    row = SourceTendency.objects.get(bulletin_id=one["bulletinID"])
    assert row.hazard_text != ""


def test_storing_writes_no_bulletin_or_day_rating() -> None:
    """A tendency is never a SourceBulletin, so it never rates a day."""
    _ingest(_sample())
    assert not SourceBulletin.objects.exists()
    assert not SourceDayRating.objects.exists()


@override_settings(SLF_API_LEGACY_URL="https://legacy.example/caaml")
def test_the_legacy_pin_makes_no_request() -> None:
    """That export has no tendencies: nothing is asked, zeros are returned."""
    with patch(_GET) as mock_get:
        counts = ingest_slf_tendencies(_NOW, commit=True)
    mock_get.assert_not_called()
    assert counts == {"created": 0, "updated": 0, "unchanged": 0, "failed": 0}


def test_an_unreadable_entry_fails_itself_not_the_rest() -> None:
    """An entry with no validTime is counted failed; the others are stored."""
    broken = copy.deepcopy(_sample()[0])
    broken["bulletinID"] = "broken"
    del broken["validTime"]
    counts = _ingest([broken, *_sample()[1:]])
    assert counts == {"created": 2, "updated": 0, "unchanged": 0, "failed": 1}


def test_an_http_error_is_raised() -> None:
    """A non-2xx answer reaches the caller, which fails the run."""
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("503")
    with patch(_GET, return_value=response), pytest.raises(requests.HTTPError):
        ingest_slf_tendencies(_NOW, commit=True)
    assert not SourceTendency.objects.exists()
