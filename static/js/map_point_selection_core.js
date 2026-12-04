/*
 * static/js/map_point_selection_core.js — which map pins and weather
 * symbols are lit and which dimmed while one's sheet is open (design rule
 * 8, Hugo, 4 Dec 2026).
 *
 * THE RULE. When an object on the map is selected and its sheet opens,
 * every other object of the same kind dims, and a leader joins the sheet
 * to it (sheet_leader.js draws the leader). For points that means two
 * kinds:
 *
 *   - pins, which the place sheet opens: resort dots (`resorts-pin`,
 *     `resorts-label`, keyed by the resort's slug, `id`) and saved pins
 *     and places (`favourites-pin`, `favourites-label`, keyed by `uuid`
 *     for a dropped pin and `short_id` for a saved place). One kind: a
 *     resort's sheet dims the saved pins as well as the other resorts;
 *   - weather symbols, which the weather sheet opens (`weather-point`,
 *     keyed by `short_id`).
 *
 * A pin's sheet leaves the weather symbols alone and the other way round,
 * and the place sheet on the reader's own position (`location`) dims
 * nothing: it is not a pin. This module answers what each layer gets;
 * route_drawing_core.js `selectionPaint` turns that into opacities and
 * map.js `paintPointSelection` applies them.
 *
 * Exports (frozen `self.pwaMapPointSelectionCore`):
 *
 *   LAYERS                          — every layer the rule touches
 *   selectionFor(layer, place, weather) — the `selectionPaint` selection
 *                                     for one layer, or null for none
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The layers, with the kind each belongs to and, for each kind of place
   * the place sheet opens, the property that names its feature here.
   *
   * @type {ReadonlyArray<{id: string, type: string, kind: string, keys: Object<string, string|undefined>}>}
   */
  const LAYERS = Object.freeze([
    { id: 'resorts-pin', type: 'circle', kind: 'pins', keys: { resort: 'id' } },
    { id: 'resorts-label', type: 'symbol', kind: 'pins', keys: { resort: 'id' } },
    { id: 'favourites-pin', type: 'symbol', kind: 'pins', keys: { favourite: 'uuid', place: 'short_id' } },
    { id: 'favourites-label', type: 'symbol', kind: 'pins', keys: { favourite: 'uuid', place: 'short_id' } },
    { id: 'weather-point', type: 'symbol', kind: 'weather', keys: { weather: 'short_id' } },
  ]);

  /** The place sheet's kinds that are a pin on the map. */
  const PIN_KINDS = ['resort', 'favourite', 'place'];

  /**
   * The selection one layer is painted with.
   *
   *   - null: nothing of its kind is open; the layer keeps its own paint.
   *   - `{key, value}`: the open object is on this layer; it stays lit
   *     and the rest dim.
   *   - `{}`: an object of this kind is open on another layer; every
   *     feature here dims.
   *
   * @param {{kind: string, keys: Object<string, string|undefined>}} layer One of LAYERS.
   * @param {?{kind: string, id: string}} place What the place sheet shows
   *   (`snowdesk:place-sheet-changed`), or null.
   * @param {?{shortId: string}} weather What the weather sheet shows
   *   (`snowdesk:weather-sheet-changed`), or null.
   * @returns {?{key?: string, value?: string}}
   */
  function selectionFor(layer, place, weather) {
    if (layer.kind === 'weather') {
      const key = layer.keys.weather;
      return key && weather && weather.shortId ? { key: key, value: String(weather.shortId) } : null;
    }
    if (!place || !place.id || !PIN_KINDS.includes(place.kind)) return null;
    const key = layer.keys[place.kind];
    return key ? { key: key, value: String(place.id) } : {};
  }

  self.pwaMapPointSelectionCore = Object.freeze({
    LAYERS: LAYERS,
    selectionFor: selectionFor,
  });
})();
