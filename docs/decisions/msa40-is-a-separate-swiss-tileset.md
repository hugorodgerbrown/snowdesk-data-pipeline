---
name: msa40-is-a-separate-swiss-tileset
description: MSA40, SLABS steepest ground within 40 m, as its own Swiss terrain-msa tileset; plain disc, national-border cut
status: current
last-reviewed: 2026-12-23
---

# MSA40 is a separate Swiss tileset

**Decision.** The SLABS model's slope input, **MSA40**, is published by the
snowdesk-tiles repo as its own tileset (SNOW-1722), not as a channel of the
terrain-class tiles:

- Tiles: `tiles.snowdesk-data.info/terrain-msa/v1/{z}/{x}/{y}.png`, z12–14,
  with `terrain-msa/v1/tiles.json` holding the encoding, the disc radius, the
  percentile and the "© swisstopo" attribution.
- **Pixel contract.** 8-bit greyscale PNG. Grey = `round(degrees × 2)` in
  0–180, so 0.5° steps and the 30, 35 and 40° thresholds stay exact.
  **255** is no data: outside Switzerland's national border, or a disc that
  holds a nodata cell. Never gentle ground. A tile with no Swiss pixel
  answers **HTTP 204**.
- **What the value is.** The 85th percentile of the slope (the class tiles'
  Horn kernel at its 10 m window, so `sample_slope`'s slope) over the 5 m
  cells within a 40 m disc, computed on a 10 m output grid.

**Why a separate tileset.** Every byte of the class pixel is already used
(height in R,G; octant and band in B; alpha fixed at 255 because a canvas
premultiplies). Repacking it would bump `TERRAIN_CLASS_VERSION` and make every
downloaded area fetch its terrain again for a feature it may not use. A
separate tileset leaves the class contract and offline areas alone, and costs a
second request only where a client asks for it.

**Why a plain disc.** The paper (Degraeuwe et al. 2024, Appendix A.3)
computes MSAx over a *relevant slope area*: a base form aligned with the
gradient, cropped at the nearest terrain fold and forest edge. Hugo chose a
plain 40 m disc for v1 on 21 Dec 2026. Neither repo holds forest data, and
Schmudlach's reference C# code has no stated licence. The disc over-reads where
it crosses a ridge or reaches across a valley floor into a facing slope. If the
SLABS paint looks wrong there, the full method is its own ticket.

**Why the national border, cut on the output only.** The elevation grid is an
Alps-wide composite, and swissALTI3D itself runs a few kilometres past the
border, so a bounding box would publish French, Italian, Austrian and German
ground. The outline is swisstopo's swissBOUNDARIES3D (Liechtenstein not
included), committed in snowdesk-tiles as `terrain/switzerland.geojson`. The
slope and the disc read the real ground on both sides of the border, and only
cells outside the outline are written 255. A slope at the border is then right.

**Read by the app since SNOW-1728**, where `TERRAIN_MSA_TILE_URL` is set: the
map decodes it on the device (`static/js/terrain_msa_core.js`), and the
location sheet and saved routes read z14 on the server
(`track/terrain_msa.py`). Both decoders are held to
`tests/fixtures/terrain_msa/`. What the rating does with it:
[swiss-problem-terrain-is-the-slabs-model.md](swiss-problem-terrain-is-the-slabs-model.md).
