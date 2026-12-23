"""
tests/ingest/test_admin.py — Tests for ingest's read-only admins.

SourceBulletinAdmin (SNOW-1250); SourceLocationAdmin and SourceWeatherAdmin
(SNOW-1253); SourcePassAdmin and SourceResortAdmin (SNOW-1271);
SourceDayRatingAdmin (SNOW-1270); SourceSkiSegmentAdmin and
SourceSkiTourAdmin (SNOW-1276); SourceTendencyAdmin (SNOW-999).

The admin is a read-only window: the list and a row render, and nothing can
be added, changed or deleted.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils.formats import date_format

from apps.ingest.models import (
    SourceBulletin,
    SourceDayRating,
    SourceLocation,
    SourcePass,
    SourceResort,
    SourceRestZone,
    SourceSkiSegment,
    SourceSkiTour,
    SourceTendency,
    SourceWeather,
)
from tests.factories import (
    SourceBulletinFactory,
    SourceDayRatingFactory,
    SourceLocationFactory,
    SourcePassFactory,
    SourceResortFactory,
    SourceRestZoneFactory,
    SourceSkiSegmentFactory,
    SourceSkiTourFactory,
    SourceTendencyFactory,
    SourceWeatherFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client: Client) -> Client:
    """A client signed in as a superuser."""
    client.force_login(User.objects.create_superuser("root", "root@example.org", "x"))
    return client


def test_the_list_and_a_row_render(admin_client: Client) -> None:
    """Both pages answer, and the row shows its CAAML pretty-printed."""
    row = SourceBulletinFactory.create(caaml={"bulletinID": "<b>"})
    listing = admin_client.get(reverse("admin:ingest_sourcebulletin_changelist"))
    assert listing.status_code == 200
    detail = admin_client.get(
        reverse("admin:ingest_sourcebulletin_change", args=[row.pk])
    )
    assert detail.status_code == 200
    assert "&lt;b&gt;" in detail.content.decode()


def test_nothing_can_be_added_changed_or_deleted(rf: RequestFactory) -> None:
    """A row is the record of what a provider said."""
    model_admin = site._registry[SourceBulletin]
    request = rf.get("/")
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)


def test_the_weather_service_pages_render(admin_client: Client) -> None:
    """The place and place-day lists and rows answer."""
    row = SourceWeatherFactory.create(location=SourceLocationFactory.create())
    for name, pk in (
        ("sourcelocation", row.location.pk),
        ("sourceweather", row.pk),
    ):
        assert (
            admin_client.get(reverse(f"admin:ingest_{name}_changelist")).status_code
            == 200
        )
        assert (
            admin_client.get(
                reverse(f"admin:ingest_{name}_change", args=[pk])
            ).status_code
            == 200
        )


@pytest.mark.parametrize(
    "model",
    [
        SourceLocation,
        SourceWeather,
        SourcePass,
        SourceResort,
        SourceDayRating,
        SourceSkiSegment,
        SourceSkiTour,
        SourceRestZone,
        SourceTendency,
    ],
)
def test_the_weather_service_is_read_only(rf: RequestFactory, model: type) -> None:
    """A place is tombstoned by a sync, a past day stands: no hand edits."""
    model_admin = site._registry[model]
    request = rf.get("/")
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)


def test_the_document_pages_render(admin_client: Client) -> None:
    """The pass, resort and day-rating lists and rows answer."""
    for name, row in (
        ("sourcepass", SourcePassFactory.create()),
        ("sourceresort", SourceResortFactory.create()),
        ("sourcedayrating", SourceDayRatingFactory.create()),
        ("sourceskisegment", SourceSkiSegmentFactory.create()),
        ("sourceskitour", SourceSkiTourFactory.create()),
        ("sourcerestzone", SourceRestZoneFactory.create()),
    ):
        assert (
            admin_client.get(reverse(f"admin:ingest_{name}_changelist")).status_code
            == 200
        )
        assert (
            admin_client.get(
                reverse(f"admin:ingest_{name}_change", args=[row.pk])
            ).status_code
            == 200
        )


class TestSourceTendencyAdmin:
    """SLF's tendency bulletins, read-only (SNOW-999)."""

    def test_the_changelist_shows_region_day_level_and_hazard(
        self, admin_client: Client
    ) -> None:
        """Region, target day, rating with subdivision and the hazard text."""
        SourceTendencyFactory.create(
            region_codes=["CH-5122"],
            target_date=datetime.date(2026, 12, 25),
            rating="moderate",
            subdivision="+",
            hazard_text="Nasse Lawinen sind möglich.",
        )
        page = admin_client.get(
            reverse("admin:ingest_sourcetendency_changelist")
        ).content.decode()
        assert "CH-5122" in page
        assert date_format(datetime.date(2026, 12, 25)) in page
        assert "moderate +" in page
        assert "Nasse Lawinen sind möglich." in page

    def test_the_changelist_cuts_long_hazard_text_and_the_row_shows_it_whole(
        self, admin_client: Client
    ) -> None:
        """The list shows a preview; the row shows every word."""
        text = "Lawinen " * 40 + "Ende."
        row = SourceTendencyFactory.create(hazard_text=text)
        listing = admin_client.get(
            reverse("admin:ingest_sourcetendency_changelist")
        ).content.decode()
        assert "Ende." not in listing
        detail = admin_client.get(
            reverse("admin:ingest_sourcetendency_change", args=[row.pk])
        ).content.decode()
        assert "Ende." in detail

    @pytest.mark.parametrize("query", ["CH-3224", "Gleitschnee"])
    def test_search_by_region_code_and_hazard_text(
        self, admin_client: Client, query: str
    ) -> None:
        """A region code or a word of the hazard text finds the row."""
        SourceTendencyFactory.create(
            bulletin_id="found",
            region_codes=["CH-3224"],
            hazard_text="Gleitschneelawinen sind möglich.",
        )
        SourceTendencyFactory.create(
            bulletin_id="other",
            region_codes=["CH-5122"],
            hazard_text="Trockene Lawinen.",
        )
        response = admin_client.get(
            reverse("admin:ingest_sourcetendency_changelist"), {"q": query}
        )
        assert [row.bulletin_id for row in response.context["cl"].result_list] == [
            "found"
        ]
