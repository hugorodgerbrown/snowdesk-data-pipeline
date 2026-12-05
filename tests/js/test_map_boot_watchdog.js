/*
 * tests/js/test_map_boot_watchdog.js — the map boot watchdog's wiring on
 * /map/ (static/js/map_boot_watchdog.js, SNOW-1624).
 *
 * Pinned, on fake timers: the first deadline counts from the script's run,
 * before DOMContentLoaded binds the roundel; at 10 s the roundel shows and
 * pulses and one application/json beacon carries a valid envelope (none
 * while the telemetry master switch is off); a press reloads; untapped,
 * the page reloads once at 20 s, and not again while the session mark is
 * set; a late `data-map-started` cancels the reload, clears the mark and
 * puts the roundel back as rendered, hidden or on show without the pulse.
 * With no roundel on the page the beacon and the one reload still happen;
 * a restore from the back/forward cache starts the deadlines over rather
 * than reloading at once.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/map_boot_watchdog_core.js';

const root = document.documentElement;
const MARK = 'snowdesk.map.boot_reloaded:' + window.location.pathname;
const PULSE = 'map-reload-roundel--pulse';

/** Put the head metas the script reads on the page. */
function setMetas({ telemetry = '1', version = 'abc123' } = {}) {
  document.head.innerHTML = `
    <meta name="pwa-app-version" content="${version}">
    <meta name="pwa-telemetry-enabled" content="${telemetry}">`;
}

/** Render the header's roundel as the server would. */
function renderRoundel({ always = false } = {}) {
  document.body.innerHTML = `
    <button id="map-reload-roundel" type="button" aria-label="Reload"
            ${always ? 'data-reload-always' : 'hidden'}></button>`;
  return document.getElementById('map-reload-roundel');
}

/** Run the watchdog as a fresh script, with its reload stood in for. */
async function runWatchdog() {
  vi.resetModules();
  await import('../../static/js/map_boot_watchdog.js');
  const reload = vi.fn();
  self.pwaMapBootWatchdog.reload = reload;
  return reload;
}

/** Let the MutationObserver's microtask run. */
const flush = () => Promise.resolve();

/** Read the one beacon's envelope back out of its Blob. */
async function beaconEnvelope(call) {
  const [url, blob] = call;
  expect(url).toBe('/api/telemetry');
  expect(blob).toBeInstanceOf(Blob);
  expect(blob.type).toBe('application/json');
  return JSON.parse(await blob.text());
}

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  root.removeAttribute('data-map-started');
  setMetas();
  Object.defineProperty(navigator, 'sendBeacon', {
    value: vi.fn(() => true),
    configurable: true,
    writable: true,
  });
});

afterEach(async () => {
  // Stand down every watchdog this file has run, so none of them reacts to
  // a later test's pageshow or attribute change.
  root.setAttribute('data-map-started', '');
  await flush();
  vi.useRealTimers();
  delete document.readyState;
  root.removeAttribute('data-map-started');
  sessionStorage.clear();
});

describe('the first deadline', () => {
  it('counts from the script running, before DOMContentLoaded', async () => {
    Object.defineProperty(document, 'readyState', {
      get: () => 'loading',
      configurable: true,
    });
    document.body.innerHTML = '';
    await runWatchdog();

    vi.advanceTimersByTime(10000);
    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);

    const roundel = renderRoundel();
    document.dispatchEvent(new Event('DOMContentLoaded'));
    expect(roundel.hidden).toBe(false);
    expect(roundel.classList.contains(PULSE)).toBe(true);
  });

  it('binds the roundel at the deadline while DOMContentLoaded is held back', async () => {
    // A deferred bundle still downloading holds DOMContentLoaded back, but
    // the header is already parsed: the roundel must show and take a press.
    Object.defineProperty(document, 'readyState', {
      get: () => 'loading',
      configurable: true,
    });
    const roundel = renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(10000);
    expect(roundel.hidden).toBe(false);
    expect(roundel.classList.contains(PULSE)).toBe(true);

    roundel.click();
    expect(reload).toHaveBeenCalledTimes(1);

    // A late DOMContentLoaded does not bind a second click handler.
    document.dispatchEvent(new Event('DOMContentLoaded'));
    roundel.click();
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it('leaves the roundel hidden while the map has not yet stalled', async () => {
    const roundel = renderRoundel();
    await runWatchdog();

    vi.advanceTimersByTime(9999);
    expect(roundel.hidden).toBe(true);
    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });
});

describe('a stall', () => {
  it('shows and pulses the roundel and beacons one valid envelope', async () => {
    const roundel = renderRoundel();
    await runWatchdog();

    vi.advanceTimersByTime(10000);

    expect(roundel.hidden).toBe(false);
    expect(roundel.classList.contains(PULSE)).toBe(true);
    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);
    const envelope = await beaconEnvelope(navigator.sendBeacon.mock.calls[0]);
    expect(envelope.event).toBe('map.boot_stalled');
    expect(envelope.client_version).toBe('abc123');
    expect(Number.isNaN(Date.parse(envelope.timestamp))).toBe(false);
    expect(envelope.session_id).toBeNull();
    expect(envelope.user_id).toBeNull();
    expect(envelope.properties).toEqual({
      path: window.location.pathname,
      elapsed_ms: 10000,
    });

    vi.advanceTimersByTime(5000);
    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);
  });

  it('sends nothing while the telemetry master switch is off', async () => {
    setMetas({ telemetry: '0' });
    renderRoundel();
    await runWatchdog();

    vi.advanceTimersByTime(10000);

    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });
});

