"""
apps/public/templatetags/components.py — Reusable component building blocks.

Registers three template abstractions that replace copy-pasted markup:

* ``{% card padding="p-6" center=False extra="" %}…{% endcard %}``
  Block tag — wraps arbitrary inner markup in the canonical card chrome
  (``bg-card rounded-card border border-text-3/10 shadow-sm``).  Callers
  control padding, centring and any extra utility classes via kwargs.

* ``button_classes`` — simple tag that returns the Tailwind class string for
  a button given its ``variant``, ``size`` and ``full_width`` flag.  Used
  internally by ``_button.html`` so the class logic lives in one place.

* ``card_classes`` — simple tag that returns the chrome class string for a
  card given ``padding``, ``center`` and ``extra``.  Shared between the
  ``_card.html`` showcase partial and the ``card`` block tag so both always
  produce identical output.

* ``page_shell_classes`` — simple tag returning the class string for the
  ``<main>`` wrapper every ordinary content page uses (SNOW-672).  Nine
  pages had written it out by hand and five of them had lost the
  ``w-full``.  A tag rather than a block tag because two of the nine carry
  their own ``data-*`` attributes: the element stays in the template, and
  only the part that drifted moves here.

* ``input_classes`` — simple tag returning the class string for a text
  input (SNOW-672), in two sizes.  ``standard`` is the account-form
  control; ``compact`` is the dense staff-panel one.  Two sizes are a real
  design distinction; two *focus* treatments were not, so both now take
  the ring.

* ``select_classes`` — simple tag returning the class string for a
  ``<select>``: ``input_classes`` in the same two sizes, with the
  browser's own arrow replaced by a chevron that sits as far from the
  right edge as the value does from the left.

* ``icon_button_classes`` — simple tag returning the class string for a
  44×44 icon-only control (SNOW-658).  Hugo's map-panel design gives every
  icon control in a panel — the header close, a row's Rename, a row's
  Remove — the same tap target and the same hover treatment, and those
  controls are spread across five templates in three apps.  A tag keeps
  that one decision in one place; five copies of the string would drift on
  the first change to any of them.

* ``saved_choices`` — simple tag returning Saved's kinds in their one
  order (SNOW-1520): Places, Routes, Trips, Observations, Downloads, each
  with its label and the icon partial it wears.  The Saved tabs
  (``includes/_saved_tabs.html``) and the map's Saved rail
  (``public/partials/_map_saved_rail.html``) both loop over it, so the two
  can never offer a different set or a different order.

* ``keep_figures_whole`` — filter that keeps each " · "-separated figure of
  a line on one line (SNOW-1742): the spaces inside a figure become
  no-break spaces, and the separator's own leading space too, so a narrow
  screen breaks the line only after a "·". The map line key's Your recordings
  item ("Your recordings · Sun 21 Dec · 22.8 km · 2,322 m ↓") wraps with it;
  ``static/js/map_lines_core.js`` ``keepFiguresWhole`` is its twin.
"""

from __future__ import annotations

from django import template
from django.template import Context, Library, Node, TemplateSyntaxError
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop

register: Library = template.Library()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# ``cursor-pointer`` is not redundant: Tailwind v4's preflight gives
# ``<button>`` the ``default`` cursor, so a native button reads as inert
# under the mouse unless it says otherwise. ``_ICON_BUTTON_BASE`` below
# already learned this the hard way (SNOW-658, via ``hover-affordance``);
# the ordinary button did not, so every CTA rendered through
# ``_button.html`` — the update toast's Reload among them — took the arrow.
# The disabled pair goes with it: a button JS disables mid-action (that
# same Reload, while the update applies) has to look unavailable, not
# merely unresponsive.
_BUTTON_BASE = (
    "text-sm font-medium rounded-tag cursor-pointer"
    " disabled:cursor-not-allowed disabled:opacity-60"
)

