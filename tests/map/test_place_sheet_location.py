"""
tests/map/test_place_sheet_location.py — the "Your location" sheet a tap
on the locate-me dot opens (SNOW-1395, ``place_sheet.location_sheet_partial``).

Covers the guards (HTMX only, a coordinate required, a malformed date), the
no-store policy (the fix is never kept), the title as the ground under the
fix and its fallbacks (the device's altitude, the region's name, the
coordinate), the bulletin card, the SLABS model's explanation of the map's
colour (SNOW-1721), the problem-terrain row that stands in for it where the
model is not used, and the save star's two shapes.

The ground reading and the region lookup are patched: the terrain tileset is
remote and the regions' geometry is fixture data the tests do not load.
"""

from __future__ import annotations

import html
import re
from typing import Any
from unittest import mock

import pytest
from django.test import Client
from django.urls import reverse

from apps.ingest.public import CoreZone, derived_of
from apps.map.place_sheet import _risk_multiple
from apps.map.your_location import GROUND_DEVICE, GROUND_TERRAIN, Ground
from apps.regions.models import MicroRegion
from tests.factories import (
    MicroRegionFactory,
    RegionDayRatingFactory,
    UserFactory,
)
from tests.public.test_resort_detail import _todays_bulletin
from track.slabs import ground_class

# A fix NE of Verbier, on the ground the tests below describe.
LAT, LON = 46.0905, 7.2737

# 2,410 m, facing NE, 30–35°: inside a wind slab rule of N–E above 2,200 m.
STEEP_NE = Ground(height_m=2410, octant="NE", slope_band=6, source=GROUND_TERRAIN)


def _url(**params: Any) -> str:
    """Build the fragment's URL with ``params`` as its query."""
    query = "&".join(f"{key}={value}" for key, value in params.items())
    url = reverse("public:location_sheet_partial")
    return f"{url}?{query}" if query else url


def _get(
    client: Client,
    *,
    ground: Ground = STEEP_NE,
    region: MicroRegion | None = None,
    **params: Any,
) -> Any:
    """GET the fragment as the sheet script does, for a patched ground and region."""
    query = {"lat": LAT, "lon": LON, **params}
    with (
        mock.patch("apps.map.place_sheet.read_ground", return_value=ground),
        mock.patch("apps.map.place_sheet.region_for_point", return_value=region),
    ):
        return client.get(_url(**query), HTTP_HX_REQUEST="true")


ZONE: CoreZone = {
    "level": 3.0,
    "aspects": [0, 1, 2],
    "elevation": 2200,
    "above": True,
    "source": "bulletin",
}


def _rated_region(zone: CoreZone | None = None) -> MicroRegion:
    """A region with today's bulletin (a wind slab, N–E, 2,200 m+) and its rating.

    ``zone`` is the bulletin's stored core zone. With none, the map paints the
    region by its problems, as it does every region outside Switzerland.
    """
    region = MicroRegionFactory.create(name="Martigny-Verbier")
    bulletin = _todays_bulletin(region)
    derived = {**derived_of(bulletin.render_model), "core_zone": zone}
    bulletin.render_model = {**bulletin.render_model, "derived": derived}
    bulletin.save()
    RegionDayRatingFactory.create(region=region, max_rating="considerable")
    return region


@pytest.mark.django_db
class TestGuards:
    """The request guards, and the policy that keeps the fix out of every cache."""

    def test_plain_get_is_rejected(self, client: Client) -> None:
        assert client.get(_url(lat=LAT, lon=LON)).status_code == 400

    def test_missing_coordinate_is_400(self, client: Client) -> None:
        response = client.get(_url(lat=LAT), HTTP_HX_REQUEST="true")
        assert response.status_code == 400

    @pytest.mark.parametrize(
        ("lat", "lon"), [("north", LON), ("91", LON), (LAT, "181"), ("nan", LON)]
    )
    def test_malformed_coordinate_is_400(
        self, client: Client, lat: Any, lon: Any
    ) -> None:
        response = client.get(_url(lat=lat, lon=lon), HTTP_HX_REQUEST="true")
        assert response.status_code == 400

    def test_malformed_date_is_400(self, client: Client) -> None:
        assert _get(client, d="yesterday").status_code == 400

    def test_nothing_keeps_the_answer(self, client: Client) -> None:
        response = _get(client)
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]

    def test_the_device_altitude_reaches_the_reader(self, client: Client) -> None:
        with (
            mock.patch(
                "apps.map.place_sheet.read_ground", return_value=STEEP_NE
            ) as read,
            mock.patch("apps.map.place_sheet.region_for_point", return_value=None),
        ):
            client.get(_url(lat=LAT, lon=LON, alt="2385"), HTTP_HX_REQUEST="true")
        assert read.call_args.args == (LAT, LON, 2385.0)

    @pytest.mark.parametrize("alt", ["high", "12000", "", "nan", "inf"])
    def test_an_unusable_altitude_is_dropped(self, client: Client, alt: str) -> None:
        with (
            mock.patch(
                "apps.map.place_sheet.read_ground", return_value=STEEP_NE
            ) as read,
            mock.patch("apps.map.place_sheet.region_for_point", return_value=None),
        ):
            client.get(_url(lat=LAT, lon=LON, alt=alt), HTTP_HX_REQUEST="true")
        assert read.call_args.args == (LAT, LON, None)


