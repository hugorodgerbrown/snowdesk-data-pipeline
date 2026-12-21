# Social share assets

## `og-default.png`

The default OpenGraph / Twitter share card (1200×630, the
`og:image` / `summary_large_image` ratio). It is referenced site-wide by the
`og:image` and `twitter:image` tags in
[`apps/public/templates/public/base.html`](../../apps/public/templates/public/base.html)
and used on every page that does not override the `og_tags` block.

**What it shows:** a render of the Snowdesk map page — the Swiss avalanche
danger choropleth with the bulletin footer strip. It is a static card; it does
not reflect the danger level, region, or date of any specific bulletin
(dynamic per-page OG generation is a separate, future ticket).

**Provenance (SNOW-221):** produced from a 2× (2400×1260) screenshot of the
live map page, downscaled and compressed to land under the 300 KB unfurl
budget. There is no committed source artefact — to regenerate, recapture the
screenshot and re-run the transform below (requires the dev `sharp` package):

```js
const sharp = require('sharp');
await sharp('<source-screenshot>.png')
  .resize(1200, 630, { fit: 'cover' })
  .flatten({ background: '#2d4a3e' })  // brand green; drops any alpha at edges
  .removeAlpha()                        // opaque, no alpha channel
  .png({ compressionLevel: 9, palette: true, colours: 128, quality: 80 })
  .toFile('static/social/og-default.png');
```

`tests/public/test_og_image.py` locks the binding spec (1200×630, opaque,
< 300 KB) against the committed file.

## `og-explorer.jpg`

The GPX Explorer's share card (gpx.snowdesk.info), referenced by the
`og:image` / `twitter:image` tags in
[`templates/explorer/base.html`](../../templates/explorer/base.html).

**What it shows:** the Verbier example day (`example/verbier-ski-day.gpx`)
drawn by the explorer on the swisstopo winter map, with the map controls
hidden, beside the headline "See your ski day on the Alps map" and the leg
colour key (lift `#0d9488`, climb `#64748b`, descent `#c026d3`, as in
`src/css/main.css`).

**Provenance:** a 2× screenshot of the drawn map, composed into a 1200×630
card in a headless browser and saved as a progressive JPEG at quality 85
(about 180 KB). A JPEG rather than a palette PNG: quantising the map to the
colours a PNG needs to stay under 300 KB lost the leg colours.
`tests/public/test_og_image.py` holds it to the same spec as `og-default.png`.

## `og-claude.jpg`

The share card of the `/claude/` page (Snowdesk in Claude, SNOW-1606),
referenced by the `og:image` / `twitter:image` tags in that page's own
`og_tags` block
([`apps/public/templates/public/claude.html`](../../apps/public/templates/public/claude.html)).

**What it shows:** the top of the homepage's Ask Claude capture
(`static/img/home/mcp-desktop.jpg`): the question "What are the conditions
like in Verbier today?" and the start of Claude's answer from Snowdesk.

**Provenance:** the top 603 px of `mcp-desktop.jpg` (1200×900), so the crop
ends between two table rows rather than through one, pasted 14 px down onto
a white 1200×630 canvas and saved with Pillow as a progressive JPEG at
quality 85 (about 65 KB):

```python
from PIL import Image

src = Image.open("static/img/home/mcp-desktop.jpg").convert("RGB")
card = Image.new("RGB", (1200, 630), (255, 255, 255))
card.paste(src.crop((0, 0, 1200, 603)), (0, 14))
card.save("static/social/og-claude.jpg", "JPEG", quality=85, progressive=True, optimize=True)
```

`tests/public/test_og_image.py` holds it to the same spec as `og-explorer.jpg`.

## `og-weather.jpg`

The weather page's share card (`/weather/`), referenced by the `og:image` /
`twitter:image` tags in
[`templates/weather_site/base.html`](../../templates/weather_site/base.html).
Hugo chose its layout from two mockups on 21 Dec 2026.

**What it shows:** top left, "Snowdesk Weather", the headline "7-day
forecast" on one line and Hugo's line "Snow, wind, and temperature for the
next 7 days, across the Alps." (21 Dec 2026). Behind it on the right, the
page's map for Thu 24 Dec 2026 from that week's run (a widespread snow
day), wind streaks on, roundels hidden; `snowdesk.info/weather` top right.
Along the bottom left, quiet and behind the map, the page's "Snowfall by
day" table for Mon 21 to Sun 27 Dec (the three past days cropped off): its
white made transparent, at 75% opacity, and faded out under the map's
soft left edge (Hugo, 21 Dec 2026: the table must not compete with the map). It is static: it does not
change with the forecast, and the page's card text is evergreen to match.

**Provenance:** 2× screenshots, in a 1500×1000 headless Chromium viewport,
of `https://snowdesk.info/weather/?day=2026-12-24`: the map element
(`[data-testid=storm-map]`, with `[data-testid=storm-map-roundels]` and
`.maplibregl-ctrl` hidden) and the table (`[data-testid=snowfall-card]`,
its band names and the forecast days cropped and joined). Both were composed
into a 1200×630 HTML card set in DM Sans (`static/fonts/dm-sans-latin.woff2`),
screenshotted at 1×, and saved with Pillow as a progressive JPEG at quality
85 (about 140 KB). There is no committed source artefact; to regenerate,
repeat the capture on a snowy day.

## `briefing/`

The cover photographs of the daily social briefing (SNOW-1630), the
Instagram carousel's first slide
([`apps/public/templates/public/social/_slide_cover.html`](../../apps/public/templates/public/social/_slide_cover.html)).
`apps.public.social_briefing.hero_path` picks `briefing/<resort slug>.jpg`
when the static file exists and `briefing/_fallback.jpg` otherwise, so a
resort gains its own cover by adding a file here and nothing else.

- **`verbier.jpg`** (1600×1143, progressive JPEG): the 3D panorama of the
  Verbier and Mont Fort terrain from the map, the image the approved cover
  design was drawn on.
- **`_fallback.jpg`** (1600×1143): a plain gradient from pale green-grey
  to the page background, for every resort without a photograph of its own.

Both are cropped to the cover's top 760 px with `object-fit: cover`, so the
centre of the frame should hold what matters. They were supplied with the
ticket; there is no committed source artefact.
