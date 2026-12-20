---
name: the-weather-page-summarises-by-climate-band
description: Weather page climate bands — Northern, Inner, Southern Alps cards, band_for prefix table, BandStory, day kind headings, storm badge
status: current
last-reviewed: 2026-12-18
---

# The weather page summarises by climate band (SNOW-1690)

Builds on
[`the-weather-site-is-a-host-routed-app`](the-weather-site-is-a-host-routed-app.md)
and
[`storm-candidates-are-detected-on-the-grid-and-linked-through-resorts`](storm-candidates-are-detected-on-the-grid-and-linked-through-resorts.md).

**Decision.** The staff weather page tells each day by **climate band**,
not by country. It shows three cards, always in this order: Northern Alps,
Inner Alps and Southern Alps. Each card's day lines count only the grid
points in that band, whichever country they are in.

**Update (Hugo, 18 Dec 2026).** The three cards are retired for one
snowfall table under the map: a row per band, in the same order, and a
column per day, each cell the band's snow as a weather symbol (none,
light, moderate, heavy), never a number (`services/snowfall.py`,
`_snowfall_table.html`). The cards' lead paragraph, day lines and
warm-up sentence went with them. The word the reader sees for a storm is
now "Snow alert"; the code keeps its storm names. The bands, their order
and the mapping below are unchanged.

- **Every avalanche region is in exactly one band.** The mapping is a
  table from region-code prefix to band in
  `apps/weather/services/climate_bands.py`, and the longest prefix wins.
  Switzerland goes by major region: CH-1, CH-2, CH-3, CH-8 and CH-9 are
  North; CH-4, CH-5 and CH-7 are Inner; CH-6 is South. Austria and Italy
  go by sub-region where a major region straddles the ridge. France goes
  by massif, because French codes do not nest under their major region's.
  A test sweeps every region in the fixtures, with no exemption list.
- **A grid point's band is its region's band.** `load_story` finds every
  point's region in one `regions_for_points` call. A point outside every
  region is in no band. It stays on the map but is in no card.
- **The page is about the weather.** A card's lead tells the band's week:
  its snowiest day, the week's total, the longest dry spell, how the
  freezing level moves, and the warm-up after its first storm. Each day
  line can say what share of the band's points get 10 cm or more.
- **Every day is headed by its day kind** (SNOW-1692). `day_kind` works
  one kind out from the 700 hPa wind, where the snow falls hardest and
  the freezing level: north-west flow (Nordstau), west flow (Westlage),
  south flow (Südstau), mild high pressure, dry, rain or mixed. The wind's
  sector is the storm detector's (`label_pattern`), so the page and the
  detector share one set of bounds. A Nordstau needs the Northern Alps to
  be the snowiest band, and a Südstau the Southern Alps; snow that fits no
  flow, or a snowy day with no wind reading, is mixed. Mild high pressure
  is a dry day with every band's highest freezing level at 2,500 m or
  above. The headline is plain words that name the snowiest band and its
  amount ("Snow on the north side of the Alps: 10–25 cm in the Northern
  Alps"), with the name underneath ("Nordstau", "High pressure"). A
  Südstau whose north side is dry and gusty adds "Föhn likely to the
  north". Dry, rain and mixed days have no name line; a day with no
  readings is headed by its date.
- **A storm is a callout, not the frame.** Storms were still found per
  country here; since SNOW-1694 they are found on the whole grid and list
  every country they cover
  ([why](storms-are-connected-areas-on-the-grid.md)). A storm **falls on**
  a band when, on one of its own days, a point in one of its countries in
  that band gets `STORM_POINT_SNOW_CM` or more. It is named on that band's day lines for
  those days, once per pattern. Two countries' Nordstau on the same day
  read as one Nordstau. `Story.storms` lists every storm in the run once,
  so a storm over two bands, or over none, is still one storm on the map.
  On a storm day the heading keeps the day kind, and the storms show
  under a "Storm" badge, each with its countries and days (SNOW-1692): a
  storm's pattern is read over its whole window and can differ from the
  day's kind, so it no longer takes the heading's place.
- **The code is named for weather.** The view is `weather_page`. The
  templates are `weather_page.html`, `_weather_map.html` and
  `_band_card.html`. The storm data keeps its names: the storm grid,
  `StormCandidate`, `detect_storms` and the `STORM_*` settings. So do the
  map scripts (`storm_map.js`, `storm_days.js`) and their DOM hooks.
  Staging still serves the page at `/storms/`.

**Why.**

- **The Alps' weather splits along the ridge, not along borders.** A
  north-westerly flow piles snow up against the northern ranges of
  Switzerland, Austria and Bavaria at once. A southerly flow does the same
  from Ticino to Friuli. Country cards told one storm two or three times
  and mixed both sides of the ridge in one summary.
- **The mapping is held in code, not on the region model.** It is a
  judgement that changes only when someone rethinks it, and the place to
  review it is a diff (Hugo reviews the Austrian, Italian and French
  entries in the PR). A model field would need a migration and an
  admin edit for every change, and the data feed would have to carry it.
- **Weather first** (Hugo, SNOW-1690). Most days have no storm, and a page
  framed by storms has nothing to say on those days. Calm spells, freezing
  level and wind are what a forecaster reads the week by.

**Consequences.**

- A new region code that no prefix starts has no band, and its points are
  in no card until an entry is added. The fixture sweep in
  `tests/weather/services/test_climate_bands.py` fails when a fixture
  gains such a region.
- The Pyrenees and Corsica are mapped South only so that the sweep passes.
  The grid's box (43.5–48.5 N) never reaches them.
- The per-country storm details (resorts hit, forecasts that showed it)
  have left the cards. They are still on the `StormCandidate` row and in
  the admin.
- The cached story's key is `weather-story:v4`, so a story pickled before
  the bands is never read back.
