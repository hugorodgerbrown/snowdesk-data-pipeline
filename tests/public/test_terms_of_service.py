"""
tests/public/test_terms_of_service.py — Tests for the /terms-of-service/ page.

Covers:

  * SNOW-1458: the page names ALBINA's whole coverage, Austria and northern
    Italy, and no longer limits it to Tyrol, South Tyrol and Trentino.

The page's licence, disclaimer and redirect obligations are tested in
``tests/public/test_provider_attribution.py``, which predates this file.
"""

from __future__ import annotations

import html as html_module
import re

import pytest
from django.test import Client
from django.urls import reverse


def _plain(html: str) -> str:
    """Return ``html`` with its tags dropped and its whitespace collapsed."""
    return " ".join(html_module.unescape(re.sub(r"<[^>]+>", " ", html)).split())


@pytest.mark.django_db
class TestTermsOfServiceCoverage:
    """SNOW-1458: the terms name ALBINA's whole coverage."""

    def test_albina_covers_austria_and_northern_italy(self, client: Client) -> None:
        """Sections 1 and 2 name Austria and northern Italy."""
        response = client.get(reverse("public:terms_of_service"))
        assert response.status_code == 200
        text = _plain(response.content.decode())

        assert "by ALBINA (avalanche.report) for Austria and northern Italy" in text
        assert "ALBINA (Austria and northern Italy)" in text
        assert "Tyrol, South Tyrol and Trentino" not in text
        assert "Tyrol, South Tyrol, Trentino" not in text
