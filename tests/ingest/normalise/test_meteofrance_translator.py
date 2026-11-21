"""
tests/bulletins/services/test_meteofrance_translator.py — Tests for the DPBRA XML translator.

Covers:
  - parse_dpbra_xml: two-band and single-band danger ratings, avalanche
    problems, tendency, custom data, UTC conversion, bulletinID format.
  - MeteoFranceDelegatedRegionError raised for non-BULLETINS_NEIGE_AVALANCHE root.
  - MeteoFranceTranslationError for missing required elements and invalid values
    (a malformed elevation split, an unknown SAT code).
  - Synthetic-XML edge cases: <TEXTE> fallbacks for the problem prose and the
    activity comment, J+2 tendency / j2Outlook omission, malformed snow-cover
    levels skipped.
  - Internal helpers: _parse_local_to_utc, _parse_local_date, _parse_plus_one_day,
    _aspects_from_pente, _elevation_from_prose, _evolution_from_levels.
  - format_comment_as_html: empty input, paragraphs, headings, bullets, escaping.
  - End-to-end HTML output via parse_dpbra_xml against sample XML files.
  - Bleach allowlist sanity: formatter output survives snowdesk_html unchanged.
  - The 2026-11-20 samples from the moved endpoint (SNOW-1534) translate,
    with danger levels exactly as the XML gives them.

All tests are pure (no database, no network): XML bytes are either
constructed inline or loaded from the committed sample data directory.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET  # noqa: S405
from pathlib import Path

import pytest

from apps.ingest.normalise.day_rating import NO_RATING, rate_render_model
from apps.ingest.normalise.meteofrance.translator import (
    MeteoFranceDelegatedRegionError,
    MeteoFranceTranslationError,
    _aspects_from_pente,
    _elevation_from_prose,
    _evolution_from_levels,
    _parse_local_date,
    _parse_local_to_utc,
    _parse_plus_one_day,
    format_comment_as_html,
    parse_dpbra_xml,
)
from apps.ingest.normalise.render_model import build_render_model

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SAMPLE_DIR = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "docs"
    / "research"
    / "meteofrance"
    / "bulletins-2026-05-18"
)


def _sample(filename: str) -> bytes:
    """Load a sample DPBRA XML file from the research directory."""
    return (_SAMPLE_DIR / filename).read_bytes()


def _minimal_dpbra(
    massif_id: int = 1,
    massif_name: str = "TestMassif",
    risque1: int = 2,
    risque2: str = "",
    altitude: str = "",
    risque_maxi_j2: int = 2,
    date_bulletin: str = "2026-05-17T16:00:00",
    date_validite: str = "2026-05-18T18:00:00",
    date_diffusion: str = "2026-05-17T16:02:00",
) -> bytes:
    """
    Build a minimal valid DPBRA XML document for unit-testing edge cases.

    Only the sections that ``parse_dpbra_xml`` strictly requires are
    included. SAT codes default to 4 (wet_snow) for a single problem.
    """
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<BULLETINS_NEIGE_AVALANCHE ID="{massif_id}" MASSIF="{massif_name}"
    DATEBULLETIN="{date_bulletin}"
    DATEECHEANCE="{date_validite}"
    DATEVALIDITE="{date_validite}"
    DATEDIFFUSION="{date_diffusion}"
    AMENDEMENT="false">
  <CARTOUCHERISQUE>
    <RISQUE RISQUE1="{risque1}" ALTITUDE="{altitude}" RISQUE2="{risque2}"
            RISQUEMAXI="{risque1}" RISQUEMAXIJ2="{risque_maxi_j2}"
            DATE_RISQUE_J2="2026-05-19T00:00:00"/>
    <PENTE NE="false" E="false" SE="false" S="false"
           SW="false" W="false" NW="false" N="false"/>
    <ACCIDENTEL/>
    <NATUREL/>
  </CARTOUCHERISQUE>
  <STABILITE>
    <SitAvalTyp SAT1="4" SAT2=""/>
    <TITRE/>
    <TEXTESANSTITRE/>
    <TEXTE/>
  </STABILITE>
  <QUALITE><TEXTE/></QUALITE>
</BULLETINS_NEIGE_AVALANCHE>""".encode()


_DEFAULT_RISQUE = (
    '<RISQUE RISQUE1="2" ALTITUDE="" RISQUE2="" RISQUEMAXI="2" '
    'RISQUEMAXIJ2="2" DATE_RISQUE_J2="2026-05-19T00:00:00"/>'
)
_DEFAULT_STABILITE = (
    '<STABILITE><SitAvalTyp SAT1="4" SAT2=""/><TITRE/>'
    "<TEXTESANSTITRE/><TEXTE/></STABILITE>"
)


