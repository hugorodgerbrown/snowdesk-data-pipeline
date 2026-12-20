"""
tests/templates/includes/test_overlay_sheet.py — Unit tests for the
_overlay_sheet.html partial's bounded-height/scroll contract (SNOW-645).

Uses ``django.template.loader.render_to_string`` directly — no test client,
no database, no browser. This is the layer for the assertion this file
makes: "does the rendered class attribute carry the right Tailwind
utilities" is reachable from a template render, so it belongs here rather
than in ``tests/js`` (no JS drives this partial's own markup — the scroll
behaviour is CSS layout, which jsdom does not compute at all) or
``tests/e2e`` (a real box-layout scroll assertion would need a live
browser, and the e2e suite is capped at ~15 journey-level tests — SNOW-649).

Covers:

  - The sheet always carries the bounded ``max-h-[calc(100dvh-...)]``
    utility referencing both edge-inset tokens, in ``dvh`` not ``vh``.
  - ``scroll_body`` (default False, favourites/report's shape): the sheet
    itself is ``overflow-y-auto`` and does NOT switch to a flex column.
  - ``scroll_body=True`` (the downloads sheet's shape): the sheet becomes
    ``flex flex-col overflow-hidden`` instead — no ``overflow-y-auto`` on
    the sheet itself, since the caller's own body carves out its own
    scroll region.
  - ``static=True`` ignores ``scroll_body`` entirely (component-library
    demo shape — no positioning classes of any kind).
  - SNOW-1709: ``within_frame`` with ``side="left"`` docks the panel top
    left of the frame, with its detents and handle; without ``side`` the
    weather map's roundel panels render the classes they always have.
"""

from __future__ import annotations

from django.template.loader import render_to_string

TEMPLATE = "includes/_overlay_sheet.html"


def render(context: dict) -> str:
    """Render _overlay_sheet.html with the given context dict."""
    return render_to_string(TEMPLATE, context)


class TestBoundedHeight:
    """Every non-static render carries the viewport-minus-insets max-height."""

    def test_default_carries_bounded_max_height(self) -> None:
        html = render({"id": "favourite-sheet", "aria_label": "Favourite"})
        assert (
            "max-h-[calc(100dvh-var(--map-edge-inset-top)-var(--map-edge-inset-bottom))]"
            in html
        )

    def test_scroll_body_also_carries_bounded_max_height(self) -> None:
        html = render(
            {
                "id": "map-downloads-sheet",
                "aria_label": "Downloads",
                "scroll_body": True,
            }
        )
        assert (
            "max-h-[calc(100dvh-var(--map-edge-inset-top)-var(--map-edge-inset-bottom))]"
            in html
        )

    def test_uses_dvh_not_vh(self) -> None:
        """dvh, never a bare vh — vh ignores mobile browser chrome."""
        html = render({"id": "favourite-sheet", "aria_label": "Favourite"})
        assert "100dvh" in html
        assert "100vh" not in html

    def test_static_omits_the_bound_entirely(self) -> None:
        """static=True renders inline (component library) — no positioning at all."""
        html = render({"id": "sheet-demo", "aria_label": "Demo", "static": True})
        assert "max-h-[calc(100dvh" not in html


class TestScrollBodyDefault:
    """scroll_body defaults to False: the sheet itself scrolls as one block."""

    def test_default_is_overflow_y_auto(self) -> None:
        html = render({"id": "favourite-sheet", "aria_label": "Favourite"})
        assert "overflow-y-auto" in html

    def test_default_does_not_become_a_flex_column(self) -> None:
        html = render({"id": "favourite-sheet", "aria_label": "Favourite"})
        assert "flex flex-col overflow-hidden" not in html

    def test_explicit_false_matches_the_default(self) -> None:
        html_default = render({"id": "favourite-sheet", "aria_label": "Favourite"})
        html_explicit = render(
            {"id": "favourite-sheet", "aria_label": "Favourite", "scroll_body": False}
        )
        assert html_default == html_explicit


class TestScrollBodyTrue:
    """scroll_body=True (the downloads sheet): a pinned-header/footer flex column."""

    def test_becomes_flex_column_with_hidden_overflow(self) -> None:
        html = render(
            {
                "id": "map-downloads-sheet",
                "aria_label": "Downloads",
                "scroll_body": True,
            }
        )
        assert "flex flex-col overflow-hidden" in html

    def test_does_not_carry_overflow_y_auto_on_the_sheet_itself(self) -> None:
        """The caller's own body carves out the scroll region — not this element."""
        html = render(
            {
                "id": "map-downloads-sheet",
                "aria_label": "Downloads",
                "scroll_body": True,
            }
        )
        assert "overflow-y-auto" not in html

    def test_ignored_when_static(self) -> None:
        """static=True renders inline regardless of scroll_body — component library demo."""
        html = render(
            {
                "id": "sheet-demo",
                "aria_label": "Demo",
                "static": True,
                "scroll_body": True,
            }
        )
        assert "flex flex-col overflow-hidden" not in html
        assert "relative" in html


