"""tests/public/test_pwa_icons.py — assertions on the checked-in PWA icon PNGs.

The four PNGs in each of ``static/icons/pwa/`` and
``static/icons/pwa-staging/``, plus the notification badge that sits
alongside them, are build artefacts of ``bin/build-pwa-icons``
(``npm run build:icons``), committed rather than generated at deploy time.
Nothing in the request path reads their pixels, so a regression in the build
script ships silently and only surfaces as a wrong-looking tile on somebody's
home screen — days later, on a device nobody is testing on. These tests read
the bytes off disk and assert the properties that have actually broken:

1. **No border under the OS mask.** Android crops a maskable icon to a
   circle that reaches the midpoint of each edge; iOS crops the
   apple-touch icon to a squircle that clips its corners. Both flattened
   PNGs must therefore be backed by the tile's own colour. SNOW-151 fixed
   this for the production maskable (cream padding showed a border); the
   staging maskable, whose canvas was a shade darker than its rect fill,
   and the production apple-touch icon, flattened onto the cream manifest
   ``background_color``, were later fixed the same way.
2. **Every mark fits the circle Android shows.** The home-screen launcher
   shows only the middle two thirds of a maskable icon (SNOW-1112
   follow-up).
3. **The notification badge is a silhouette.** Android keeps only the
   alpha channel of a notification's ``badge`` and tints what survives, so
   an edge-to-edge opaque PNG becomes a solid white block in the status
   bar — precisely what passing ``icon-192.png`` as the badge did
   (SNOW-874). The badge is the one file here that must *keep* its alpha.
4. **One mark everywhere.** The launcher artwork (``static/icons/app-icon.svg``)
   and every favicon draw the same two peaks, and both peaks are
   symmetrical at one apex angle.
5. **The alert icons are in the EAWS colours (SNOW-1576).** Five 192px
   tiles, one per danger level, whose fill is the level's EAWS colour and
   level 5's the red-and-black chequer, with the build script's colours
   pinned to the tokens in ``src/css/main.css``.

Pixel colours are read with Pillow rather than decoded by hand; the alpha
assertion reads the PNG IHDR byte directly, which needs no decoder at all.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest
from django.conf import settings
from PIL import Image, ImageChops

# Tile colours, one per icon set — the fill of the rounded rect in the
# artwork itself. Mirrors TILE_COLOUR_PRODUCTION / TILE_COLOUR_STAGING in
# bin/build-pwa-icons; the production value is additionally asserted
# against static/favicon.svg below, so the three cannot drift apart
# silently.
TILE_COLOURS = {
    "pwa": (0x2D, 0x4A, 0x3E),
    "pwa-staging": (0xB4, 0x53, 0x09),
}

ICON_SETS = sorted(TILE_COLOURS)

# The two variants that are flattened onto an opaque backdrop. The
# purpose:any icons (192/512) keep their alpha deliberately — the browser
# composites those itself.
OPAQUE_ICONS = ["icon-maskable-512.png", "apple-touch-icon-180.png"]


def _icons_dir() -> Path:
    """Return the directory holding both committed PWA icon sets."""
    return Path(settings.BASE_DIR) / "static" / "icons"


def _icon_path(icon_set: str, name: str) -> Path:
    """Return the on-disk path of one committed icon PNG."""
    return _icons_dir() / icon_set / name


def _rgb(path: Path, x: int, y: int) -> tuple[int, int, int]:
    """Return the RGB triple at ``(x, y)`` of the PNG at ``path``."""
    with Image.open(path) as image:
        pixel = image.convert("RGB").getpixel((x, y))
    assert isinstance(pixel, tuple)
    return (pixel[0], pixel[1], pixel[2])


def _edge_samples(size: int) -> dict[str, tuple[int, int]]:
    """Return the four cardinal edge midpoints of a ``size``-square image.

    These are the outermost points an Android circular mask keeps — the
    circle inscribed in the square touches the square exactly here, so
    any padding colour that differs from the tile shows as a border ring
    precisely at these four points and nowhere else.
    """
    mid = size // 2
    return {
        "top": (mid, 0),
        "bottom": (mid, size - 1),
        "left": (0, mid),
        "right": (size - 1, mid),
    }


@pytest.mark.parametrize("icon_set", ICON_SETS)
def test_maskable_icon_has_no_border_at_cardinal_edges(icon_set: str) -> None:
    """The maskable icon's edge midpoints are the tile colour (SNOW-151).

    Android's adaptive-icon mask crops to a circle that touches each edge
    at its midpoint. The maskable variant shrinks the artwork well inside
    that circle, so those four points fall on the canvas, not the artwork —
    and any canvas colour other than the tile's own reads as a border
    ring against the launcher background.
    """
    path = _icon_path(icon_set, "icon-maskable-512.png")
    assert path.exists(), f"maskable icon not found at {path}"
    expected = TILE_COLOURS[icon_set]
    for edge, (x, y) in _edge_samples(512).items():
        assert _rgb(path, x, y) == expected, (
            f"{icon_set}/icon-maskable-512.png has {_rgb(path, x, y)} at the "
            f"{edge} edge midpoint, expected the tile colour {expected}. "
            "Android's circular mask reaches this pixel, so a mismatch shows "
            "as a border ring. Rebuild with `npm run build:icons`."
        )


@pytest.mark.parametrize("icon_set", ICON_SETS)
def test_maskable_marks_sit_inside_the_circle_android_shows(icon_set: str) -> None:
    """Every light mark on the maskable icon is inside Android's visible circle.

    Android's home-screen launcher draws a maskable icon as an adaptive
    icon, showing a circle two thirds of the canvas wide; it is the
    tightest crop the icon gets (the launch splash shows all of it).
    Built to the looser W3C 80% safe zone, the old season label's corners
    and the staging asterisk were sliced off (SNOW-1112 follow-up).
    """
    path = _icon_path(icon_set, "icon-maskable-512.png")
    with Image.open(path) as img:
        rgb = img.convert("RGB")
    size = rgb.width
    visible = size / 3
    # Each pixel's darkest channel: above 200 only on the cream marks.
    red, green, blue = rgb.split()
    darkest = ImageChops.darker(ImageChops.darker(red, green), blue).tobytes()
    furthest = max(
        math.hypot(i % size + 0.5 - size / 2, i // size + 0.5 - size / 2)
        for i, value in enumerate(darkest)
        if value > 200
    )
    assert furthest < visible * 0.95, (
        f"{icon_set}/icon-maskable-512.png has a mark {furthest:.0f}px from "
        f"the centre; Android shows only {visible:.0f}px. "
        "Rebuild with `npm run build:icons`."
    )


@pytest.mark.parametrize("icon_set", ICON_SETS)
def test_maskable_marks_are_centred_in_the_circle(icon_set: str) -> None:
    """The marks' bounding box is centred on the maskable canvas.

    The favicon's mountain sits below the middle of its square, which reads
    as too low once Android frames it in a circle, so the build centres
    the marks themselves rather than the tile they are drawn on.
    """
    path = _icon_path(icon_set, "icon-maskable-512.png")
    with Image.open(path) as img:
        rgb = img.convert("RGB")
    red, green, blue = rgb.split()
    darkest = ImageChops.darker(ImageChops.darker(red, green), blue)
    bbox = darkest.point(lambda value: 255 if value > 200 else 0).getbbox()
    assert bbox is not None
    left, top, right, bottom = bbox
    centre = rgb.width / 2
    assert abs((left + right) / 2 - centre) <= 2, bbox
    assert abs((top + bottom) / 2 - centre) <= 2, bbox


@pytest.mark.parametrize("icon_set", ICON_SETS)
def test_apple_touch_icon_has_no_fringe_at_corners(icon_set: str) -> None:
    """The apple-touch icon's corners are the tile colour.

    iOS rounds home-screen icons with a squircle whose curvature differs
    from the artwork's own ``rx``, so slivers of whatever the PNG was
    flattened onto survive at the corners. Flattening onto the tile
    colour makes those slivers invisible.
    """
    path = _icon_path(icon_set, "apple-touch-icon-180.png")
    assert path.exists(), f"apple-touch icon not found at {path}"
    expected = TILE_COLOURS[icon_set]
    corners = {
        "top-left": (0, 0),
        "top-right": (179, 0),
        "bottom-left": (0, 179),
        "bottom-right": (179, 179),
    }
    for corner, (x, y) in corners.items():
        assert _rgb(path, x, y) == expected, (
            f"{icon_set}/apple-touch-icon-180.png has {_rgb(path, x, y)} at the "
            f"{corner} corner, expected the tile colour {expected}. "
            "Rebuild with `npm run build:icons`."
        )


@pytest.mark.parametrize("icon_set", ICON_SETS)
@pytest.mark.parametrize("name", OPAQUE_ICONS)
def test_flattened_icons_have_no_alpha_channel(icon_set: str, name: str) -> None:
    """The flattened PWA icon PNGs are opaque RGB (SNOW-150).

    Android's adaptive-icon system applies a mask (circle, squircle, etc.)
    to the icon. If the PNG retains an alpha channel (PNG color_type 6,
    RGBA), the transparent pixels outside the rounded SVG corners leak
    through the mask as white or black depending on the device launcher,
    making the logo appear shrunken on a coloured background. iOS refuses
    to render transparency in home-screen icons cleanly for the same
    reason.

    This reads the IHDR color_type byte directly from the on-disk PNG
    (offset 25: 8-byte signature + 4-byte length + 4-byte type + 4-byte
    width + 4-byte height + 1-byte bit-depth = offset 25) and asserts it
    equals 2 (RGB). Any other value — including 0 (greyscale) or 6 (RGBA)
    — would indicate the build script is not producing a plain-RGB PNG.
    """
    path = _icon_path(icon_set, name)
    assert path.exists(), f"icon not found at {path}"
    colour_type = path.read_bytes()[25]
    assert colour_type == 2, (
        f"{icon_set}/{name} has color_type={colour_type}, expected 2 (RGB). "
        "It must be opaque RGB so the OS icon mask doesn't leak transparency "
        "at the masked corners. "
        "Regenerate via `npm run build:icons` after fixing bin/build-pwa-icons."
    )


def test_production_tile_colour_matches_the_favicon_rect_fill() -> None:
    """The production tile colour is the brand green in ``static/favicon.svg``.

    Both icon sets are rendered from the launcher artwork, whose tile is
    the favicon's, so the colour the
    flattened PNGs are backed with has to be the colour the artwork's own
    rounded rect is filled with. Asserting it here means a brand-colour
    change that misses ``bin/build-pwa-icons`` fails a test rather than
    reintroducing the border this module exists to prevent.
    """
    red, green, blue = TILE_COLOURS["pwa"]
    for name in ("favicon.svg", "icons/app-icon.svg"):
        svg = (Path(settings.BASE_DIR) / "static" / name).read_text()
        assert f'fill="#{red:02x}{green:02x}{blue:02x}"' in svg, name


def _peak_path(svg_path: Path) -> str:
    """Return the ``d`` attribute of the first ``<path>`` in an SVG — the peaks."""
    match = re.search(r'<path d="([^"]+)"', svg_path.read_text())
    assert match is not None, f"no <path> in {svg_path}"
    return match.group(1)


def test_every_artwork_draws_the_same_peaks() -> None:
    """The launcher artwork and every favicon share one peak path.

    The PWA icons are rendered from ``static/icons/app-icon.svg`` (with a
    snowline) while the tab favicon, the danger-level favicons and the
    notification badge use the plain path in ``static/favicon.svg``. A
    redraw that reaches one file and not the rest would show two different
    logos depending on where the user looks.
    """
    static = Path(settings.BASE_DIR) / "static"
    expected = _peak_path(static / "favicon.svg")
    artworks = [static / "icons" / "app-icon.svg", *sorted(static.glob("favicon*.svg"))]
    for artwork in artworks:
        assert _peak_path(artwork) == expected, artwork.name


def test_peaks_are_symmetrical_at_one_apex_angle() -> None:
    """Both peaks are isosceles and share an apex angle.

    The path is the union of two triangles on one base line: left foot,
    big apex, the valley where the flanks cross, small apex, right foot.
    Each of its four flanks must therefore run at the same gradient, which
    is what makes each peak symmetrical and the two alike.
    """
    path = _peak_path(Path(settings.BASE_DIR) / "static" / "favicon.svg")
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path)]
    foot_l, apex_big, valley, apex_small, foot_r = (
        tuple(numbers[i : i + 2]) for i in range(0, 10, 2)
    )
    flanks = [
        (foot_l, apex_big),
        (apex_big, valley),
        (valley, apex_small),
        (apex_small, foot_r),
    ]
    gradients = [abs((b[0] - a[0]) / (b[1] - a[1])) for a, b in flanks]
    assert max(gradients) - min(gradients) < 0.01, gradients


def test_notification_badge_is_an_alpha_silhouette() -> None:
    """The Android notification badge is a glyph on transparent, not a tile.

    SNOW-874. Android renders a notification's ``badge`` in the status bar
    by discarding its colours, keeping the alpha channel, and tinting what
    survives. The service worker passed ``icon-192.png``, whose rounded
    rect is opaque edge to edge, so the silhouette Android extracted was
    the whole square and the status bar showed a solid white block. The
    notification itself looked perfect, which is why it went unnoticed
    until someone looked at an Android status bar.

    Two properties make a badge a badge, and this asserts both: it keeps
    an alpha channel (color_type 6, the opposite of what
    ``test_flattened_icons_have_no_alpha_channel`` demands of the tiles),
    and it is genuinely a silhouette — some pixels fully transparent,
    some fully opaque. A file that is uniformly opaque passes the first
    check and reproduces the exact bug.
    """
    path = _icon_path("pwa", "badge-96.png")
    assert path.exists(), (
        f"notification badge not found at {path} — "
        "generate it with `npm run build:icons`."
    )

    colour_type = path.read_bytes()[25]
    assert colour_type == 6, (
        f"pwa/badge-96.png has color_type={colour_type}, expected 6 (RGBA). "
        "Android reads the badge's alpha channel and nothing else; a PNG "
        "without one is a solid block in the status bar."
    )

    with Image.open(path) as image:
        alpha = image.convert("RGBA").getchannel("A")
    levels = alpha.getextrema()
    assert levels == (0, 255), (
        f"pwa/badge-96.png has alpha range {levels}, expected (0, 255). "
        "The badge must be a silhouette: fully transparent around the "
        "mountain glyph and fully opaque within it. An all-opaque badge is "
        "the SNOW-874 white square."
    )


# SNOW-1576 — the alert notification icons. The EAWS token each level's
# tile is filled with, and the -fg token its peaks are drawn in.
ALERT_LEVEL_TOKENS = {1: "low", 2: "moderate", 3: "considerable", 4: "high"}


def _css_token(name: str) -> tuple[int, int, int]:
    """Return the RGB triple of one ``--color-*`` token in ``src/css/main.css``."""
    css = (Path(settings.BASE_DIR) / "src" / "css" / "main.css").read_text()
    match = re.search(rf"--color-{re.escape(name)}:\s*#([0-9a-fA-F]{{6}})\s*;", css)
    assert match is not None, f"--color-{name} not found in src/css/main.css"
    return _hex(match.group(1))


def _hex(value: str) -> tuple[int, int, int]:
    """Return the RGB triple of a six-digit hex colour, with or without "#"."""
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def _build_script() -> str:
    """Return the source of ``bin/build-pwa-icons``."""
    return (Path(settings.BASE_DIR) / "bin" / "build-pwa-icons").read_text()


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_alert_icon_exists_at_192(level: int) -> None:
    """Each danger level has a committed 192×192 alert icon."""
    path = _icon_path("pwa", f"alert-level-{level}.png")
    assert path.exists(), f"{path} missing — run `npm run build:icons`."
    with Image.open(path) as image:
        assert image.size == (192, 192)


@pytest.mark.parametrize(("level", "token"), sorted(ALERT_LEVEL_TOKENS.items()))
def test_alert_icon_tile_is_the_level_colour(level: int, token: str) -> None:
    """A point inside the tile's top edge is the level's EAWS colour.

    The top-centre of the tile is clear of the rounded corners and of the
    peaks, so it shows the fill alone.
    """
    path = _icon_path("pwa", f"alert-level-{level}.png")
    assert _rgb(path, 96, 4) == _css_token(f"eaws-{token}")


def test_alert_icon_level_five_is_chequered_red_and_ink() -> None:
    """Level 5's tile holds both the EAWS red and the -fg ink, side by side."""
    path = _icon_path("pwa", "alert-level-5.png")
    red = _css_token("eaws-high")
    ink = _css_token("eaws-low-fg")
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        # One square is 24px: sample the centres of the top row's squares.
        row = {rgb.getpixel((12 + 24 * i, 36)) for i in range(1, 7)}
    assert red in row
    assert ink in row