_BUTTON_VARIANT_CLASSES: dict[str, str] = {
    "primary": ("bg-text-1 text-card hover:opacity-90 transition-opacity"),
    "secondary": (
        "bg-card text-text-1 border border-text-1 hover:opacity-90 transition-opacity"
    ),
    "ghost": (
        "text-text-2 border border-text-3/30"
        " hover:text-text-1 hover:border-text-2 transition-colors"
    ),
    # SNOW-746 — the outlined destructive control. Delete account is the one
    # button on the settings page that must not read as a peer of Reset local
    # data beside it, and ``ghost`` makes them identical.
    #
    # Outlined rather than filled, and that is the whole point: a solid red
    # button is the loudest thing on a page whose other controls are quiet
    # outlines, which invites the press it is trying to make deliberate.  It
    # names itself in the border and the label instead, and fills only under
    # the pointer.  ``icon_button_classes``'s own ``destructive`` variant
    # reaches the same conclusion from the other side — neutral at rest,
    # red on hover — because a row of red bins reads as an error state.
    "destructive": (
        "text-status-error-text border border-status-error-text"
        " hover:bg-status-error-bg transition-colors"
    ),
    # SNOW-848 — the accent-filled CTA. The trips design draws "Save this
    # trip" on ``--color-accent`` rather than the ink fill ``primary``
    # uses, and it is the only button in the codebase that does.
    #
    # The two are not interchangeable and the rule is narrow: ``primary``
    # stays the site's default CTA, the loudest thing on an ordinary page.
    # ``accent`` is for the one control that puts SOMEBODY ELSE'S object on
    # your account — today that is saving a shared trip. The blue is the
    # same ink the w3w address and "View on the map" already carry on that
    # page, so the page's one filled control matches its own links rather
    # than importing the black CTA from the account forms.
    #
    # ``--color-accent-text`` is not theme-mirrored (see its note in
    # src/css/main.css): it is white on a filled accent track, and that
    # combination reads correctly in both themes.
    "accent": ("bg-accent text-accent-text hover:bg-accent-hover transition-colors"),
}

_BUTTON_SIZE_CLASSES: dict[str, str] = {
    "standard": "px-5 py-2.5",
    "compact": "px-4 py-2",
}

# SNOW-658 — the 44×44 icon-only control shared by every UGC panel.
#
# 44×44 is the tap-target minimum, and the design applies it to the header
# close and to each row action alike; ``shrink-0`` keeps it at that size
# inside the row's flex line, where the label beside it is the part allowed
# to give.
#
# The hover treatment is ``hover-affordance`` (src/css/main.css), the one
# class every clickable control on the map and in its panels carries —
# pointer cursor plus a translucent infill.  It replaces this string's own
# ``transition-colors hover:bg-chip-strong``, which painted the same fill
# and gave no cursor: a native ``<button>`` does not take the pointer from
# the browser, so these controls read as inert under the mouse.
_ICON_BUTTON_BASE = (
    "hover-affordance flex h-11 w-11 shrink-0 items-center justify-center"
    " rounded-tag text-text-2 transition-colors"
)

# ``destructive`` is Remove, the one action every panel's rows have.  It
# differs only on hover: the control is neutral at rest (a row of red bins
# reads as an error state), and names itself as destructive under the
# pointer that is about to press it.
_ICON_BUTTON_VARIANT_CLASSES: dict[str, str] = {
    "default": "hover:text-text-1",
    "destructive": "hover:text-status-error-text",
}


