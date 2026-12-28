---
name: sync-with-bulletin-is-the-filter-set-by-the-bulletin
description: Terrain panel's Sync with bulletin — steep terrain filter set per region by the bulletin's rules, hatch where unknown, not SLABS
status: current
last-reviewed: 2026-12-27
---

# Sync with bulletin is the filter, set by the bulletin

**Decision.** In the phone's Terrain panel, **Sync with bulletin** hands the
steep terrain filter to the bulletin (SNOW-1749; Hugo, 27 Dec 2026). It is the
filter's own layer, tiles and palettes with a different classifier
(`static/js/terrain_sync_core.js`). Each region follows its own bulletin for the
map's day, on ground of 30° and over, and the reader's own settings are kept
untouched and come back when it goes off.

It stands beside Problem terrain, which stays in Avalanche. They answer the same
question two ways: Problem terrain colours the ground by danger, with the SLABS
model where it is Swiss
([`swiss-problem-terrain-is-the-slabs-model.md`](swiss-problem-terrain-is-the-slabs-model.md));
sync marks the slopes the bulletin names, and nothing more.

- **An aspect keeps its own heights.** The rules are the ones the
  problem-terrain layer already reads, and each is matched as a pair. "North
  above 2,400 m, south below 2,000 m" merged into one filter would mark north at
  1,900 m, which no bulletin said.
- **Hatched means nobody has said.** Steep ground is hatched where no region has
  a bulletin that day, where the bulletin describes the ground only in words, and
  where the day failed to load. It is the filter's no-data hatch, which readers
  already know.
- **Clear means the bulletin does not name it**, which is not the same as safe.
  Help says so, one tap from the panel's "?" side (Read more on the Sync
  entry). The panel said it under the switch until the product owner took the
  line out (28 Dec 2026).
- **Nothing is painted while the day loads.** A hatch would claim there is no
  bulletin before anyone knows.
- **The reader's own settings are hidden, not locked.** In the filter's sheet
  a line says the bulletin sets aspect and elevation on slopes of 30° and over,
  and only Colour shows. Dimmed controls would show the reader's values under
  that line, and the bulletin's differ by region, so there is no one value to
  show instead.
- **It holds only where its switch is drawn.** The choice is stored on the
  device, and outside the phone's bar it has no effect, so nobody meets a
  filter they have no way to switch back.
- **One request feeds both layers.** The day's rules are held once, for
  whichever of sync, Problem terrain and the open panel wants them. They are
  read again when a listed region's outline lands late, or its ground would stay
  hatched.

**Rejected.**

- **Copying the bulletin's values into the reader's filter.** It loses the
  reader's settings, goes stale with the day, and can hold one region only.
- **A flat grey for ground with no answer.** Grey reads as a rating, the lowest
  one. The hatch already means "no data" on this layer.
- **Rating the ground with SLABS here too.** That is Problem terrain, twice.
- **Leaving unknown ground blank.** Blank already means "not named".