def test_alert_icon_colours_match_the_eaws_tokens() -> None:
    """The build script's alert colours equal the tokens in main.css.

    ``ALERT_LEVEL_TILES`` and ``ALERT_CHEQUER`` in ``bin/build-pwa-icons``
    are copies, like ``CHIP_COLOURS`` in the alert email; this keeps them
    in step with ``src/css/main.css``.
    """
    script = _build_script()
    tiles = {
        int(level): (_hex(fill), _hex(mark))
        for level, fill, mark in re.findall(
            r"(\d): \{ fill: '(#[0-9a-fA-F]{6})', mark: '(#[0-9a-fA-F]{6})' \}",
            script,
        )
    }
    assert tiles == {
        level: (_css_token(f"eaws-{token}"), _css_token(f"eaws-{token}-fg"))
        for level, token in ALERT_LEVEL_TOKENS.items()
    }
    chequer = re.search(
        r"ALERT_CHEQUER = \{ red: '(#[0-9a-fA-F]{6})', ink: '(#[0-9a-fA-F]{6})',"
        r" mark: '(#[0-9a-fA-F]{6})' \}",
        script,
    )
    assert chequer is not None, "ALERT_CHEQUER not found in bin/build-pwa-icons"
    assert tuple(_hex(v) for v in chequer.groups()) == (
        _css_token("eaws-high"),
        _css_token("eaws-low-fg"),
        _css_token("eaws-very-high-fg"),
    )
