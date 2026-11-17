---
name: aspects-name-the-gap
description: Aspect and elevation wording everywhere — aspect_summary "All but S, SW", _aspect_elevation.html, heights "2,600 m"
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
- **One component**, `templates/includes/_aspect_elevation.html`: the rose
  and one line, "aspects · band", via the `aspect_elevation_line` tag. The
  Today card passes a title and gets the two-line layout; the problem card
  (region sheet, Saved, place sheet, bulletin page) gets one row. The
  problem card's separate mountain icon is gone from this row. The line
  already names the band. The "Since …" strip and alerts use the same
  aspect words in their sentences ("now on all but S, SW above 2,600 m").

**Why.** Two formats had grown up for the same data. The Today card wrote
clockwise ranges, with a middle point for runs of five or more
("W–NE–SE"). The problem card listed every aspect ("N, NE, E, SE, W, NW")
beside a mountain icon. The range form was ambiguous: "W–NE–SE" reads as
three aspects, and hides both that N is in and that S and SW are out.
Listing every aspect is unambiguous but runs to seven names. Naming the gap
never lists more than four, and it says plainly which side is out, which
is what the reader needs to know.

**Options weighed** (mockup in the project's
`aspect-elevation-2026-11-17/format-options.png`): A, list every aspect.
B, name the gap (chosen). C, clockwise start → end ("W → SE"), the
shortest, but it only works if the reader knows it runs clockwise, and it
is no help in the prose, which has no rose beside it.
