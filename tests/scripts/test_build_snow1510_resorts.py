"""
tests/scripts/test_build_snow1510_resorts.py — SNOW-1510's approval page and
the resort sheet hold the same new resorts.

Hugo approved the list on ``docs/research/2026-12-snow-1510-resort-list.html``.
These tests hold the sheet to that page, so a row cannot reach production
without having been on the page he approved, and check the build script's
rules on the rows it wrote.

The new rows are the sheet's French, Austrian and Italian ones: the sheet
held no others before SNOW-1510. They were once marked by a
"SNOW-1510: …" note, which the resort page showed publicly; Hugo had the
notes cleared on 6 Dec 2026, and a test here keeps them clear.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHEET = ROOT / "apps" / "regions" / "data" / "resorts.tsv"
PAGE = ROOT / "docs" / "research" / "2026-12-snow-1510-resort-list.html"


def _new_rows() -> list[dict[str, str]]:
    """Return the sheet rows the SNOW-1510 build added: those outside Switzerland."""
    with SHEET.open(encoding="utf-8") as fh:
        return [
            r
            for r in csv.DictReader(fh, delimiter="\t")
            if r["region"][:2] in {"FR", "AT", "IT"}
        ]


def test_the_page_lists_exactly_the_new_sheet_rows() -> None:
    """Every uuid on the approval page is a new sheet row, and the reverse."""
    page = set(re.findall(r'data-uuid="([0-9a-f-]{36})"', PAGE.read_text("utf-8")))
    sheet = {r["uuid"] for r in _new_rows()}
    assert page == sheet
    assert len(sheet) > 0


def test_every_new_row_is_a_listed_resort_outside_switzerland() -> None:
    """The new rows are uncurated, unreviewed resorts with no canton."""
    for r in _new_rows():
        assert r["curated"] == "false", r["name"]
        assert r["needs_review"] == "true", r["name"]
        assert r["geocode_source"] == "IMPORT", r["name"]
        assert r["canton"] == "", r["name"]


def test_new_resort_names_are_unique() -> None:
    """No two new rows share a name."""
    names = [r["name"] for r in _new_rows()]
    assert len(names) == len(set(names))


def test_no_sheet_row_carries_a_build_note() -> None:
    """No row's notes name the build: notes render on the public resort page."""
    with SHEET.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    assert [r["name"] for r in rows if "SNOW-1510" in (r.get("notes") or "")] == []
