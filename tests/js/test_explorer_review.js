/*
 * tests/js/test_explorer_review.js — the GPX Explorer's review on a trip's
 * page (SNOW-1571).
 *
 * A trip with a timed line renders templates/explorer/partials/_review.html
 * with the page, read-only, inside a `[data-explorer-review]` wrapper, and
 * explorer.js draws it at once, with no htmx swap. Pinned here, against a
 * MapLibre double: the preloaded markup binds the legs, the timeline, Play
 * and Skip stops; a leg selected on the timeline or the profile is
 * selected on every surface (the map's highlight, the profile's band, the
 * timeline's block and the leg card); the wrapper's `data-meeting-point`
 * puts the trip map's own marker on the map, and with none there is no
 * marker; and with no drop zone the drop-zone binders do nothing.
 *
 * The modules load in the page's order (includes/_map_core_scripts.html,
 * trips/partials/_trip_map_scripts.html, explorer/partials/_review_scripts.html),
 * because each reads the ones before it off `self`. explorer.js runs its
 * `init` on import, so each test builds the page first and imports it
 * afresh.
 */

import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

/** The maps the page built, newest last. */
const maps = [];

/** A MapLibre double: sources, layers, images, listeners and a projection. */
class FakeMap {
  constructor(options) {
    this.options = options;
    this.container = options.container;
    this.handlers = {};
    this.sources = {};
    this.layers = [];
    this.images = {};
    this.controls = [];
    maps.push(this);
  }

  on(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }

  once(type, fn) { this.on(type, fn); }

  off(type, fn) { this.handlers[type] = (this.handlers[type] || []).filter((h) => h !== fn); }

  fire(type, event = {}) { for (const fn of [...(this.handlers[type] || [])]) fn(event); }

  getContainer() { return this.container; }

  addControl(control) { this.controls.push(control); }

  addSource(id, spec) {
    this.sources[id] = Object.assign({}, spec, { setData: vi.fn((data) => { this.sources[id].data = data; }) });
  }

  getSource(id) { return this.sources[id]; }

  addLayer(layer) { this.layers.push(layer); }

  getLayer(id) { return this.layers.find((layer) => layer.id === id); }

  getStyle() { return { layers: this.layers }; }

  getPaintProperty(id, name) {
    const layer = this.getLayer(id);
    return layer && layer.paint ? layer.paint[name] : undefined;
  }

  setPaintProperty(id, name, value) {
    const layer = this.getLayer(id);
    if (layer) layer.paint = Object.assign({}, layer.paint, { [name]: value });
  }

  hasImage(id) { return id in this.images; }

  addImage(id, image) { this.images[id] = image; }

  project(lngLat) { return { x: lngLat[0] * 1000, y: lngLat[1] * 1000 }; }

  jumpTo() {}

  remove() {}
}

/** A day of two legs and a stop between them, as analyse_recording sends it. */
function payload() {
  return {
    route: {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: [
          [7.0, 46.0, 1000],
          [7.0, 46.01, 1300],
          [7.0, 46.02, 1100],
        ],
      },
      properties: {
        distance_m: 2200,
        ascent_m: 300,
        descent_m: 200,
        slope: {
          points: [[7.0, 46.0], [7.0, 46.01], [7.0, 46.02]],
          angles: [32, 36],
        },
        legs: [
          { i: 1, from: 0, to: 0, climbing: true, point_from: 0, point_to: 1 },
          { i: 2, from: 1, to: 1, climbing: false, point_from: 1, point_to: 2 },
        ],
      },
    },
    bounds: [7.0, 46.0, 7.0, 46.02],
    max_bounds: [4, 43, 17, 49],
    outside_supported_area: false,
    timed: true,
    breakdown: [
      { kind: 'climb', from: 0, to: 0, point_from: 0, point_to: 1 },
      { kind: 'descent', from: 1, to: 1, point_from: 1, point_to: 2 },
    ],
    timeline: {
      clock_s: 36000,
      total_s: 1800,
      blocks: [
        { kind: 'climb', start_s: 0, duration_s: 900, leg: 0, from: 0, to: 0, point_from: 0, point_to: 1 },
        { kind: 'stop', start_s: 900, duration_s: 300, leg: null, from: 1, to: 1, point_from: 1, point_to: 1 },
        { kind: 'descent', start_s: 1200, duration_s: 600, leg: 1, from: 1, to: 1, point_from: 1, point_to: 2 },
      ],
    },
    started_at: '2026-03-13T09:00:00+00:00',
  };
}

