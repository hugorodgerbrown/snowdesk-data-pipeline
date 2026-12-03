"""
tests/public/templatetags/test_card_tags.py — Tests for the card_tags
template filters not already covered by ``test_aspect_rose.py``.

Covers ``aspect_text``, and ``elevation_icon``: the falsy-input guards and the three
``bound_type`` branches (``LOWER``, ``UPPER``, ``BOTH``). The filter
duck-types its argument via ``getattr(elevation, "bound_type", None)``,
so a ``SimpleNamespace`` stub is used in lieu of the production
``ElevationBounds`` dataclass — keeping the tests self-contained and
free of cross-app imports.
"""

from __future__ import annotations

from types import SimpleNamespace

from apps.public.templatetags.card_tags import aspect_text, elevation_icon


class TestElevationIconFalsyGuards:
    """The falsy-input guards short-circuit to an empty string."""

    def test_none_elevation_returns_empty(self) -> None:
        """``None`` elevation hits the leading guard."""
        assert elevation_icon(None) == ""  # type: ignore[arg-type]

    def test_falsy_elevation_returns_empty(self) -> None:
        """A falsy stand-in (e.g. an object with ``__bool__`` False) returns ""."""

        class FalsyElevation:
            def __bool__(self) -> bool:
                return False

        assert elevation_icon(FalsyElevation()) == ""  # type: ignore[arg-type]

    def test_missing_bound_type_returns_empty(self) -> None:
        """Truthy elevation without a ``bound_type`` attribute returns ""."""
        elevation = SimpleNamespace()  # no bound_type attribute
        assert elevation_icon(elevation) == ""  # type: ignore[arg-type]

    def test_none_bound_type_returns_empty(self) -> None:
        """Truthy elevation with ``bound_type=None`` returns ""."""
        elevation = SimpleNamespace(bound_type=None)
        assert elevation_icon(elevation) == ""  # type: ignore[arg-type]

    def test_empty_string_bound_type_returns_empty(self) -> None:
        """Truthy elevation with ``bound_type=""`` returns "" (the empty-bounds case)."""
        elevation = SimpleNamespace(bound_type="")
        assert elevation_icon(elevation) == ""  # type: ignore[arg-type]


class TestElevationIconLowerBranch:
    """The ``LOWER`` branch — shaded zone above the dashed line."""

    def test_returns_svg_with_above_lower_bound_aria(self) -> None:
        """``LOWER`` gives the ``"above lower bound"`` aria label."""
        result = elevation_icon(SimpleNamespace(bound_type="LOWER"))  # type: ignore[arg-type]
        assert "<svg " in result
        assert "</svg>" in result
        assert 'aria-label="Elevation: above lower bound"' in result

    def test_lower_has_single_dashed_line(self) -> None:
        """``LOWER`` draws exactly one dashed line."""
        result = elevation_icon(SimpleNamespace(bound_type="LOWER"))  # type: ignore[arg-type]
        assert result.count("<line ") == 1
        assert 'stroke-dasharray="2,2"' in result

    def test_lower_has_shading_slice(self) -> None:
        """``LOWER`` draws its shaded slice as a polygon inside the mountain."""
        result = elevation_icon(SimpleNamespace(bound_type="LOWER"))  # type: ignore[arg-type]
        assert result.count("<polygon ") == 2  # the shaded slice, then the outline
        assert 'opacity="0.18"' in result

    def test_lower_respects_custom_size(self) -> None:
        """A custom ``size`` argument is reflected in the SVG dimensions."""
        result = elevation_icon(SimpleNamespace(bound_type="LOWER"), size=48)  # type: ignore[arg-type]
        assert 'width="48"' in result
        assert 'height="48"' in result
        assert 'viewBox="0 0 48 48"' in result


class TestElevationIconUpperBranch:
    """The ``UPPER`` branch — shaded zone below the dashed line."""

    def test_returns_svg_with_below_upper_bound_aria(self) -> None:
        """``UPPER`` gives the ``"below upper bound"`` aria label."""
        result = elevation_icon(SimpleNamespace(bound_type="UPPER"))  # type: ignore[arg-type]
        assert "<svg " in result
        assert 'aria-label="Elevation: below upper bound"' in result

    def test_upper_has_single_dashed_line(self) -> None:
        """``UPPER`` draws exactly one dashed line."""
        result = elevation_icon(SimpleNamespace(bound_type="UPPER"))  # type: ignore[arg-type]
        assert result.count("<line ") == 1
        assert 'stroke-dasharray="2,2"' in result

    def test_upper_has_shading_slice(self) -> None:
        """``UPPER`` draws its shaded slice as a polygon inside the mountain."""
        result = elevation_icon(SimpleNamespace(bound_type="UPPER"))  # type: ignore[arg-type]
        assert result.count("<polygon ") == 2  # the shaded slice, then the outline
        assert 'opacity="0.18"' in result


class TestElevationIconBothBranch:
    """The ``BOTH`` branch — shaded band between two dashed lines."""

    def test_returns_svg_with_between_bounds_aria(self) -> None:
        """``BOTH`` gives the ``"between bounds"`` aria label."""
        result = elevation_icon(SimpleNamespace(bound_type="BOTH"))  # type: ignore[arg-type]
        assert "<svg " in result
        assert 'aria-label="Elevation: between bounds"' in result

    def test_both_has_two_dashed_lines(self) -> None:
        """``BOTH`` draws two dashed lines (band edges)."""
        result = elevation_icon(SimpleNamespace(bound_type="BOTH"))  # type: ignore[arg-type]
        assert result.count("<line ") == 2
        # Both dashed lines share the dasharray attribute.
        assert result.count('stroke-dasharray="2,2"') == 2

    def test_both_has_shading_slice(self) -> None:
        """``BOTH`` draws its shaded band as a polygon inside the mountain."""
        result = elevation_icon(SimpleNamespace(bound_type="BOTH"))  # type: ignore[arg-type]
        assert result.count("<polygon ") == 2  # the shaded slice, then the outline
        assert 'opacity="0.18"' in result


class TestElevationIconNeedsNoIds:
    """Icons stand alone, so one in a folded card cannot break another."""

    def test_no_icon_declares_or_references_an_id(self) -> None:
        """
        No ``id``, ``clipPath`` or ``url(#…)``, for every kind.

        A shared clip id resolved to the first icon in the document; when
        that icon sat in a folded Today card its shading spilled out of
        the mountain on every other card.
        """
        for bound_type in ("LOWER", "UPPER", "BOTH"):
            result = elevation_icon(SimpleNamespace(bound_type=bound_type))  # type: ignore[arg-type]
            assert " id=" not in result
            assert "clipPath" not in result
            assert "url(#" not in result

    def test_lower_slice_rises_to_the_peak(self) -> None:
        """``LOWER``'s slice is the mountain's tip: its top edge is the peak."""
        result = elevation_icon(SimpleNamespace(bound_type="LOWER"), size=100)  # type: ignore[arg-type]
        assert '<polygon points="50.00,8.00 50.00,8.00 ' in result


class TestAspectText:
    """``aspect_text`` writes the words beside the rose."""

    def test_the_gap_is_named_and_capitalised(self) -> None:
        """Five to seven aspects name the gap, capitalised for a label."""
        assert aspect_text(["N", "NE", "E", "SE", "W", "NW"]) == "All but S, SW"

    def test_a_short_list_and_none(self) -> None:
        """Up to four are listed; none gives an empty label."""
        assert aspect_text(["NE", "N"]) == "N, NE"
        assert aspect_text(None) == ""
