// @ts-check
/*
 * static/js/basemap_wash_core.js — the pale wash that quietens the basemap
 * in Conditions, as pure functions (map_basemap_wash.js draws it).
 *
 * Hugo, 15 Nov 2026: Conditions and Terrain looked almost the same on a day
 * with no bulletins. In Conditions a wash now sits over the basemap and
 * under every layer of ours, so the day (danger, problem terrain, weather,
 * reports, routes, pins) reads on a quieter map, and Terrain keeps the map
 * at full strength. The wash is one fill over the whole world, painted
 * DEFAULT_STRENGTH opaque in WASH_COLOUR. Staff may tune the strength on
 * their own device; everyone else gets the default.
 *
 * WHERE IT GOES. Directly under the lowest of our layers that can sit on
 * the basemap (ANCHOR_LAYER_IDS), so nothing of ours is washed; on top when
 * none is installed yet, since everything of ours is added above it later.
 * `placement` says where it belongs from MapLibre's paint order, and
 * whether it is already there, so the runtime moves it only when it must.
 *
 * Decision: docs/decisions/the-map-has-a-dated-mode-and-a-terrain-mode.md
 * ("Conditions quietens the basemap").
 */
(function basemapWashCoreInit() {
  'use strict';

  /** The wash's layer and source, one id for both. */
  const LAYER_ID = 'basemap-wash';

  /**
   * A cool near-white, a touch bluer than the winter basemap's own paper,
   * so the wash reads as quiet rather than as fog. A MapLibre paint value
   * (AGENTS.md design rule 3's exemption).
   */
  const WASH_COLOUR = '#f3f5f8';

  /** How opaque the wash is by default (Hugo picked 50 %, 15 Nov 2026). */
  const DEFAULT_STRENGTH = 0.5;

  /** The most a staff reader may wash: past this the basemap is gone. */
  const MAX_STRENGTH = 0.9;

  /** Where a staff reader's strength is kept on their device. */
  const STORAGE_KEY = 'snowdesk.map.basemapWash';

  /**
   * Our layers that can sit lowest on the basemap: Steep terrain, which
   * map.js puts under the region fill, then the region fill that every
   * other layer of ours is placed above.
   */
  const ANCHOR_LAYER_IDS = Object.freeze(['terrain-filter-raster', 'regions-fill']);

  /**
   * A strength from anywhere (a slider, storage) as a number in range.
   *
   * @param {unknown} value
   * @returns {number}
   */
  const normaliseStrength = (value) => {
    const n = typeof value === 'number' ? value : Number(value);
    if (!Number.isFinite(n)) return DEFAULT_STRENGTH;
    return Math.min(MAX_STRENGTH, Math.max(0, n));
  };

  /**
   * Whether a mode washes its basemap: Conditions does, Terrain does not.
   *
   * @param {string} mode `dated` or `terrain` (pwaMapModeCore.MODES).
   * @returns {boolean}
   */
  const washedIn = (mode) => mode === 'dated';

  /**
   * Where the wash belongs in a paint order, and whether it is there.
   *
   * @param {readonly string[]} order Layer ids, lowest first.
   * @returns {{ beforeId: (string|undefined), inPlace: boolean }}
   */
  const placement = (order) => {
    let anchorIndex = -1;
    for (const id of ANCHOR_LAYER_IDS) {
      const i = order.indexOf(id);
      if (i !== -1 && (anchorIndex === -1 || i < anchorIndex)) anchorIndex = i;
    }
    const beforeId = anchorIndex === -1 ? undefined : order[anchorIndex];
    const at = order.indexOf(LAYER_ID);
    if (at === -1) return { beforeId, inPlace: false };
    // In place: just under the anchor, or on top with no anchor.
    const inPlace = anchorIndex === -1 ? at === order.length - 1 : at === anchorIndex - 1;
    return { beforeId, inPlace };
  };

  /** @returns {object} The wash's source: one polygon over the world. */
  const source = () => ({
    type: 'geojson',
    data: {
      type: 'Feature',
      properties: {},
      geometry: {
        type: 'Polygon',
        coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]],
      },
    },
  });

  /**
   * The wash's layer.
   *
   * @param {number} strength 0..MAX_STRENGTH.
   * @param {boolean} visible Whether the mode washes.
   * @returns {object}
   */
  const layer = (strength, visible) => ({
    id: LAYER_ID,
    type: 'fill',
    source: LAYER_ID,
    layout: { visibility: visible ? 'visible' : 'none' },
    paint: { 'fill-color': WASH_COLOUR, 'fill-opacity': normaliseStrength(strength) },
  });

  self.pwaBasemapWashCore = Object.freeze({
    LAYER_ID,
    WASH_COLOUR,
    DEFAULT_STRENGTH,
    MAX_STRENGTH,
    STORAGE_KEY,
    ANCHOR_LAYER_IDS,
    normaliseStrength,
    washedIn,
    placement,
    source,
    layer,
  });
})();