/**
 * Build a trip's page holding the review, as trips/trip.html renders it.
 *
 * @param {{meeting?: ?Object}} [options] The wrapper's meeting point.
 */
function buildPage({ meeting = null } = {}) {
  const attr = meeting ? ` data-meeting-point='${JSON.stringify(meeting)}'` : '';
  document.body.innerHTML = `
    <script type="application/json" id="trip-basemaps">{}</script>
    <script type="application/json" id="explorer-payload">${JSON.stringify(payload())}</script>
    <div data-explorer data-explorer-review data-default-basemap-key=""${attr}>
      <header data-explorer-day>
        <h2 data-testid="explorer-route-name">Verbier · Fri 13 Mar</h2>
      </header>
      <div data-explorer-map></div>
      <div data-explorer-legs>
        <p data-explorer-leg-hint>Tap a leg on the map, the profile or the timeline</p>
        <div data-leg-card="0" hidden></div>
        <div data-leg-card="1" hidden></div>
        <div data-stop-card="1" hidden></div>
      </div>
      <div data-explorer-profile>
        <svg data-route-rail-lane></svg>
        <div data-route-rail-ticks></div>
      </div>
      <div data-explorer-timeline>
        <svg data-explorer-leader>
          <g visibility="hidden" data-explorer-leader-band>
            <path class="explorer-leader-band" d="" />
            <path class="explorer-leader-edge" d="" />
            <path class="explorer-leader-edge" d="" />
          </g>
        </svg>
        <svg data-explorer-timeline-bar>
          <line data-explorer-timeline-head visibility="hidden" />
        </svg>
        <div data-explorer-timeline-ticks></div>
        <button type="button" data-action="play">Play</button>
        <span data-explorer-elapsed></span>
        <button type="button" data-action="skip-stops" aria-pressed="false"></button>
      </div>
    </div>`;
}

/** Wait for the map's style to resolve, then load it. */
async function loadedMap() {
  await vi.waitFor(() => expect(maps.length).toBe(1));
  const map = maps[0];
  map.fire('style.load');
  return map;
}

/** Import explorer.js afresh, so its `init` runs on the page just built. */
async function boot() {
  vi.resetModules();
  await import('../../static/js/explorer.js');
}

beforeAll(async () => {
  globalThis.maplibregl = { Map: FakeMap, NavigationControl: class {} };
  await import('../../static/js/i18n_strings.js');
  await import('../../static/js/elevation_profile_core.js');
  await import('../../static/js/route_markers_core.js');
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/route_slope_core.js');
  await import('../../static/js/route_legs_core.js');
  await import('../../static/js/route_lifts_core.js');
  await import('../../static/js/route_drawing_core.js');
  await import('../../static/js/basemap_style_core.js');
  await import('../../static/js/route_rail_core.js');
  await import('../../static/js/route_profile.js');
  await import('../../static/js/route_cursor_map_core.js');
  await import('../../static/js/trip_map.js');
  await import('../../static/js/explorer_core.js');
});

afterEach(() => {
  maps.length = 0;
  document.body.innerHTML = '';
});