def _button_chrome_classes(
    variant: str,
    size: str,
    full_width: bool,
    is_anchor: bool,
) -> str:
    """Return the full Tailwind class string for a button element.

    Args:
        variant: One of ``"primary"``, ``"secondary"``, ``"ghost"``,
            ``"destructive"``, ``"accent"``.
        size: One of ``"standard"``, ``"compact"``.
        full_width: When ``True``, append ``w-full`` to the class string.
        is_anchor: When ``True``, append ``inline-block`` (required so an
            ``<a>`` tag takes up its own block in flow layout while still
            behaving as an inline element — matching the pre-migration
            markup that explicitly set ``inline-block`` on all anchor CTAs).

    Returns:
        A space-joined class string ready to emit into a ``class=""``
        attribute.  The output is safe to use without further escaping
        because it contains only ASCII alphanumeric chars and Tailwind
        utility class punctuation.

    """
    variant_cls = _BUTTON_VARIANT_CLASSES.get(
        variant, _BUTTON_VARIANT_CLASSES["primary"]
    )
    size_cls = _BUTTON_SIZE_CLASSES.get(size, _BUTTON_SIZE_CLASSES["standard"])

    parts: list[str] = [_BUTTON_BASE, variant_cls, size_cls]
    if full_width:
        parts.append("w-full")
    if is_anchor:
        parts.append("inline-block")
    return " ".join(parts)


# The ``<main>`` wrapper shared by every ordinary content page — the legal
# pages, the guide, help, observations, the resort page and a favourite's
# detail page. ``w-full`` is included: it is a no-op on a block-level
# ``<main>`` in normal flow, but four of the nine pages had it and five did
# not, and a shell that is textually identical everywhere is the point.
PAGE_SHELL_CLASSES = "font-sans w-full max-w-wide mx-auto px-4 py-8 flex-1"

# Text inputs. The parts every input shares, then the two genuine sizes.
_INPUT_BASE = (
    "w-full border bg-card text-text-1 placeholder:text-text-3 "
    "focus:outline-none focus:ring-2 focus:ring-text-1/30"
)
_INPUT_SIZE_CLASSES: dict[str, str] = {
    # Account forms: a comfortable standalone control on a card.
    "standard": "px-4 py-2.5 rounded-tag border-text-3/30",
    # Dense staff panels and debug pages, where inputs sit in a tight grid.
    "compact": "px-2 py-1 rounded-sm border-border text-sm",
}

# A <select> is an input whose arrow we draw. The browser places its own
# hard against the right border whatever the padding, and indents the value
# past it. The glyph's ink stops 4px short of its 16px box, so each offset is
# the size's own horizontal padding less 4px. Forced colours take the native
# control back: a background image cannot follow the reader's palette.
_SELECT_BASE = (
    "appearance-none bg-(image:--select-chevron) bg-no-repeat bg-size-[1rem]"
    " forced-colors:appearance-auto forced-colors:bg-none"
)
_SELECT_SIZE_CLASSES: dict[str, str] = {
    "standard": "pr-10 bg-position-[right_0.75rem_center]",
    "compact": "pr-7 bg-position-[right_0.25rem_center]",
}


def _input_classes(size: str, extra: str) -> str:
    """Return the class string for one text input.

    Args:
        size: ``"standard"`` or ``"compact"``. An unknown value falls back
            to ``"standard"``, matching ``_button_chrome_classes``.
        extra: Any additional utility classes to append verbatim — margin
            and other layout belongs to the call site, not to the control.

    Returns:
        A space-joined class string.

    """
    parts: list[str] = [
        _INPUT_BASE,
        _INPUT_SIZE_CLASSES.get(size, _INPUT_SIZE_CLASSES["standard"]),
    ]
    if extra:
        parts.append(extra)
    return " ".join(parts)


def _card_chrome_classes(padding: str, center: bool, extra: str) -> str:
    """Return the Tailwind class string for the card chrome wrapper.

    Called by both the ``card_classes`` simple tag and the ``CardNode``
    block-tag render method so the two consumers can never drift apart.

    Args:
        padding: Tailwind padding utility string (e.g. ``"p-6"``).  Passed
            straight through — any valid Tailwind padding value is accepted.
        center: When ``True``, append ``text-center`` to the class string.
        extra: Any additional utility classes to append verbatim.

    Returns:
        A space-joined class string ready to emit into a ``class=""``
        attribute.

    """
    parts: list[str] = [
        "bg-card",
        "rounded-card",
        "border",
        "border-text-3/10",
        "shadow-sm",
        padding,
    ]
    if center:
        parts.append("text-center")
    if extra:
        parts.append(extra)
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Simple tags
# ---------------------------------------------------------------------------


