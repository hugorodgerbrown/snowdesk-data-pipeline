"""
tests/locations/services/test_place_candidates.py — the place-candidate rules (SNOW-1609).

Pure functions over fixture Overpass and GeoNames payloads
(``tests/locations/fixtures/place_candidates/``):

  - The selection rule: a town or village within 2 km of a lift or ski area,
    a hamlet with a station within 500 m; a city cable car qualifies nobody.
  - The nearest lift: the nearest station within 10 km, or none — including
    for a candidate a ski area alone qualified.
  - The alternate-name merge: OSM ``alt_name`` / ``name:*`` with the
    GeoNames place of the same name within 1 km; codes, links, non-Latin
    and all-lowercase names dropped.
  - The match score on the scope's five worked examples (Haute-Nendaz,
    Thyon 2000, Saas-Almagell, Le Châble, Mayens-de-Riddes) and the band
    edges.
  - The tiling of the extent, the Overpass query and the TSV round trip.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from apps.locations.services import place_candidates as pc
from tests.factories import LocationFactory, ResortFactory, ResortLocationFactory

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "place_candidates"


def _osm() -> pc.OsmData:
    """Return the fixture Overpass answer, parsed."""
    return pc.parse_overpass(json.loads((FIXTURES / "overpass.json").read_text()))


def _geonames() -> list[pc.GeoName]:
    """Return the fixture GeoNames dump's Swiss populated places."""
    return pc.read_geonames_file(FIXTURES / "geonames_CH.txt", {"CH"})


def _rows() -> dict[str, pc.CandidateRow]:
    """Build the fixture rows, with node/7 outside the extent."""
    rows = pc.build_candidates(
        _osm(),
        _geonames(),
        lambda points: [point != (46.2, 7.21) for point in points],
    )
    return {row.osm_id: row for row in rows}


class TestParseOverpass:
    """parse_overpass: the elements the rules read."""

    def test_settlements_are_towns_villages_and_hamlets(self) -> None:
        """An isolated dwelling is not a settlement."""
        settlements = _osm().settlements
        assert "node/9" not in settlements
        assert settlements["node/3"].settlement == "TOWN"
        assert settlements["node/5"].settlement == "HAMLET"

    def test_a_station_takes_the_name_of_its_lift(self) -> None:
        """An unnamed station on a named lift is named after it."""
        stations = _osm().stations
        assert stations[200].name == "Sesselbahn"
        assert stations[201].name == "Gipfel"

    def test_only_lifts_a_skier_rides_are_lifts(self) -> None:
        """A goods lift is not read as a lift."""
        assert set(_osm().lifts) == {"way/100", "way/102", "way/103"}

    def test_ski_areas_are_ways_relations_and_piste_sites(self) -> None:
        """A winter-sports way, a multipolygon and a piste site's centre."""
        assert set(_osm().ski_areas) == {"way/300", "relation/301", "relation/302"}

    def test_merge_keeps_one_of_each_element(self) -> None:
        """Two overlapping tiles give one settlement each, not two."""
        merged = _osm()
        merged.merge(_osm())
        assert len(merged.settlements) == len(_osm().settlements)


_SQUARE = [(46.0, 7.0), (46.0, 7.1), (46.1, 7.1), (46.1, 7.0), (46.0, 7.0)]


def _relation(*members: tuple[str, list[tuple[float, float]]]) -> dict[str, Any]:
    """Return an Overpass multipolygon whose members are the given ways."""
    return {
        "type": "relation",
        "id": 900,
        "tags": {"landuse": "winter_sports", "type": "multipolygon"},
        "members": [
            {
                "type": "way",
                "role": role,
                "geometry": [{"lat": lat, "lon": lon} for lat, lon in points],
            }
            for role, points in members
        ],
    }


