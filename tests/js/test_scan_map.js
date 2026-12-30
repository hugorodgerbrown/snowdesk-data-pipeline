/*
 * tests/js/test_scan_map.js — the scan page's live map card, run in jsdom
 * against the markup public/partials/_scan_body.html renders.
 *
 *   - nothing loads before the page's load event;
 *   - after it, MapLibre's script and stylesheet are added once;
 *   - the map is drawn in the card's canvas, centred on the place, with no
 *     gestures;
 *   - on the map's load, each label moves onto its point and shows; a point
 *     off the card stays hidden;
 *   - the winter style's coverage past the Swiss border is loaded after
 *     MapLibre, in order, and attached to the map;
 *   - the labels follow a resize;
 *   - a card swapped in by htmx is drawn too.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const CARD = `
  <a data-scan-map data-latitude="46.09610" data-longitude="7.22860"
     data-zoom="10.6" data-style-url="https://example.test/style.json"
     data-maplibre-js="/static/js/maplibre-gl.min.js"
     data-maplibre-css="/static/css/maplibre-gl.css"
     data-beyond-scripts="/static/js/one.js /static/js/two.js">
    <div data-scan-map-canvas></div>
    <span class="map-weather-label invisible" data-latitude="46.1" data-longitude="7.2" data-testid="on"></span>
    <span class="map-weather-label invisible" data-latitude="46.0" data-longitude="7.9" data-testid="off"></span>
  </a>`;

/** @type {any[]} */
let maps;
let scale = 1;

class FakeMap {
  /** @param {any} options */
  constructor(options) {
    this.options = options;
    /** @type {Record<string, () => void>} */
    this.handlers = {};
    maps.push(this);
  }

  /**
   * @param {string} event
   * @param {() => void} handler
   */
  once(event, handler) {
    this.handlers[event] = handler;
  }

  /**
   * @param {string} event
   * @param {() => void} handler
   */
  on(event, handler) {
    this.handlers[event] = handler;
  }

  /** @param {[number, number]} lngLat */
  project([lng]) {
    // 7.2 E lands mid-card; 7.9 E lands past the right edge.
    return lng < 7.5 ? { x: 200 * scale, y: 80 } : { x: 390, y: 80 };
  }
}

/** @param {string} state */
function setReadyState(state) {
  Object.defineProperty(document, 'readyState', { value: state, configurable: true });
}

async function load() {
  vi.resetModules();
  await import('../../static/js/scan_map.js');
}

function card() {
  return /** @type {HTMLElement} */ (document.querySelector('[data-scan-map]'));
}

/** Let the promise chain run. */
async function settle() {
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
}

/** Pretend each injected script has loaded, MapLibre first, in order. */
async function libraryArrives() {
  globalThis.maplibregl = { Map: FakeMap };
  for (const name of ['maplibre-gl.min.js', 'one.js', 'two.js']) {
    const script = document.head.querySelector(`script[src$="${name}"]`);
    script?.dispatchEvent(new Event('load'));
    await settle();
  }
}

describe('scan map', () => {
  beforeEach(() => {
    maps = [];
    scale = 1;
    document.head.innerHTML = '';
    document.body.innerHTML = `<div id="scan-body">${CARD}</div>`;
    Object.defineProperty(card(), 'clientWidth', { value: 400, configurable: true });
    Object.defineProperty(card(), 'clientHeight', { value: 166, configurable: true });
  });

  afterEach(async () => {
    // Settle every loader this test started, so an earlier copy of the
    // module (vi.resetModules leaves its listeners on document) never holds
    // a later test's card as pending.
    globalThis.maplibregl = { Map: FakeMap };
    for (let round = 0; round < 4; round += 1) {
      document.head.querySelectorAll('script').forEach((script) => {
        script.dispatchEvent(new Event('load'));
      });
      await settle();
    }
    delete globalThis.maplibregl;
    delete globalThis.pwaBeyondSwitzerlandAttach;
    setReadyState('complete');
  });

  it('waits for the page to load', async () => {
    setReadyState('loading');
    await load();

    expect(document.head.querySelector('script')).toBeNull();

    window.dispatchEvent(new Event('load'));

    expect(document.head.querySelectorAll('script[src$="maplibre-gl.min.js"]')).toHaveLength(1);
    expect(document.head.querySelectorAll('link[href$="maplibre-gl.css"]')).toHaveLength(1);
  });

  it('draws the plain map centred on the place', async () => {
    setReadyState('complete');
    await load();
    await libraryArrives();

    expect(maps).toHaveLength(1);
    const { options } = maps[0];
    expect(options.container).toBe(card().querySelector('[data-scan-map-canvas]'));
    expect(options.center).toEqual([7.2286, 46.0961]);
    expect(options.zoom).toBe(10.6);
    expect(options.style).toBe('https://example.test/style.json');
    expect(options.interactive).toBe(false);
  });

  it('shows the labels on the card once the map has drawn', async () => {
    setReadyState('complete');
    await load();
    await libraryArrives();
    const on = /** @type {HTMLElement} */ (document.querySelector('[data-testid="on"]'));
    const off = /** @type {HTMLElement} */ (document.querySelector('[data-testid="off"]'));

    expect(on.classList.contains('invisible')).toBe(true);

    maps[0].handlers.load();

    expect(on.classList.contains('invisible')).toBe(false);
    expect(on.style.left).toBe('200px');
    expect(on.style.top).toBe('80px');
    expect(off.classList.contains('invisible')).toBe(true);
  });

  it('loads the coverage past the border after MapLibre, then attaches it', async () => {
    setReadyState('complete');
    await load();
    const scripts = () =>
      [...document.head.querySelectorAll('script')].map((node) => node.getAttribute('src'));

    expect(scripts()).toEqual(['/static/js/maplibre-gl.min.js']);

    globalThis.maplibregl = { Map: FakeMap };
    document.head.querySelector('script')?.dispatchEvent(new Event('load'));
    await settle();

    expect(scripts()).toEqual(['/static/js/maplibre-gl.min.js', '/static/js/one.js']);

    const attach = vi.fn();
    globalThis.pwaBeyondSwitzerlandAttach = attach;
    await libraryArrives();

    expect(scripts()).toEqual([
      '/static/js/maplibre-gl.min.js',
      '/static/js/one.js',
      '/static/js/two.js',
    ]);
    expect(attach).toHaveBeenCalledWith(maps[0], card());
  });

  it('moves the labels when the map resizes', async () => {
    setReadyState('complete');
    await load();
    await libraryArrives();
    maps[0].handlers.load();
    const on = /** @type {HTMLElement} */ (document.querySelector('[data-testid="on"]'));

    scale = 1.5;
    maps[0].handlers.resize();

    expect(on.style.left).toBe('300px');
  });

  it('draws a card that htmx swaps in', async () => {
    setReadyState('complete');
    await load();
    await libraryArrives();

    document.getElementById('scan-body').innerHTML = CARD;
    const canvas = card().querySelector('[data-scan-map-canvas]');
    document.dispatchEvent(new Event('htmx:afterSwap'));
    await settle();

    expect(maps.filter((map) => map.options.container === canvas)).toHaveLength(1);
    expect(document.head.querySelectorAll('script[src$="maplibre-gl.min.js"]')).toHaveLength(1);
  });
});
