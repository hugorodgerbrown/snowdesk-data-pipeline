/*
 * tests/js/test_storm_map.js — the storm page's map on the winter basemap
 * (static/js/storm_map.js, SNOW-1665), run in jsdom with MapLibre stubbed
 * against the markup templates/weather_site/_weather_map.html renders.
 *
 *   - the map is framed on the points, with no rotation or pitch, zoom
 *     buttons and compact credits, folded after styledata or sourcedata;
 *   - it is handed to map_beyond_switzerland.js with its root;
 *   - on load it adds the L4 borders and the dots filtered
 *     to the shown day, and no storm region outlines or labels (Hugo,
 *     20 Dec 2026);
 *   - band colours are read off .map-surface-light, not <html>;
 *   - the winter style's country and boundary labels are hidden;
 *   - DAY_EVENT filters the dots, and reset frames the points again;
 *   - no fronts and no warm/cold wash (Hugo, 20 Dec 2026, after the front
 *     study, SNOW-1675);
 *   - the climate bands sit under the borders and dots, a fill and a line
 *     tinted by band off the light surface, their names above the dots,
 *     and a payload without them draws none;
 *   - SNOW-1693's hourly mode: showHour fills the hour's source, hides the
 *     daily dots; a day event then changes no filter; daily mode is as
 *     before; a style reload keeps the hour;
 *   - SNOW-1697: the rain rings, one faint ring layer on each dots
 *     source, filtered to the day and `rain` (on load and after showDay,
 *     with no timeline) or to `rain` over the hour's dots, switched with
 *     their dots by showHour and showDay, and wide enough at every DOT zoom
 *     stop to clear a snow dot and its white ring;
 *   - SNOW-1698: a past day's DAY_EVENT leaves hourly mode: the day's dots,
 *     rings come back, HOURLY is cleared so a
 *     style reload replays no hour, and a forecast day after it stays
 *     daily until the next showHour;
 *   - the "Show" switches (Hugo, 20 Dec 2026) hide and show their groups' layers,
 *     keep the choice in localStorage and set it again after a style reload;
 *   - SNOW-1711: expandDots turns the page's compact dots into the
 *     features the dots source takes, a feature per row, day by day;
 *   - SNOW-1709: selectPoint draws the tapped dot on the selected layer,
 *     ringed in text-1, fades every dot and ring layer to SELECTION_FADE
 *     and restores them on null, with no camera call, and through a style
 *     reload; hourDots hands back the hour showHour drew; the projection
 *     window.pwaMapProjection projects and follows move and resize.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import { BOUNDS, CLIMATE, GRID, fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const core = self.pwaStormMapCore;
const DAYS = ['2026-12-11', '2026-12-12'];

/** @returns {HTMLElement} the map root */
const root = () => /** @type {HTMLElement} */ (document.querySelector('[data-storm-map]'));

/** @param {any} map @param {string} id */
const layer = (map, id) => map.layers.find((each) => each.id === id);

describe('expandDots (SNOW-1711)', () => {
  it('rebuilds a feature per row, day by day, in row order', () => {
    const collection = core.expandDots({
      points: [[8.6, 46.6], [8.5, 46.5]],
      days: {
        '2026-12-11': [[0, 0, 'snow-dry', 0], [1, 35, 'snow-5', 1]],
        '2026-12-12': [[1, 4.2, 'snow-2', 0]],
      },
    });
    expect(collection.type).toBe('FeatureCollection');
    expect(collection.features).toEqual([
      { type: 'Feature', geometry: { type: 'Point', coordinates: [8.6, 46.6] },
        properties: { day: '2026-12-11', band: 'snow-dry', cm: 0, rain: false } },
      { type: 'Feature', geometry: { type: 'Point', coordinates: [8.5, 46.5] },
        properties: { day: '2026-12-11', band: 'snow-5', cm: 35, rain: true } },
      { type: 'Feature', geometry: { type: 'Point', coordinates: [8.5, 46.5] },
        properties: { day: '2026-12-12', band: 'snow-2', cm: 4.2, rain: false } },
    ]);
  });

  it('gives an empty collection for nothing, and passes a collection through', () => {
    expect(core.expandDots(null).features).toEqual([]);
    expect(core.expandDots({ points: [], days: {} }).features).toEqual([]);
    const ready = { type: 'FeatureCollection', features: [] };
    expect(core.expandDots(ready)).toBe(ready);
  });
});

