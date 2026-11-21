/*
 * tests/js/test_map_tour_offer.js — Vitest unit tests for
 * static/js/map_tour_offer.js: a first visit's landing on help mode, and
 * the panels demo the "?" menu opens (SNOW-1117, SNOW-1230; reworked
 * 18 Nov 2026).
 *
 * The landing cases pin what keeps it from being an interruption: nothing
 * at first paint, a wait for the map to settle, once per device, never on a
 * deep link or over a screen something else already holds. The demo cases
 * pin that each row turns help mode on before it opens its sample panel,
 * so help mode's guide numbers that panel.
 *
 * Help mode itself is stood in for: a listener on
 * 'snowdesk:map-help-mode-requested' sets <html data-map-help-mode>, as
 * map_help_mode.js's enter() does. The module reads #map-tour-offer at parse
 * time and returns early without it, so the fixture exists before each
 * import; `vi.resetModules()` gives every case a fresh IIFE run. Fake
 * timers drive the settle wait.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const OFFER_KEY = 'snowdesk.map.tour-offer';
const RATINGS_WAIT_MS = 6000;
const SETTLE_MS = 1500;

function buildFixture({ popular = true } = {}) {
  const rows = popular
    ? '[{"slug": "verbier", "name": "Verbier", "region_id": "CH-4115", "region_name": "Martigny-Verbier"}]'
    : '[]';
  document.body.innerHTML = `
    <div id="map">
      <div id="map-tour-offer" hidden>
        <div class="map-tour-offer-card">
          <button id="map-tour-offer-close" type="button">×</button>
          <button id="map-tour-offer-region" type="button">A region</button>
          <button id="map-tour-offer-resort" type="button">A resort</button>
          <a id="map-tour-offer-example" href="#example">A route</a>
        </div>
      </div>
      <div id="map-help-overlay" hidden></div>
    </div>
    <script type="application/json" id="map-resort-guide-popular">${rows}</script>
  `;
}

/** The events the module sends, in order: help mode first, then a panel. */
let sent = [];
const record = (event) => sent.push({ type: event.type, detail: event.detail });
const WATCHED = [
  'snowdesk:map-help-mode-requested',
  'snowdesk:region-open',
  'snowdesk:resort-open',
];
const enterHelpMode = () => document.documentElement.setAttribute('data-map-help-mode', '');

/**
 * Re-import the overlay registry and the module against the current
 * fixture, in the page's load order. The registry is deleted first because
 * it is frozen once assigned.
 */
async function loadModules() {
  vi.resetModules();
  delete window.pwaMapOverlays;
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/map_tour_offer.js');
}

const offer = () => document.getElementById('map-tour-offer');
const isShown = () => !offer().hasAttribute('hidden');
const landed = () => sent.filter((e) => e.type === 'snowdesk:map-help-mode-requested').length;
const ratingsLoaded = () => document.dispatchEvent(
  new CustomEvent('snowdesk:country-ratings-loaded'),
);
const settled = () => document.documentElement.hasAttribute('data-map-welcome-settled');

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  history.replaceState(null, '', '/map/');
  document.documentElement.removeAttribute('data-map-sheet');
  document.documentElement.removeAttribute('data-map-help-mode');
  document.documentElement.removeAttribute('data-map-welcome-settled');
  sent = [];
  WATCHED.forEach((name) => document.addEventListener(name, record));
  document.addEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  buildFixture();
});

afterEach(() => {
  // A case that never sent the colours leaves its module instance listening
  // for them; drain it, so it cannot land in the next case.
  ratingsLoaded();
  vi.clearAllTimers();
  WATCHED.forEach((name) => document.removeEventListener(name, record));
  document.removeEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  vi.useRealTimers();
  history.replaceState(null, '', '/');
  delete window.pwaTelemetry;
});