@register.simple_tag
def button_classes(
    variant: str = "primary",
    size: str = "standard",
    full_width: bool = False,
    is_anchor: bool = False,
) -> str:
    """Return the Tailwind class string for a button.

    Used by ``_button.html`` to keep the class logic out of the template.

    Args:
        variant: Visual style — ``"primary"`` (default), ``"secondary"``,
            ``"ghost"``, ``"destructive"``, or ``"accent"``.
        size: Padding scale — ``"standard"`` (default, ``px-5 py-2.5``) or
            ``"compact"`` (``px-4 py-2``).
        full_width: When ``True``, appends ``w-full``.
        is_anchor: When ``True``, appends ``inline-block`` (for ``<a>``
            elements that need to behave as block-level anchors).

    Returns:
        Space-joined Tailwind class string.

    """
    return _button_chrome_classes(variant, size, bool(full_width), bool(is_anchor))


# The glass roundel (SNOW-814's ``.map-glass-roundel``, static/css/map.css):
# a frosted circle floating over the map, and in a map sheet's header the
# shape of every action beside the title. The region sheet's pin and
# download proxies take it from the ribbon roundels they press; the resort
# and location sheets' save stars drew a bare icon beside them until Hugo
# asked for one shape for one act ("the favourite icon on the resort panel
# should appear in a roundel, as per the region panel", 4 Nov 2026). One
# string, so a new roundel cannot drift from the others.
_ROUNDEL_BASE = "map-glass-roundel hover-affordance"


@register.simple_tag
def roundel_classes(extra: str = "") -> str:
    """Return the class string for a glass roundel control.

    The shape a map control or a map sheet's header action takes: the
    ribbon's region pin and download, the custom-area download, and the
    resort and location sheets' save stars all render through this tag.

    Args:
        extra: Classes to append verbatim — a control's own state hook, such
            as ``map-region-pin-control``.

    Returns:
        Space-joined class string.

    """
    return f"{_ROUNDEL_BASE} {extra}" if extra else _ROUNDEL_BASE


# Saved's kinds, in the order the tabs run left to right and the rail top to
# bottom (SNOW-1520). Every reader is offered all five (SNOW-1518): a list a
# visitor cannot have asks them to sign in, and Downloads lists what the
# device holds. So the availability rule is this tuple whole; a kind that
# one day depends on the reader would be filtered here, once, for both.
# The labels are marked here and translated per request in the tag.
_SAVED_CHOICES: tuple[tuple[str, str, str], ...] = (
    ("places", gettext_noop("Places"), "includes/_icon_pin.html"),
    ("routes", gettext_noop("Routes"), "includes/_icon_route.html"),
    ("trips", gettext_noop("Trips"), "includes/_icon_trip.html"),
    ("observations", gettext_noop("Observations"), "includes/_icon_observation.html"),
    ("downloads", gettext_noop("Downloads"), "includes/_icon_downloads.html"),
)


@register.simple_tag
def saved_choices() -> list[dict[str, str]]:
    """Return Saved's kinds in their one order, for the tabs and the rail.

    Returns:
        One dict per kind: ``value`` (the choice saved_panel.js knows it
        by), ``label`` (translated now, for the active language) and
        ``icon_template`` (the glyph the tab and the roundel share).

    """
    return [
        {"value": value, "label": gettext(label), "icon_template": icon}
        for value, label, icon in _SAVED_CHOICES
    ]


@register.simple_tag
def saved_title(saved_tab: str) -> str:
    """Return a Saved sheet's title, naming its tab: "Saved – Places".

    The tabs are icons alone, so the title names the one selected (Hugo,
    18 Nov 2026).

    Args:
        saved_tab: The tab's choice value, as ``saved_choices`` gives it.

    Returns:
        The translated title, or plain "Saved" for a value that is not a
        tab.

    """
    for value, label, _icon in _SAVED_CHOICES:
        if value == saved_tab:
            return gettext("Saved – %(tab)s") % {"tab": gettext(label)}
    return gettext("Saved")