class TestJoinRings:
    """A multipolygon's outer boundary split over several ways is one ring."""

    def test_two_open_ways_meeting_end_to_end_make_a_ring(self) -> None:
        """Halves running the same way are joined."""
        (ring,) = pc.join_rings([tuple(_SQUARE[:3]), tuple(_SQUARE[2:])])
        assert ring[0] == ring[-1]
        assert set(ring) == set(_SQUARE)
        assert len(ring) == len(_SQUARE)

    def test_a_way_running_backwards_is_reversed(self) -> None:
        """The second half is drawn the other way round."""
        rings = pc.join_rings([tuple(_SQUARE[:3]), tuple(reversed(_SQUARE[2:]))])
        assert len(rings) == 1
        assert rings[0][0] == rings[0][-1]
        assert len(rings[0]) == 5

    def test_an_end_that_never_closes_is_no_ring(self) -> None:
        """A lone open way is left out."""
        assert pc.join_rings([tuple(_SQUARE[:3])]) == ()

    def test_a_village_inside_a_split_relation_is_inside_the_ski_area(
        self,
    ) -> None:
        """The same square as two outer ways holds the point, as a closed way does."""
        relation = _relation(("outer", _SQUARE[:3]), ("outer", _SQUARE[2:]))
        area = pc.parse_overpass({"elements": [relation]}).ski_areas["relation/900"]
        assert area.distance_m((46.05, 7.05)) == 0

    def test_an_inner_ring_is_not_an_outer_boundary(self) -> None:
        """A hole drawn as an inner way does not make a ring of its own."""
        relation = _relation(("inner", _SQUARE))
        area = pc.parse_overpass({"elements": [relation]}).ski_areas["relation/900"]
        assert area.rings == ()


class TestSelectionRule:
    """The settled rule: 2 km of a lift or ski area; a hamlet 500 m of a station."""

    def test_a_village_near_a_lift_qualifies(self) -> None:
        """Liftdorf is 1.5 km from the chair lift."""
        assert _rows()["node/1"].qualified_by.startswith("lift within 15")

    def test_a_village_far_from_everything_does_not(self) -> None:
        """Fernweiler has only a goods lift and a city cable car near it."""
        assert "node/2" not in _rows()

    def test_a_town_inside_a_ski_area_qualifies(self) -> None:
        """Pistenstadt sits inside the winter-sports area."""
        assert _rows()["node/3"].qualified_by == "inside a ski area"

    def test_a_village_near_a_ski_area_qualifies(self) -> None:
        """Skiwinkel is about 555 m from the multipolygon's edge."""
        assert _rows()["node/4"].qualified_by.startswith("ski area within 5")

    def test_a_hamlet_with_a_station_within_500_m_qualifies(self) -> None:
        """Weiler is about 308 m from the station."""
        assert _rows()["node/5"].qualified_by.startswith("station within 3")

    def test_a_hamlet_further_than_500_m_does_not(self) -> None:
        """Einsam is 1.2 km away: near enough for a village, not a hamlet."""
        assert "node/6" not in _rows()

    def test_a_settlement_outside_the_extent_is_dropped(self) -> None:
        """Ausland qualifies but lies in no region being built."""
        assert "node/7" not in _rows()

    @pytest.mark.parametrize(
        ("lon", "expected"),
        [(7.2195 + 0.0259, True), (7.2195 + 0.0262, False)],
    )
    def test_the_2_km_edge(self, lon: float, expected: bool) -> None:
        """Just inside 2 km of the lift qualifies; just outside does not."""
        osm = _osm()
        point = (46.205, lon)
        found = pc.qualify(
            "VILLAGE",
            point,
            lifts=pc.feature_grid(osm.lifts.values()),
            ski_areas=pc.feature_grid([]),
            stations=pc.station_grid([]),
        )
        assert (found is not None) is expected


class TestSkiingLifts:
    """Only lifts and stations that serve skiing count (2 Dec 2026)."""

    @staticmethod
    def _line(name: str, kind: str, lon: float) -> pc.Feature:
        """Return a north-south lift 500 m long at a longitude."""
        return pc.Feature(name=name, lines=(((46.2, lon), (46.2045, lon)),), kind=kind)

    def test_a_ski_lift_always_serves_skiing(self) -> None:
        """A drag lift far from everything still counts."""
        drag = self._line("Drag", "drag_lift", 7.0)
        lifts, _ = pc.skiing_lifts([drag], [], [])
        assert lifts == [drag]

    def test_a_city_cable_car_does_not(self) -> None:
        """A cable car with no ski area or lift within 1 km is left out."""
        city = self._line("City", "cable_car", 7.0)
        far = self._line("Drag", "drag_lift", 7.1)
        lifts, _ = pc.skiing_lifts([city, far], [], [])
        assert lifts == [far]

    def test_a_gondola_up_to_a_ski_lift_does(self) -> None:
        """A gondola whose top is 500 m from a drag lift serves skiing."""
        gondola = self._line("Up", "gondola", 7.0)
        drag = pc.Feature(
            name="Top", lines=(((46.209, 7.0), (46.212, 7.0)),), kind="drag_lift"
        )
        lifts, _ = pc.skiing_lifts([gondola, drag], [], [])
        assert gondola in lifts

    def test_a_long_span_is_measured_along_its_length(self) -> None:
        """A 4.4 km span crossing a drag lift counts, though both ends are far."""
        span = pc.Feature(
            name="Span", lines=(((46.18, 7.0), (46.22, 7.0)),), kind="cable_car"
        )
        drag = pc.Feature(
            name="Drag", lines=(((46.2, 7.0), (46.2, 7.004)),), kind="drag_lift"
        )
        lifts, _ = pc.skiing_lifts([span, drag], [], [])
        assert span in lifts

    def test_a_cable_car_into_a_ski_area_does(self) -> None:
        """A cable car that ends inside a winter-sports area serves skiing."""
        car = self._line("Up", "cable_car", 7.0)
        area = pc.Feature(
            name="Area",
            lines=(
                ((46.204, 6.999), (46.204, 7.001), (46.206, 7.001), (46.204, 6.999)),
            ),
            rings=(
                ((46.204, 6.999), (46.204, 7.001), (46.206, 7.001), (46.204, 6.999)),
            ),
        )
        lifts, _ = pc.skiing_lifts([car], [area], [])
        assert lifts == [car]

    def test_a_station_follows_its_lift(self) -> None:
        """A station on the city cable car is left out; one on a ski lift is kept."""
        city = self._line("City", "cable_car", 7.0)
        drag = self._line("Drag", "drag_lift", 7.1)
        on_city = pc.Station("City", 46.2, 7.0)
        on_drag = pc.Station("Drag", 46.2, 7.1)
        _, stations = pc.skiing_lifts([city, drag], [], [on_city, on_drag])
        assert stations == [on_drag]

    def test_a_town_by_a_city_cable_car_is_no_candidate(self) -> None:
        """Fernweiler is 380 m from the Stadtbahn, which reaches no skiing."""
        assert "node/2" not in _rows()