describe('a first visit lands on help mode', () => {
  it('does nothing at first paint', async () => {
    await loadModules();

    expect(landed()).toBe(0);
    expect(isShown()).toBe(false);
  });

  it('lands once the map has its colours and has settled', async () => {
    await loadModules();
    ratingsLoaded();

    vi.advanceTimersByTime(SETTLE_MS - 1);
    expect(landed()).toBe(0);
    vi.advanceTimersByTime(1);
    expect(landed()).toBe(1);
  });

  it('never shows the demo card by itself', async () => {
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(1);
    expect(isShown()).toBe(false);
  });

  it('records the landing, so the next visit does not land again', async () => {
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(localStorage.getItem(OFFER_KEY)).toBe('dismissed');
  });

  it('does not miss a season that landed before it loaded (SNOW-957)', async () => {
    // map_shared.js's flag: the boot season's one-shot event already went
    // out, before this deferred script registered its listener.
    globalThis.SEASON_RATINGS_READY = true;
    try {
      await loadModules();
      vi.advanceTimersByTime(SETTLE_MS);
      expect(landed()).toBe(1);
    } finally {
      delete globalThis.SEASON_RATINGS_READY;
    }
  });

  it('does not wait for the colours for ever', async () => {
    await loadModules();

    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(1);
  });

  it('does not miss colours painted before the page finished loading', async () => {
    Object.defineProperty(document, 'readyState', { value: 'loading', configurable: true });
    try {
      await loadModules();
      ratingsLoaded();
      window.dispatchEvent(new Event('load'));

      vi.advanceTimersByTime(SETTLE_MS);

      expect(landed()).toBe(1);
    } finally {
      delete document.readyState;
    }
  });

  it.each([
    ['snowdesk.map.tour-offer', 'dismissed'],
    ['snowdesk.map.help', 'seen'],
    ['snowdesk.home.intro', 'dismissed'],
  ])('does not land on a device that has %s = %s', async (key, value) => {
    localStorage.setItem(key, value);
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(0);
  });

  it.each(['route_share=abc', 'trip=1', 'resort=verbier', 'panel=routes'])(
    'does not land on a deep link (?%s)',
    async (query) => {
      history.replaceState(null, '', `/map/?${query}`);
      await loadModules();
      vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

      expect(landed()).toBe(0);
    },
  );

  it('lands on a link that only names a day', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(1);
  });

  it('stays away when a sheet holds the screen, and records nothing', async () => {
    await loadModules();
    document.documentElement.setAttribute('data-map-sheet', 'peek');
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(0);
    expect(localStorage.getItem(OFFER_KEY)).toBeNull();
  });

  it('stays away while a route is open', async () => {
    await loadModules();
    document.getElementById('map').setAttribute('data-route-rail-open', '');
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(0);
  });

  it('stays away while the visitor has an overlay open, and leaves it open', async () => {
    await loadModules();
    const layersClose = vi.fn();
    window.pwaMapOverlays.register('basemap-menu', { isOpen: () => true, close: layersClose });
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(0);
    expect(layersClose).not.toHaveBeenCalled();
  });

  it('?tour-offer=1 lands whatever was recorded, and leaves the address', async () => {
    localStorage.setItem(OFFER_KEY, 'dismissed');
    history.replaceState(null, '', '/map/?d=2026-02-01&tour-offer=1');
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(landed()).toBe(1);
    expect(location.search).toBe('?d=2026-02-01');
  });
});