describe('storm_map', () => {
  let maplibre;

  beforeEach(() => {
    maplibre = fakeMaplibre();
    self.maplibregl = maplibre.ns;
    renderStormMap(document, { days: DAYS, shown: DAYS[0] });
  });

  afterEach(() => {
    self.localStorage.clear();
    delete self.maplibregl;
    delete self.pwaBeyondSwitzerlandAttach;
    document.body.innerHTML = '';
    document.documentElement.removeAttribute('style');
  });

  it('paints the air-change wash red or blue, faint, by strength (SNOW-1708)', () => {
    const paint = core.airPaint({ 'air-warm': '#dc2626', 'air-cold': '#1d4ed8' });
    expect(paint['circle-color']).toEqual(['case', ['get', 'warm'], '#dc2626', '#1d4ed8']);
    expect(paint['circle-opacity']).toEqual([
      '*',
      core.AIR.maxOpacity,
      ['min', 1, ['max', 0, ['get', 'strength']]],
    ]);
    expect(core.AIR.maxOpacity).toBe(0.35);
    expect(paint['circle-blur']).toBe(1);
  });

  it('records the wash before the style is in and draws it once it is', () => {
    const map = core.init(document);
    const wash = { type: 'FeatureCollection', features: [{ type: 'Feature' }] };
    core.setAir(map, wash);
    expect(map.sources['storm-air']).toBeUndefined();
    map.fire('style.load');
    expect(map.sources['storm-air'].data).toBe(wash);
    core.setAir(map, null);
    expect(map.sources['storm-air'].data.features).toEqual([]);
  });

  it('frames the points with no rotation or pitch and compact credits', () => {
    const map = core.init(document);
    expect(map.options).toMatchObject({
      container: document.querySelector('[data-storm-map-canvas]'),
      style: 'https://tiles.example/winter.json',
      bounds: BOUNDS,
      // Held inside the grid's box, where the wind and dots are (Hugo, 20 Dec 2026).
      maxBounds: GRID,
      fitBoundsOptions: { padding: core.FIT_PADDING },
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
    });
    expect(map.touchRotation).toBe(false);
    expect(map.keyRotation).toBe(false);
    // No zoom buttons: pinch or scroll zooms (Hugo, 20 Dec 2026).
    expect(map.controls).toEqual([]);
  });

  it('draws nothing without MapLibre or its payload', () => {
    delete self.maplibregl;
    expect(core.init(document)).toBeNull();
    self.maplibregl = maplibre.ns;
    document.getElementById('storm-map-layers').remove();
    expect(core.init(document)).toBeNull();
    expect(maplibre.made.maps).toHaveLength(0);
  });

  it('hands the map and its root to map_beyond_switzerland.js', () => {
    const attach = vi.fn();
    self.pwaBeyondSwitzerlandAttach = attach;
    const map = core.init(document);
    expect(attach).toHaveBeenCalledWith(map, root());
  });

  it('folds the credits once they open, after styledata or sourcedata', () => {
    const map = core.init(document);
    const container = map.getContainer();
    map.fire('styledata'); // no credits yet: nothing to fold
    container.innerHTML =
      '<div class="maplibregl-ctrl-attrib maplibregl-compact maplibregl-compact-show"></div>';
    const credits = container.firstElementChild;
    map.fire('sourcedata');
    expect(credits.classList.contains('maplibregl-compact-show')).toBe(false);
    credits.classList.add('maplibregl-compact-show');
    map.fire('styledata'); // let go: a tap on the ⓘ opens them again
    expect(credits.classList.contains('maplibregl-compact-show')).toBe(true);
  });

  it('adds the borders and the day\'s dots once the style is in', () => {
    const map = core.init(document);
    map.fire('style.load');
    expect(map.layers.map((each) => each.id)).toEqual([
      'storm-fade',
      'storm-climate-fill',
      'storm-climate-line',
      'storm-border',
      'storm-air',
      'storm-dots',
      'storm-rain-ring',
      'storm-dots-hour',
      'storm-rain-ring-hour',
      'storm-point-selected',
      'storm-climate-label',
    ]);
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBeUndefined(); // always drawn
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[0]]);
    map.fire('style.load');
    expect(map.layers).toHaveLength(11); // added once, with the fade
  });

  it('reads the band colours off the light map surface, not <html>', () => {
    document.documentElement.style.setProperty('--color-snow-3', '#000033');
    root().style.setProperty('--color-snow-3', '#123456');
    const map = core.init(document);
    map.fire('style.load');
    const colour = layer(map, 'storm-dots').paint['circle-color'];
    expect(colour[colour.indexOf('snow-3') + 1]).toBe('#123456');
  });

  it('rings a snow dot in white and leaves a dry one small and unringed', () => {
    const paint = core.dotsPaint({ 'snow-dry': '#9c978d', 'snow-1': '#93c5fd' });
    expect(paint['circle-stroke-color']).toBe('#ffffff');
    const dry = ['==', ['get', 'band'], 'snow-dry'];
    const zoom = ['interpolate', ['linear'], ['zoom']];
    expect(paint['circle-radius']).toEqual([
      ...zoom,
      5, ['case', dry, 0.8, 1.8],
      7, ['case', dry, 1.3, 3.6],
      10, ['case', dry, 2.5, 7],
    ]);
    expect(paint['circle-stroke-width']).toEqual([
      ...zoom,
      5, ['case', dry, 0, 0.6],
      7, ['case', dry, 0, 1.1],
      10, ['case', dry, 0, 1.6],
    ]);
    expect(paint['circle-opacity']).toEqual(['case', dry, 0.8, 1]);
  });

  it("hides the winter style's country and boundary labels, not its border lines", () => {
    const map = core.init(document);
    map.styleLayers = [
      { id: 'place_country', type: 'symbol' },
      { id: 'boundary_label_l', type: 'symbol' },
      { id: 'place_city', type: 'symbol' },
      { id: 'boundary_country', type: 'line' },
    ];
    map.fire('styledata');
    expect(map.getLayoutProperty('place_country', 'visibility')).toBe('none');
    expect(map.getLayoutProperty('boundary_label_l', 'visibility')).toBe('none');
    expect(map.getLayoutProperty('place_city', 'visibility')).toBeUndefined();
    expect(map.getLayoutProperty('boundary_country', 'visibility')).toBeUndefined();
  });

  it('fades the tiles under the climate bands, borders and dots, 40% at first', () => {
    const map = core.init(document);
    map.fire('style.load');
    const ids = map.layers.map((each) => each.id);
    expect(ids.indexOf('storm-fade')).toBe(ids.indexOf('storm-climate-fill') - 1);
    expect(layer(map, 'storm-fade').paint).toEqual({ 'fill-color': '#ffffff', 'fill-opacity': 0.4 });
  });

  it('fades the map as its slider moves left (strength), and keeps the veil for the next visit', () => {
    const map = core.init(document);
    map.fire('style.load');
    const slider = /** @type {HTMLInputElement} */ (document.querySelector('[data-storm-map-fade]'));
    slider.value = '30';
    slider.dispatchEvent(new Event('input'));
    expect(layer(map, 'storm-fade').paint['fill-opacity']).toBe(0.7);
    expect(self.localStorage.getItem(core.FADE_KEY)).toBe('70');
  });

  it('opens at the kept fade', () => {
    self.localStorage.setItem(core.FADE_KEY, '0');
    const map = core.init(document);
    map.fire('style.load');
    expect(layer(map, 'storm-fade').paint['fill-opacity']).toBe(0);
    expect(/** @type {HTMLInputElement} */ (document.querySelector('[data-storm-map-fade]')).value).toBe('100');
  });

  it('draws the climate regions at 35% strength at first', () => {
    const map = core.init(document);
    map.fire('style.load');
    expect(layer(map, 'storm-climate-fill').paint['fill-opacity']).toBeCloseTo(0.12 * 0.35);
    expect(layer(map, 'storm-climate-line').paint['line-opacity']).toBeCloseTo(0.55 * 0.35);
    expect(layer(map, 'storm-climate-label').paint['text-opacity']).toBeCloseTo(0.35);
  });

  it('sets the regions from their slider and keeps it for the next visit', () => {
    const map = core.init(document);
    map.fire('style.load');
    const slider = /** @type {HTMLInputElement} */ (
      document.querySelector('[data-storm-map-regions]')
    );
    slider.value = '0';
    slider.dispatchEvent(new Event('input'));
    expect(layer(map, 'storm-climate-fill').paint['fill-opacity']).toBe(0);
    expect(layer(map, 'storm-climate-label').paint['text-opacity']).toBe(0);
    expect(self.localStorage.getItem(core.REGIONS_KEY)).toBe('0');
  });

  it('opens the regions at the kept strength', () => {
    self.localStorage.setItem(core.REGIONS_KEY, '100');
    const map = core.init(document);
    map.fire('style.load');
    expect(layer(map, 'storm-climate-fill').paint['fill-opacity']).toBeCloseTo(0.12);
  });

  it('sets no region strength before the layers exist', () => {
    const map = new (self.maplibregl.Map)({});
    expect(() => core.setRegions(map, 50)).not.toThrow();
  });

  /**
   * Add the "Show" switches, as _weather_map.html renders them through
   * includes/_switch.html: a checkbox per group, #storm-layer-<group>, on.
   */
  const addSwitches = () => {
    ['eaws', 'alpine'].forEach((group) => {
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.id = `storm-layer-${group}`;
      input.checked = true;
      document.body.appendChild(input);
    });
  };

  /** @param {string} group */
  const toggle = (group) => {
    const input = /** @type {HTMLInputElement} */ (document.getElementById(`storm-layer-${group}`));
    input.checked = !input.checked;
    input.dispatchEvent(new Event('change'));
  };

  it('hides and shows each switch group\'s layers, keeping the choice', () => {
    addSwitches();
    const map = core.init(document);
    map.fire('style.load');
    toggle('eaws');
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('none');
    toggle('alpine');
    core.LAYER_GROUPS.alpine.forEach((id) => {
      expect(map.getLayoutProperty(id, 'visibility')).toBe('none');
    });
    expect(JSON.parse(self.localStorage.getItem(core.LAYERS_KEY))).toEqual({
      eaws: false,
      alpine: false,
    });
    toggle('eaws');
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('visible');
    expect(Object.keys(core.LAYER_GROUPS)).toEqual(['eaws', 'alpine', 'air']);
    expect(core.LAYER_GROUPS.air).toEqual(['storm-air']);
    // The dots are no switch's: never touched.
    expect(map.getLayoutProperty('storm-dots', 'visibility')).not.toBe('none');
  });

  it('opens with the kept switches, and keeps them through a style reload', () => {
    self.localStorage.setItem(core.LAYERS_KEY, JSON.stringify({ eaws: false }));
    addSwitches();
    const map = core.init(document);
    map.fire('style.load');
    expect(/** @type {HTMLInputElement} */ (document.getElementById('storm-layer-eaws')).checked).toBe(false);
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('none');
    expect(map.getLayoutProperty('storm-climate-fill', 'visibility')).toBe('visible');
    map.reloadStyle();
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('none');
  });

  it('ignores a kept value that is not an object', () => {
    self.localStorage.setItem(core.LAYERS_KEY, '[1]');
    addSwitches();
    const map = core.init(document);
    map.fire('style.load');
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('visible');
  });

  it('sets no switch before the layers exist', () => {
    const map = new (self.maplibregl.Map)({});
    expect(() => core.setGroup(map, 'eaws', false)).not.toThrow();
    expect(() => core.setGroup(map, 'nothing', false)).not.toThrow();
  });

  it('filters the dots to the day storm_days.js shows', () => {
    const map = core.init(document);
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
    expect(map.filters['storm-dots']).toBeUndefined(); // not loaded yet
    root().setAttribute('data-shown-day', DAYS[1]);
    map.fire('style.load');
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[1]]);
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[0] } }));
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[0]]);
  });

  it('draws no storm region outlines or labels on any day (Hugo, 20 Dec 2026)', () => {
    const map = core.init(document);
    map.fire('style.load');
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
    const ids = map.layers.map((each) => each.id).concat(Object.keys(map.sources));
    expect(ids.filter((id) => id.includes('outline'))).toEqual([]);
    expect(Object.values(core.LAYERS).filter((id) => id.includes('outline'))).toEqual([]);
    expect(core.showOutlines).toBeUndefined();
  });

  it('draws no fronts and no wash (Hugo, 20 Dec 2026)', () => {
    const map = core.init(document);
    map.fire('style.load');
    const ids = map.layers.map((each) => each.id).concat(Object.keys(map.sources));
    expect(ids.filter((id) => id.includes('front') || id.includes('wash'))).toEqual([]);
    expect(Object.keys(map.images)).toEqual([]);
    expect(core.washPaint).toBeUndefined();
    expect(core.frontIcon).toBeUndefined();
  });

  it('tints each climate band off the light surface, its name above the dots', () => {
    root().style.setProperty('--color-climate-north', '#004444');
    const map = core.init(document);
    map.fire('style.load');
    expect(map.sources['storm-climate-bands'].data).toEqual(CLIMATE);
    const colour = [
      'match', ['get', 'band'],
      'north', '#004444',
      'inner', '#b45309',
      'south', '#7a5c7e',
      '#6e6b65',
    ];
    const area = ['==', ['get', 'kind'], 'area'];
    const fill = layer(map, 'storm-climate-fill');
    expect(fill.filter).toEqual(area);
    expect(fill.paint['fill-color']).toEqual(colour);
    expect(fill.paint['fill-opacity']).toBeLessThanOrEqual(0.15);
    const line = layer(map, 'storm-climate-line');
    expect(line.filter).toEqual(area);
    expect(line.paint['line-color']).toEqual(colour);
    const label = layer(map, 'storm-climate-label');
    expect(label.filter).toEqual(['==', ['get', 'kind'], 'label']);
    expect(label.layout['text-field']).toEqual(['get', 'name']);
    expect(label.paint['text-color']).toEqual(colour);
    expect(label.paint['text-halo-color']).toBe('#ffffff');
  });

  it('keeps the climate bands on a day switch', () => {
    const map = core.init(document);
    map.fire('style.load');
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
    expect(map.filters['storm-climate-fill']).toEqual(['==', ['get', 'kind'], 'area']);
    expect(map.filters['storm-climate-label']).toEqual(['==', ['get', 'kind'], 'label']);
  });

  it('draws no climate bands from a page without them', () => {
    renderStormMap(document, { days: DAYS, shown: DAYS[0], climate: null });
    const map = core.init(document);
    map.fire('style.load');
    expect(map.sources['storm-climate-bands'].data).toEqual({ type: 'FeatureCollection', features: [] });
  });

  it('opens on Switzerland on a phone, and returns there on reset', () => {
    const before = window.matchMedia;
    window.matchMedia = (query) => ({ matches: query === core.PHONE_QUERY });
    try {
      const map = core.init(document);
      expect(map.options.bounds).toEqual(core.SWITZERLAND);
      document.querySelector('[data-storm-map-reset]').dispatchEvent(new MouseEvent('click'));
      expect(map.camera).toEqual([['fitBounds', core.SWITZERLAND, { padding: core.FIT_PADDING }]]);
    } finally {
      window.matchMedia = before;
    }
  });

  it('frames Switzerland only on a phone', () => {
    expect(core.frameFor(BOUNDS, true)).toEqual(core.SWITZERLAND);
    expect(core.frameFor(BOUNDS, false)).toBe(BOUNDS);
  });

  it('frames the points again on reset', () => {
    const map = core.init(document);
    document.querySelector('[data-storm-map-reset]').dispatchEvent(new MouseEvent('click'));
    expect(map.camera).toEqual([['fitBounds', BOUNDS, { padding: core.FIT_PADDING }]]);
  });

  describe('hour by hour', () => {
    const HOUR = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [8, 46.5] },
          properties: { band: 'snow-2', cm: 6.5 },
        },
      ],
    };

    it('adds the hour layer hidden, painted as the daily dots', () => {
      const map = core.init(document);
      map.fire('style.load');
      const hour = layer(map, 'storm-dots-hour');
      expect(hour.layout).toEqual({ 'circle-sort-key': ['get', 'cm'], visibility: 'none' });
      expect(hour.paint).toEqual(layer(map, 'storm-dots').paint);
      expect(map.sources['storm-dots-hour'].data).toEqual({ type: 'FeatureCollection', features: [] });
      expect(core.isHourly(map)).toBe(false);
    });

    it('sets the hour source and hides the daily dots', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      expect(core.isHourly(map)).toBe(true);
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
    });

    it('changes no filter on a day event in hourly mode', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[0]]);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
    });

    it('leaves daily mode as it was', () => {
      const map = core.init(document);
      map.fire('style.load');
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[1]]);
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
    });

    it('keeps the hour through a style reload, and one asked before the style', () => {
      const map = core.init(document);
      core.showHour(map, HOUR); // before the style: kept for style.load
      map.fire('style.load');
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
      // A new style drops every source and layer; style.load draws them again.
      map.layers = [];
      map.sources = {};
      map.layout = {};
      map.filters = {};
      map.fire('style.load');
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
    });
  });
  describe('past days (SNOW-1698)', () => {
    const PAST = '2026-12-09';
    const HOUR = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [8, 46.5] },
          properties: { band: 'snow-2', cm: 6.5, rain: false },
        },
      ],
    };
    const dayIs = (day) => ['==', ['get', 'day'], day];
    const show = (day) =>
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day } }));

    beforeEach(() => {
      document.body.innerHTML = '';
      renderStormMap(document, { days: [PAST, ...DAYS], shown: DAYS[0], past: [PAST] });
    });

    /** @param {any} map @param {string} day */
    const expectDaily = (map, day) => {
      expect(core.isHourly(map)).toBe(false);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(day));
    };

    it('a scrub then a past tab brings back the day and clears the hour', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      expect(core.isHourly(map)).toBe(true);
      show(PAST);
      expectDaily(map, PAST);
    });

    it('replays no hour on a style reload after a past day', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      show(PAST);
      root().setAttribute('data-shown-day', PAST);
      map.reloadStyle();
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots', 'visibility')).not.toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(PAST));
      expect(map.sources['storm-dots-hour'].data).toEqual({
        type: 'FeatureCollection',
        features: [],
      });
    });

    it('shows a forecast day whole after a past one, until the next scrub', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      show(PAST);
      show(DAYS[1]);
      expectDaily(map, DAYS[1]);
      core.showHour(map, HOUR);
      expect(core.isHourly(map)).toBe(true);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
    });

    it('forgets an hour asked before the style when a past day comes first', () => {
      const map = core.init(document);
      core.showHour(map, HOUR);
      show(PAST);
      expect(core.isHourly(map)).toBe(false);
      root().setAttribute('data-shown-day', PAST);
      map.fire('style.load');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(PAST));
    });
  });

  describe('rain rings (SNOW-1697)', () => {
    const RAINING = ['==', ['get', 'rain'], true];
    const dayRing = (day) => ['all', ['==', ['get', 'day'], day], RAINING];
    const HOUR = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [8, 46.5] },
          properties: { band: 'snow-dry', cm: 0, rain: true },
        },
      ],
    };

    it('lays a ring over each dots source, the day on the day and rain', () => {
      const map = core.init(document);
      map.fire('style.load');
      expect(layer(map, 'storm-rain-ring').source).toBe('storm-dots');
      expect(layer(map, 'storm-rain-ring-hour').source).toBe('storm-dots-hour');
      expect(map.filters['storm-rain-ring']).toEqual(dayRing(DAYS[0]));
      expect(map.filters['storm-rain-ring-hour']).toEqual(RAINING);
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBeUndefined();
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
    });

    it('draws a hollow, faint rain-blue ring with no dark edge, thinner than the white ring', () => {
      root().style.setProperty('--color-rain', '#0a0b0c');
      const map = core.init(document);
      map.fire('style.load');
      const ring = layer(map, 'storm-rain-ring').paint;
      expect(ring['circle-opacity']).toBe(0);
      expect(ring['circle-stroke-color']).toBe('#0a0b0c');
      expect(ring['circle-stroke-opacity']).toBe(core.RING.opacity);
      expect(core.RING.opacity).toBeLessThan(1);
      core.RING.width.forEach((width, index) => {
        expect(width).toBeLessThan(core.DOT.stroke[index]);
      });
      expect(layer(map, 'storm-rain-ring-hour').paint).toEqual(ring);
    });

    it('rings the day where it rains, after a day switch, with no timeline', () => {
      const map = core.init(document);
      map.fire('style.load');
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      expect(map.filters['storm-rain-ring']).toEqual(dayRing(DAYS[1]));
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
    });

    it('switches the rings with their dots between hours and days', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('none');
      core.showDay(map, DAYS[1]);
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
    });

    it('rings rain alone: a dry dot with rain matches the hour filter', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      const [key, [, prop], value] = map.filters['storm-rain-ring-hour'];
      expect(key).toBe('==');
      expect(HOUR.features[0].properties[prop]).toBe(value);
      expect(HOUR.features[0].properties.band).toBe('snow-dry');
    });

    it('keeps the hour rings through a style reload', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR);
      map.reloadStyle();
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('none');
    });

    it('clears a snow dot and its white ring at every DOT zoom stop', () => {
      const paint = core.ringPaint({ rain: '#0891b2' });
      const stops = paint['circle-radius'].slice(3);
      expect(stops.filter((_v, i) => i % 2 === 0)).toEqual(core.DOT.zooms);
      core.DOT.zooms.forEach((_zoom, index) => {
        const dot = core.DOT.radius[index] + core.DOT.stroke[index];
        expect(stops[index * 2 + 1]).toBeGreaterThan(dot);
        expect(stops[index * 2 + 1]).toBeGreaterThan(core.DOT.dryRadius[index]);
      });
      expect(core.ringFilter(DAYS[0])).toEqual(dayRing(DAYS[0]));
    });
  });

  describe('a selected dot (SNOW-1709)', () => {
    const FEATURE = {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [8, 46.5] },
      properties: { band: 'snow-3', cm: 12 },
    };

    it('lights the tapped dot and fades the rest, then restores them', () => {
      const map = core.init(document);
      map.fire('style.load');
      const before = layer(map, 'storm-dots').paint['circle-opacity'];
      core.selectPoint(map, FEATURE);
      expect(map.sources['storm-point-selected'].data.features).toEqual([FEATURE]);
      const selected = layer(map, 'storm-point-selected');
      expect(selected.paint['circle-stroke-color']).toBe(core.selectedPaint({ 'text-1': '#1a1916' })['circle-stroke-color']);
      expect(selected.paint['circle-opacity']).toBe(1);
      for (const id of ['storm-dots', 'storm-dots-hour']) {
        expect(layer(map, id).paint['circle-opacity']).toEqual(['*', core.SELECTION_FADE, before]);
        expect(layer(map, id).paint['circle-stroke-opacity']).toBe(core.SELECTION_FADE);
      }
      expect(layer(map, 'storm-rain-ring').paint['circle-stroke-opacity']).toBeCloseTo(
        core.RING.opacity * core.SELECTION_FADE,
      );
      core.selectPoint(map, null);
      expect(map.sources['storm-point-selected'].data.features).toEqual([]);
      expect(layer(map, 'storm-dots').paint['circle-opacity']).toEqual(before);
      expect(layer(map, 'storm-dots-hour').paint['circle-stroke-opacity']).toBe(1);
      expect(layer(map, 'storm-rain-ring-hour').paint['circle-stroke-opacity']).toBe(core.RING.opacity);
      expect(map.camera).toEqual([]);
    });

    it('keeps the selection through a style reload', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.selectPoint(map, FEATURE);
      map.reloadStyle();
      expect(map.sources['storm-point-selected'].data.features).toEqual([FEATURE]);
      expect(layer(map, 'storm-dots').paint['circle-stroke-opacity']).toBe(core.SELECTION_FADE);
    });

    it('records a selection made before the style is in', () => {
      const map = core.init(document);
      core.selectPoint(map, FEATURE);
      map.fire('style.load');
      expect(map.sources['storm-point-selected'].data.features).toEqual([FEATURE]);
    });

    it('hands back the hour showHour drew, and none in daily mode', () => {
      const map = core.init(document);
      map.fire('style.load');
      expect(core.hourDots(map)).toBeNull();
      const hour = { type: 'FeatureCollection', features: [FEATURE] };
      core.showHour(map, hour);
      expect(core.hourDots(map)).toBe(hour);
    });

    it('publishes the projection the leader line reads', () => {
      const map = core.init(document);
      const projection = window.pwaMapProjection;
      expect(projection.project([8, 46.5])).toEqual(map.project([8, 46.5]));
      expect(projection.project(null)).toBeNull();
      const moved = vi.fn();
      const unbind = projection.onChange(moved);
      map.fire('move');
      map.fire('resize');
      expect(moved).toHaveBeenCalledTimes(2);
      unbind();
      map.fire('move');
      expect(moved).toHaveBeenCalledTimes(2);
    });
  });
});
