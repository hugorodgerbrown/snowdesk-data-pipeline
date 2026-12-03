"""apps/regions/countries.py — Country codes and their English names.

Every region's country is its EAWS major region's ISO 3166-1 alpha-2 code
(``MajorRegion.country``). ``COUNTRY_NAMES`` holds the four countries
Snowdesk covers, keyed by the upper-case code, in English: it is also the set
of valid ``?country=`` values on the map's GeoJSON endpoints and the MCP
tools, so it lists only covered countries. ``country_name`` is the reader for
a page: the name in the active language, for the covered four and for the
neighbours a read names (Germany, Slovenia), falling back to the code.

SNOW-1621 moved the map here from ``apps.public.bulletin_panels``,
``apps.public.feeds`` and ``apps.public.daily_read``, which each held a copy.
Domain reference data, so it lives in ``regions`` beside the models that
carry the code, as ``cantons`` does.
"""

from __future__ import annotations

import logging

from django.utils.translation import gettext, gettext_noop as N_

logger = logging.getLogger(__name__)

# ISO 3166-1 alpha-2 → English name, for the countries Snowdesk covers.
COUNTRY_NAMES: dict[str, str] = {
    "CH": N_("Switzerland"),
    "FR": N_("France"),
    "AT": N_("Austria"),
    "IT": N_("Italy"),
}

# Neighbours a page may name without covering them (the daily read's
# country list counts bulletins from them).
_NEIGHBOUR_NAMES: dict[str, str] = {
    "DE": N_("Germany"),
    "SI": N_("Slovenia"),
}


def country_name(code: str) -> str:
    """
    Return a country's name in the active language.

    Args:
        code: An ISO 3166-1 alpha-2 code, in either case.

    Returns:
        The name, or the code as given for a country this module does not
        name.

    """
    upper = code.upper()
    name = COUNTRY_NAMES.get(upper) or _NEIGHBOUR_NAMES.get(upper)
    return gettext(name) if name else code