describe('the panels demo', () => {
  async function openDemo() {
    localStorage.setItem(OFFER_KEY, 'dismissed');
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(isShown()).toBe(true);
  }

  it('opens on request, whatever was recorded', async () => {
    await openDemo();
  });

  it('"A region" turns help mode on, then opens the sample resort\'s region', async () => {
    await openDemo();

    document.getElementById('map-tour-offer-region').click();

    expect(isShown()).toBe(false);
    expect(sent).toEqual([
      { type: 'snowdesk:map-help-mode-requested', detail: null },
      { type: 'snowdesk:region-open', detail: { region_id: 'CH-4115' } },
    ]);
  });

  it('"A resort" turns help mode on, then opens the sample resort', async () => {
    await openDemo();

    document.getElementById('map-tour-offer-resort').click();

    expect(isShown()).toBe(false);
    expect(sent).toEqual([
      { type: 'snowdesk:map-help-mode-requested', detail: null },
      { type: 'snowdesk:resort-open', detail: { slug: 'verbier' } },
    ]);
  });

  it('out of season, moves to the guide\'s day first and back when help mode ends', async () => {
    document.body.insertAdjacentHTML('beforeend', `
      <div id="map-resort-guide" data-guide-date="2026-04-10" hidden></div>
      <div id="season-scrubber" data-today="2026-11-18" data-date="2026-11-18"></div>
    `);
    const scrubbed = [];
    const onScrub = (e) => scrubbed.push(e.detail.date);
    document.addEventListener('snowdesk:scrub-to', onScrub);
    try {
      await openDemo();
      document.getElementById('map-tour-offer-region').click();
      expect(scrubbed).toEqual(['2026-04-10']);
      expect(sent[0].type).toBe('snowdesk:map-help-mode-requested');

      document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-ended'));
      expect(scrubbed).toEqual(['2026-04-10', '2026-11-18']);
    } finally {
      document.removeEventListener('snowdesk:scrub-to', onScrub);
    }
  });

  it('in season, leaves the day alone', async () => {
    document.body.insertAdjacentHTML('beforeend', `
      <div id="map-resort-guide" data-guide-date="" hidden></div>
    `);
    const onScrub = vi.fn();
    document.addEventListener('snowdesk:scrub-to', onScrub);
    try {
      await openDemo();
      document.getElementById('map-tour-offer-resort').click();
      document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-ended'));
      expect(onScrub).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('snowdesk:scrub-to', onScrub);
    }
  });

  it('opens nothing without a sample resort', async () => {
    buildFixture({ popular: false });
    await openDemo();

    document.getElementById('map-tour-offer-region').click();

    expect(isShown()).toBe(false);
    expect(sent).toEqual([]);
  });

  it('"A route" lets its link go', async () => {
    await openDemo();
    const link = document.getElementById('map-tour-offer-example');
    let prevented = null;
    link.addEventListener('click', (e) => {
      prevented = e.defaultPrevented;
      e.preventDefault();
    });

    link.click();

    expect(prevented).toBe(false);
    expect(isShown()).toBe(false);
  });

  it.each([
    ['map-tour-offer-region', 'region'],
    ['map-tour-offer-resort', 'resort'],
    ['map-tour-offer-example', 'example'],
    ['map-tour-offer-close', 'close'],
  ])('#%s reports the choice %s', async (id, choice) => {
    const emit = vi.fn();
    window.pwaTelemetry = { emit };
    await openDemo();
    const el = document.getElementById(id);
    el.addEventListener('click', (e) => e.preventDefault());

    el.click();

    expect(emit).toHaveBeenCalledWith('map.welcome.chosen', { choice });
  });

  it('the × and Escape close it and start nothing', async () => {
    await openDemo();
    document.getElementById('map-tour-offer-close').click();
    expect(isShown()).toBe(false);

    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(isShown()).toBe(false);
    expect(sent).toEqual([]);
  });

  it('another overlay opening closes it', async () => {
    await openDemo();

    window.pwaMapOverlays.opening('basemap-menu');

    expect(isShown()).toBe(false);
  });
});

describe('the settled signal (SNOW-1513)', () => {
  it('is not set while the landing is pending, or while help mode is on', async () => {
    await loadModules();
    expect(settled()).toBe(false);
    ratingsLoaded();
    vi.advanceTimersByTime(SETTLE_MS);
    expect(landed()).toBe(1);
    expect(settled()).toBe(false);
  });

  it('is set once help mode ends', async () => {
    await loadModules();
    ratingsLoaded();
    vi.advanceTimersByTime(SETTLE_MS);

    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-ended'));
    vi.advanceTimersByTime(0);

    expect(settled()).toBe(true);
  });

  it('waits for the tour that help mode\'s "Tour" opens to close', async () => {
    await loadModules();
    ratingsLoaded();
    vi.advanceTimersByTime(SETTLE_MS);
    const tour = document.getElementById('map-help-overlay');

    // "Tour": help mode ends, then the tour opens in the same tick.
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-ended'));
    tour.removeAttribute('hidden');
    vi.advanceTimersByTime(0);
    expect(settled()).toBe(false);

    tour.setAttribute('hidden', '');
    await Promise.resolve();
    expect(settled()).toBe(true);
  });

  it('is set at once when the page has no help mode to wait for', async () => {
    document.removeEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
    await loadModules();
    vi.advanceTimersByTime(RATINGS_WAIT_MS + SETTLE_MS);

    expect(settled()).toBe(true);
  });

  it('is set at once when the device has already landed', async () => {
    localStorage.setItem(OFFER_KEY, 'dismissed');
    await loadModules();
    expect(settled()).toBe(true);
  });

  it('is set when a busy screen skips the landing', async () => {
    await loadModules();
    document.documentElement.setAttribute('data-map-sheet', '');
    ratingsLoaded();
    vi.advanceTimersByTime(SETTLE_MS);
    expect(landed()).toBe(0);
    expect(settled()).toBe(true);
  });
});
