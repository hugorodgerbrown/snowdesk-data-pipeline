---
name: ui-icons-are-house-stroke-partials
description: UI icons — _icon_*.html stroke partials, 24×24 stroke-2; one icon per content type (Places pin, Trips people); two filled map glyphs exempt
status: current
last-reviewed: 2026-11-17
---

# UI icons are house stroke partials

> Amended by [an-open-panel-inverts-its-roundel](an-open-panel-inverts-its-roundel.md) (SNOW-1516): `_icon_observation.html`'s binoculars are a house stroke now, so two glyphs are excepted, not three.
>
> Amended by SNOW-1521: one icon per content type, in the table below.

**Decision.** Every icon in the site chrome is a `templates/includes/_icon_*.html`
partial: a `24 24` viewBox, `fill="none"`, `stroke="currentColor"`,
`stroke-width="2"`, `aria-hidden="true"`, with a `size` parameter and an
optional `svg_class`. One partial per mark, and every surface that shows
that mark includes it — an icon is never drawn inline in a calling
template.

Two glyphs are the named exception, and they are filled Font Awesome
Free paths on a 512 grid, each carrying its CC BY 4.0 attribution inline:
the map's favourites star and community-report flag (`static/js/map.js`,
with the same two paths repeated as the legend key in
`public/partials/_map_embed.html`). They are MapLibre SDF
symbols painted at roughly 18px over aerial imagery, where a 2px stroke
washes out and a filled silhouette does not. Every other icon is an
outline, so a roundel glyph reads the same on either ground when an open
panel inverts it.

**One icon per content type** (SNOW-1521). Each kind of content has one
icon, and every surface that shows that kind uses it: the Saved lists'
roundels, Saved's tabs, sheet headers and tiles, search rows, menus and
Help. Before it a saved place, a region and a search result swapped icons
from surface to surface, Trips had none of its own and Downloads drew an
arrow in some places and a frame in others.

| Content | Icon | Partial |
|---|---|---|
| Saved, the group | star | `_icon_favourite.html` |
| Places | placemark pin | `_icon_pin.html` |
| Routes | route line | `_icon_route.html` |
| Trips | two people | `_icon_trip.html` |
| Observations | binoculars | `_icon_observation.html` |
| Downloads | frame | `_icon_downloads.html` |

The rail and the tabs, until SNOW-1779 removed them, read the table from one place, the `saved_choices`
tag (`apps/public/templatetags/components.py`). The star stays on the save
toggles, which put a thing into Saved. A download control carries the frame
in its idle state; its busy, refresh and error glyphs are state marks, not
content types. Terrain mode takes the slope glyph (`_icon_slope.html`),
since its job is steep ground, and Help's "Test 3D" a "3D" text mark, the
3D switch's own face. The map key keeps its flag marks for observations
(`_icon_observation_family.html`), because they match what is painted on
the map, and the map paint is not part of this rule.

**Why.** The rule exists because of what happened without it. The service-
worker update banner's refresh mark lived inline in
`includes/_overlay_banner.html`, the one glyph in the tree with no partial
behind it, and it was corrupt: a Feather `refresh-cw` that kept the first
arrowhead and one arc, dropped the second subpath, and left the arc's
`L23 10` running as a straight chord back across the circle. It drew, it
was wrong, and it survived a year of review because there was no second
copy to compare it against and no rule saying it should have been a
partial (SNOW-869).

Writing the rule down immediately found the other two. The same template
drew the off-season strip's calendar and the off-map nudge's struck-through
pin inline, and the calendar had a second copy in `includes/nav.html`'s
season trigger at a different size — the failure mode from the opposite
direction: not one copy nobody could check, but two that had to be edited
in step and would not have been. Both are partials now, so the rule below
describes the tree rather than an intention for it.

The uniform geometry is what makes copies comparable at all. Two marks at
the same box size read as the same weight only if they share a grid and a
stroke width, so "24×24, stroke 2" is not a style preference — it is the
thing that lets a reviewer see that one glyph is heavier than the rest and
ask why. The two exceptions are legible precisely because they are
enumerated here.

**Consequences.** A new kind of content gets a row in the table above and
one partial. A new mark means a new `_icon_*.html`, not an inline
`<svg>` in the template that happens to need it first — and a second
surface wanting the same mark includes the partial rather than pasting the
path. Every icon partial is registered in the component library, in
`ICON_PARTIALS` (`apps/design_system/design_tokens.py`), and browsable as the
"UI icons" foundation at `/_components/?slug=ui-icons`;
`tests/design_system/test_design_tokens.py` fails on one that is not. Until
5 Nov 2026 this record said the opposite — that an icon is a primitive of a
composed surface and needs no entry — which left forty glyphs that a designer
could only compare by opening forty files. Hugo's rule that day: all icons
are in the component library.

A third filled glyph needs an argument that answers this file, not a
precedent from the two above — "there is already a filled one" is not
the reason either of them is filled. A path taken from a third-party set
carries its licence attribution in the partial's header comment, as the
existing two do; the project depends on no icon webfont and adding one
would be a separate decision.
