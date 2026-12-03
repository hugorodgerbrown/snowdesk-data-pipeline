"""
tests/regions/test_countries.py — Country codes and names (SNOW-1621).

Covers ``apps.regions.countries``: ``COUNTRY_NAMES`` holds only the four
covered countries (it is also the set of valid ``?country=`` values), and
``country_name`` names those and the neighbours a page counts, in either
case, falling back to the code.
"""

from __future__ import annotations

import pytest
from django.utils import translation

from apps.regions.countries import COUNTRY_NAMES, country_name


def test_covered_countries_only() -> None:
    """The map holds the four countries Snowdesk covers."""
    assert set(COUNTRY_NAMES) == {"CH", "FR", "AT", "IT"}


@pytest.mark.parametrize(
    ("code", "name"),
    [
        ("CH", "Switzerland"),
        ("FR", "France"),
        ("AT", "Austria"),
        ("IT", "Italy"),
        ("DE", "Germany"),
        ("SI", "Slovenia"),
        ("ch", "Switzerland"),
    ],
)
def test_country_name(code: str, name: str) -> None:
    """Each known code is named, whatever its case."""
    with translation.override("en"):
        assert country_name(code) == name


def test_an_unknown_code_is_itself() -> None:
    """A code the module does not name comes back as given."""
    assert country_name("xx") == "xx"