def _dpbra_from_parts(
    risque: str = _DEFAULT_RISQUE,
    stabilite: str = _DEFAULT_STABILITE,
    extra: str = "",
) -> bytes:
    """
    Build a DPBRA XML document from raw ``<RISQUE>`` / ``<STABILITE>`` fragments.

    Unlike ``_minimal_dpbra``, the caller supplies the fragments verbatim, so
    a test can drop an element or set an attribute to a value the typed
    helper cannot express (a non-integer, an out-of-range code). ``extra`` is
    appended inside the root, after ``<STABILITE>`` (e.g. ``<ENNEIGEMENT>``).
    """
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<BULLETINS_NEIGE_AVALANCHE ID="1" MASSIF="TestMassif"
    DATEBULLETIN="2026-05-17T16:00:00"
    DATEECHEANCE="2026-05-18T18:00:00"
    DATEVALIDITE="2026-05-18T18:00:00"
    DATEDIFFUSION="2026-05-17T16:02:00"
    AMENDEMENT="false">
  <CARTOUCHERISQUE>
    {risque}
    <PENTE NE="false" E="false" SE="false" S="false"
           SW="false" W="false" NW="false" N="false"/>
    <ACCIDENTEL/>
    <NATUREL/>
  </CARTOUCHERISQUE>
  {stabilite}
  {extra}
  <QUALITE><TEXTE/></QUALITE>
</BULLETINS_NEIGE_AVALANCHE>""".encode()


# ---------------------------------------------------------------------------
# _parse_local_to_utc
# ---------------------------------------------------------------------------


class TestParseLocalToUtc:
    """_parse_local_to_utc converts Paris local-time strings to UTC Z strings."""

    def test_standard_datetime_converts_to_utc(self) -> None:
        """A standard Paris datetime converts correctly to UTC."""
        # 2026-01-01T12:00:00 Paris = 2026-01-01T11:00:00Z (UTC+1 in winter)
        result = _parse_local_to_utc("2026-01-01T12:00:00")
        assert result == "2026-01-01T11:00:00Z"

    def test_summer_time_converts_to_utc(self) -> None:
        """A Paris summer datetime (UTC+2) converts correctly to UTC."""
        # 2026-05-18T16:00:00 Paris = 2026-05-18T14:00:00Z (UTC+2 in summer)
        result = _parse_local_to_utc("2026-05-18T16:00:00")
        assert result == "2026-05-18T14:00:00Z"

    def test_result_ends_with_z(self) -> None:
        """The output always ends with Z (not +00:00)."""
        result = _parse_local_to_utc("2026-05-17T16:00:00")
        assert result.endswith("Z")

    def test_raises_on_invalid_string(self) -> None:
        """A non-datetime string raises MeteoFranceTranslationError."""
        with pytest.raises(MeteoFranceTranslationError, match="Cannot parse datetime"):
            _parse_local_to_utc("not-a-date")


# ---------------------------------------------------------------------------
# _parse_local_date
# ---------------------------------------------------------------------------


class TestParseLocalDate:
    """_parse_local_date extracts the Paris-local calendar date."""

    def test_extracts_date(self) -> None:
        """A valid datetime string returns the local date component."""
        from datetime import date

        result = _parse_local_date("2026-05-18T00:00:00")
        assert result == date(2026, 5, 18)

    def test_raises_on_invalid_string(self) -> None:
        """An invalid string raises MeteoFranceTranslationError."""
        with pytest.raises(MeteoFranceTranslationError):
            _parse_local_date("bad")


# ---------------------------------------------------------------------------
# _parse_plus_one_day
# ---------------------------------------------------------------------------


class TestParsePlusOneDay:
    """_parse_plus_one_day advances a Paris datetime by one calendar day."""

    def test_advances_by_one_day(self) -> None:
        """Result is one calendar day later than the input, in UTC."""
        result = _parse_plus_one_day("2026-05-18T00:00:00")
        # 2026-05-19T00:00:00 Paris CEST (UTC+2) = 2026-05-18T22:00:00Z
        assert result == "2026-05-18T22:00:00Z"

    def test_raises_on_invalid_string(self) -> None:
        """An invalid string raises MeteoFranceTranslationError."""
        with pytest.raises(MeteoFranceTranslationError):
            _parse_plus_one_day("garbage")


# ---------------------------------------------------------------------------
# _aspects_from_pente
# ---------------------------------------------------------------------------


class TestAspectsFromPente:
    """_aspects_from_pente extracts aspects from a <PENTE> element."""

    def test_returns_true_aspects_only(self) -> None:
        """Only compass attributes with value 'true' are returned."""
        xml = '<PENTE NE="true" E="false" SE="true" S="false" SW="false" W="false" NW="false" N="true"/>'
        el = ET.fromstring(xml)  # noqa: S314
        result = _aspects_from_pente(el)
        assert sorted(result) == ["N", "NE", "SE"]

    def test_empty_when_all_false(self) -> None:
        """All-false rose returns an empty list."""
        xml = '<PENTE NE="false" E="false" SE="false" S="false" SW="false" W="false" NW="false" N="false"/>'
        el = ET.fromstring(xml)  # noqa: S314
        assert _aspects_from_pente(el) == []

    def test_all_aspects_when_all_true(self) -> None:
        """All-true rose returns all 8 CAAML compass tokens."""
        xml = '<PENTE NE="true" E="true" SE="true" S="true" SW="true" W="true" NW="true" N="true"/>'
        el = ET.fromstring(xml)  # noqa: S314
        assert len(_aspects_from_pente(el)) == 8


# ---------------------------------------------------------------------------
# _elevation_from_prose
# ---------------------------------------------------------------------------


class TestElevationFromProse:
    """_elevation_from_prose parses French altitude-range phrases."""

    def test_au_dessus_returns_lower_bound(self) -> None:
        """'Au-dessus de 2400 m' → lowerBound: '2400'."""
        result = _elevation_from_prose("Au-dessus de 2400 m", None)
        assert result == {"lowerBound": "2400"}

    def test_en_dessous_returns_upper_bound(self) -> None:
        """'En dessous de 1800 m' → upperBound: '1800'."""
        result = _elevation_from_prose("En dessous de 1800 m", None)
        assert result == {"upperBound": "1800"}

    def test_entre_returns_both_bounds(self) -> None:
        """'Entre 1800 et 2400 m' → lowerBound + upperBound."""
        result = _elevation_from_prose("Entre 1800 et 2400 m", None)
        assert result == {"lowerBound": "1800", "upperBound": "2400"}

    def test_falls_back_to_bulletin_split(self) -> None:
        """No match in prose → falls back to bulletin-wide split as lowerBound."""
        result = _elevation_from_prose("texte sans altitude", 2200)
        assert result == {"lowerBound": "2200"}

    def test_returns_none_when_no_data(self) -> None:
        """No prose match and no bulletin split → None."""
        assert _elevation_from_prose(None, None) is None

    def test_prose_beats_bulletin_split(self) -> None:
        """Prose match overrides the bulletin split fallback."""
        result = _elevation_from_prose(
            "Au-dessus de 1600 m dans les versants nord", 2400
        )
        assert result == {"lowerBound": "1600"}


# ---------------------------------------------------------------------------
# _evolution_from_levels
# ---------------------------------------------------------------------------


class TestEvolutionFromLevels:
    """_evolution_from_levels derives tendency from danger level comparison."""

    def test_higher_tomorrow_is_increasing(self) -> None:
        """Tomorrow > today → 'increasing'."""
        assert _evolution_from_levels(2, 3) == "increasing"

    def test_lower_tomorrow_is_decreasing(self) -> None:
        """Tomorrow < today → 'decreasing'."""
        assert _evolution_from_levels(3, 2) == "decreasing"

    def test_same_levels_is_steady(self) -> None:
        """Same level → 'steady'."""
        assert _evolution_from_levels(2, 2) == "steady"


# ---------------------------------------------------------------------------
# parse_dpbra_xml — delegated region
# ---------------------------------------------------------------------------


class TestParseDpbraXmlDelegated:
    """parse_dpbra_xml raises MeteoFranceDelegatedRegionError for delegation docs."""

    def test_real_andorre_sample(self) -> None:
        """The real massif-071 delegation XML triggers the delegated error."""
        xml_bytes = _sample("massif-071.xml")
        with pytest.raises(MeteoFranceDelegatedRegionError):
            parse_dpbra_xml(xml_bytes)

    def test_any_non_bna_root_tag(self) -> None:
        """Any root element other than BULLETINS_NEIGE_AVALANCHE is delegated."""
        xml_bytes = (
            b"<?xml version='1.0'?><delegation><text>foreign</text></delegation>"
        )
        with pytest.raises(MeteoFranceDelegatedRegionError):
            parse_dpbra_xml(xml_bytes)


# ---------------------------------------------------------------------------
# parse_dpbra_xml — parse errors
# ---------------------------------------------------------------------------


class TestParseDpbraXmlErrors:
    """parse_dpbra_xml raises MeteoFranceTranslationError for bad input."""

    def test_raises_on_invalid_xml(self) -> None:
        """Malformed XML raises MeteoFranceTranslationError."""
        with pytest.raises(MeteoFranceTranslationError, match="XML parse error"):
            parse_dpbra_xml(b"<not valid xml<<")

    def test_raises_on_missing_cartoucherisque(self) -> None:
        """Missing <CARTOUCHERISQUE> raises MeteoFranceTranslationError."""
        xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<BULLETINS_NEIGE_AVALANCHE ID="1" MASSIF="X"
    DATEBULLETIN="2026-05-17T16:00:00"
    DATEECHEANCE="2026-05-18T18:00:00"
    DATEVALIDITE="2026-05-18T18:00:00"
    DATEDIFFUSION="2026-05-17T16:02:00"
    AMENDEMENT="false"/>"""
        with pytest.raises(MeteoFranceTranslationError, match="CARTOUCHERISQUE"):
            parse_dpbra_xml(xml_bytes)

    def test_raises_on_invalid_risque_level(self) -> None:
        """An out-of-range RISQUE1 value raises MeteoFranceTranslationError."""
        xml_bytes = _minimal_dpbra(risque1=9)
        with pytest.raises(MeteoFranceTranslationError, match="out of range"):
            parse_dpbra_xml(xml_bytes)


