/*
 * tests/js/test_storm_map.js — the storm page's map on the winter basemap
 * (static/js/storm_map.js, SNOW-1665), run in jsdom with MapLibre stubbed
 * against the markup templates/weather_site/_weather_map.html renders.
 *
 *   - the map is framed on the points, with no rotation or pitch, zoom
 *     buttons and compact credits, folded after styledata or sourcedata;
 *   - it is handed to map_beyond_switzerland.js with its root;
 *   - on load it adds the L4 borders, the dots filtered
 *     to the shown day, the outlines and their labels;
 *   - band colours are read off .map-surface-light, not <html>;
 *   - the winter style's country and boundary labels are hidden;
 *   - DAY_EVENT filters the dots, the fronts and the storm outlines and
 *     labels, so a region is drawn only on its storm's days, and reset
 *     frames the points again;
 *   - the fronts (SNOW-1676, Beta) sit between the dots and the outlines,
 *     coloured by kind off the light surface, the later snapshots stronger;
 *   - the climate bands sit under the borders and dots, a fill and a line
 *     tinted by band off the light surface, their names above the dots,
 *     and a payload without them draws none;
 *   - SNOW-1693's hourly mode: showHour fills the hour's source, hides the
 *     daily dots and shows one front snapshot (none before the first); a day
 *     event then refilters only the outlines and labels; daily mode is as
 *     before; a style reload keeps the hour;
 *   - SNOW-1696: the wash layer (blurred, red/blue by sign, capped and never
 *     transitioning) is hidden until showHour fills it and showDay hides it;
 *     it survives a scrub before the style and a style reload, and an empty
 *     hour clears the last; the front symbol layers (triangles cold,
 *     semicircles warm, oriented fronts only) keep their kind and
 *     `oriented` filters through day and snapshot changes; the SDF icons
 *     are built pure and registered again after a style reload;
 *   - SNOW-1697: the rain rings, a ring and its dark edge on each dots
 *     source, filtered to the day and `rain` (on load and after showDay,
 *     with no timeline) or to `rain` over the hour's dots, switched with
 *     their dots by showHour and showDay, and wide enough at every DOT zoom
 *     stop to clear a snow dot and its white ring;
 *   - SNOW-1698: a past day's DAY_EVENT leaves hourly mode: the day's dots,
 *     rings and fronts (symbols too) come back, HOURLY is cleared so a
 *     style reload replays no hour, and a forecast day after it stays
 *     daily until the next showHour;
 *   - the "Show" switches (Hugo, 20 Dec 2026) hide and show their groups' layers,
 *     keep the choice in localStorage and set it again after a style reload.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import { BOUNDS, CLIMATE, fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const core = self.pwaStormMapCore;
const DAYS = ['2026-12-11', '2026-12-12'];

/** @returns {HTMLElement} the map root */
const root = () => /** @type {HTMLElement} */ (document.querySelector('[data-storm-map]'));

