---
name: swiss-problem-terrain-is-the-slabs-model
description: SLABS model paints Swiss problem terrain elevated or high; ground_class, MSA40 slope within 40 m, slope and gentle choices, level 4 fallback
status: current
last-reviewed: 2026-12-28
---

# Swiss problem terrain is painted by the SLABS model

**Decision.** In a Swiss region whose bulletin has a core zone and whose
danger is under level 4, the problem-terrain layer rates each slope with the
SLABS model and paints it **elevated** (light purple,
`--color-slabs-elevated`) or **high** (dark purple, `--color-slabs-high`), over
the region's danger colour. Slight ground is clear. Every other region keeps the paint of
[the-bulletin-terrain-layer-paints-what-it-cannot-decide.md](the-bulletin-terrain-layer-paints-what-it-cannot-decide.md).

**The model.** SLABS is Degraeuwe, Schmudlach, Winkler and Köhler, _Cold
Regions Science and Technology_ 221, 2024,
[doi:10.1016/j.coldregions.2024.104169](https://doi.org/10.1016/j.coldregions.2024.104169).
The paper does not publish its coefficients. Ours are reconstructed from its
risk ratios (Table 1) and class boundaries (Fig. 3), so code and copy say
"reconstructed" or "rebuilt".

`ln risk = S(slope) − S(28) + H(dce) − H(960) + ln(4.3)·(level − 3) + ln(3.4)·(in_aspect − 1)`

A risk of 1.0 is the paper's average point. Elevated starts at 2.52 and high
at 6.73. The knots are in `track/slabs.py`; slopes under 20° and ground more
than 500 m outside the critical height are our extrapolation.

**Why.**

- The bulletin's aspects and heights mark a core zone, not an edge. The rules
  left steep ground just outside it clear and painted every slope inside it
  alike.
- **One rule for every surface.** `ground_class` (`groundClass` in
  JavaScript) takes a core zone, a height, an octant, a 5° slope band and,
  where it is known, MSA40. The map, the location sheet (SNOW-1721) and a route
  (SNOW-1723) all call it, so they cannot disagree about one slope.
- **Two twins, one fixture.** The map classes pixels on the device and the
  sheet is rendered on the server. `track/slabs.py` and
  `static/js/slabs_core.js` are both held to `tests/fixtures/slabs_cases.json`,
  which `scripts/slabs_reference.py` writes from arithmetic of its own.
- **Not used from level 4 up**, SLF's 4− included (Hugo, 21 Dec 2026): the
  model is weak there, with few tours to learn from.
- **Its own two colours.** A class is not a danger level, so the pair is not
  the EAWS orange and red. They were burnt orange and crimson until
  SNOW-1769 drew the slopes over the region colour: orange on an orange region
  disappears, and purple is on no danger level. One hue, two depths, so the
  darker reads as the worse (Hugo, 28 Dec 2026).

## The slope is the steepest ground within 40 m (SNOW-1728)

The paper's slope input is MSA40, not the slope under the skier. Since 23 Dec
2026 the rating reads it from
[its own tileset](msa40-is-a-separate-swiss-tileset.md)
(`TERRAIN_MSA_TILE_URL`).

- **One optional input.** `ground_class` takes `steepest`, in degrees. Without
  it the slope is the band's midpoint and ground under 30° is slight, exactly
  as before. With it there is no 30° floor: a bench in a steep face can be high.
- **No figure is not gentle ground.** No data, a 204, a failed request and a
  broken tile all fall back to the band. The setting empty does the same on
  every surface, which is the rollback.
- **The class boundaries stay.** The published ones belong to MSA40, so the
  paint grew. Measured at Davos, Verbier and Andermatt: ×1.40–1.61 more ground
  coloured, ×1.53–2.05 more of it high, 10–22% of it under 30°, and 1–4% of
  the ground coloured before now clear.
- **Two choices, kept on the device** (Hugo, 23 Dec 2026). "Within 40 m" (the
  default) or "At the point", and "Include ground under 30°", on by default.
  They sit on problem terrain's own page of the layers menu.
  The first changes the input. The second only hides: it drops a pixel or a
  segment whose own band is under 30° after rating, so the location sheet
  still gives the class there and says the map leaves it clear. At the point
  it has nothing to hide, so its row is disabled and reads off; the stored
  value is kept.
- **Routes store it, trips do not.** A saved route's slope record gains
  `steepest`, one figure for each 25 m segment. One unavailable tile omits the
  whole key, so an outage is never stored as an answer. `stale_route_terrain()`
  picks such a route up again.

**Known limits.**

- The aspect and the height are still the point's own. Only the slope looks
  round it.
- The plain disc over-reads across a ridge or a narrow valley floor.
- Exactly level ground has no aspect, so the map leaves it clear however steep
  its surroundings (at most 0.02% of the pixels sampled).
- A route segment under 5° carries no aspect (`ASPECT_FLAT_DEG`), so it is
  unmarked even beside steep ground that the map colours.

**This reverses "never a score".** The route overlay of SNOW-839 described
which problems a route met and never scored it, and SNOW-1062 withdrew it.
On 21 Dec 2026 Hugo accepted a modelled class for each slope, provided the
copy calls it a planning starting point, not a verdict. A total for a route is
still not shown (SNOW-1724 is deferred).

**Consequences.**

- A payload a device cached before SNOW-1719 has no `core_zones` and paints by
  the rules.
- A malformed zone is no zone. The model never guesses at a missing number.
- The trip planner's metres of problem terrain
  (`apps/trips/services/exposure.py`) keep the bulletin's rules, so they can
  differ from the map on one slope.
- The paper blurs the critical aspects at their edges. We do not: a slope is
  in or out by its octant.