# ---------------------------------------------------------------------------
# parse_dpbra_xml — two-band bulletin (massif-001, 2026-05-18)
# ---------------------------------------------------------------------------


class TestParseTwoBandBulletin:
    """parse_dpbra_xml correctly handles the two-band massif-001 sample."""

    @pytest.fixture()
    def result(self) -> dict:
        """Parse the massif-001 sample once and return the CAAML dict."""
        return parse_dpbra_xml(_sample("massif-001.xml"))

    def test_bulletin_id_format(self, result: dict) -> None:
        """bulletinID is 'FR-{NN}-{covered date}-{@DATEDIFFUSION as UTC}'.

        The publication stamp is what separates the two issues Météo-France
        publishes for one massif-day; without it they collided and the second
        was silently skipped (SNOW-559).  Here @DATEDIFFUSION is
        2026-05-17T16:02:00 Paris (CEST) → 14:02:00Z.
        """
        assert result["bulletinID"] == "FR-01-2026-05-18-20260517140200"

    def test_lang_is_fr(self, result: dict) -> None:
        """Language is always 'fr' for MeteoFrance bulletins."""
        assert result["lang"] == "fr"

    def test_valid_time_start_in_utc(self, result: dict) -> None:
        """validTime.startTime is a UTC Z-string."""
        start = result["validTime"]["startTime"]
        assert start.endswith("Z")
        # 2026-05-17T16:00:00 Paris CEST (UTC+2) → 14:00:00Z
        assert start == "2026-05-17T14:00:00Z"

    def test_valid_time_end_in_utc(self, result: dict) -> None:
        """validTime.endTime is a UTC Z-string."""
        end = result["validTime"]["endTime"]
        assert end.endswith("Z")

    def test_two_danger_ratings(self, result: dict) -> None:
        """Two dangerRatings are returned for a two-band bulletin."""
        ratings = result["dangerRatings"]
        assert len(ratings) == 2

    def test_lower_band_danger(self, result: dict) -> None:
        """The first rating (below split) uses RISQUE1 ('low') with upperBound."""
        lower = result["dangerRatings"][0]
        assert lower["mainValue"] == "low"
        assert lower["elevation"] == {"upperBound": "2400"}

    def test_upper_band_danger(self, result: dict) -> None:
        """The second rating (above split) uses RISQUE2 ('moderate') with lowerBound."""
        upper = result["dangerRatings"][1]
        assert upper["mainValue"] == "moderate"
        assert upper["elevation"] == {"lowerBound": "2400"}

    def test_regions_list(self, result: dict) -> None:
        """Regions list has exactly one entry with regionID 'FR-01'."""
        regions = result["regions"]
        assert len(regions) == 1
        assert regions[0]["regionID"] == "FR-01"
        assert regions[0]["name"] == "Chablais"

    def test_avalanche_problems_present(self, result: dict) -> None:
        """At least one avalanche problem is extracted."""
        assert len(result["avalancheProblems"]) >= 1

    def test_problem_has_problem_type(self, result: dict) -> None:
        """Each avalanche problem has a problemType field."""
        for problem in result["avalancheProblems"]:
            assert "problemType" in problem

    def test_tendency_present(self, result: dict) -> None:
        """Tendency list is present with at least one entry."""
        assert "tendency" in result
        tendency = result["tendency"]
        assert isinstance(tendency, list)
        assert len(tendency) >= 1
        assert "tendencyType" in tendency[0]
        assert "validTime" in tendency[0]

    def test_custom_data_mf_present(self, result: dict) -> None:
        """customData.MF is populated with the mfInternalId."""
        mf = result["customData"]["MF"]
        assert mf["mfInternalId"] == 1
        assert mf["amendment"] is False

    def test_custom_data_j2_outlook(self, result: dict) -> None:
        """customData.MF.j2Outlook is populated when RISQUEMAXIJ2 is present."""
        j2 = result["customData"]["MF"]["j2Outlook"]
        assert j2 is not None
        assert "maxDanger" in j2


