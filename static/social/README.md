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
