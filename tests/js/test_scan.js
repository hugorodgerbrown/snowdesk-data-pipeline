/*
 * tests/js/test_scan.js — "Show me local conditions" on the scan page
 * (SNOW-1773), run in jsdom against the markup public/scan.html renders.
 *
 *   - nothing is asked on load;
 *   - a tap asks for the position;
 *   - a position swaps the body through htmx.ajax, rounded to 2 decimals,
 *     into #scan-body;
 *   - a refusal, no geolocation API, or a request that swaps nothing,
 *     reads "Location is off" and disables the button.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const LOCAL_URL = '/partials/scan/local/';

function render() {
  document.body.innerHTML = `
    <main>
      <div id="scan-body" data-local-url="${LOCAL_URL}">
        <button type="button" id="scan-locate" data-action="scan-locate">Show me local conditions</button>
      </div>
      <template id="scan-strings-template">
        <span data-string="location-off">Location is off</span>
        <span data-string="locating">Finding you…</span>
      </template>
    </main>`;
}

/** @param {any} geolocation */
async function load(geolocation) {
  Object.defineProperty(navigator, 'geolocation', {
    value: geolocation,
    configurable: true,
  });
  globalThis.htmx = { ajax: vi.fn() };
  vi.resetModules();
  await import('../../static/js/scan.js');
}

function button() {
  return /** @type {HTMLButtonElement} */ (document.getElementById('scan-locate'));
}

describe('scan', () => {
  beforeEach(() => {
    render();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.htmx;
  });

  it('asks nothing on load', async () => {
    const geolocation = { getCurrentPosition: vi.fn() };
    await load(geolocation);

    expect(geolocation.getCurrentPosition).not.toHaveBeenCalled();
  });

  it('swaps in the local body, the position rounded', async () => {
    const geolocation = {
      getCurrentPosition: vi.fn((ok) =>
        ok({ coords: { latitude: 46.09612, longitude: 7.228449 } }),
      ),
    };
    await load(geolocation);

    button().click();

    expect(geolocation.getCurrentPosition).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    const [method, url, options] = globalThis.htmx.ajax.mock.calls[0];
    expect(method).toBe('GET');
    expect(url).toBe(`${LOCAL_URL}?lat=46.10&lon=7.23`);
    expect(options.target).toBe(document.getElementById('scan-body'));
    expect(options.swap).toBe('innerHTML');
  });

  it('says location is off when refused', async () => {
    const geolocation = {
      getCurrentPosition: vi.fn((_ok, fail) => fail({ code: 1 })),
    };
    await load(geolocation);

    button().click();

    expect(button().textContent).toBe('Location is off');
    expect(button().disabled).toBe(true);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });

  it('says location is off with no geolocation API', async () => {
    await load(undefined);

    button().click();

    expect(button().textContent).toBe('Location is off');
    expect(button().disabled).toBe(true);
  });

  it('leaves the swapped body alone once the request lands', async () => {
    const geolocation = {
      getCurrentPosition: vi.fn((ok) => ok({ coords: { latitude: 46, longitude: 7 } })),
    };
    await load(geolocation);
    globalThis.htmx.ajax = vi.fn((_m, _u, { target }) => {
      target.innerHTML =
        '<button type="button" id="scan-locate" data-action="scan-locate">Show me local conditions</button>';
      return Promise.resolve();
    });

    button().click();
    await Promise.resolve();
    await Promise.resolve();

    expect(button().textContent).toBe('Show me local conditions');
    expect(button().disabled).toBe(false);
  });

  it('titles the tab after the swapped place', async () => {
    const geolocation = {
      getCurrentPosition: vi.fn((ok) => ok({ coords: { latitude: 46, longitude: 7 } })),
    };
    await load(geolocation);
    document.title = 'Verbier · Wed 30 Dec';
    globalThis.htmx.ajax = vi.fn((_m, _u, { target }) => {
      target.innerHTML = '<div data-scan-title="Zermatt · Wed 30 Dec"></div>';
      return Promise.resolve();
    });

    button().click();
    await Promise.resolve();
    await Promise.resolve();

    expect(document.title).toBe('Zermatt · Wed 30 Dec');
  });

  it('says location is off when the request fails', async () => {
    const geolocation = {
      getCurrentPosition: vi.fn((ok) => ok({ coords: { latitude: 46, longitude: 7 } })),
    };
    await load(geolocation);
    globalThis.htmx.ajax = vi.fn(() => Promise.reject(new Error('offline')));

    button().click();
    await Promise.resolve();
    await Promise.resolve();

    expect(button().textContent).toBe('Location is off');
    expect(button().disabled).toBe(true);
  });
});