class TestDetents:
    """SNOW-1097: a sheet that declares detents renders a labelled handle."""

    def test_no_detents_renders_no_handle(self) -> None:
        html = render({"id": "report-sheet", "aria_label": "Report"})
        assert "data-sheet-handle" not in html
        assert "data-detents" not in html

    def test_detents_render_a_labelled_handle_button(self) -> None:
        html = render(
            {"id": "region-sheet", "aria_label": "Region", "detents": "peek,half,full"}
        )
        assert 'type="button"' in html
        assert "data-sheet-handle" in html
        assert 'aria-label="Resize panel"' in html

    def test_detents_and_initial_reach_the_sheet(self) -> None:
        html = render(
            {
                "id": "region-sheet",
                "aria_label": "Region",
                "detents": "peek,half,full",
                "initial": "half",
            }
        )
        assert 'data-detents="peek,half,full"' in html
        assert 'data-detent-initial="half"' in html
        assert "data-detent-initial-wins" not in html

    def test_initial_wins_reaches_the_sheet(self) -> None:
        """Downloads opens at its own detent, even from a card switch."""
        html = render(
            {
                "id": "map-downloads-sheet",
                "aria_label": "Downloads",
                "detents": "peek,half,full",
                "initial": "full",
                "initial_wins": True,
            }
        )
        assert 'data-detent-initial="full"' in html
        assert "data-detent-initial-wins" in html

    def test_handle_is_hidden_from_sm_up(self) -> None:
        """Phones only: the inset desktop panel takes no handle."""
        html = render(
            {"id": "region-sheet", "aria_label": "Region", "detents": "half,full"}
        )
        assert "sm:hidden" in html

    def test_static_handle_shows_at_every_width(self) -> None:
        """The component library renders the handle on a desktop screen."""
        html = render(
            {
                "id": "sheet-demo",
                "aria_label": "Demo",
                "static": True,
                "detents": "peek,half,full",
            }
        )
        assert "data-sheet-handle" in html
        assert "sm:hidden" not in html

    def test_a_saved_card_that_scrolls_its_body(self) -> None:
        """SNOW-1518: Saved › Downloads' shape — left dock, card, detents, scroll body."""
        html = render(
            {
                "id": "map-downloads-sheet",
                "aria_label": "Downloads",
                "scroll_body": True,
                "side": "left",
                "detents": "peek,half,full",
                "initial": "half",
                "card": True,
            }
        )
        assert 'data-sheet-side="left"' in html
        assert "sm:right-auto sm:w-[25rem]" in html
        assert 'data-detents="peek,half,full"' in html
        assert 'data-detent-initial="half"' in html
        assert "data-sheet-card" in html
        assert "data-sheet-handle" in html
        assert "flex flex-col overflow-hidden" in html
        assert "overflow-y-auto" not in html


# The within_frame panel's classes before SNOW-1709: the weather map's Layers
# and Map key panels render exactly these.
WITHIN_FRAME_CLASSES = (
    "absolute inset-x-0 bottom-0 z-[3] max-h-[75%] overflow-y-auto rounded-t-card "
    "border-t border-border bg-card px-4 pb-6 pt-4 shadow-glass sm:inset-x-auto "
    "sm:bottom-auto sm:top-2.5 sm:right-16 sm:w-80 sm:max-h-[calc(100%-1.25rem)] "
    "sm:rounded-card sm:border"
)


def _class_of(html: str) -> str:
    """Return the sheet's class attribute, its whitespace collapsed."""
    start = html.index('class="') + len('class="')
    return " ".join(html[start : html.index('"', start)].split())


class TestWithinFrame:
    """The weather map's sheets, inside its frame (SNOW-1709)."""

    def test_a_roundel_panel_is_unchanged(self) -> None:
        """No side: the right-hand panel beside the roundels, no detents."""
        html = render(
            {"id": "storm-panel-key", "aria_label": "Map key", "within_frame": True}
        )
        assert _class_of(html) == WITHIN_FRAME_CLASSES
        assert "data-sheet-side" not in html
        assert "data-sheet-handle" not in html
        assert "data-detents" not in html

    def test_side_left_docks_top_left(self) -> None:
        """The point sheet: top left of the frame from sm, the phone's foot below."""
        html = render(
            {
                "id": "storm-point-sheet",
                "aria_label": "Weather at this point",
                "within_frame": True,
                "side": "left",
                "detents": "peek,full",
                "initial": "full",
            }
        )
        classes = _class_of(html)
        assert classes == WITHIN_FRAME_CLASSES.replace(
            "sm:right-16", "sm:left-2.5 sm:right-auto"
        )
        assert "fixed" not in classes
        assert 'data-sheet-side="left"' in html
        assert 'data-detents="peek,full"' in html
        assert 'data-detent-initial="full"' in html
        assert "data-sheet-handle" in html
