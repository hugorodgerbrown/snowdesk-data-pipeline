/*
 * tests/js/helpers/storm_map_stub.js — a stand-in for MapLibre and the
 * storm page's map markup (SNOW-1665), shared by tests/js/test_storm_map.js
 * and tests/js/test_storm_days.js. Not a test module: vitest.config.mjs
 * only collects ``tests/js/<any depth>/test_*.js``.
 *
 *   fakeMaplibre()  → {made, ns}: `ns` is a maplibregl namespace whose Map
 *                     records its options, controls, sources (whose
 *                     `getSource(id).setData` replaces the data), layers,
 *                     layout properties, filters, images (`addImage`,
 *                     `hasImage`; SNOW-1696) and camera calls, and fires
 *                     its handlers on `fire(event)`; `reloadStyle()` drops
 *                     every source, layer, layout property, filter and
 *                     image, as a new style does, then fires style.load;
 *                     `made.maps` lists every map built. For the wind's
 *                     canvas (SNOW-1695): `project([lon, lat])` is a plain
 *                     linear projection, 100 px a degree, and `getBounds()`
 *                     returns `view` (BOUNDS until a test sets it) with
 *                     getWest/South/East/North. For the point sheet
 *                     (SNOW-1709): `on(event, layerId, handler)` keeps a
 *                     layer's handler under `event:layerId`, and
 *                     `fire(event, data)` hands `data` to each handler;
 *                     `queryRenderedFeatures(point, {layers})` returns
 *                     `rendered` (set by a test) on those layers;
 *                     `getCanvas()` is one canvas element.
 *   renderStormMap(doc, {days, shown, layers, climate, past}) → writes the day
 *                     tabs, the run arrows, each day's wind line, the map
 *                     root with its arrow overlay and reset button, the
 *                     border boxes and the json_script payloads (a
 *                     northern band's area and label as the climate
 *                     bands, none when
 *                     `climate` is null), as _weather_map.html does. The
 *                     `past` days (SNOW-1698), among `days`, get data-past
 *                     tabs and the layers' `past` list.
 */

/** The box round the drawn points, as map_layers.bounds gives it. */
export const BOUNDS = [
  [7.5, 46.1],
  [10.2, 47.2],
];

/** The storm grid's box, as map_layers.GRID_BOX gives it. */
export const GRID = [
  [5.0, 43.5],
  [16.5, 48.5],
];

/** One climate band's area and label, as map_layers.climate_bands gives them. */
export const CLIMATE = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'MultiPolygon',
        coordinates: [[[[7.5, 46.5], [8.5, 46.5], [8.5, 47], [7.5, 47], [7.5, 46.5]]]],
      },
      properties: { band: 'north', name: 'Northern Alps', kind: 'area' },
    },
    {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [8, 46.75] },
      properties: { band: 'north', name: 'Northern Alps', kind: 'label' },
    },
  ],
};

/** The camera calls a day switch must not make. */
export const CAMERA_CALLS = ['jumpTo', 'easeTo', 'flyTo', 'fitBounds', 'setCenter', 'setZoom'];

/**
 * A stand-in for the maplibregl namespace, recording what it was asked.
 *
 * @returns {{made: {maps: Array<any>}, ns: any}}
 */