# ---------------------------------------------------------------------------
# parse_dpbra_xml — single-band bulletin (massif-064, 2026-05-18)
# ---------------------------------------------------------------------------


class TestParseSingleBandBulletin:
    """parse_dpbra_xml correctly handles the single-band massif-064 sample."""

    @pytest.fixture()
    def result(self) -> dict:
        """Parse the massif-064 sample once and return the CAAML dict."""
        return parse_dpbra_xml(_sample("massif-064.xml"))

    def test_bulletin_id_format(self, result: dict) -> None:
        """bulletinID follows FR-{NN}-{YYYY-MM-DD} format."""
        assert result["bulletinID"].startswith("FR-64-")

    def test_single_danger_rating(self, result: dict) -> None:
        """One dangerRating returned for a single-band bulletin."""
        ratings = result["dangerRatings"]
        assert len(ratings) == 1

    def test_single_rating_has_no_elevation(self, result: dict) -> None:
        """Single-band rating has no elevation key."""
        rating = result["dangerRatings"][0]
        assert "elevation" not in rating

    def test_danger_level_low(self, result: dict) -> None:
        """Massif-064 on 2026-05-18 has danger level 'low' (RISQUE1=1)."""
        assert result["dangerRatings"][0]["mainValue"] == "low"


# ---------------------------------------------------------------------------
# parse_dpbra_xml — minimal synthetic XMLs
# ---------------------------------------------------------------------------


class TestParseSyntheticBulletin:
    """parse_dpbra_xml edge-cases tested with synthetically constructed XML."""

    def test_amendment_flag_reflected_as_unscheduled(self) -> None:
        """@AMENDEMENT="true" sets unscheduled=True in the output."""
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<BULLETINS_NEIGE_AVALANCHE ID="5" MASSIF="Belledonne"
    DATEBULLETIN="2026-05-17T16:00:00"
    DATEECHEANCE="2026-05-18T18:00:00"
    DATEVALIDITE="2026-05-18T18:00:00"
    DATEDIFFUSION="2026-05-17T16:02:00"
    AMENDEMENT="true">
  <CARTOUCHERISQUE>
    <RISQUE RISQUE1="2" ALTITUDE="" RISQUE2=""
            RISQUEMAXI="2" RISQUEMAXIJ2="2"
            DATE_RISQUE_J2="2026-05-19T00:00:00"/>
    <PENTE NE="false" E="false" SE="false" S="false"
           SW="false" W="false" NW="false" N="false"/>
  </CARTOUCHERISQUE>
