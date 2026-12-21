---
name: swiss-problem-terrain-is-the-slabs-model
description: SLABS model paints Swiss problem terrain elevated or high; ground_class in track/slabs.py and slabs_core.js, level 4 fallback
status: current
last-reviewed: 2026-12-21
---

# Swiss problem terrain is painted by the SLABS model

**Decision.** In a Swiss region whose bulletin has a core zone and whose
danger is under level 4, the problem-terrain layer rates each slope of 30° and
over with the SLABS model and paints it **elevated** (burnt orange,
`--color-slabs-elevated`) or **high** (crimson, `--color-slabs-high`). Slight
ground is clear. Every other region keeps the paint of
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
  JavaScript) takes a core zone, a height, an octant and a 5° slope band. The
  map, the location sheet (SNOW-1721) and a route (SNOW-1723) all call it, so
  they cannot disagree about one slope. The slope is the band's midpoint,
  because the tiles hold nothing finer.
- **Two twins, one fixture.** The map classes pixels on the device and the
  sheet is rendered on the server. `track/slabs.py` and
  `static/js/slabs_core.js` are both held to `tests/fixtures/slabs_cases.json`,
  which `scripts/slabs_reference.py` writes from arithmetic of its own.
- **Not used from level 4 up**, SLF's 4− included (Hugo, 21 Dec 2026): the
  model is weak there, with few tours to learn from.
- **Its own two colours.** A class is not a danger level, so the pair is not
  the EAWS orange and red. The values are Claude's, for Hugo to judge on
  staging.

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