export function fakeMaplibre() {
  const made = { maps: [] };
  class FakeMap {
    constructor(options) {
      this.options = options;
      this.handlers = {};
      this.controls = [];
      this.sources = {};
      this.layers = [];
      this.layout = {};
      this.filters = {};
      this.camera = [];
      this.styleLayers = [];
      this.images = {};
      this.view = { west: BOUNDS[0][0], south: BOUNDS[0][1], east: BOUNDS[1][0], north: BOUNDS[1][1] };
      this.touchZoomRotate = { disableRotation: () => (this.touchRotation = false) };
      this.keyboard = { disableRotation: () => (this.keyRotation = false) };
      for (const name of CAMERA_CALLS) {
        this[name] = (...args) => this.camera.push([name, ...args]);
      }
      made.maps.push(this);
    }
    getContainer() {
      return this.options.container;
    }
    project([lon, lat]) {
      return { x: (lon - 7) * 100, y: (48 - lat) * 100 };
    }
    getBounds() {
      const view = this.view;
      return {
        getWest: () => view.west,
        getSouth: () => view.south,
        getEast: () => view.east,
        getNorth: () => view.north,
      };
    }
    on(event, layerOrHandler, handler) {
      const key = typeof layerOrHandler === 'function' ? event : `${event}:${layerOrHandler}`;
      const fn = typeof layerOrHandler === 'function' ? layerOrHandler : handler;
      (this.handlers[key] = this.handlers[key] || []).push(fn);
    }
    off(event, handler) {
      this.handlers[event] = (this.handlers[event] || []).filter((h) => h !== handler);
    }
    fire(event, data) {
      for (const handler of [...(this.handlers[event] || [])]) handler(data);
    }
    queryRenderedFeatures(_point, options) {
      const layers = (options && options.layers) || null;
      return (this.rendered || []).filter((each) => !layers || layers.includes(each.layer.id));
    }
    getCanvas() {
      if (!this.canvas) this.canvas = document.createElement('canvas');
      return this.canvas;
    }
    addControl(control, position) {
      this.controls.push([control, position]);
    }
    addSource(id, source) {
      this.sources[id] = source;
    }
    getSource(id) {
      const source = this.sources[id];
      return source && { setData: (data) => (source.data = data) };
    }
    addLayer(layer, beforeId) {
      const at = beforeId ? this.layers.findIndex((each) => each.id === beforeId) : -1;
      if (at >= 0) this.layers.splice(at, 0, layer);
      else this.layers.push(layer);
      if (layer.layout && layer.layout.visibility) {
        this.layout[`${layer.id}.visibility`] = layer.layout.visibility;
      }
      if (layer.filter) this.filters[layer.id] = layer.filter;
    }
    getLayer(id) {
      return this.layers.find((layer) => layer.id === id) || this.styleLayers.find((l) => l.id === id);
    }
    getStyle() {
      return { layers: [...this.styleLayers, ...this.layers] };
    }
    getLayoutProperty(id, name) {
      return this.layout[`${id}.${name}`];
    }
    setLayoutProperty(id, name, value) {
      this.layout[`${id}.${name}`] = value;
    }
    setFilter(id, filter) {
      this.filters[id] = filter;
    }
    setPaintProperty(id, name, value) {
      this.getLayer(id).paint[name] = value;
    }
    addImage(name, image, options) {
      if (this.images[name]) throw new Error(`An image named ${name} already exists.`);
      this.images[name] = { image, options };
    }
    hasImage(name) {
      return Boolean(this.images[name]);
    }
    reloadStyle() {
      this.layers = [];
      this.sources = {};
      this.layout = {};
      this.filters = {};
      this.images = {};
      this.fire('style.load');
    }
  }
  class FakeNavigationControl {
    constructor(options) {
      this.options = options;
    }
  }
  return { made, ns: { Map: FakeMap, NavigationControl: FakeNavigationControl } };
}

/**
 * Write the storm page's map markup into `doc`.
 *
 * @param {Document} doc
 * @param {{days: string[], shown: string, layers?: any, climate?: any, past?: string[]}} options
 */
export function renderStormMap(doc, { days, shown, layers, climate = CLIMATE, past = [] }) {
  const payload = layers || {
    // The page's compact dots (SNOW-1711): one position, a row a day.
    dots: {
      points: [[8, 46.5]],
      days: Object.fromEntries(days.map((day) => [day, [[0, 12, 'snow-3', 0]]])),
    },
    bounds: BOUNDS,
    grid: GRID,
    past,
  };
  const borders = { type: 'FeatureCollection', features: [] };
  const tabs = days
    .map(
      (day) => `<a href="/?run=2026-12-10&day=${day}" data-day-link="${day}"
         data-testid="day-tab" ${day === shown ? 'aria-current="date"' : ''}
         ${past.includes(day) ? 'data-past' : ''}>${day}</a>`,
    )
    .join('');
  const winds = days
    .map(
      (day) =>
        `<span data-map-day="${day}" data-testid="map-wind" ${day === shown ? '' : 'hidden'}>W</span>`,
    )
    .join('');
  const arrows = days
    .map(
      (day) => `<g data-map-day="${day}" data-label="Snow on ${day}"
         ${day === shown ? '' : 'hidden'}><svg data-testid="wind-arrow"></svg></g>`,
    )
    .join('');
  doc.body.innerHTML = `
    <a href="/?run=2026-12-09&amp;day=${shown}" data-run-link data-testid="run-previous">‹</a>
    <a href="/?run=2026-12-11&amp;day=${shown}" data-run-link data-testid="run-next">›</a>
    <nav>${tabs}</nav>${winds}
    <div class="map-surface-light" data-storm-map role="region" aria-label="Snow on ${shown}"
         data-style-url="https://tiles.example/winter.json" data-shown-day="${shown}"
         data-osm-style-url="https://tiles.example/liberty">
      <div data-storm-map-canvas></div>
      <svg data-testid="wind-overlay" data-storm-wind-arrows>${arrows}</svg>
      <button type="button" data-storm-map-reset></button>
      <input type="range" min="15" max="100" step="5" value="60" data-storm-map-fade>
      <input type="range" min="0" max="100" step="5" value="35" data-storm-map-regions>
    </div>
    <script id="storm-map-layers" type="application/json">${JSON.stringify(payload)}</script>
    <script id="storm-map-borders" type="application/json">${JSON.stringify(borders)}</script>
    ${
      climate === null
        ? ''
        : `<script id="storm-map-climate-bands" type="application/json">${JSON.stringify(climate)}</script>`
    }`;
}