describe('a trip page review, drawn with the page', () => {
  it('draws the map, the profile and the timeline with no swap', async () => {
    buildPage();
    await boot();

    const map = await loadedMap();
    expect(map.getSource('explorer-route')).toBeTruthy();
    expect(document.querySelectorAll('[data-route-rail-lane] path').length).toBeGreaterThan(0);
    expect(document.querySelectorAll('[data-timeline-block]')).toHaveLength(3);
    expect(document.querySelector('[data-explorer-elapsed]').textContent).toBe('00h00m / 00h30m');
  });

  it('binds Play and Skip stops', async () => {
    buildPage();
    await boot();
    await loadedMap();
    const play = document.querySelector('[data-action="play"]');
    const skip = document.querySelector('[data-action="skip-stops"]');

    play.click();
    expect(play.textContent).toBe('Pause');
    play.click();
    expect(play.textContent).toBe('Play');

    skip.click();
    expect(skip.getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelector('[data-explorer-timeline-bar]').hasAttribute('data-skip-stops')).toBe(true);
    skip.click();
    expect(skip.getAttribute('aria-pressed')).toBe('false');
  });

  it('selects a leg tapped on the timeline on every surface', async () => {
    buildPage();
    await boot();
    const map = await loadedMap();

    const block = document.querySelector('[data-timeline-block="2"]');
    block.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    // The leg card, the timeline's block, the profile's band and the map.
    expect(document.querySelector('[data-leg-card="1"]').hidden).toBe(false);
    expect(document.querySelector('[data-leg-card="0"]').hidden).toBe(true);
    expect(block.hasAttribute('data-on')).toBe(true);
    expect(document.querySelector('[data-timeline-block="0"]').hasAttribute('data-dim')).toBe(true);
    const band = document.querySelector('[data-route-profile-highlight]');
    expect(band).not.toBeNull();
    expect(band.getAttribute('data-kind')).toBe('descent');
    const highlight = map.getSource(self.pwaExplorerCore.HIGHLIGHT_SOURCE).data;
    expect(highlight.features.length).toBeGreaterThan(0);
  });

  it('selects a stop tapped on the timeline, and shows its card', async () => {
    buildPage();
    await boot();
    await loadedMap();

    document
      .querySelector('[data-timeline-block="1"]')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));

    expect(document.querySelector('[data-stop-card="1"]').hidden).toBe(false);
    expect(document.querySelector('[data-explorer-leg-hint]').hidden).toBe(true);
  });
});

describe('the meeting point', () => {
  it('pins it with the trip map\'s marker when the wrapper carries it', async () => {
    buildPage({ meeting: { lon: 7.01, lat: 46.005, label: 'Meeting point' } });
    await boot();

    const map = await loadedMap();

    const source = map.getSource('explorer-meeting-point');
    expect(source).toBeTruthy();
    expect(source.data.features[0].geometry.coordinates).toEqual([7.01, 46.005]);
    const layer = map.getLayer('explorer-meeting-point');
    expect(layer.type).toBe('symbol');
    expect(layer.layout['icon-image']).toBe('trip-meeting-point');
    expect(map.hasImage('trip-meeting-point')).toBe(true);
    // Over the route it sits on.
    const ids = map.layers.map((l) => l.id);
    expect(ids.indexOf('explorer-meeting-point')).toBe(ids.length - 1);
  });

  it('draws no marker without one', async () => {
    buildPage();
    await boot();

    const map = await loadedMap();

    expect(map.getSource('explorer-meeting-point')).toBeUndefined();
    expect(map.getLayer('explorer-meeting-point')).toBeUndefined();
  });

  it('draws no marker from an unreadable attribute', async () => {
    buildPage({ meeting: { lon: 'east', lat: 46 } });
    await boot();

    const map = await loadedMap();

    expect(map.getSource('explorer-meeting-point')).toBeUndefined();
  });
});

describe('the drop zone', () => {
  it('binds nothing on a page with no drop zone or result area', async () => {
    buildPage();
    const listen = vi.spyOn(HTMLElement.prototype, 'addEventListener');
    await boot();
    await loadedMap();

    const events = listen.mock.calls.map((call) => call[0]);
    listen.mockRestore();
    for (const type of ['dragenter', 'dragover', 'drop', 'htmx:beforeSwap', 'htmx:afterSettle']) {
      expect(events).not.toContain(type);
    }
    // The page is laid out as a result, and nothing reaches for a file.
    expect(document.querySelector('[data-explorer]').getAttribute('data-explorer-state')).toBe('result');
    expect(document.querySelector('[data-explorer-input]')).toBeNull();
  });
});
