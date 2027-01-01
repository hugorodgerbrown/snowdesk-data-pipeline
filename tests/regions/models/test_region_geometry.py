"""
tests/regions/models/test_region_geometry.py — Joins that leave geometry out.

Covers ``region_geometry_fields`` and the two ``with_area()`` queryset methods,
and holds the pages and feeds that list resorts to them: none may select a
region outline or an offline tile list.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.regions.models import MicroRegion, Resort, region_geometry_fields
from apps.regions.services.resort_edit import nearby_resorts
from tests.factories import MicroRegionFactory, ResortFactory

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.1, 46.0], [7.1, 46.1], [7.0, 46.0]]],
}


def _geometry_selects(queries: CaptureQueriesContext) -> list[str]:
    """Return the captured statements that read a geometry column."""
    return [
        query["sql"]
        for query in queries.captured_queries
        if '"boundary"' in query["sql"] or '"basemap_download"' in query["sql"]
    ]


def test_region_geometry_fields_follow_the_path() -> None:
    """The lookups carry the path, and the area's outlines only when joined."""
    assert region_geometry_fields("region", area=False) == (
        "region__boundary",
        "region__basemap_download",
    )
    assert region_geometry_fields() == (
        "boundary",
        "basemap_download",
        "subregion__boundary",
        "subregion__major__boundary",
    )


@pytest.mark.django_db
class TestWithArea:
    """with_area(): the names in one query, the geometry still readable."""

    def test_a_resort_names_its_area_in_one_query(
        self, django_assert_num_queries: Any
    ) -> None:
        """Region, subregion and major region are joined; no outline is."""
        ResortFactory.create(region=MicroRegionFactory.create(boundary=SQUARE))
        with (
            django_assert_num_queries(1),
            CaptureQueriesContext(connection) as queries,
        ):
            resort = Resort.objects.with_area().get()
            assert resort.region.name
            assert resort.region.subregion.major.country == "CH"
        assert _geometry_selects(queries) == []

    def test_a_region_names_its_area_in_one_query(
        self, django_assert_num_queries: Any
    ) -> None:
        """The same for a region, and its outline loads when asked for."""
        MicroRegionFactory.create(boundary=SQUARE)
        with (
            django_assert_num_queries(1),
            CaptureQueriesContext(connection) as queries,
        ):
            region = MicroRegion.objects.with_area().get()
            assert region.subregion.major.country == "CH"
        assert _geometry_selects(queries) == []
        assert region.boundary == SQUARE


@pytest.mark.django_db
class TestResortSurfacesReadNoGeometry:
    """A surface that lists resorts never selects a region's geometry."""

    @pytest.fixture(autouse=True)
    def _resorts(self) -> None:
        """Two pinned neighbours in a region that has an outline."""
        region = MicroRegionFactory.create(boundary=SQUARE)
        ResortFactory.create(
            name="Alpha", slug="alpha", region=region, latitude=46.05, longitude=7.05
        )
        ResortFactory.create(
            name="Beta", slug="beta", region=region, latitude=46.06, longitude=7.06
        )

    def test_nearby_resorts(self) -> None:
        """The scan behind every resort page's nearby list."""
        with CaptureQueriesContext(connection) as queries:
            hits = nearby_resorts(46.05, 7.05)
            assert [hit.resort.region.subregion.major.country for hit in hits] == [
                "CH",
                "CH",
            ]
        assert _geometry_selects(queries) == []

    @pytest.mark.parametrize(
        ("name", "args"),
        [
            ("public:resorts", []),
            ("public:resort", ["alpha"]),
            ("api:resorts_by_region", []),
            ("api:resorts_geojson", []),
        ],
    )
    def test_pages_and_feeds(self, name: str, args: list[str]) -> None:
        """The index, a resort's page and the two resort feeds."""
        with CaptureQueriesContext(connection) as queries:
            response = Client().get(reverse(name, args=args))
        assert response.status_code == 200
        assert b"Beta" in response.content
        assert _geometry_selects(queries) == []