describe('reloading', () => {
  it('reloads at once on a press', async () => {
    const roundel = renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(10000);
    roundel.click();

    expect(reload).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(10000);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(MARK)).toBeNull();
  });

  it('reloads by itself once at 20 s when untapped, and sets the mark', async () => {
    renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(19999);
    expect(reload).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(MARK)).toBe('1');
  });

  it('does not reload a second time while the mark is set', async () => {
    sessionStorage.setItem(MARK, '1');
    const roundel = renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(30000);

    expect(reload).not.toHaveBeenCalled();
    expect(roundel.hidden).toBe(false);
    expect(roundel.classList.contains(PULSE)).toBe(true);
  });
});

describe('a late start', () => {
  it('cancels the reload and hides the roundel again', async () => {
    const roundel = renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(12000);
    expect(roundel.hidden).toBe(false);

    root.setAttribute('data-map-started', '');
    await flush();

    expect(roundel.hidden).toBe(true);
    expect(roundel.classList.contains(PULSE)).toBe(false);
    vi.advanceTimersByTime(20000);
    expect(reload).not.toHaveBeenCalled();
  });

  it('clears the mark an earlier automatic reload left', async () => {
    sessionStorage.setItem(MARK, '1');
    const roundel = renderRoundel();
    await runWatchdog();

    vi.advanceTimersByTime(25000);
    expect(roundel.classList.contains(PULSE)).toBe(true);

    root.setAttribute('data-map-started', '');
    await flush();

    expect(sessionStorage.getItem(MARK)).toBeNull();
    expect(roundel.hidden).toBe(true);
  });

  it('leaves the roundel on show, without the pulse, while the switch is on', async () => {
    const roundel = renderRoundel({ always: true });
    const reload = await runWatchdog();
    expect(roundel.hidden).toBe(false);

    vi.advanceTimersByTime(10000);
    expect(roundel.classList.contains(PULSE)).toBe(true);

    root.setAttribute('data-map-started', '');
    await flush();

    expect(roundel.hidden).toBe(false);
    expect(roundel.classList.contains(PULSE)).toBe(false);
    vi.advanceTimersByTime(20000);
    expect(reload).not.toHaveBeenCalled();
  });

  it('a start in time clears the mark the last reload left', async () => {
    sessionStorage.setItem(MARK, '1');
    renderRoundel();
    await runWatchdog();

    root.setAttribute('data-map-started', '');
    await flush();

    expect(sessionStorage.getItem(MARK)).toBeNull();
    vi.advanceTimersByTime(10000);
    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });
});

describe('a page with no roundel', () => {
  it('still beacons once and reloads once at 20 s', async () => {
    document.body.innerHTML = '';
    const reload = await runWatchdog();

    vi.advanceTimersByTime(10000);
    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(10000);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(MARK)).toBe('1');
  });
});

describe('a restore from the back/forward cache', () => {
  /** A pageshow event, restored from the bfcache or not. */
  const pageshow = (persisted) => {
    const event = new Event('pageshow');
    Object.defineProperty(event, 'persisted', { value: persisted });
    return event;
  };

  it('starts the deadlines over instead of reloading at once', async () => {
    const roundel = renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(15000);
    expect(roundel.classList.contains(PULSE)).toBe(true);

    window.dispatchEvent(pageshow(true));
    expect(roundel.hidden).toBe(true);
    expect(roundel.classList.contains(PULSE)).toBe(false);

    vi.advanceTimersByTime(9999);
    expect(reload).not.toHaveBeenCalled();
    expect(roundel.hidden).toBe(true);

    vi.advanceTimersByTime(1);
    expect(roundel.classList.contains(PULSE)).toBe(true);
    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(10000);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('ignores a pageshow that is not a restore', async () => {
    renderRoundel();
    const reload = await runWatchdog();

    vi.advanceTimersByTime(15000);
    window.dispatchEvent(pageshow(false));
    vi.advanceTimersByTime(5000);

    expect(reload).toHaveBeenCalledTimes(1);
  });
});
