---
name: aspects-name-the-gap
description: Aspect and elevation everywhere — rose and elevation icon beside their words, aspect_summary "All but S, SW", "2,600 m"
status: current
last-reviewed: 2026-11-17
---

# Aspects name the gap

**Decision.** 17 November 2026, Hugo. Every surface that says where an
avalanche problem is writes it the same way, in one component:

- **Aspects** come from `aspect_summary` in
  `apps/bulletins/services/alert_wording.py`. Up to four are listed
  clockwise from north ("N, NE, E"). Five to seven name what is missing
  ("All but S, SW"). All eight read "All aspects".
- **Heights** are grouped in the reader's locale with a spaced unit:
  "above 2,600 m", "1,800–2,400 m". `ElevationBounds.display`
  (`apps/public/bulletin_panels.py`) and the alert prose both use
  `alert_wording.metres`.
- **One component**, `templates/includes/_aspect_elevation.html`: the
  aspect rose beside its words, then the elevation icon beside the band,
  on one row that wraps on a narrow card. The Today card passes a title,
  which sits above the row; the problem card (region sheet, Saved, place
  sheet, bulletin page) draws the row alone. Until this change the Today
  card drew the rose but never the elevation icon, though the icon
  existed. A half with no data is left out: no rose without aspects, no
  icon without a band. The "Since …" strip and alerts use the same aspect
  words in their sentences ("now on all but S, SW above 2,600 m").

**Why.** Two formats had grown up for the same data. The Today card wrote
clockwise ranges, with a middle point for runs of five or more
("W–NE–SE"). The problem card listed every aspect ("N, NE, E, SE, W, NW")
beside a mountain icon. The range form was ambiguous: "W–NE–SE" reads as
three aspects, and hides both that N is in and that S and SW are out.
Listing every aspect is unambiguous but runs to seven names. Naming the gap
never lists more than four, and it says plainly which side is out, which
is what the reader needs to know.

**Options weighed** (mockups in the project's
`aspect-elevation-2026-11-17/` folder). Words: A, list every aspect; B,
name the gap (chosen); C, clockwise start → end ("W → SE"), the shortest,
but it only works if the reader knows it runs clockwise, and it is no help
in the prose, which has no rose beside it. Layout: 1, each icon beside its
words (chosen, Hugo); 2, both icons first and one line of text, which
makes the reader match icon to words; 3, icons with captions underneath,
clear but taller.