@register.simple_tag
def icon_button_classes(variant: str = "default", extra: str = "") -> str:
    """Return the Tailwind class string for a 44×44 icon-only control.

    Used by the map panels' header close and row actions (SNOW-658), which
    the design draws identically wherever they appear.

    Args:
        variant: ``"default"`` (neutral hover) or ``"destructive"`` (the
            Remove control, which reddens on hover only).
        extra: Any extra Tailwind utilities to append verbatim — the sheet
            header's own negative margins are the only caller today.

    Returns:
        Space-joined Tailwind class string.

    """
    variant_cls = _ICON_BUTTON_VARIANT_CLASSES.get(
        variant, _ICON_BUTTON_VARIANT_CLASSES["default"]
    )
    parts: list[str] = [_ICON_BUTTON_BASE, variant_cls]
    if extra:
        parts.append(extra)
    return " ".join(parts)


@register.simple_tag
def card_classes(
    padding: str = "p-6",
    center: bool = False,
    extra: str = "",
) -> str:
    """Return the Tailwind class string for the card chrome wrapper.

    Used by ``_card.html`` so the library showcase and call sites that
    use the ``{% card %}`` block tag always see identical chrome.

    Args:
        padding: Tailwind padding utility string (e.g. ``"p-6"``).
        center: When ``True``, appends ``text-center``.
        extra: Any extra Tailwind utilities to append verbatim.

    Returns:
        Space-joined Tailwind class string.

    """
    return _card_chrome_classes(padding, bool(center), extra)


@register.simple_tag
def page_shell_classes(extra: str = "") -> str:
    """Return the class string for an ordinary content page's ``<main>``.

    Args:
        extra: Any extra Tailwind utilities to append verbatim.

    Returns:
        Space-joined Tailwind class string.

    """
    return f"{PAGE_SHELL_CLASSES} {extra}".strip()


@register.simple_tag
def input_classes(size: str = "standard", extra: str = "") -> str:
    """Return the class string for a text input.

    Args:
        size: ``"standard"`` (account forms) or ``"compact"`` (dense staff
            panels and debug pages).
        extra: Any extra Tailwind utilities to append verbatim.

    Returns:
        Space-joined Tailwind class string.

    """
    return _input_classes(str(size), str(extra))


@register.simple_tag
def select_classes(size: str = "standard", extra: str = "") -> str:
    """Return the class string for a ``<select>``.

    Args:
        size: ``"standard"`` or ``"compact"``, as for ``input_classes``. An
            unknown value falls back to ``"standard"``.
        extra: Any extra Tailwind utilities to append verbatim.

    Returns:
        Space-joined Tailwind class string.

    """
    size_cls = _SELECT_SIZE_CLASSES.get(str(size), _SELECT_SIZE_CLASSES["standard"])
    return _input_classes(str(size), f"{_SELECT_BASE} {size_cls} {extra}".strip())


# ---------------------------------------------------------------------------
# Block tag: {% card %}…{% endcard %}
# ---------------------------------------------------------------------------