/** @param {any} map @param {string} id */
const layer = (map, id) => map.layers.find((each) => each.id === id);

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

  it('frames the points with no rotation or pitch and compact credits', () => {
    const map = core.init(document);
    expect(map.options).toMatchObject({
      container: document.querySelector('[data-storm-map-canvas]'),
      style: 'https://tiles.example/winter.json',
      bounds: BOUNDS,
      fitBoundsOptions: { padding: core.FIT_PADDING },
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
    });
    expect(map.touchRotation).toBe(false);
    expect(map.keyRotation).toBe(false);
    const [[control, position]] = map.controls;
    expect(control.options).toEqual({ showCompass: false });
    expect(position).toBe('top-right');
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

  it('adds the borders, the day\'s dots, the outlines and labels once the style is in', () => {
    const map = core.init(document);
    map.fire('style.load');
    expect(map.layers.map((each) => each.id)).toEqual([
      'storm-fade',
      'storm-climate-fill',
      'storm-climate-line',
      'storm-border',
      'storm-wash',
      'storm-dots',
      'storm-rain-ring-edge',
      'storm-rain-ring',
      'storm-dots-hour',
      'storm-rain-ring-hour-edge',
      'storm-rain-ring-hour',
      'storm-climate-label',
      'storm-front-casing',
      'storm-front',
      'storm-front-cold-symbols',
      'storm-front-warm-symbols',
      'storm-outline-casing',
      'storm-outline',
      'storm-outline-label',
    ]);
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBeUndefined(); // always drawn
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[0]]);
    expect(layer(map, 'storm-outline-label').layout['text-field']).toEqual(['get', 'name']);
    map.fire('style.load');
    expect(map.layers).toHaveLength(19); // added once, with the fade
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

  it('sets the fade from the slider and keeps it for the next visit', () => {
    const map = core.init(document);
    map.fire('style.load');
    const slider = /** @type {HTMLInputElement} */ (document.querySelector('[data-storm-map-fade]'));
    slider.value = '70';
    slider.dispatchEvent(new Event('input'));
    expect(layer(map, 'storm-fade').paint['fill-opacity']).toBe(0.7);
    expect(self.localStorage.getItem(core.FADE_KEY)).toBe('70');
  });

  it('opens at the kept fade', () => {
    self.localStorage.setItem(core.FADE_KEY, '0');
    const map = core.init(document);
    map.fire('style.load');
    expect(layer(map, 'storm-fade').paint['fill-opacity']).toBe(0);
    expect(/** @type {HTMLInputElement} */ (document.querySelector('[data-storm-map-fade]')).value).toBe('0');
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
    ['fronts', 'eaws', 'alpine'].forEach((group) => {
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
    toggle('fronts');
    core.LAYER_GROUPS.fronts.forEach((id) => {
      expect(map.getLayoutProperty(id, 'visibility')).toBe('none');
    });
    toggle('eaws');
    expect(map.getLayoutProperty('storm-border', 'visibility')).toBe('none');
    toggle('alpine');
    core.LAYER_GROUPS.alpine.forEach((id) => {
      expect(map.getLayoutProperty(id, 'visibility')).toBe('none');
    });
    expect(JSON.parse(self.localStorage.getItem(core.LAYERS_KEY))).toEqual({
      fronts: false,
      eaws: false,
      alpine: false,
    });
    toggle('fronts');
    expect(map.getLayoutProperty('storm-front', 'visibility')).toBe('visible');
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
    expect(() => core.setGroup(map, 'fronts', false)).not.toThrow();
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

  it('draws a storm region only on its storm days', () => {
    const map = core.init(document);
    map.fire('style.load');
    const day0 = ['==', ['get', 'day'], DAYS[0]];
    expect(map.filters['storm-outline']).toEqual(['all', ['==', ['get', 'kind'], 'outline'], day0]);
    expect(map.filters['storm-outline-casing']).toEqual(map.filters['storm-outline']);
    expect(map.filters['storm-outline-label']).toEqual(['all', ['==', ['get', 'kind'], 'label'], day0]);
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
    const day1 = ['==', ['get', 'day'], DAYS[1]];
    expect(map.filters['storm-outline']).toEqual(['all', ['==', ['get', 'kind'], 'outline'], day1]);
    expect(map.filters['storm-outline-casing']).toEqual(map.filters['storm-outline']);
    expect(map.filters['storm-outline-label']).toEqual(['all', ['==', ['get', 'kind'], 'label'], day1]);
  });

  it('draws the fronts only on their day', () => {
    const map = core.init(document);
    map.fire('style.load');
    const day0 = ['==', ['get', 'day'], DAYS[0]];
    expect(map.filters['storm-front']).toEqual(day0);
    expect(map.filters['storm-front-casing']).toEqual(day0);
    root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
    const day1 = ['==', ['get', 'day'], DAYS[1]];
    expect(map.filters['storm-front']).toEqual(day1);
    expect(map.filters['storm-front-casing']).toEqual(day1);
  });

  it('colours a front by its kind off the light surface, its snapshot setting the opacity', () => {
    root().style.setProperty('--color-front-cold', '#0000aa');
    const map = core.init(document);
    map.fire('style.load');
    const paint = layer(map, 'storm-front').paint;
    expect(paint['line-color']).toEqual([
      'match', ['get', 'kind'],
      'warm', '#dc2626',
      'cold', '#0000aa',
      'occluded', '#9333ea',
      '#9333ea',
    ]);
    expect(paint['line-opacity']).toEqual(['get', 'opacity']);
    expect(layer(map, 'storm-front-casing').paint['line-color']).toBe('#ffffff');
  });

  it('draws no fronts from a payload without them', () => {
    renderStormMap(document, {
      days: DAYS,
      shown: DAYS[0],
      layers: {
        dots: { type: 'FeatureCollection', features: [] },
        outlines: { type: 'FeatureCollection', features: [] },
        bounds: BOUNDS,
      },
    });
    const map = core.init(document);
    map.fire('style.load');
    expect(map.sources['storm-fronts'].data).toEqual({ type: 'FeatureCollection', features: [] });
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
    const AT = '2026-12-11T12:00:00+00:00';

    it('adds the hour layer hidden, painted as the daily dots', () => {
      const map = core.init(document);
      map.fire('style.load');
      const hour = layer(map, 'storm-dots-hour');
      expect(hour.layout).toEqual({ 'circle-sort-key': ['get', 'cm'], visibility: 'none' });
      expect(hour.paint).toEqual(layer(map, 'storm-dots').paint);
      expect(map.sources['storm-dots-hour'].data).toEqual({ type: 'FeatureCollection', features: [] });
      expect(core.isHourly(map)).toBe(false);
    });

    it('sets the hour source, hides the daily dots and shows one snapshot', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT);
      expect(core.isHourly(map)).toBe(true);
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
      expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], AT]);
      expect(map.filters['storm-front-casing']).toEqual(['==', ['get', 'at'], AT]);
    });

    it('draws no front before the first snapshot', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, null);
      expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], '']);
    });

    it('refilters only the outlines and labels on a day event in hourly mode', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT);
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      const day1 = ['==', ['get', 'day'], DAYS[1]];
      expect(map.filters['storm-outline']).toEqual(['all', ['==', ['get', 'kind'], 'outline'], day1]);
      expect(map.filters['storm-outline-label']).toEqual(['all', ['==', ['get', 'kind'], 'label'], day1]);
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[0]]);
      expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], AT]);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
    });

    it('leaves daily mode as it was', () => {
      const map = core.init(document);
      map.fire('style.load');
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], DAYS[1]]);
      expect(map.filters['storm-front']).toEqual(['==', ['get', 'day'], DAYS[1]]);
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
    });

    it('keeps the hour through a style reload, and one asked before the style', () => {
      const map = core.init(document);
      core.showHour(map, HOUR, AT); // before the style: kept for style.load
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
      expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], AT]);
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
    const AT = '2026-12-11T12:00:00+00:00';
    const WASH = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [8, 46.5] },
          properties: { sign: 1, strength: 1 },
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
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(day));
      expect(map.filters['storm-front']).toEqual(dayIs(day));
      expect(map.filters['storm-front-casing']).toEqual(dayIs(day));
      expect(map.filters['storm-front-cold-symbols']).toEqual(
        core.symbolFilter('cold', dayIs(day)),
      );
    };

    it('a scrub then a past tab brings back the day and clears the hour', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      expect(core.isHourly(map)).toBe(true);
      show(PAST);
      expectDaily(map, PAST);
    });

    it('replays no hour on a style reload after a past day', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      show(PAST);
      root().setAttribute('data-shown-day', PAST);
      map.reloadStyle();
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots', 'visibility')).not.toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(PAST));
      expect(map.filters['storm-front']).toEqual(dayIs(PAST));
      expect(map.sources['storm-dots-hour'].data).toEqual({
        type: 'FeatureCollection',
        features: [],
      });
    });

    it('shows a forecast day whole after a past one, until the next scrub', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      show(PAST);
      show(DAYS[1]);
      expectDaily(map, DAYS[1]);
      core.showHour(map, HOUR, AT, WASH);
      expect(core.isHourly(map)).toBe(true);
      expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('visible');
    });

    it('forgets an hour asked before the style when a past day comes first', () => {
      const map = core.init(document);
      core.showHour(map, HOUR, AT, WASH);
      show(PAST);
      expect(core.isHourly(map)).toBe(false);
      root().setAttribute('data-shown-day', PAST);
      map.fire('style.load');
      expect(map.getLayoutProperty('storm-dots-hour', 'visibility')).toBe('none');
      expect(map.filters['storm-dots']).toEqual(dayIs(PAST));
    });
  });

  describe('front symbols and the wash (SNOW-1696)', () => {
    const AT = '2026-12-11T12:00:00+00:00';
    const HOUR = { type: 'FeatureCollection', features: [] };
    const WASH = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [8, 46.5] },
          properties: { sign: 1, strength: 0.5 },
        },
      ],
    };
    const fixed = (kind) => [['==', ['get', 'kind'], kind], ['==', ['get', 'oriented'], true]];

    it('lays a triangle layer for cold fronts and a semicircle layer for warm ones', () => {
      root().style.setProperty('--color-front-cold', '#0000aa');
      const map = core.init(document);
      map.fire('style.load');
      const cold = layer(map, 'storm-front-cold-symbols');
      const warm = layer(map, 'storm-front-warm-symbols');
      expect(cold.type).toBe('symbol');
      expect(cold.source).toBe('storm-fronts');
      expect(cold.layout).toEqual({
        'symbol-placement': 'line',
        'symbol-spacing': 28,
        'icon-image': core.ICONS.cold,
        'icon-allow-overlap': true,
        'icon-rotation-alignment': 'map',
        'icon-keep-upright': false,
        'icon-anchor': 'bottom',
      });
      expect(warm.layout['icon-image']).toBe(core.ICONS.warm);
      expect(cold.paint['icon-color']).toBe('#0000aa');
      expect(warm.paint['icon-color']).toBe('#dc2626');
      expect(cold.paint['icon-halo-color']).toBe('#ffffff');
      expect(cold.paint['icon-opacity']).toEqual(['get', 'opacity']);
      const day0 = ['==', ['get', 'day'], DAYS[0]];
      expect(map.filters['storm-front-cold-symbols']).toEqual(['all', ...fixed('cold'), day0]);
      expect(map.filters['storm-front-warm-symbols']).toEqual(['all', ...fixed('warm'), day0]);
    });

    it('keeps the kind and oriented parts through day and snapshot changes', () => {
      const map = core.init(document);
      map.fire('style.load');
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      const day1 = ['==', ['get', 'day'], DAYS[1]];
      expect(map.filters['storm-front-cold-symbols']).toEqual(['all', ...fixed('cold'), day1]);
      expect(map.filters['storm-front-warm-symbols']).toEqual(['all', ...fixed('warm'), day1]);
      core.showHour(map, HOUR, AT, WASH);
      const snapshot = ['==', ['get', 'at'], AT];
      expect(map.filters['storm-front-cold-symbols']).toEqual(['all', ...fixed('cold'), snapshot]);
      expect(map.filters['storm-front-warm-symbols']).toEqual(['all', ...fixed('warm'), snapshot]);
      expect(map.filters['storm-front']).toEqual(snapshot);
      core.showHour(map, HOUR, null, WASH);
      expect(map.filters['storm-front-warm-symbols']).toEqual([
        'all', ...fixed('warm'), ['==', ['get', 'at'], ''],
      ]);
    });

    it('builds each icon pointing up, its base on the bottom edge', () => {
      for (const kind of ['cold', 'warm']) {
        const icon = core.frontIcon(kind);
        expect(icon.data).toBeInstanceOf(Uint8Array);
        expect(icon.data).toHaveLength(icon.width * icon.height * 4);
        const alpha = (x, y) => icon.data[(y * icon.width + x) * 4 + 3];
        const middle = Math.floor(icon.width / 2);
        // Inside at the base's middle, outside at the top corners.
        expect(alpha(middle, icon.height - 1)).toBe(255);
        expect(alpha(0, 0)).toBe(0);
        expect(alpha(icon.width - 1, 0)).toBe(0);
        // The edge (alpha ~192) is crossed going up the middle column.
        const column = Array.from({ length: icon.height }, (_, y) => alpha(middle, y));
        expect(column[0]).toBeLessThan(192);
        expect(column[column.length - 1]).toBeGreaterThan(192);
        for (let y = 1; y < column.length; y++) expect(column[y]).toBeGreaterThanOrEqual(column[y - 1]);
        // Symmetric across.
        expect(alpha(2, icon.height - 3)).toBe(alpha(icon.width - 3, icon.height - 3));
      }
      // The triangle narrows to a point; the semicircle stays round.
      const triangle = core.frontIcon('cold');
      const semicircle = core.frontIcon('warm');
      expect(triangle.height).toBeGreaterThan(semicircle.height);
    });

    it('registers both icons as SDF images once, and again after a style reload', () => {
      const map = core.init(document);
      map.fire('style.load');
      expect(Object.keys(map.images).sort()).toEqual([core.ICONS.warm, core.ICONS.cold].sort());
      expect(map.images[core.ICONS.cold].options).toMatchObject({ sdf: true });
      expect(map.images[core.ICONS.cold].image).toEqual(core.frontIcon('cold'));
      core.addIcons(map); // already in: not added twice
      map.reloadStyle();
      expect(Object.keys(map.images)).toHaveLength(2);
      expect(layer(map, 'storm-front-cold-symbols')).toBeDefined();
    });

    it('lays the wash under the dots, blurred, coloured by sign, capped and never transitioning', () => {
      root().style.setProperty('--color-front-warm', '#aa0000');
      const map = core.init(document);
      map.fire('style.load');
      const wash = layer(map, 'storm-wash');
      expect(wash.type).toBe('circle');
      expect(wash.layout).toEqual({ visibility: 'none' });
      expect(map.sources['storm-wash'].data).toEqual({ type: 'FeatureCollection', features: [] });
      const ids = map.layers.map((each) => each.id);
      expect(ids.indexOf('storm-wash')).toBeGreaterThan(ids.indexOf('storm-climate-line'));
      expect(ids.indexOf('storm-wash')).toBeLessThan(ids.indexOf('storm-dots'));
      expect(wash.paint['circle-color']).toEqual(['match', ['get', 'sign'], 1, '#aa0000', '#1d4ed8']);
      expect(wash.paint['circle-opacity']).toEqual([
        '*', core.WASH.maxOpacity, ['min', 1, ['max', 0, ['get', 'strength']]],
      ]);
      expect(core.WASH.maxOpacity).toBeLessThanOrEqual(0.35);
      expect(wash.paint['circle-opacity-transition']).toEqual({ duration: 0, delay: 0 });
      expect(wash.paint['circle-blur']).toBe(1);
      expect(wash.paint['circle-radius'].slice(0, 3)).toEqual(['interpolate', ['exponential', 2], ['zoom']]);
    });

    it('fills and shows the wash in hourly mode; the whole day hides it', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      expect(map.sources['storm-wash'].data).toBe(WASH);
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('visible');
      core.showDay(map, DAYS[1]);
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('none');
    });

    it('clears the last wash on an hour with none', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      const empty = { type: 'FeatureCollection', features: [] };
      core.showHour(map, HOUR, AT, empty);
      expect(map.sources['storm-wash'].data).toEqual(empty);
      core.showHour(map, HOUR, AT);
      expect(map.sources['storm-wash'].data).toEqual(empty);
    });

    it('draws a wash scrubbed before the style once the style loads', () => {
      const map = core.init(document);
      core.showHour(map, HOUR, AT, WASH);
      map.fire('style.load');
      expect(map.sources['storm-wash'].data).toBe(WASH);
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('visible');
    });

    it('redraws the wash and the icons after a reload at the same hour', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, AT, WASH);
      map.reloadStyle();
      expect(map.hasImage(core.ICONS.cold)).toBe(true);
      expect(map.hasImage(core.ICONS.warm)).toBe(true);
      expect(map.sources['storm-wash'].data).toBe(WASH);
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('visible');
      expect(map.filters['storm-front-cold-symbols']).toEqual([
        'all', ...fixed('cold'), ['==', ['get', 'at'], AT],
      ]);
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

    it('lays a ring and its edge over each dots source, the day on the day and rain', () => {
      const map = core.init(document);
      map.fire('style.load');
      expect(layer(map, 'storm-rain-ring').source).toBe('storm-dots');
      expect(layer(map, 'storm-rain-ring-edge').source).toBe('storm-dots');
      expect(layer(map, 'storm-rain-ring-hour').source).toBe('storm-dots-hour');
      expect(layer(map, 'storm-rain-ring-hour-edge').source).toBe('storm-dots-hour');
      expect(map.filters['storm-rain-ring']).toEqual(dayRing(DAYS[0]));
      expect(map.filters['storm-rain-ring-edge']).toEqual(dayRing(DAYS[0]));
      expect(map.filters['storm-rain-ring-hour']).toEqual(RAINING);
      expect(map.filters['storm-rain-ring-hour-edge']).toEqual(RAINING);
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBeUndefined();
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
      expect(map.getLayoutProperty('storm-rain-ring-hour-edge', 'visibility')).toBe('none');
    });

    it('draws a hollow rain-blue ring on a text-1 edge one pixel wider', () => {
      root().style.setProperty('--color-rain', '#0a0b0c');
      root().style.setProperty('--color-text-1', '#111111');
      const map = core.init(document);
      map.fire('style.load');
      const ring = layer(map, 'storm-rain-ring').paint;
      const edge = layer(map, 'storm-rain-ring-edge').paint;
      expect(ring['circle-opacity']).toBe(0);
      expect(edge['circle-opacity']).toBe(0);
      expect(ring['circle-stroke-color']).toBe('#0a0b0c');
      expect(edge['circle-stroke-color']).toBe('#111111');
      const radii = (paint) => paint['circle-radius'].slice(3).filter((_v, i) => i % 2 === 1);
      expect(radii(edge)).toEqual(radii(ring).map((r) => r + core.RING.edge));
      expect(layer(map, 'storm-rain-ring-hour').paint).toEqual(ring);
    });

    it('rings the day where it rains, after a day switch, with no timeline', () => {
      const map = core.init(document);
      map.fire('style.load');
      root().dispatchEvent(new CustomEvent(core.DAY_EVENT, { detail: { day: DAYS[1] } }));
      expect(map.filters['storm-rain-ring']).toEqual(dayRing(DAYS[1]));
      expect(map.filters['storm-rain-ring-edge']).toEqual(dayRing(DAYS[1]));
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('none');
    });

    it('switches the rings with their dots between hours and days', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, null);
      for (const id of ['storm-rain-ring-hour', 'storm-rain-ring-hour-edge']) {
        expect(map.getLayoutProperty(id, 'visibility')).toBe('visible');
      }
      for (const id of ['storm-rain-ring', 'storm-rain-ring-edge']) {
        expect(map.getLayoutProperty(id, 'visibility')).toBe('none');
      }
      core.showDay(map, DAYS[1]);
      for (const id of ['storm-rain-ring', 'storm-rain-ring-edge']) {
        expect(map.getLayoutProperty(id, 'visibility')).toBe('visible');
      }
      for (const id of ['storm-rain-ring-hour', 'storm-rain-ring-hour-edge']) {
        expect(map.getLayoutProperty(id, 'visibility')).toBe('none');
      }
    });

    it('rings rain alone: a dry dot with rain matches the hour filter', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, null);
      expect(map.sources['storm-dots-hour'].data).toBe(HOUR);
      const [key, [, prop], value] = map.filters['storm-rain-ring-hour'];
      expect(key).toBe('==');
      expect(HOUR.features[0].properties[prop]).toBe(value);
      expect(HOUR.features[0].properties.band).toBe('snow-dry');
    });

    it('keeps the hour rings through a style reload', () => {
      const map = core.init(document);
      map.fire('style.load');
      core.showHour(map, HOUR, null);
      map.reloadStyle();
      expect(map.getLayoutProperty('storm-rain-ring-hour', 'visibility')).toBe('visible');
      expect(map.getLayoutProperty('storm-rain-ring', 'visibility')).toBe('none');
    });

    it('clears a snow dot and its white ring at every DOT zoom stop', () => {
      const paint = core.ringPaint({ rain: '#0891b2', 'text-1': '#1a1916' }, false);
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
});
