"""
tests/public/test_site_nav_status_bar.py — the header and the status bar.

Covers:
  - base.html asks for viewport-fit=cover, so iOS reports the status bar's
    height as env(safe-area-inset-top) in the installed app.
  - The header (includes/nav.html) carries .site-nav, which pads itself by
    that inset, so its controls sit below the clock instead of in the band
    iOS blurs.
  - In the installed app the header is pinned, off the map, with one fade
    layer behind it (a masked backdrop blur); the map keeps its solid bar.
  - Nothing positioned inside the map adds the top inset again: the header
    has already absorbed it. Only viewport-measured values do.
  - Beside the map's sidebar (from 640px) the body clears the bar, under
    a full-width strip that keeps iOS 26 from blurring the top edge.
  - What else hangs from the top of the screen clears the bar too: the
    danger calendar sheet and the mutation-queue toast banner.

No browser here runs standalone, so the stylesheets are read as text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse

MAIN_CSS = Path(settings.BASE_DIR) / "src" / "css" / "main.css"
MAP_CSS = Path(settings.BASE_DIR) / "static" / "css" / "map.css"


def _uncommented(path: Path) -> str:
    """Return ``path``'s text with every ``/* … */`` comment removed."""
    return re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)


def _standalone_block(css: str) -> str:
    """Return the body of the bare ``@media (display-mode: standalone)`` block."""
    opener = "@media (display-mode: standalone) {"
    start = css.index(opener) + len(opener)
    depth, at = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(css[at], 0)
        at += 1
    return css[start : at - 1]


@pytest.mark.django_db
class TestThePage:
    """What base.html and the header render."""

    def test_the_viewport_covers_the_status_bar(self, client: Client) -> None:
        """viewport-fit=cover is what makes iOS report the inset at all."""
        content = client.get(reverse("public:help")).content.decode()
        assert (
            '<meta name="viewport" content="width=device-width, '
            'initial-scale=1.0, viewport-fit=cover">'
        ) in content

    def test_the_header_carries_site_nav(self, client: Client) -> None:
        """Every page's header gets the status-bar rules."""
        for name in ("public:help", "public:map"):
            content = client.get(reverse(name)).content.decode()
            assert '<nav class="site-nav border-b border-border">' in content, name


class TestTheStylesheet:
    """The rules, read as text."""

    def test_the_header_pads_itself_by_the_safe_area(self) -> None:
        """Zero everywhere but the installed iOS app, so nothing moves elsewhere."""
        css = _uncommented(MAIN_CSS)
        body = css.split(".site-nav {", 1)[1].split("}", 1)[0]
        assert "padding-top: env(safe-area-inset-top, 0px)" in body
        assert "padding-left: env(safe-area-inset-left, 0px)" in body
        assert "padding-right: env(safe-area-inset-right, 0px)" in body

    def test_the_installed_app_pins_the_header_off_the_map(self) -> None:
        """Pinned with a fade behind it; body.map-fullscreen is left alone."""
        block = _standalone_block(_uncommented(MAIN_CSS))
        pinned = "body:not(.map-fullscreen) > .site-nav {"
        assert pinned in block
        rule = block.split(pinned, 1)[1].split("}", 1)[0]
        assert "position: sticky" in rule
        assert "top: 0" in rule

        fade = block.split("body:not(.map-fullscreen) > .site-nav::before {", 1)[1]
        fade = fade.split("}", 1)[0]
        assert "backdrop-filter: blur(" in fade
        assert "mask-image: linear-gradient(" in fade
        assert "z-index: -1" in fade
        assert "pointer-events: none" in fade

    def test_nothing_inside_the_map_adds_the_top_inset_again(self) -> None:
        """
        The header already took the inset; only --map-sheet-top reads it.

        --map-sheet-top is measured from the viewport, so it must still count
        the taller header. The first-launch intro (.map-intro-inner,
        SNOW-1729) is the one other reader: it is fixed over the whole
        screen, header and status bar included, so it pads the inset itself,
        less on a short screen (a phone on its side). Its rules are in
        main.css since SNOW-1730.
        """
        css = _uncommented(MAP_CSS)
        uses = re.findall(r"[^\n;{]*env\(safe-area-inset-top[^\n;]*", css)
        assert [use.strip() for use in uses] == [
            "--map-sheet-top: calc(env(safe-area-inset-top, 0px) + 116px)",
        ]
        # SNOW-1730: the intro's rules live in main.css, for the homepage.
        intro_rules = re.split(r"(?m)^\s*\.map-intro-inner \{", _uncommented(MAIN_CSS))[
            1:
        ]
        assert len(intro_rules) == 2
        intro, short = (rule.split("}", 1)[0] for rule in intro_rules)
        assert "calc(env(safe-area-inset-top, 0px) + 20px)" in intro
        assert "calc(env(safe-area-inset-top, 0px) + 12px)" in short

    def test_the_toast_banner_clears_the_status_bar(self) -> None:
        """The mutation-queue banner drops from the top edge, so it pads too."""
        css = _uncommented(MAIN_CSS)
        body = css.split(".pt-status-bar {", 1)[1].split("}", 1)[0]
        assert "calc(env(safe-area-inset-top, 0px) + 0.75rem)" in body
        banner = (
            Path(settings.BASE_DIR) / "templates" / "includes" / "_toast_banner.html"
        ).read_text(encoding="utf-8")
        assert "fixed inset-x-0 top-0" in banner
        assert "pb-3 pt-status-bar" in banner

    def test_beside_the_sidebar_the_body_clears_the_status_bar(self) -> None:
        """
        From 640px the header is a column, so the map reaches the top edge.

        The body pads by the inset, and a fixed full-width strip fills the
        status bar, opaque, so WebKit skips iOS 26's top-edge blur (Hugo's
        iPad mini, 2 Jan 2027).
        """
        css = _uncommented(MAIN_CSS)
        body = css.split(":root[data-side-nav] body {", 1)[1].split("}", 1)[0]
        assert "padding-top: env(safe-area-inset-top, 0px)" in body

        strip = css.split(":root[data-side-nav] body::before {", 1)[1]
        strip = strip.split("}", 1)[0]
        assert "position: fixed" in strip
        assert "inset: 0 0 auto 0" in strip
        assert "height: env(safe-area-inset-top, 0px)" in strip
        assert "background-color: var(--color-card)" in strip