@pytest.mark.django_db
class TestTitle:
    """The kind line, then the ground itself as the title."""

    def test_kind_line_names_the_sheet(self, client: Client) -> None:
        content = _get(client).content.decode()
        assert 'data-place-kind="location"' in content
        assert "Your location" in content

    def test_title_is_height_aspect_and_band(self, client: Client) -> None:
        content = _get(client).content.decode()
        assert "2,410&nbsp;m" in content
        assert ">NE<" in content
        assert "30–35°" in content
        assert 'data-slope-class="0"' in content

    def test_gentle_ground_names_its_band_uncoloured(self, client: Client) -> None:
        gentle = Ground(height_m=1520, octant="S", slope_band=2, source=GROUND_TERRAIN)
        content = _get(client, ground=gentle).content.decode()
        assert "10–15°" in content
        assert "data-slope-class" not in content

    def test_device_height_alone(self, client: Client) -> None:
        device = Ground(
            height_m=980, octant=None, slope_band=None, source=GROUND_DEVICE
        )
        content = _get(client, ground=device).content.decode()
        assert "980&nbsp;m" in content
        assert 'data-testid="location-slope"' not in content

    def test_no_height_is_the_regions_name(self, client: Client) -> None:
        unknown = Ground(height_m=None, octant=None, slope_band=None, source=None)
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        content = _get(client, ground=unknown, region=region).content.decode()
        title = content.split('data-testid="location-title"', 1)[1].split("</h2>")[0]
        assert "Martigny-Verbier" in title

    def test_nothing_at_all_is_the_coordinate(self, client: Client) -> None:
        unknown = Ground(height_m=None, octant=None, slope_band=None, source=None)
        content = _get(client, ground=unknown).content.decode()
        assert "46.0905, 7.2737" in content


@pytest.mark.django_db
class TestHeader:
    """SNOW-1524: the header every object sheet draws."""

    def test_header_has_the_shared_anatomy(self, client: Client) -> None:
        """Tile, kind label, flag, the star and × on one row; then the title."""
        client.force_login(UserFactory.create())
        region = MicroRegionFactory.create()
        content = _get(client, region=region).content.decode()
        peek = content[content.index("data-sheet-peek") :]
        assert (
            peek.index('data-testid="location-tile"')
            < peek.index('data-testid="sheet-kind"')
            < peek.index('data-testid="sheet-flag"')
            < peek.index("data-location-star")
            < peek.index('data-action="dismiss"')
            < peek.index('data-testid="location-title"')
        )
        # 27 Nov 2026: no line under the title; the flag says the country.
        assert "place-sheet-detail" not in content

    def test_outside_coverage_there_is_no_flag(self, client: Client) -> None:
        """No region, no country to name: the kind row ends at its label."""
        content = _get(client).content.decode()
        assert 'data-testid="sheet-flag"' not in content

    def test_a_coordinate_title_is_not_said_twice(self, client: Client) -> None:
        unknown = Ground(height_m=None, octant=None, slope_band=None, source=None)
        content = _get(client, ground=unknown).content.decode()
        assert content.count("46.0905, 7.2737") == 1