class TestNearestLift:
    """The nearest station within 10 km, whatever qualified the candidate."""

    def test_a_lift_qualified_candidate_names_its_lift(self) -> None:
        """Liftdorf's nearest station is the chair lift's."""
        row = _rows()["node/1"]
        assert row.nearest_lift_name == "Sesselbahn"
        assert row.nearest_lift_m is not None
        assert 1450 < row.nearest_lift_m < 1550

    def test_a_ski_area_candidate_gets_a_station_within_10_km(self) -> None:
        """Pistenstadt, inside an area, is about 6 km from Gipfel."""
        row = _rows()["node/3"]
        assert row.nearest_lift_name == "Gipfel"
        assert row.nearest_lift_m is not None
        assert 6000 < row.nearest_lift_m < 6300

    def test_none_further_than_10_km(self) -> None:
        """Skiwinkel has no station within 10 km."""
        row = _rows()["node/4"]
        assert (row.nearest_lift_name, row.nearest_lift_m) == ("", None)


class TestAlternateNames:
    """OSM alternates merged with GeoNames, filtered."""

    def test_osm_and_geonames_names_merge_and_filter(self) -> None:
        """Codes, links, non-Latin names and the far namesake are left out."""
        assert _rows()["node/8"].alt_names == (
            "San Antonio",
            "Sankt Anton",
            "Sankt Anton am Arlberg",
            "St. Anton am Arlberg",
        )

    def test_a_non_populated_place_and_another_country_lend_nothing(self) -> None:
        """Liftdorf takes only the Swiss populated place's alternate."""
        assert _rows()["node/1"].alt_names == ("Liftdorf im Tal",)

    @pytest.mark.parametrize(
        ("name", "useful"),
        [
            ("San Antonio", True),
            ("Saas-Fee", True),
            ("ZRH", False),
            ("CH-VS", False),
            ("ab", False),
            ("https://x.org", False),
            ("www.example.org", False),
            ("1234", False),
            ("Санкт-Антон", False),
            ("a er shan lu sheng an dong", False),
            ("la Thuile", True),
        ],
    )
    def test_is_useful_alt_name(self, name: str, useful: bool) -> None:
        """Only names a reader would type are kept."""
        assert pc.is_useful_alt_name(name) is useful

    def test_read_geonames_from_the_downloaded_zip(self, tmp_path: Path) -> None:
        """The per-country dump is read straight from its zip."""
        archive = tmp_path / "CH.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("CH.txt", (FIXTURES / "geonames_CH.txt").read_text())
            handle.writestr("readme.txt", "not data\n")
        assert pc.read_geonames_file(archive, {"CH"}) == _geonames()


