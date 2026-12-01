/*
 * tests/js/test_map_tour_offer.js — Vitest unit tests for
 * static/js/map_tour_offer.js: "What's the plan?", the card the "?" menu's
 * "Where to start" opens (SNOW-1573; before it SNOW-1117, SNOW-1230 and the
 * 18 Nov 2026 help-mode landing).
 *
 * Since 30 Nov 2026 a first visit no longer lands on it: the first cases pin
 * that it never opens by itself. The card cases pin each row's hand-off: Check the danger turns help mode on before it
 * opens the sample region, so help mode's guide numbers it; Find my resort
 * starts the resort walkthrough; Just show me the map starts nothing.
 *
 * Help mode itself is stood in for: a listener on
 * 'snowdesk:map-help-mode-requested' sets <html data-map-help-mode>, as
 * map_help_mode.js's enter() does. The module reads #map-tour-offer at parse
 * time and returns early without it, so the fixture exists before each
 * import; `vi.resetModules()` gives every case a fresh IIFE run. Fake
 * timers stand in for a map left to settle.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';


function buildFixture({ popular = true } = {}) {
  const rows = popular
    ? '[{"slug": "verbier", "name": "Verbier", "region_id": "CH-4115", "region_name": "Martigny-Verbier"}]'
    : '[]';
  document.body.innerHTML = `
    <div id="map">
      <div id="map-tour-offer" hidden>
        <div class="map-tour-offer-card">
          <button id="map-tour-offer-region" type="button">Check the danger</button>
          <button id="map-tour-offer-resort" type="button">Find my resort</button>
          <a id="map-tour-offer-example" href="#example">See an example route</a>
          <button id="map-tour-offer-close" type="button">Just show me the map</button>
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
  'snowdesk:resort-guide-requested',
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

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  history.replaceState(null, '', '/map/');
  document.documentElement.removeAttribute('data-map-sheet');
  document.documentElement.removeAttribute('data-map-help-mode');
  sent = [];
  WATCHED.forEach((name) => document.addEventListener(name, record));
  document.addEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  buildFixture();
});

afterEach(() => {
  vi.clearAllTimers();
  WATCHED.forEach((name) => document.removeEventListener(name, record));
  document.removeEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  vi.useRealTimers();
  history.replaceState(null, '', '/');
  delete window.pwaTelemetry;
});

describe('it never opens by itself', () => {
  it('stays hidden on a first visit, however long the map has settled', async () => {
    await loadModules();
    window.dispatchEvent(new Event('load'));
    document.dispatchEvent(new CustomEvent('snowdesk:country-ratings-loaded'));
    vi.advanceTimersByTime(60_000);
    expect(isShown()).toBe(false);
    expect(localStorage.length).toBe(0);
  });

  it('stays hidden with the old ?tour-offer=1', async () => {
    history.replaceState(null, '', '/map/?tour-offer=1');
    await loadModules();
    window.dispatchEvent(new Event('load'));
    vi.advanceTimersByTime(60_000);
    expect(isShown()).toBe(false);
  });
});

describe('the card\'s rows', () => {
  async function openDemo() {
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(isShown()).toBe(true);
  }

  it('opens when the "?" menu asks for it', async () => {
    await openDemo();
  });

  it('"Check the danger" turns help mode on, then opens the sample resort\'s region', async () => {
    await openDemo();

    document.getElementById('map-tour-offer-region').click();

    expect(isShown()).toBe(false);
    expect(sent).toEqual([
      { type: 'snowdesk:map-help-mode-requested', detail: null },
      { type: 'snowdesk:region-open', detail: { region_id: 'CH-4115' } },
    ]);
  });

  it('"Find my resort" starts the resort walkthrough, and nothing else', async () => {
    await openDemo();

    document.getElementById('map-tour-offer-resort').click();

    expect(isShown()).toBe(false);
    expect(sent).toEqual([{ type: 'snowdesk:resort-guide-requested', detail: null }]);
  });

  it('"Find my resort" needs no sample resort', async () => {
    buildFixture({ popular: false });
    await openDemo();

    document.getElementById('map-tour-offer-resort').click();

    expect(sent).toEqual([{ type: 'snowdesk:resort-guide-requested', detail: null }]);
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
      document.getElementById('map-tour-offer-region').click();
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

  it('"See an example route" lets its link go', async () => {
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

  it('"Just show me the map" and Escape close it and start nothing', async () => {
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