@pytest.mark.django_db
class TestBulletin:
    """The region's card, and the warning row only when the fix is inside."""

    def test_the_regions_level_opens_its_bulletin(self, client: Client) -> None:
        region = _rated_region()
        content = _get(client, region=region).content.decode()
        assert 'data-testid="location-region-link"' in content
        assert 'data-level="considerable"' in content

    def test_in_problem_terrain_says_so(self, client: Client) -> None:
        content = _get(client, region=_rated_region()).content.decode()
        assert 'data-testid="location-in-terrain"' in content
        assert "In problem terrain" in content
        assert "Wind slab · NE · 2,200 m+" in content

    @pytest.mark.parametrize(
        "ground",
        [
            # Below the band.
            Ground(height_m=1900, octant="NE", slope_band=6, source=GROUND_TERRAIN),
            # An aspect the problem does not name.
            Ground(height_m=2410, octant="S", slope_band=6, source=GROUND_TERRAIN),
            # Under 30°, where the map paints nothing either.
            Ground(height_m=2410, octant="NE", slope_band=5, source=GROUND_TERRAIN),
            # Level ground: no aspect to test.
            Ground(height_m=2410, octant=None, slope_band=0, source=GROUND_TERRAIN),
            # The device's height alone: no aspect or slope to test.
            Ground(height_m=2410, octant=None, slope_band=None, source=GROUND_DEVICE),
        ],
    )
    def test_anywhere_else_says_nothing(self, client: Client, ground: Ground) -> None:
        content = _get(client, ground=ground, region=_rated_region()).content.decode()
        assert 'data-testid="location-in-terrain"' not in content

    def test_a_region_with_no_bulletin_says_so(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        content = _get(client, region=region).content.decode()
        assert "No bulletin available on this date." in content
        assert 'data-testid="location-in-terrain"' not in content

    def test_outside_every_region_says_so(self, client: Client) -> None:
        content = _get(client).content.decode()
        assert "No avalanche bulletin covers this spot" in content

    def test_problems_are_judged_at_the_fixs_height(self, client: Client) -> None:
        with mock.patch(
            "apps.map.place_sheet.annotate_problem_relevance", return_value=[]
        ) as annotate:
            _get(client, region=_rated_region())
        assert annotate.call_args.args[1] == 2410


def _ground(height: int, octant: str | None, band: int | None) -> Ground:
    """Ground the terrain model read."""
    return Ground(
        height_m=height, octant=octant, slope_band=band, source=GROUND_TERRAIN
    )


def _beside(band: int, steepest: float | None) -> Ground:
    """Ground at 3,160 m on NE, its steepest neighbour within 40 m given."""
    return Ground(
        height_m=3160,
        octant="NE",
        slope_band=band,
        source=GROUND_TERRAIN,
        steepest_deg=steepest,
    )


def _facts(content: str) -> list[str]:
    """The facts the risk block lists, in order."""
    return [
        " ".join(html.unescape(fact).split())
        for fact in re.findall(
            r'data-testid="location-risk-fact"\s*>(.*?)</span>', content, re.S
        )
    ]


@pytest.mark.django_db
class TestRisk:
    """SNOW-1721: why the map paints Swiss ground the colour it does."""

    @pytest.mark.parametrize(
        ("ground", "cls", "title", "multiple"),
        [
            (_ground(3160, "NE", 7), "high", "High risk", "About 14× average"),
            (_ground(3160, "S", 7), "elevated", "Elevated risk", "About 4× average"),
            (_ground(3160, "NE", 5), "slight", "Slight risk", "About 0.9× average"),
            (_ground(2410, "NE", 6), "slight", "Slight risk", "About 2× average"),
            (_ground(700, "S", 2), "slight", "Slight risk", "Less than 0.1× average"),
        ],
    )
    def test_names_the_class_and_the_multiple(
        self, client: Client, ground: Ground, cls: str, title: str, multiple: str
    ) -> None:
        content = _get(client, ground=ground, region=_rated_region(ZONE))
        text = content.content.decode()
        assert f'data-risk-class="{cls}"' in text
        assert title in text
        assert multiple in text
        assert "In problem terrain" not in text
        # Only what the map paints has its colour here.
        assert (f"--terrain-slabs-{cls}" in text) is (cls != "slight")
        reminder = "Accidents happen on slight ground too." in text
        assert reminder is (cls == "slight")
        assert "A planning starting point, not a verdict." in text

    @pytest.mark.parametrize(
        ("risk", "words"),
        [
            (0.0999, "Less than 0.1× average risk"),
            (0.1, "About 0.1× average risk"),
            (0.949, "About 0.9× average risk"),
            (0.95, "About average risk"),
            (1.49, "About average risk"),
            (1.5, "About 2× average risk"),
            (2.52, "About 3× average risk"),
            (6.73, "About 7× average risk"),
        ],
    )
    def test_the_multiple_is_rounded(self, risk: float, words: str) -> None:
        """Whole from 1.5 up, one decimal under the average, no finer."""
        assert _risk_multiple(risk) == words

    def test_the_facts_keep_their_units_case(self, client: Client) -> None:
        """A metre is "m": the facts are not set in capitals."""
        content = _get(client, region=_rated_region(ZONE)).content.decode()
        block = content[content.index('data-testid="location-risk-facts"') :]
        assert "uppercase" not in block[: block.index("</div>")]

    def test_the_class_is_the_maps_own(self, client: Client) -> None:
        """The shared rule on the same inputs, over the painted range."""
        region = _rated_region(ZONE)
        for height, octant, band in [
            (1700, "NE", 6),
            (2100, "NE", 7),
            (2300, "S", 8),
            (2700, "N", 6),
        ]:
            ground = _ground(height, octant, band)
            rated = ground_class(ZONE, height, ground.octant_index, band)
            assert rated is not None
            content = _get(client, ground=ground, region=region).content.decode()
            assert f'data-risk-class="{rated.cls}"' in content

    def test_four_facts(self, client: Client) -> None:
        zone: CoreZone = {**ZONE, "level": 2.333}
        content = _get(client, region=_rated_region(zone)).content.decode()
        assert _facts(content) == [
            "30–35° slope",
            "Danger level 2+",
            "210 m above critical height",
            "NE, critical direction",
        ]

    @pytest.mark.parametrize(
        ("level", "label"), [(1.667, "2−"), (2.0, "2"), (2.333, "2+"), (1.0, "1")]
    )
    def test_the_level_is_written_as_slf_does(
        self, client: Client, level: float, label: str
    ) -> None:
        zone: CoreZone = {**ZONE, "level": level}
        content = _get(client, region=_rated_region(zone)).content.decode()
        assert _facts(content)[1] == f"Danger level {label}"

    @pytest.mark.parametrize(
        ("above", "height", "fact"),
        [
            (True, 1000, "1,200 m below critical height"),
            (True, 2200, "At critical height"),
            (False, 1900, "300 m below critical height, inside"),
            (False, 2410, "210 m above critical height, outside"),
        ],
    )
    def test_the_height_fact(
        self, client: Client, above: bool, height: int, fact: str
    ) -> None:
        zone: CoreZone = {**ZONE, "above": above}
        content = _get(
            client, ground=_ground(height, "NE", 6), region=_rated_region(zone)
        ).content.decode()
        assert _facts(content)[2] == fact

    @pytest.mark.parametrize(
        ("aspects", "fact"),
        [
            ([0, 1, 2], "S, not a critical direction"),
            ([], "S, every direction critical"),
        ],
    )
    def test_the_direction_fact(
        self, client: Client, aspects: list[int], fact: str
    ) -> None:
        zone: CoreZone = {**ZONE, "aspects": aspects}
        content = _get(
            client, ground=_ground(2410, "S", 6), region=_rated_region(zone)
        ).content.decode()
        assert _facts(content)[3] == fact

    @pytest.mark.parametrize("zone", [None, {**ZONE, "level": 3.667}])
    def test_where_the_model_is_not_used_the_warning_stays(
        self, client: Client, zone: CoreZone | None
    ) -> None:
        """No core zone (all ground outside Switzerland too), and 4− up."""
        content = _get(client, region=_rated_region(zone)).content.decode()
        assert 'data-testid="location-risk"' not in content
        assert 'data-testid="location-in-terrain"' in content

    @pytest.mark.parametrize(
        "ground",
        [
            _ground(2410, None, 0),
            Ground(height_m=2410, octant=None, slope_band=None, source=GROUND_DEVICE),
            Ground(height_m=None, octant=None, slope_band=None, source=None),
        ],
    )
    def test_ground_it_cannot_rate_says_nothing(
        self, client: Client, ground: Ground
    ) -> None:
        """Level ground, a device's height alone, and nothing at all."""
        content = _get(
            client, ground=ground, region=_rated_region(ZONE)
        ).content.decode()
        assert 'data-testid="location-risk"' not in content
        assert 'data-testid="location-in-terrain"' not in content

    def test_no_bulletin_says_nothing(self, client: Client) -> None:
        content = _get(client, region=MicroRegionFactory.create()).content.decode()
        assert 'data-testid="location-risk"' not in content


@pytest.mark.django_db
class TestStar:
    """The star saves the spot; a reader who cannot save is offered sign-in."""

    def test_signed_in_reader_gets_the_save_star(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        content = _get(client).content.decode()
        assert "data-location-star" in content
        assert 'data-lat="46.090500"' in content
        assert 'data-lon="7.273700"' in content
        assert "data-location-star-signin" not in content

    def test_the_star_is_a_glass_roundel(self, client: Client) -> None:
        """The resort sheet's star shape, and the region sheet's pin's."""
        client.force_login(UserFactory.create())
        content = _get(client).content.decode()
        star = re.search(r"<button\b[^>]*data-location-star\b[^>]*>", content)
        assert star is not None
        assert "map-glass-roundel" in star.group(0)
        assert "map-sheet-roundel" in star.group(0)

    def test_the_sign_in_link_is_a_glass_roundel(self, client: Client) -> None:
        """A visitor's way in takes the same shape as the star it stands for."""
        content = _get(client).content.decode()
        link = re.search(r"<a\b[^>]*data-location-star-signin[^>]*>", content)
        assert link is not None
        assert "map-glass-roundel" in link.group(0)

    def test_anonymous_reader_gets_sign_in(self, client: Client) -> None:
        content = _get(client).content.decode()
        assert "data-location-star-signin" in content
        assert reverse("accounts:sign_in") in content


@pytest.mark.django_db
class TestOneSheetEitherMode:
    """30 Nov 2026: the fix's body is the same with Conditions on or off."""

    def test_nothing_is_marked_for_one_mode(self, client: Client) -> None:
        content = _get(client, region=_rated_region()).content.decode()
        assert 'data-testid="place-sheet-today"' not in content
        assert "data-dated" not in content
        assert "data-terrain-only" not in content
        assert 'data-testid="location-region"' in content


@pytest.mark.django_db
class TestSteepestWithin40M:
    """SNOW-1728: the class follows the steepest ground within 40 m."""

    def test_a_gentle_spot_beside_steep_ground_is_high(self, client: Client) -> None:
        content = _get(
            client, ground=_beside(4, 38.5), region=_rated_region(ZONE)
        ).content.decode()
        assert 'data-risk-class="high"' in content
        assert _facts(content)[0] == "38.5° within 40 m"

    def test_the_header_still_names_the_ground_underfoot(self, client: Client) -> None:
        content = _get(
            client, ground=_beside(4, 38.5), region=_rated_region(ZONE)
        ).content.decode()
        assert "20–25°" in content

    def test_a_whole_figure_has_no_decimal(self, client: Client) -> None:
        content = _get(
            client, ground=_beside(7, 41.0), region=_rated_region(ZONE)
        ).content.decode()
        assert _facts(content)[0] == "41° within 40 m"

    def test_with_no_figure_the_band_rates_it(self, client: Client) -> None:
        content = _get(
            client, ground=_beside(7, None), region=_rated_region(ZONE)
        ).content.decode()
        assert 'data-risk-class="high"' in content
        assert _facts(content)[0] == "35–40° slope"

    @pytest.mark.parametrize(
        ("params", "asked"),
        [({}, True), ({"slope": "radius"}, True), ({"slope": "?"}, True)]
        + [({"slope": "point"}, False)],
    )
    def test_the_readers_choice_reaches_the_reading(
        self, client: Client, params: dict[str, str], asked: bool
    ) -> None:
        """Anything but "at the point" is the default."""
        with (
            mock.patch(
                "apps.map.place_sheet.read_ground", return_value=_beside(4, None)
            ) as read,
            mock.patch("apps.map.place_sheet.region_for_point", return_value=None),
        ):
            client.get(_url(lat=LAT, lon=LON, **params), HTTP_HX_REQUEST="true")
        assert read.call_args.kwargs == {"within_40_m": asked}

    @pytest.mark.parametrize(
        ("band", "steepest", "params", "said"),
        [
            (4, 38.5, {"gentle": "0"}, True),
            (4, 38.5, {}, False),
            (4, 38.5, {"gentle": "1"}, False),
            # The spot itself is steep, so the map colours it either way.
            (7, 38.5, {"gentle": "0"}, False),
            # Slight ground is clear on every map.
            (4, 20.0, {"gentle": "0"}, False),
        ],
    )
    def test_ground_the_reader_leaves_clear_says_so(
        self,
        client: Client,
        band: int,
        steepest: float,
        params: dict[str, str],
        said: bool,
    ) -> None:
        content = _get(
            client, ground=_beside(band, steepest), region=_rated_region(ZONE), **params
        ).content.decode()
        assert ('data-testid="location-risk-left-clear"' in content) is said