class TestTilesAndQuery:
    """The extent is tiled and queried box by box."""

    def test_a_small_box_is_one_tile(self) -> None:
        """A box under 1° is queried as it is."""
        box = (6.8, 46.1, 7.4, 46.8)
        assert pc.tiles(box) == [box]

    def test_a_wide_box_is_split(self) -> None:
        """A 2.5° by 1.5° box becomes 3 × 2 tiles that cover it."""
        found = pc.tiles((5.0, 45.0, 7.5, 46.5))
        assert len(found) == 6
        assert found[0][:2] == (5.0, 45.0)
        assert found[-1][2:] == (7.5, 46.5)
        assert all(t[2] - t[0] <= 1.0 and t[3] - t[1] <= 1.0 for t in found)

    def test_the_query_takes_south_west_north_east(self) -> None:
        """Overpass's bbox is (south, west, north, east)."""
        query = pc.overpass_query((6.8, 46.1, 7.4, 46.8))
        assert "[bbox:46.1,6.8,46.8,7.4]" in query
        assert 'node["aerialway"="station"]' in query
        assert "out geom;" in query


class TestTsv:
    """The file format round-trips."""

    def test_write_then_read(self) -> None:
        """Every column survives, an empty lift as None."""
        rows = list(_rows().values())
        buffer = io.StringIO()
        assert pc.write_tsv(rows, buffer) == len(rows)
        assert pc.read_tsv(buffer.getvalue()) == [
            pc.CandidateRow(
                **{
                    **row.__dict__,
                    "latitude": round(row.latitude, 7),
                    "longitude": round(row.longitude, 7),
                }
            )
            for row in rows
        ]

    def test_a_header_only_file_is_empty(self) -> None:
        """The committed placeholder holds no rows."""
        assert pc.read_tsv("\t".join(pc.TSV_COLUMNS) + "\n") == []

    def test_a_missing_column_is_refused(self) -> None:
        """A file without the columns cannot be read."""
        with pytest.raises(ValueError, match="missing column"):
            pc.read_tsv("osm_id\tname\n")

    def test_a_bad_cell_names_its_line(self) -> None:
        """A coordinate that does not parse says where."""
        header = "\t".join(pc.TSV_COLUMNS)
        with pytest.raises(ValueError, match="line 2"):
            pc.read_tsv(f"{header}\nnode/1\tX\tnorth\t7\tVILLAGE\t\t\t\t\n")

    def test_a_repeated_osm_id_is_refused(self) -> None:
        """One OSM element is one row; a second names both lines."""
        header = "\t".join(pc.TSV_COLUMNS)
        row = "node/1\tX\t46\t7\tVILLAGE\t\t\t\t"
        with pytest.raises(ValueError, match="line 3: node/1 is already on line 2"):
            pc.read_tsv(f"{header}\n{row}\n{row}\n")

    def test_an_unknown_settlement_is_refused(self) -> None:
        """Only towns, villages and hamlets are candidates."""
        header = "\t".join(pc.TSV_COLUMNS)
        with pytest.raises(ValueError, match="settlement"):
            pc.read_tsv(f"{header}\nnode/1\tX\t46\t7\tCITY\t\t\t\t\n")


# The five worked examples. Points are the villages' approximate positions.
NENDAZ = pc.ResortRef(pk=1, name="Nendaz", names=("Nendaz",), pin=(46.1806, 7.2925))
THYON = pc.ResortRef(pk=2, name="Thyon", names=("Thyon",))
SAAS_FEE = pc.ResortRef(
    pk=3, name="Saas-Fee", names=("Saas-Fee",), pin=(46.1081, 7.9277)
)
VERBIER = pc.ResortRef(
    pk=4,
    name="Verbier",
    names=("Verbier",),
    pin=(46.0961, 7.2286),
    points=(("Le Châble", 46.0820, 7.2120),),
)
RESORTS = [NENDAZ, THYON, SAAS_FEE, VERBIER]


