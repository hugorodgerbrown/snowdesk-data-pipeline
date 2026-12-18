"""
apps/weather/services/climate_bands.py — Which climate band an avalanche region is in (SNOW-1690).

The weather page tells each day by **climate band**, not by country: the
Northern Alps (outer ranges facing north and west, where a north-westerly
flow piles snow up — Nordstau), the Inner Alps (valleys shielded on both
sides, drier, colder) and the Southern Alps (south of the main ridge, where
a southerly flow piles it up — Südstau). A storm crossing a border falls on
the same side of the ridge in both countries, so a band reads one weather
where a country reads two.

Every avalanche region we hold belongs to exactly one band. The mapping is
held here, in code, as a table from region-code prefix to band, reviewed by
hand (``docs/decisions/the-weather-page-summarises-by-climate-band.md``),
not as a model field: it changes only when someone rethinks it, and the
review is the diff.

**Longest prefix wins.** ``band_for`` tries the longest prefix in the table
that starts the code, so a sub-region entry (``AT-07-14``) overrides its
major region's (``AT-07``). Swiss codes nest by character (``CH-4`` →
``CH-41`` → ``CH-4115``), Austrian and Italian ones by segment
(``AT-07`` → ``AT-07-14`` → ``AT-07-14-01``). French micro-region codes do
**not** nest under their major region's (``FR-13`` Thabor is in ``FR-2``,
Alpes du Sud), so each French massif is listed by its own code and the
major entries only answer for the major and sub-region codes themselves.

An unknown code has no band; so has a grid point outside every region,
which the caller never looks up.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

NORTH = "north"
INNER = "inner"
SOUTH = "south"

# The bands in the order the page shows them.
BANDS: tuple[str, ...] = (NORTH, INNER, SOUTH)

BAND_NAMES: dict[str, str] = {
    NORTH: "Northern Alps",
    INNER: "Inner Alps",
    SOUTH: "Southern Alps",
}

# Region-code prefix → band. Longest prefix wins; see the module docstring.
PREFIXES: dict[str, str] = {
    # --- Switzerland (SLF), by major region, as agreed in SNOW-1690 ---
    "CH-1": NORTH,  # Western Prealps and Bernese Oberland
    "CH-2": NORTH,  # Central Prealps and Northern Alps, Gotthard included
    "CH-3": NORTH,  # Eastern Prealps
    "CH-4": INNER,  # Valais
    "CH-5": INNER,  # Northern and Central Grisons
    "CH-6": SOUTH,  # Ticino, Moesa and Calanca
    "CH-7": INNER,  # Engadine and Southern Grisons
    "CH-8": NORTH,  # Jura and Mittelland
    "CH-9": NORTH,  # Lowlands
    # --- Austria (EUREGIO and the Austrian services) ---
    "AT-02": SOUTH,  # Carinthia: south of the main ridge throughout
    "AT-03": NORTH,  # Lower Austria: northern limestone Alps and prealps
    "AT-04": NORTH,  # Upper Austria: northern limestone Alps
    "AT-05": NORTH,  # Salzburg: fallback; the inner sub-regions follow
    "AT-05-01": INNER,  # Nockberge (Lungau)
    "AT-05-02": INNER,  # Lower Tauern south (Lungau)
    "AT-05-03": INNER,  # Weisseck, Muhr valley (Lungau)
    "AT-05-04": INNER,  # Lower Tauern main ridge
    "AT-05-05": INNER,  # Goldberg group, main ridge
    "AT-05-06": INNER,  # Glockner group, main ridge
    "AT-05-07": INNER,  # Venediger group, main ridge
    # AT-05-08 to -11, the Tauern's north side, stay North: a north-westerly
    # flow piles up against it (Nordstau reaches the main ridge).
    "AT-06": INNER,  # Styria: fallback; the Lower Tauern and upper Mur
    "AT-06-01": NORTH,  # Dachstein
    "AT-06-02": NORTH,  # Totes Gebirge south
    "AT-06-03": NORTH,  # Ennstal Alps
    "AT-06-09": NORTH,  # Eisenerz Alps
    "AT-06-10": NORTH,  # Hochschwab
    "AT-06-11": NORTH,  # Mürzsteg Alps
    "AT-06-12": SOUTH,  # Mürztal Alps: south-east ranges, snow on a southerly
    "AT-06-13": SOUTH,  # Fischbach Alps east, Wechsel
    "AT-06-14": SOUTH,  # Fischbach Alps west, Graz highlands
    "AT-06-15": SOUTH,  # Stub- and Gleinalpe
    "AT-06-16": SOUTH,  # Koralpe east
    "AT-07": INNER,  # Tyrol: fallback; north and East Tyrol follow
    "AT-07-01": NORTH,  # Allgäu Alps east
    "AT-07-02": NORTH,  # Lechtal Alps east, Ammergau Alps
    "AT-07-03": NORTH,  # Mieming mountains
    "AT-07-04": NORTH,  # Karwendel
    "AT-07-05": NORTH,  # Brandenberg Alps
    "AT-07-06": NORTH,  # Kaiser mountains, Waidring Alps
    "AT-07-07": NORTH,  # Lechtal Alps west
    "AT-07-08": NORTH,  # Lechtal Alps central
    "AT-07-10": NORTH,  # Verwall central: the Arlberg, a Nordstau crest
    "AT-07-17": NORTH,  # Kitzbühel Alps west
    "AT-07-18": NORTH,  # Kitzbühel Alps, Wildseeloder
    "AT-07-24": SOUTH,  # Venediger group south (East Tyrol)
    "AT-07-25": SOUTH,  # Lasörling group (East Tyrol)
    "AT-07-26": SOUTH,  # Glockner group (East Tyrol)
    "AT-07-27": SOUTH,  # Defereggen Alps east (East Tyrol)
    "AT-07-28": SOUTH,  # Schober group west (East Tyrol)
    "AT-07-29": SOUTH,  # Lienz Dolomites, Carnic Alps (East Tyrol)
    # AT-07-09 and -11 to -16, -19 to -23 stay Inner: Grieskogel, Verwall
    # east, Silvretta east, Samnaun, the Ötztal, Pitztal, Kaunertal and
    # Stubai, the Tux Alps and the northern Zillertal Alps.
    "AT-08": NORTH,  # Vorarlberg: outer ranges facing north-west
    # --- France (Météo-France), by massif; codes do not nest ---
    "FR-1": NORTH,  # Alpes du Nord
    "FR-2": SOUTH,  # Alpes du Sud
    "FR-3": SOUTH,  # Pyrenees: beyond the grid's box; south for completeness
    "FR-4": SOUTH,  # Corsica: beyond the grid's box; south for completeness
    "FR-01": NORTH,  # Chablais
    "FR-02": NORTH,  # Aravis
    "FR-03": NORTH,  # Mont-Blanc
    "FR-04": NORTH,  # Bauges
    "FR-05": NORTH,  # Beaufortain
    "FR-06": NORTH,  # Haute-Tarentaise
    "FR-07": NORTH,  # Chartreuse
    "FR-08": NORTH,  # Belledonne
    "FR-09": NORTH,  # Maurienne
    "FR-10": NORTH,  # Vanoise
    "FR-11": NORTH,  # Haute-Maurienne
    "FR-12": NORTH,  # Grandes-Rousses
    "FR-13": SOUTH,  # Thabor (Alpes du Sud)
    "FR-14": NORTH,  # Vercors
    "FR-15": NORTH,  # Oisans
    "FR-16": SOUTH,  # Pelvoux
    "FR-17": SOUTH,  # Queyras
    "FR-18": SOUTH,  # Dévoluy
    "FR-19": SOUTH,  # Champsaur
    "FR-20": SOUTH,  # Embrunais-Parpaillon
    "FR-21": SOUTH,  # Ubaye
    "FR-22": SOUTH,  # Haut-Var, Haut-Verdon
    "FR-23": SOUTH,  # Mercantour
    "FR-40": SOUTH,  # Cinto-Rotondo (Corsica)
    "FR-41": SOUTH,  # Renoso-Incudine (Corsica)
    "FR-6": SOUTH,  # Pyrenean massifs FR-64 to FR-69
    "FR-7": SOUTH,  # Pyrenean massifs FR-70 to FR-74
    # --- Italy (AINEVA and EUREGIO) ---
    "IT-21": SOUTH,  # Piedmont, Ossola included
    "IT-23": SOUTH,  # Aosta
    "IT-25": SOUTH,  # Lombardy, Valtellina included
    "IT-32-BZ": SOUTH,  # South Tyrol: fallback; the Vinschgau follows
    "IT-32-BZ-01": INNER,  # Val Müstair Alps, Sesvenna (upper Vinschgau)
    "IT-32-BZ-02": INNER,  # Langtaufers (upper Vinschgau)
    "IT-32-BZ-03": INNER,  # Schnals ridge (Vinschgau)
    "IT-32-BZ-06": INNER,  # Saldurn-Mastaun ridge (Vinschgau)
    "IT-32-BZ-07": INNER,  # Texel mountains (Vinschgau and Meran, dry)
    "IT-32-TN": SOUTH,  # Trentino
    "IT-34": SOUTH,  # Veneto
    "IT-36": SOUTH,  # Friuli Venezia Giulia
}


def band_for(region_id: str) -> str | None:
    """Return the climate band of an avalanche region, by its code.

    Args:
        region_id: A micro-region, sub-region or major region code, such
            as ``"CH-4115"``, ``"AT-07-14"`` or ``"IT-32-BZ"``.

    Returns:
        ``NORTH``, ``INNER`` or ``SOUTH``, from the longest prefix in
        ``PREFIXES`` that starts the code; None for a code no entry starts.

    """
    best = ""
    for prefix in PREFIXES:
        if region_id.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    if not best:
        logger.debug("No climate band for region %s", region_id)
        return None
    return PREFIXES[best]