class CardNode(Node):
    """Template node that wraps inner content in the card chrome ``<div>``.

    Parsed by :func:`do_card`.  Accepts keyword arguments for ``padding``,
    ``center``, and ``extra`` — each resolved as a filter expression so
    template variables work (e.g. ``{% card padding=padding_var %}``).
    """

    def __init__(
        self,
        nodelist: template.NodeList,
        padding_expr: template.base.FilterExpression,
        center_expr: template.base.FilterExpression,
        extra_expr: template.base.FilterExpression,
    ) -> None:
        """Initialise the node with its inner nodelist and kwarg expressions.

        Args:
            nodelist: The inner template nodes between ``{% card %}`` and
                ``{% endcard %}``.
            padding_expr: Compiled filter expression for the ``padding``
                kwarg (default resolved to ``"p-6"``).
            center_expr: Compiled filter expression for the ``center``
                kwarg (default resolved to ``False``).
            extra_expr: Compiled filter expression for the ``extra``
                kwarg (default resolved to ``""``).

        """
        self.nodelist = nodelist
        self.padding_expr = padding_expr
        self.center_expr = center_expr
        self.extra_expr = extra_expr

    def render(self, context: Context) -> str:
        """Render the card wrapper with inner content.

        Args:
            context: The current template rendering context.

        Returns:
            HTML string: a ``<div>`` with the card chrome class wrapping
            the rendered inner nodelist.

        """
        padding = self.padding_expr.resolve(context) or "p-6"
        center = self.center_expr.resolve(context)
        extra = self.extra_expr.resolve(context) or ""

        css_classes = _card_chrome_classes(str(padding), bool(center), str(extra))
        inner = self.nodelist.render(context)
        # ``inner`` is a ``SafeString`` returned by ``NodeList.render()``;
        # ``format_html`` passes safe strings through without re-escaping while
        # still escaping ``css_classes`` defensively.
        return format_html('<div class="{}">{}</div>', css_classes, inner)


@register.tag("card")
def do_card(parser: template.base.Parser, token: template.base.Token) -> CardNode:
    """Parse the ``{% card %}`` block tag.

    Accepted kwargs (all optional):

    * ``padding`` — Tailwind padding string, default ``"p-6"``.
    * ``center`` — boolean, default ``False``.
    * ``extra`` — extra Tailwind utilities, default ``""``.

    Each value is compiled as a filter expression so template variables
    can be passed (e.g. ``{% card padding=padding_var %}``).

    Args:
        parser: The Django template parser.
        token: The opening ``{% card … %}`` token.

    Returns:
        A :class:`CardNode` instance.

    Raises:
        TemplateSyntaxError: If an unrecognised kwarg is supplied or if
            the syntax of a kwarg is malformed.

    """
    bits = token.split_contents()
    tag_name = bits[0]

    # Defaults
    _DEFAULTS: dict[str, str] = {
        "padding": '"p-6"',
        "center": "False",
        "extra": '""',
    }
    kwargs: dict[str, str] = dict(_DEFAULTS)

    for bit in bits[1:]:
        if "=" not in bit:
            raise TemplateSyntaxError(
                f"'{tag_name}' tag kwargs must use key=value syntax, got: {bit!r}"
            )
        key, _, raw_value = bit.partition("=")
        if key not in kwargs:
            raise TemplateSyntaxError(
                f"'{tag_name}' received unknown kwarg {key!r}. "
                f"Allowed: {', '.join(_DEFAULTS)}"
            )
        kwargs[key] = raw_value

    nodelist = parser.parse(("endcard",))
    parser.delete_first_token()

    return CardNode(
        nodelist=nodelist,
        padding_expr=parser.compile_filter(kwargs["padding"]),
        center_expr=parser.compile_filter(kwargs["center"]),
        extra_expr=parser.compile_filter(kwargs["extra"]),
    )


# ---------------------------------------------------------------------------
# Figures kept whole (SNOW-1742)
# ---------------------------------------------------------------------------

_FIGURE_SEPARATOR = " · "
_NO_BREAK_SPACE = "\u00a0"


@register.filter(is_safe=True)
def keep_figures_whole(value: str | None) -> str:
    """Keep each " · "-separated figure of ``value`` on one line.

    Spaces inside a figure become no-break spaces, and so does the space
    before each "·", so a line breaks only after a separator. A value with
    no separator (a translation that drops it) is returned as it is.
    ``is_safe``: only spaces change, so an escaped value stays escaped.

    Args:
        value: The line, such as "Your recordings · Sun 21 Dec · 22.8 km".

    Returns:
        The line with its figures kept whole; "" for None.

    """
    if not value:
        return ""
    text = str(value)
    if _FIGURE_SEPARATOR not in text:
        return text
    parts = [
        part.replace(" ", _NO_BREAK_SPACE) for part in text.split(_FIGURE_SEPARATOR)
    ]
    return f"{_NO_BREAK_SPACE}· ".join(parts)
