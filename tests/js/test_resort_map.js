/*
 * tests/js/test_resort_map.js — the resort page's "On the map" card
 * (static/js/resort_map.js, SNOW-1627), run in jsdom against the markup
 * public/partials/_resort_map_card.html renders.
 *
 *   - the map's options are non-interactive, keyboard-less, with folded
 *     compact credits, centred on the payload's pin at the card's zoom;
 *   - a missing or malformed payload draws nothing;
 *   - init draws one marker on the reader's stored basemap and names its
 *     credit in the sources line;
 *   - init hands the map and its container to map_beyond_switzerland.js,
 *     when that script is on the page;
 *   - a click on a MapLibre control does not follow the card's link.
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/basemap_style_core.js';
import '../../static/js/resort_map.js';

const core = self.pwaResortMapCore;

const CATALOGUE = {
  swisstopo_winter: 'https://tiles.example/winter.json',
  ign_plan: 'https://tiles.example/ign.json',
};

/**
 * Render the card as the partial does.
 *
 * @param {?Object} payload The map payload, or null for none.
 */
function render(payload) {
  document.body.innerHTML = `
    <a href="/map/?resort=zermatt" data-testid="resort-map-area">
      <div data-resort-map data-default-basemap-key="swisstopo_winter"></div>
    </a>
    ${payload === null ? '' : `<script id="resort-map-payload" type="application/json">${JSON.stringify(payload)}</script>`}
    <script id="resort-basemaps" type="application/json">${JSON.stringify(CATALOGUE)}</script>
    <p>Data: SLF, Open-Meteo, <span data-resort-map-credit>swisstopo</span>.</p>`;
}

const PAYLOAD = {
  center: [7.7491, 46.0207],
  name: 'Zermatt',
  credits: { swisstopo_winter: 'swisstopo', ign_plan: 'IGN' },
};

/** A stand-in for the maplibregl namespace, recording what it was asked. */
function fakeMaplibre() {
  const made = { maps: [], markers: [] };
  class FakeMap {
    constructor(options) {
      this.options = options;
      made.maps.push(this);
    }
    getContainer() {
      return this.options.container;
    }
    on() {}
    off() {}
  }
  class FakeMarker {
    setLngLat(lngLat) {
      this.lngLat = lngLat;
      return this;
    }
    addTo(map) {
      this.map = map;
      made.markers.push(this);
      return this;
    }
  }
  return { made, ns: { Map: FakeMap, Marker: FakeMarker } };
}

describe('mapOptions', () => {
  it('is a still picture centred on the pin', () => {
    const container = document.createElement('div');
    const options = core.mapOptions(container, 'https://tiles.example/s.json', PAYLOAD);
    expect(options).toMatchObject({
      container,
      style: 'https://tiles.example/s.json',
      center: [7.7491, 46.0207],
      zoom: core.ZOOM,
      interactive: false,
      keyboard: false,
      attributionControl: { compact: true },
    });
    expect(core.ZOOM).toBe(10.5);
  });

  it('copies the centre rather than sharing the payload array', () => {
    const options = core.mapOptions(document.createElement('div'), 's', PAYLOAD);
    expect(options.center).not.toBe(PAYLOAD.center);
  });
});

describe('readPayload', () => {
  it('reads the pin and the credits', () => {
    render(PAYLOAD);
    expect(core.readPayload(document)).toEqual(PAYLOAD);
  });

  it('is null with no payload', () => {
    render(null);
    expect(core.readPayload(document)).toBeNull();
  });

  it('is null for a centre that is not two numbers', () => {
    render({ center: ['east', 46] });
    expect(core.readPayload(document)).toBeNull();
  });
});

describe('init', () => {
  let maplibre;

  beforeEach(() => {
    maplibre = fakeMaplibre();
    self.maplibregl = maplibre.ns;
    localStorage.clear();
  });

  afterEach(() => {
    delete self.maplibregl;
    localStorage.clear();
  });

  it('draws nothing without a payload', async () => {
    render(null);
    expect(await core.init(document)).toBeNull();
    expect(maplibre.made.maps).toHaveLength(0);
  });

  it('draws nothing without MapLibre', async () => {
    render(PAYLOAD);
    delete self.maplibregl;
    expect(await core.init(document)).toBeNull();
  });

  it('draws one marker on the pin, on the default basemap', async () => {
    render(PAYLOAD);
    const map = await core.init(document);
    expect(map).not.toBeNull();
    expect(maplibre.made.maps).toHaveLength(1);
    expect(maplibre.made.maps[0].options.style).toBe(CATALOGUE.swisstopo_winter);
    expect(maplibre.made.markers).toHaveLength(1);
    expect(maplibre.made.markers[0].lngLat).toEqual([7.7491, 46.0207]);
  });

  it("uses the reader's stored basemap and names its credit", async () => {
    localStorage.setItem(self.pwaBasemapStyleCore.STORAGE_KEY, 'ign_plan');
    render(PAYLOAD);
    await core.init(document);
    expect(maplibre.made.maps[0].options.style).toBe(CATALOGUE.ign_plan);
    expect(document.querySelector('[data-resort-map-credit]').textContent).toBe('IGN');
  });

  it('attaches the winter style past the Swiss border to the map', async () => {
    const calls = [];
    self.pwaBeyondSwitzerlandAttach = (map, el) => {
      calls.push({ map, el });
      return null;
    };
    try {
      render(PAYLOAD);
      const map = await core.init(document);
      expect(calls).toHaveLength(1);
      expect(calls[0].map).toBe(map);
      expect(calls[0].el).toBe(document.querySelector('[data-resort-map]'));
    } finally {
      delete self.pwaBeyondSwitzerlandAttach;
    }
  });
});

/**
 * Record whether the card's own handler prevented a click, then stop jsdom
 * navigating (it cannot).
 *
 * @param {HTMLElement} link
 * @returns {{prevented: ?boolean}}
 */
function watch(link) {
  const seen = { prevented: null };
  link.addEventListener('click', (event) => {
    seen.prevented = event.defaultPrevented;
    event.preventDefault();
  });
  return seen;
}

describe('keepControlClicks', () => {
  it("keeps a control's click from following the link, and nothing else", () => {
    render(PAYLOAD);
    const link = document.querySelector('a');
    core.keepControlClicks(link);
    const control = document.createElement('button');
    control.className = 'maplibregl-ctrl-attrib-button';
    const wrapper = document.createElement('div');
    wrapper.className = 'maplibregl-ctrl';
    wrapper.appendChild(control);
    link.appendChild(wrapper);
    const seen = watch(link);

    control.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(seen.prevented).toBe(true);

    document
      .querySelector('[data-resort-map]')
      .dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(seen.prevented).toBe(false);
  });

  it("lets a provider's credit link open", () => {
    render(PAYLOAD);
    const link = document.querySelector('a');
    core.keepControlClicks(link);
    const wrapper = document.createElement('div');
    wrapper.className = 'maplibregl-ctrl';
    const credit = document.createElement('a');
    credit.href = 'https://www.swisstopo.admin.ch';
    wrapper.appendChild(credit);
    link.appendChild(wrapper);
    const seen = watch(link);

    credit.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(seen.prevented).toBe(false);
  });
});