</BULLETINS_NEIGE_AVALANCHE>"""
        result = parse_dpbra_xml(xml)
        assert result["unscheduled"] is True

    def test_non_amendment_bulletin_is_scheduled(self) -> None:
        """@AMENDEMENT="false" sets unscheduled=False."""
        result = parse_dpbra_xml(_minimal_dpbra())
        assert result["unscheduled"] is False

    def test_tendency_steady_when_same_level(self) -> None:
        """RISQUEMAXIJ2 == RISQUE1 → tendencyType 'steady' in tendency list."""
        result = parse_dpbra_xml(_minimal_dpbra(risque1=2, risque_maxi_j2=2))
        tendency = result["tendency"]
        assert isinstance(tendency, list)
        assert tendency[0]["tendencyType"] == "steady"

    def test_tendency_increasing_when_j2_higher(self) -> None:
        """RISQUEMAXIJ2 > RISQUE1 → tendencyType 'increasing'."""
        result = parse_dpbra_xml(_minimal_dpbra(risque1=2, risque_maxi_j2=3))
        assert result["tendency"][0]["tendencyType"] == "increasing"

    def test_tendency_decreasing_when_j2_lower(self) -> None:
        """RISQUEMAXIJ2 < RISQUE1 → tendencyType 'decreasing'."""
        result = parse_dpbra_xml(_minimal_dpbra(risque1=3, risque_maxi_j2=2))
        assert result["tendency"][0]["tendencyType"] == "decreasing"

    # -- No rating (RISQUE="-1") ------------------------------------------

    def test_risque1_minus_one_is_no_rating(self) -> None:
        """RISQUE1="-1" (Queyras, 4 December 2025) translates to no_rating."""
        result = parse_dpbra_xml(_minimal_dpbra(risque1=-1, risque_maxi_j2=2))
        assert result["dangerRatings"] == [
            {"mainValue": "no_rating", "validTimePeriod": "all_day"}
        ]

    def test_risque1_minus_one_suppresses_tendency(self) -> None:
        """With no rating today, J+2 has nothing to compare with: no tendency."""
        result = parse_dpbra_xml(_minimal_dpbra(risque1=-1, risque_maxi_j2=2))
        assert result["tendency"] == []

    def test_risque1_minus_one_renders_as_an_unrated_day(self) -> None:
        """The no_rating bulletin builds a render model and its day is unrated."""
        caaml = parse_dpbra_xml(_minimal_dpbra(risque1=-1))
        render_model = build_render_model(caaml)
        assert render_model["danger"]["key"] == NO_RATING
        rating = rate_render_model(render_model, caaml["bulletinID"])
        assert rating["min_rating"] == rating["max_rating"] == NO_RATING
        assert rating["rated"] is False

    def test_risque2_minus_one_is_no_rating(self) -> None:
        """RISQUE2="-1" gives the upper band no_rating and keeps the lower one."""
        result = parse_dpbra_xml(
            _minimal_dpbra(risque1=2, risque2="-1", altitude="2200")
        )
        assert [r["mainValue"] for r in result["dangerRatings"]] == [
            "moderate",
            "no_rating",
        ]
        assert result["tendency"][0]["tendencyType"] == "steady"

    def test_bulletin_id_uses_paris_local_date(self) -> None:
        """bulletinID date component uses Europe/Paris calendar day from DATEVALIDITE.

        At 2026-01-01T01:00:00 CET (UTC+1) the Paris local date is 2026-01-01;
        the corresponding UTC instant is 2025-12-31T23:00:00Z — but the
        bulletinID must use the Paris date, not the UTC date.
        """
        result = parse_dpbra_xml(
            _minimal_dpbra(
                date_validite="2026-01-01T01:00:00",
                date_bulletin="2025-12-31T16:00:00",
            )
        )
        bid = result["bulletinID"]
        # Format: FR-01-YYYY-MM-DD — must use Paris local date 2026-01-01
        assert "-2026-01-01" in bid

    # -- Elevation split --------------------------------------------------

    @pytest.mark.parametrize(
        ("altitude", "risque2", "message"),
        [
            ("deux mille", "3", "Non-integer ALTITUDE"),
            ("2200", "fort", "Non-integer RISQUE2"),
            ("2200", "7", "RISQUE2=7 out of range"),
        ],
    )
    def test_malformed_elevation_split_raises(
        self, altitude: str, risque2: str, message: str
    ) -> None:
        """A split whose ALTITUDE or RISQUE2 cannot be read is refused, not guessed."""
        risque = (
            f'<RISQUE RISQUE1="2" ALTITUDE="{altitude}" RISQUE2="{risque2}" '
            'RISQUEMAXI="3" RISQUEMAXIJ2="2" DATE_RISQUE_J2="2026-05-19T00:00:00"/>'
        )
        with pytest.raises(MeteoFranceTranslationError, match=message):
            parse_dpbra_xml(_dpbra_from_parts(risque=risque))

    # -- Problem prose (STABILITE) ----------------------------------------

    def test_problem_prose_falls_back_to_texte(self) -> None:
        """With no <TEXTESANSTITRE>, a problem's elevation is read from <TEXTE>."""
        stabilite = (
            '<STABILITE><SitAvalTyp SAT1="4" SAT2=""/><TITRE/>'
            "<TEXTE>Au-dessus de 2400 m, plaques friables.</TEXTE></STABILITE>"
        )
        result = parse_dpbra_xml(_dpbra_from_parts(stabilite=stabilite))
        assert result["avalancheProblems"][0]["elevation"] == {"lowerBound": "2400"}

    def test_activity_comment_strips_titre_prefix_from_texte(self) -> None:
        """A <TITRE> that opens <TEXTE> is not repeated in the activity comment."""
        stabilite = (
            '<STABILITE><SitAvalTyp SAT1="4" SAT2=""/>'
            "<TITRE>Risque faible</TITRE>"
            "<TEXTE>Risque faible\nLa neige est stable.</TEXTE></STABILITE>"
        )
        result = parse_dpbra_xml(_dpbra_from_parts(stabilite=stabilite))
        assert result["avalancheActivity"]["comment"] == "<p>La neige est stable.</p>"

    def test_activity_comment_keeps_texte_when_titre_is_not_a_prefix(self) -> None:
        """A <TITRE> that does not open <TEXTE> leaves the comment whole."""
        stabilite = (
            '<STABILITE><SitAvalTyp SAT1="4" SAT2=""/>'
            "<TITRE>Autre titre</TITRE>"
            "<TEXTE>Risque faible\nLa neige est stable.</TEXTE></STABILITE>"
        )
        result = parse_dpbra_xml(_dpbra_from_parts(stabilite=stabilite))
        assert result["avalancheActivity"]["comment"] == (
            "<p>Risque faible</p><p>La neige est stable.</p>"
        )

    def test_missing_sitavaltyp_yields_no_problems(self) -> None:
        """A <STABILITE> with no <SitAvalTyp> publishes no avalanche problems."""
        stabilite = "<STABILITE><TITRE/><TEXTESANSTITRE/><TEXTE/></STABILITE>"
        result = parse_dpbra_xml(_dpbra_from_parts(stabilite=stabilite))
        assert result["avalancheProblems"] == []

    @pytest.mark.parametrize(
        ("sat1", "message"),
        [
            ("neige", "Non-integer SAT1='neige'"),
            ("9", "SAT1=9 is outside the known SAT vocabulary"),
        ],
    )
    def test_unknown_sat_code_raises(self, sat1: str, message: str) -> None:
        """A SAT code that maps to no EAWS problem type is refused, not dropped."""
        stabilite = (
            f'<STABILITE><SitAvalTyp SAT1="{sat1}" SAT2=""/><TITRE/>'
            "<TEXTESANSTITRE/><TEXTE/></STABILITE>"
        )
        with pytest.raises(MeteoFranceTranslationError, match=message):
            parse_dpbra_xml(_dpbra_from_parts(stabilite=stabilite))

    # -- J+2 tendency and customData.MF.j2Outlook --------------------------

    @pytest.mark.parametrize(
        "risque",
        [
            '<RISQUE RISQUE1="2" ALTITUDE="" RISQUE2="" RISQUEMAXI="2" '
            'DATE_RISQUE_J2="2026-05-19T00:00:00"/>',
            '<RISQUE RISQUE1="2" ALTITUDE="" RISQUE2="" RISQUEMAXI="2" '
            'RISQUEMAXIJ2="2"/>',
        ],
        ids=["no-risquemaxij2", "no-date-risque-j2"],
    )
    def test_absent_j2_field_yields_no_tendency(self, risque: str) -> None:
        """Without both J+2 attributes there is no tendency and no j2Outlook."""
        result = parse_dpbra_xml(_dpbra_from_parts(risque=risque))
        assert result["tendency"] == []
        assert result["customData"]["MF"]["j2Outlook"] is None

    def test_non_integer_risquemaxij2_yields_no_tendency_or_outlook(self) -> None:
        """A non-integer RISQUEMAXIJ2 drops the tendency and the j2Outlook."""
        risque = (
            '<RISQUE RISQUE1="2" ALTITUDE="" RISQUE2="" RISQUEMAXI="2" '
            'RISQUEMAXIJ2="?" DATE_RISQUE_J2="2026-05-19T00:00:00"/>'
        )
        result = parse_dpbra_xml(_dpbra_from_parts(risque=risque))
        assert result["tendency"] == []
        assert result["customData"]["MF"]["j2Outlook"] is None

    def test_unparseable_j2_date_yields_no_tendency_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An unparseable DATE_RISQUE_J2 omits the tendency and says so in the log."""
        risque = (
            '<RISQUE RISQUE1="2" ALTITUDE="" RISQUE2="" RISQUEMAXI="2" '
            'RISQUEMAXIJ2="3" DATE_RISQUE_J2="demain"/>'
        )
        with caplog.at_level(
            "ERROR", logger="apps.ingest.normalise.meteofrance.translator"
        ):
            result = parse_dpbra_xml(_dpbra_from_parts(risque=risque))
        assert result["tendency"] == []
        assert "Could not parse DATE_RISQUE_J2='demain'" in caplog.text

    # -- Snow cover (customData.MF.snowCover) ------------------------------

    def test_malformed_snow_cover_level_is_skipped(self) -> None:
        """A <NIVEAU> with a non-integer depth is dropped; the others survive."""
        enneigement = (
            '<ENNEIGEMENT LimiteNord="1200" LimiteSud="1500" DATE="2026-05-17">'
            '<NIVEAU ALTI="1000" N="10" S="5"/>'
            '<NIVEAU ALTI="2000" N="beaucoup" S="40"/>'
            '<NIVEAU ALTI="3000" N="120" S="90"/>'
            "</ENNEIGEMENT>"
        )
        result = parse_dpbra_xml(_dpbra_from_parts(extra=enneigement))
        assert result["customData"]["MF"]["snowCover"]["depthsCm"] == [
            {"altitudeM": 1000, "north": 10, "south": 5},
            {"altitudeM": 3000, "north": 120, "south": 90},
        ]


# ---------------------------------------------------------------------------
# format_comment_as_html — direct unit tests
# ---------------------------------------------------------------------------


class TestFormatCommentAsHtml:
    """format_comment_as_html converts DPBRA plain-text prose to structural HTML."""

    def test_empty_string_returns_empty(self) -> None:
        """An empty string returns an empty string."""
        assert format_comment_as_html("") == ""

    def test_whitespace_only_returns_empty(self) -> None:
        """Whitespace-only input returns an empty string."""
        assert format_comment_as_html("   \n  \n  ") == ""

    def test_blank_lines_inside_and_after_bullet_list(self) -> None:
        r"""Blank lines the block split misses close a bullet list and are skipped.

        ``str.splitlines`` breaks on a bare ``\r`` while the blank-line block
        split matches only ``\n``, so ``\r\r`` reaches the body as an empty
        line: the first one ends the list, a second is skipped outright.
        """
        result = format_comment_as_html("* un\r* deux\r\r\rAprès la liste")
        assert result == "<ul><li>un</li><li>deux</li></ul><p>Après la liste</p>"

    def test_single_paragraph_no_heading(self) -> None:
        """A plain prose line with no colon becomes a single <p>."""
        result = format_comment_as_html("La neige est stable.")
        assert result == "<p>La neige est stable.</p>"

    def test_label_inline_body_becomes_heading_and_paragraph(self) -> None:
        """'Label : inline body' produces <h2>Label</h2><p>body</p>."""
        result = format_comment_as_html("Enneigement : Bon à toutes altitudes.")
        assert result == "<h2>Enneigement</h2><p>Bon à toutes altitudes.</p>"

    def test_label_body_on_next_line(self) -> None:
        r"""'Label :\nbody on next line' produces <h2>Label</h2><p>body</p>."""
        result = format_comment_as_html("Enneigement :\nBon à toutes altitudes.")
        assert result == "<h2>Enneigement</h2><p>Bon à toutes altitudes.</p>"

    def test_star_bullets_produce_ul(self) -> None:
        """Lines starting with '* ' become <ul><li> items."""
        text = "* Premier élément\n* Deuxième élément"
        result = format_comment_as_html(text)
        assert result == "<ul><li>Premier élément</li><li>Deuxième élément</li></ul>"

    def test_dash_bullets_produce_ul(self) -> None:
        """Lines starting with '- ' become <ul><li> items."""
        text = "- Premier élément\n- Deuxième élément"
        result = format_comment_as_html(text)
        assert result == "<ul><li>Premier élément</li><li>Deuxième élément</li></ul>"

    def test_mixed_prose_and_bullets(self) -> None:
        """Non-bullet lines become <p> and bullet lines become <ul><li>."""
        text = "Texte introductif.\n* Bullet un\n* Bullet deux"
        result = format_comment_as_html(text)
        assert "<p>Texte introductif.</p>" in result
        assert "<ul><li>Bullet un</li><li>Bullet deux</li></ul>" in result

    def test_two_heading_blocks(self) -> None:
        """Two blank-line-separated blocks each get their own <h2>."""
        text = "Section A :\nContenu A.\n\nSection B :\nContenu B."
        result = format_comment_as_html(text)
        assert "<h2>Section A</h2>" in result
        assert "<h2>Section B</h2>" in result
        assert "<p>Contenu A.</p>" in result
        assert "<p>Contenu B.</p>" in result

    def test_html_special_chars_escaped(self) -> None:
        """Characters < and & in prose are HTML-escaped."""
        result = format_comment_as_html("Altitude < 2000 m & au-dessus.")
        assert "&lt;" in result
        assert "&amp;" in result
        assert "<" not in result.replace("<p>", "").replace("</p>", "")

    def test_heading_text_escaped(self) -> None:
        """Special chars in the heading label are also HTML-escaped."""
        result = format_comment_as_html("Risque & neige : Contenu.")
        assert "<h2>Risque &amp; neige</h2>" in result

    def test_label_over_50_chars_not_treated_as_heading(self) -> None:
        """A pre-colon portion longer than 50 chars falls back to a <p>."""
        long_label = "A" * 51
        result = format_comment_as_html(f"{long_label} : contenu")
        assert "<h2>" not in result
        assert "<p>" in result

    def test_empty_inline_body_omits_paragraph(self) -> None:
        """'Label :' with nothing after the colon emits only <h2>, no empty <p>."""
        result = format_comment_as_html("Enneigement :\nDétails sur l'enneigement.")
        assert result.startswith("<h2>Enneigement</h2>")
        assert "<p>" in result

    def test_inline_body_after_colon_only_heading_no_empty_body(self) -> None:
        """'Label :' (colon only, nothing after) produces only the heading."""
        result = format_comment_as_html("Titre :")
        assert result == "<h2>Titre</h2>"


# ---------------------------------------------------------------------------
# End-to-end HTML output via parse_dpbra_xml (massif-001 sample)
# ---------------------------------------------------------------------------


class TestHtmlOutputEndToEnd:
    """parse_dpbra_xml emits HTML in comment fields when using real sample XML."""

    @pytest.fixture()
    def result(self) -> dict:
        """Parse massif-001 and return the CAAML dict."""
        return parse_dpbra_xml(_sample("massif-001.xml"))

    def test_snowpack_comment_starts_with_h2(self, result: dict) -> None:
        """snowpackStructure.comment begins with an <h2> heading."""
        comment = result["snowpackStructure"]["comment"]
        assert comment.startswith("<h2>")

    def test_snowpack_comment_contains_ul_and_li(self, result: dict) -> None:
        """snowpackStructure.comment contains <ul> and <li> for bullet lines."""
        comment = result["snowpackStructure"]["comment"]
        assert "<ul>" in comment
        assert "<li>" in comment

    def test_avalanche_activity_comment_contains_ul(self, result: dict) -> None:
        """avalancheActivity.comment contains <ul> for '* '-prefixed bullet lines."""
        comment = result["avalancheActivity"]["comment"]
        assert "<ul>" in comment

    def test_tendency_comment_is_nonempty_html(self, result: dict) -> None:
        """tendency[0].comment is a non-empty HTML string."""
        comment = result["tendency"][0]["comment"]
        assert comment
        assert "<" in comment

    def test_tendency_highlights_is_plain_text(self, result: dict) -> None:
        """tendency[0].highlights remains plain text (not HTML-formatted)."""
        highlights = result["tendency"][0]["highlights"]
        assert highlights
        assert "<" not in highlights


# ---------------------------------------------------------------------------
# Bleach allowlist sanity
# ---------------------------------------------------------------------------


class TestBleachAllowlistSanity:
    """Formatter output passes through snowdesk_html unchanged."""

    def test_formatter_output_survives_bleach(self) -> None:
        """HTML produced by format_comment_as_html is not stripped by bleach."""
        from apps.public.templatetags.snowdesk_html import snowdesk_html

        raw = (
            "Enneigement :\n"
            "* En dessous de 2000 m : neige récente.\n"
            "* Au-dessus de 2000 m : bon enneigement.\n\n"
            "État de la neige :\n"
            "La neige est stable en altitude."
        )
        html_output = format_comment_as_html(raw)
        sanitised = snowdesk_html(html_output)
        assert str(sanitised) == html_output


# ---------------------------------------------------------------------------
# Samples from the moved endpoint (SNOW-1534)
# ---------------------------------------------------------------------------

_SAMPLE_DIR_2026_11 = _SAMPLE_DIR.parent / "bulletins-2026-11-20"


class TestMovedEndpointSamples:
    """The XML the query-string endpoint serves translates as before.

    Fetched 2026-11-20 from ``/massif/BRA?id-massif={id}&format=xml``. The
    shape matches the 2026-05-18 samples except for a new ``RR24``
    attribute on ``NEIGE24H``, which the translator does not read.
    """

    @pytest.mark.parametrize(
        ("filename", "bulletin_id", "ratings", "problems"),
        [
            (
                "massif-001.xml",
                "FR-01-2026-11-20-20261119150400",
                [
                    ("moderate", {"upperBound": "2000"}),
                    ("considerable", {"lowerBound": "2000"}),
                ],
                ["new_snow"],
            ),
            (
                "massif-003.xml",
                "FR-03-2026-11-20-20261119150500",
                [
                    ("moderate", {"upperBound": "2000"}),
                    ("considerable", {"lowerBound": "2000"}),
                ],
                ["new_snow"],
            ),
            (
                "massif-007.xml",
                "FR-07-2026-11-20-20261119142700",
                [("low", None)],
                ["no_distinct_avalanche_problem"],
            ),
            (
                "massif-012.xml",
                "FR-12-2026-11-20-20261119142700",
                [
                    ("moderate", {"upperBound": "2600"}),
                    ("considerable", {"lowerBound": "2600"}),
                ],
                ["new_snow", "wind_slab"],
            ),
            (
                "massif-040.xml",
                "FR-40-2026-11-20-20261119150500",
                [("low", None)],
                ["no_distinct_avalanche_problem"],
            ),
        ],
    )
    def test_sample_translates(
        self,
        filename: str,
        bulletin_id: str,
        ratings: list[tuple[str, dict[str, str] | None]],
        problems: list[str],
    ) -> None:
        """bulletinID, danger levels and problems come straight from the XML.

        Météo-France sends no sub-level, so none appears (project rule:
        sub-levels follow the raw provider data).
        """
        result = parse_dpbra_xml((_SAMPLE_DIR_2026_11 / filename).read_bytes())
        assert result["bulletinID"] == bulletin_id
        assert [
            (rating["mainValue"], rating.get("elevation"))
            for rating in result["dangerRatings"]
        ] == ratings
        assert all("customData" not in rating for rating in result["dangerRatings"])
        assert [p["problemType"] for p in result["avalancheProblems"]] == problems
        assert result["validTime"]["endTime"] == "2026-11-20T17:00:00Z"