class TestMatchScore:
    """How sure we are a candidate is already one of our resorts."""

    def test_haute_nendaz_is_left_out(self) -> None:
        """It contains Nendaz and sits by its pin: 90+."""
        match = pc.match_score("Haute-Nendaz", [], (46.1830, 7.2930), RESORTS)
        assert match.score >= 90
        assert match.resort_pk == NENDAZ.pk
        assert pc.band(match.score) == "MATCHED"
        assert match.reason.startswith("'Haute-Nendaz' contains 'Nendaz', 0.3 km")

    def test_thyon_2000_is_capped_by_name_alone(self) -> None:
        """Thyon has no point, so the name decides, at most 80."""
        match = pc.match_score("Thyon 2000", [], (46.1697, 7.3628), RESORTS)
        assert match.score <= pc.NO_POINT_CAP
        assert match.resort_pk == THYON.pk
        assert pc.band(match.score) == "LIKELY"
        assert "Thyon has no point to compare" in match.reason

    def test_an_exact_name_with_no_point_scores_the_cap(self) -> None:
        """Even the same name scores no more than 80 without a point."""
        match = pc.match_score("Thyon", [], (46.0, 7.0), [THYON])
        assert match.score == pc.NO_POINT_CAP

    def test_saas_almagell_is_possible(self) -> None:
        """It shares 'Saas' and is 2.9 km from the Saas-Fee pin."""
        match = pc.match_score("Saas-Almagell", [], (46.0937, 7.9590), RESORTS)
        assert pc.band(match.score) == "POSSIBLE"
        assert match.resort_pk == SAAS_FEE.pk
        assert match.reason == "Shares 'Saas', 2.9 km from the Saas-Fee pin"

    def test_le_chable_is_possible(self) -> None:
        """No shared name, but beside a Verbier point."""
        match = pc.match_score("Le Châble", [], (46.0794, 7.2108), RESORTS)
        assert pc.band(match.score) == "POSSIBLE"
        assert match.resort_pk == VERBIER.pk
        assert match.reason == "0.3 km from Verbier's Le Châble point"

    def test_mayens_de_riddes_is_new(self) -> None:
        """No name in common and no resort within 5 km."""
        match = pc.match_score("Mayens-de-Riddes", [], (46.1600, 7.2280), RESORTS)
        assert pc.band(match.score) == "NEW"
        assert match == pc.Match(0, None, "")

    def test_an_alternate_name_matches_too(self) -> None:
        """St. Anton's alternate is the resort's name."""
        anton = pc.ResortRef(
            pk=9,
            name="St. Anton am Arlberg",
            names=("St. Anton am Arlberg",),
            pin=(47.1296, 10.2682),
        )
        match = pc.match_score(
            "St. Anton", ["Sankt Anton am Arlberg"], (47.1290, 10.2680), [anton]
        )
        assert match.score >= 90

    def test_a_namesake_far_away_is_only_possible(self) -> None:
        """The same name 40 km from the pin is a different village, probably."""
        match = pc.match_score("Nendaz", [], (46.5, 7.6), [NENDAZ])
        assert match.score == 50
        assert match.reason == "Same name as Nendaz, but 42.6 km away"

    @pytest.mark.parametrize(
        ("score", "expected"),
        [
            (100, "MATCHED"),
            (90, "MATCHED"),
            (89, "LIKELY"),
            (60, "LIKELY"),
            (59, "POSSIBLE"),
            (25, "POSSIBLE"),
            (24, "NEW"),
            (0, "NEW"),
        ],
    )
    def test_band_edges(self, score: int, expected: str) -> None:
        """90+ out, 60–89 Likely, 25–59 Possible, below 25 new."""
        assert pc.band(score) == expected


class TestNameRelation:
    """Exact, containment and a shared word."""

    @pytest.mark.parametrize(
        ("candidate", "resort", "relation"),
        [
            ("St. Anton", "Sankt Anton", "exact"),
            ("Le Châble", "le chable", "exact"),
            ("Haute-Nendaz", "Nendaz", "contains"),
            ("Nendaz", "Haute-Nendaz", "contains"),
            ("Saas-Almagell", "Saas-Fee", "shares"),
            ("St. Moritz", "St. Anton", None),
            ("Les Agettes", "Les Collons", None),
            ("Thyon 2000", "Veysonnaz 2000", None),
        ],
    )
    def test_relations(self, candidate: str, resort: str, relation: str | None) -> None:
        """Saints, stop words and numbers identify nothing on their own."""
        assert pc.name_relation(candidate, resort)[0] == relation


@pytest.mark.django_db
class TestLoadResortRefs:
    """The live resorts, their names and points, in two queries."""

    def test_reads_names_pins_and_points(self, django_assert_num_queries: Any) -> None:
        """A resort's ``name_alt`` and its linked points are read with it."""
        resort = ResortFactory.create(
            name="Verbier",
            name_alt="4 Vallées / Le Châble",
            latitude=46.1,
            longitude=7.2,
        )
        ResortLocationFactory.create(
            resort=resort,
            location=LocationFactory.create(
                name="Médran", latitude=46.09, longitude=7.23
            ),
        )
        ResortFactory.create(name="Thyon", latitude=None, longitude=None)

        with django_assert_num_queries(2):
            refs = {ref.name: ref for ref in pc.load_resort_refs()}

        assert refs["Verbier"].names == ("Verbier", "4 Vallées", "Le Châble")
        assert refs["Verbier"].pin == (46.1, 7.2)
        assert refs["Verbier"].points == (("Médran", 46.09, 7.23),)
        assert refs["Thyon"].has_point is False
