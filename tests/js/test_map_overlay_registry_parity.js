/*
 * tests/js/test_map_overlay_registry_parity.js — every layers-menu row the
 * picker can be asked to toggle must have an entry in the overlay registry.
 *
 * SNOW-761 shipped a Weather row in the layers menu whose key was absent
 * from the picker's layer table. The row was therefore in the DOM,
 * clickable, and wired to a storage key, but the click handler's non-lazy
 * branch does
 *
 *     for (const layerId of OVERLAY_LAYERS[overlayKey])
 *
 * which threw ``... is not iterable`` on an undefined entry. The failure is
 * a nasty shape: the row still flipped aria-checked, so it LOOKED toggled,
 * while the throw happened before any fetch or layer install. Nothing
 * server-side could see it, every Python test passed, and the boot-time
 * restore path — which does not go through this handler — kept working, so
 * a developer who already had the overlay enabled saw a working map.
 *
 * SNOW-897: this was a SOURCE-TEXT assertion, because "the registry is a
 * module-private literal inside an IIFE, so there is nothing to import".
 * That is no longer true — the two near-identical tables became one
 * ``OVERLAY_LAYERS`` in map_state.js, published on ``snowdeskMapState`` —
 * so the check is now a runtime one against the real object. The regexes it
 * used to need are gone, and with them the risk that a reformat of the
 * literal silently made the whole file vacuous.
 *
 * Only the template is still parsed, because ``data-overlay-key`` genuinely
 * is source text: the contract is a correspondence between what the menu
 * renders and what the registry knows.
 *
 * Two sets of keys are deliberately excluded, both because the handler
 * RETURNS before reaching that loop:
 *
 *   - ``country.*``, which dispatch snowdesk:country-toggle instead;
 *   - ``downloads`` (SNOW-904), which is routed to
 *     ``window.pwaDownloadedOverlay``. That bridge owns the
 *     ``cached-tiles-*`` layers directly and paints them itself, so the
 *     key has never been in this registry and must not be added to it —
 *     a basemap swap re-seeds ``overlayState`` wholesale, and this
 *     overlay's whole point is surviving that untouched.
 *   - ``terrain`` (SNOW-1109), the terrain filter's row, routed to
 *     ``window.pwaTerrainFilter``. Its bridge sets the visibility of
 *     ``OVERLAY_LAYERS.terrain_filter`` itself, under the key its storage
 *     uses; the row's key is never looked up in this registry.
 *   - ``unsupported`` (SNOW-1185), "Show unsupported regions", routed to
 *     ``window.pwaUnsupportedRegions``. It owns no layers at all: it
 *     re-filters the micro-region layers through applyCountryFilters, and
 *     an entry here would have a visibility loop hide the whole L4 tier.
 *
 * The three other rows SNOW-904 added — favourites, community_reports and
 * routes — are NOT excluded. They are routed to bridges too, but those
 * bridges hide their layers through ``OVERLAY_LAYERS`` and so genuinely
 * need an entry. Every remaining key does as well: a lazy overlay needs one
 * for its toggle-OFF path even though the layer is installed by the main
 * IIFE.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';

await import('../../static/js/map_state.js');

const { overlayLayers } = window.snowdeskMapState;

const ROOT = join(import.meta.dirname, '..', '..');
const MAP_EMBED = readFileSync(
  join(
    ROOT, 'apps', 'map', 'templates', 'public', 'partials', '_map_embed.html',
  ),
  'utf8',
);

/** Return every data-overlay-key rendered by the layers menu. */
function templateOverlayKeys() {
  const keys = new Set();
  for (const m of MAP_EMBED.matchAll(/data-overlay-key="([^"]+)"/g)) {
    keys.add(m[1]);
  }
  return keys;
}

// SNOW-904: keys whose click is handed to a bridge that owns its own layer
// ids. See the module docstring for why this is two keys and not five.
const BRIDGE_OWNED_LAYERS = new Set(['downloads', 'terrain', 'unsupported']);

describe('layers-menu overlay registry parity', () => {
  it('every non-country row has an entry in OVERLAY_LAYERS', () => {
    const rows = [...templateOverlayKeys()].filter(
      (k) => !k.startsWith('country.') && !BRIDGE_OWNED_LAYERS.has(k),
    );

    expect(rows.length).toBeGreaterThan(0);
    const missing = rows.filter((k) => !(k in overlayLayers));
    expect(
      missing,
      `layers-menu rows with no OVERLAY_LAYERS entry: ${missing.join(', ')}`,
    ).toEqual([]);
  });

  it('reads a plausible template rather than silently matching nothing', () => {
    // Guards the regex above: a parser that quietly returns an empty set
    // would make the assertion vacuous and the whole file worthless. The
    // registry side needs no such guard any more — it is a real object.
    expect(templateOverlayKeys().size).toBeGreaterThanOrEqual(5);
    expect(Object.keys(overlayLayers).length).toBeGreaterThanOrEqual(5);
    expect(overlayLayers).toHaveProperty('weather');
    // SNOW-1504: resorts are not a map layer, so they have no entry.
    expect(overlayLayers).not.toHaveProperty('resorts');
  });
});
