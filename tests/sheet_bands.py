"""
tests/sheet_bands.py — read a map sheet's section bands out of its HTML.

A map sheet's sections are the direct children of a ``sheet-bands``
container (src/css/main.css; Hugo, 1 Jan 2027), and the stylesheet
alternates their background by position among those siblings. So what a
test needs to know is which elements are direct children of which
container — something a substring search cannot tell. This parses the
HTML with the standard library and returns, for each container in
document order, the classes and ``data-testid`` of each band.

Shared by the region, resort and weather point sheet tests.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

# Elements that never hold children, so they never open a level.
_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "track",
    "wbr",
}


@dataclass
class Band:
    """One direct child of a ``sheet-bands`` container."""

    tag: str
    classes: list[str]
    testid: str | None
    testids_within: list[str] = field(default_factory=list)


@dataclass
class Container:
    """One ``sheet-bands`` element and its bands."""

    classes: list[str]
    testid: str | None
    bands: list[Band] = field(default_factory=list)


class _Parser(HTMLParser):
    """Collect every ``sheet-bands`` container's direct children."""

    def __init__(self) -> None:
        """Start with no open elements and no containers."""
        super().__init__()
        self.stack: list[tuple[str, Container | None, Band | None]] = []
        self.containers: list[Container] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open an element, noting a container or a band as it is met."""
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        testid = attr.get("data-testid")
        for _tag, _container, band in self.stack:
            if band is not None and testid:
                band.testids_within.append(testid)
        parent = self.stack[-1][1] if self.stack else None
        band_here = None
        if parent is not None and tag not in {"template", "script"}:
            band_here = Band(tag=tag, classes=classes, testid=testid)
            parent.bands.append(band_here)
        container = None
        if "sheet-bands" in classes:
            container = Container(classes=classes, testid=testid)
            self.containers.append(container)
        if tag not in _VOID:
            # A level records the container it is (for its children) and
            # the band it is, if any (for testids met further in).
            self.stack.append((tag, container, band_here))

    def handle_endtag(self, tag: str) -> None:
        """Close the innermost open element of this name."""
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return


def sheet_bands(html: str) -> list[Container]:
    """Return every ``sheet-bands`` container in ``html``, in document order.

    Args:
        html: A rendered sheet body.

    Returns:
        One ``Container`` per ``sheet-bands`` element, each with its bands.

    """
    parser = _Parser()
    parser.feed(html)
    parser.close()
    return parser.containers


def band_testids(band: Band) -> list[str]:
    """Return a band's own testid, then every testid inside it.

    Args:
        band: One band.

    Returns:
        The testids, the band's own first.

    """
    own = [band.testid] if band.testid else []
    return own + band.testids_within
