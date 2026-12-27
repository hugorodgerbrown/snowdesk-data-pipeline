/*
 * tests/js/test_map_place_sheet.js — the phone place sheet
 * (static/js/map_place_sheet.js, SNOW-1100).
 *
 * map.js calls `pwaPlaceSheet.open()` for a resort or a saved pin; on a
 * phone the sheet opens at peek and fetches the body. On a desktop it opens
 * for a resort (SNOW-1161, which retired the resort popup) and for a saved
 * pin (SNOW-1519, which retired the pin's popup), and declines a kind it
 * cannot load. A newer open drops an older answer, a
 * failed fetch falls back to what the map already holds, the date follows
 * the scrubber, and the saved pin's Share and Delete act from inside the
 * sheet. While the timeline plays (SNOW-1239) the sheet stays open under a
 * "Playback in progress" band, fetches nothing, and loads once on stop.
 * SNOW-1313: a pin's sheet asks with the map's day (the offline key), says
 * when that day is not downloaded, and its "Full forecast" link opens the
 * map's weather sheet for the map's day instead of navigating.
 * SNOW-1610: a listed place's Add opens its inline form, the form posts
 * with `HX-Request` and re-reads the sheet on success, a refusal toasts the
 * server's message, and a signed-out Add is bound as a sign-in link.
 *
 * The module wires itself at import, so the page is built and the modules
 * imported ONCE; each test starts from a closed sheet instead. jsdom's
 * `matchMedia` stub (tests/js/setup.js) answers `matches: false`, a phone.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const FAVOURITE_BODY = `
  <div data-testid="place-sheet-body" data-place-kind="favourite">
    <div data-sheet-peek id="place-sheet-row" data-row-renameable>
      <h2 data-row-label>Lac des Vaux</h2>
      <button type="button" data-row-rename data-favourite-rename="abc">Rename</button>
      <button type="button" data-favourite-share data-favourite-share-text="Lac des Vaux - https://w3w.co/a.b.c">Share</button>
      <a href="/weather/Ab3dE/?date=2026-10-30" data-testid="place-sheet-forecast-link" data-forecast-short-id="Ab3dE">Full forecast</a>
      <form data-row-remove hx-post="/favourites/abc/delete/" hx-confirm="Delete this pin?">
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
        <button type="submit">Delete</button>
      </form>
    </div>
  </div>
`;

const RESORT_BODY = `
  <div data-testid="place-sheet-body" data-place-kind="resort">
    <div data-sheet-peek>
      <h2>Verbier</h2>
      <button type="button" data-resort-star data-favourited="false" aria-pressed="false"><svg fill="none"></svg></button>
    </div>
  </div>
`;

// SNOW-1608: a listed place, with the star that saves it by its short id.
const PLACE_BODY = `
  <div data-testid="place-sheet-body" data-place-kind="place">
    <div data-sheet-peek>
      <h2>Bruson</h2>
      <button type="button" data-place-star data-short-id="Br5sN" data-place-name="Bruson"
              data-lat="46.060000" data-lon="7.220000"
              data-save-url="/favourites/partials/place/save/" data-delete-url=""
              data-favourited="false" aria-pressed="false"><svg fill="none"></svg></button>
    </div>
  </div>
`;

document.body.innerHTML = `
  <div id="map"
       data-place-sheet-url="/partials/place-sheet/place/__SHORTID__/"
       data-resort-sheet-url="/partials/place-sheet/resort/__SLUG__/"
       data-favourite-sheet-url="/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/"></div>
  <div id="place-sheet" data-overlay hidden tabindex="-1"
       data-detents="peek,half,full" data-detent-initial="half">
    <button type="button" data-sheet-handle aria-label="Resize panel"></button>
  </div>
  <template id="sheet-playback-band-template"><div role="status"><p>Playback in progress</p></div></template>
  <template id="place-sheet-strings-template">
    <span data-string="loading">Loading place details…</span>
    <span data-string="failed">Place details are unavailable offline.</span>
    <span data-string="notDownloaded">This day isn't downloaded for offline use.</span>
    <span data-string="unreachable">Couldn't load this.</span>
    <span data-string="retry">Try again</span>
  </template>
`;
await import('../../static/js/i18n_strings.js');
await import('../../static/js/sheet_detents_core.js');
await import('../../static/js/map_sheet.js');
await import('../../static/js/sheet_playback_core.js');
await import('../../static/js/map_place_sheet.js');

const sheet = /** @type {HTMLElement} */ (document.getElementById('place-sheet'));

/** Let the fetch chain settle. */
async function settle() {
  for (let i = 0; i < 6; i += 1) await Promise.resolve();
}

/** @param {string} html */
const answer = (html) => Promise.resolve({ ok: true, text: () => Promise.resolve(html) });

let fetchMock;

beforeEach(() => {
  window.snowdeskMapState = { isPlaying: false };
  window.pwaPlaceSheet.close();
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: null } }));
  fetchMock = vi.fn(() => answer(FAVOURITE_BODY));
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('opening', () => {
  it('opens a resort at half on a phone and fetches its body', async () => {
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
    expect(window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' })).toBe(true);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/');
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ 'HX-Request': 'true' });
    await settle();
    expect(sheet.textContent).toContain('Verbier');
  });

  it('fetches a saved pin by its uuid', () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' });
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/favourite/abc-123/');
  });

  // SNOW-1524: every object sheet opens at half — a saved pin opened at
  // peek until then. Your location's is test_map_place_sheet_location.js's.
  it.each([
    ['a resort', { kind: 'resort', id: 'verbier' }],
    ['a saved pin', { kind: 'favourite', id: 'abc-123' }],
  ])('opens %s at half on a phone', (_label, place) => {
    expect(window.pwaPlaceSheet.open(place)).toBe(true);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('opens a saved pin at half after a resort, with nothing left over', () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    window.pwaPlaceSheet.close();
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' });
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('opens a resort on a desktop too, as the inset panel (SNOW-1161)', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    expect(window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' })).toBe(true);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/');
  });

  it('opens a saved pin on a desktop too, as the inset panel (SNOW-1519)', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    expect(window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' })).toBe(true);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/favourite/abc-123/');
  });

  it("keeps a saved pin's sheet open when the window widens or narrows (SNOW-1519)", () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' });
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    window.dispatchEvent(new Event('resize'));
    expect(sheet.hasAttribute('hidden')).toBe(false);
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    window.dispatchEvent(new Event('resize'));
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('swaps a saved pin for a resort on a desktop without closing (SNOW-1519)', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    fetchMock
      .mockImplementationOnce(() => answer(FAVOURITE_BODY))
      .mockImplementationOnce(() => answer(RESORT_BODY));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123', name: 'Lac des Vaux' });
    await settle();
    expect(sheet.textContent).toContain('Lac des Vaux');
    expect(window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' })).toBe(true);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    await settle();
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(sheet.textContent).toContain('Verbier');
    expect(sheet.textContent).not.toContain('Lac des Vaux');
    expect(fetchMock.mock.calls[1][0]).toBe('/partials/place-sheet/resort/verbier/');
  });

  it('declines a kind it cannot load, on every width', () => {
    expect(window.pwaPlaceSheet.open({ kind: 'observation', id: 'x' })).toBe(false);
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    expect(window.pwaPlaceSheet.open({ kind: 'observation', id: 'x' })).toBe(false);
    expect(sheet.hasAttribute('hidden')).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('carries the scrubbed day', () => {
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-04-27' } }));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/?d=2026-04-27');
  });

  it('drops an older answer that lands after a newer tap', async () => {
    let releaseFirst;
    fetchMock
      .mockImplementationOnce(() => new Promise((resolve) => { releaseFirst = resolve; }))
      .mockImplementationOnce(() => answer(RESORT_BODY));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    releaseFirst({ ok: true, text: () => Promise.resolve(FAVOURITE_BODY) });
    await settle();
    expect(sheet.textContent).toContain('Verbier');
    expect(sheet.textContent).not.toContain('Lac des Vaux');
  });
});

describe('from one place to the next (Hugo, 27 Oct 2026)', () => {
  const ZERMATT = `
    <div data-testid="place-sheet-body" data-place-kind="resort">
      <div data-sheet-peek><h2 data-row-label>Zermatt</h2></div>
      <section data-testid="place-sheet-weather">Zermatt weather</section>
    </div>
  `;

  /** @param {Function} [hold] Receives the second answer's resolver. */
  async function openZermattThenTap(hold) {
    fetchMock
      .mockImplementationOnce(() => answer(ZERMATT))
      .mockImplementationOnce(() => new Promise((resolve) => { hold(resolve); }));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'zermatt', name: 'Zermatt' });
    await settle();
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'saas-fee', name: 'Saas-Fee' });
  }

  it('keeps the open body up, dimmed, under the new name until the answer lands', async () => {
    let release;
    await openZermattThenTap((r) => { release = r; });
    // Not emptied to a loading line: that is what made the sheet bob.
    expect(sheet.textContent).toContain('Zermatt weather');
    expect(sheet.textContent).not.toContain('Loading place details');
    expect(sheet.querySelector('h2[data-row-label]').textContent).toBe('Saas-Fee');
    expect(sheet.getAttribute('aria-busy')).toBe('true');
    expect(sheet.querySelector('[data-testid="place-sheet-weather"]').hasAttribute('data-sheet-stale')).toBe(true);
    expect(sheet.querySelector('h2[data-row-label]').hasAttribute('data-sheet-stale')).toBe(false);
    expect(sheet.querySelector('[data-sheet-handle]').hasAttribute('data-sheet-stale')).toBe(false);

    release({ ok: true, text: () => Promise.resolve(RESORT_BODY) });
    await settle();
    expect(sheet.textContent).toContain('Verbier');
    expect(sheet.hasAttribute('aria-busy')).toBe(false);
    expect(sheet.hasAttribute('data-sheet-pending')).toBe(false);
    expect(sheet.querySelector('[data-sheet-stale]')).toBeNull();
  });

  it("does not save the last resort from its star while the next one loads", async () => {
    const ZERMATT_STAR = `
      <div data-testid="place-sheet-body" data-place-kind="resort">
        <div data-sheet-peek><h2 data-row-label>Zermatt</h2>
          <button type="button" data-resort-star data-resort-slug="zermatt" data-favourited="false" aria-pressed="false"><svg fill="none"></svg></button>
        </div>
      </div>
    `;
    fetchMock
      .mockImplementationOnce(() => answer(ZERMATT_STAR))
      .mockImplementationOnce(() => new Promise(() => {}));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'zermatt', name: 'Zermatt' });
    await settle();
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'saas-fee', name: 'Saas-Fee' });
    const star = sheet.querySelector('[data-resort-star]');
    star.click();
    expect(star.getAttribute('aria-pressed')).toBe('false');
  });

  it('stays at the detent it rests at', async () => {
    await openZermattThenTap(() => {});
    expect(sheet.getAttribute('data-detent')).toBe('half');
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('takes the stale body down when the next place cannot be fetched', async () => {
    let release;
    await openZermattThenTap((r) => { release = r; });
    release({ ok: false });
    await settle();
    expect(sheet.textContent).not.toContain('Zermatt weather');
    expect(sheet.textContent).toContain("Couldn't load this.");
    expect(sheet.hasAttribute('data-sheet-pending')).toBe(false);
  });
});

describe('offline', () => {
  it('falls back to a saved pin\'s own name', async () => {
    fetchMock.mockImplementation(() => Promise.reject(new Error('offline')));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc', name: 'Lac des Vaux' });
    await settle();
    expect(sheet.textContent).toContain('Lac des Vaux');
  });

  it('asks for a saved pin on the map\'s current day, the key it was kept under (SNOW-1313)', () => {
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' });
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/favourite/abc-123/?d=2026-10-30');
  });

  it('says a day the device does not hold is not downloaded, under the pin\'s name (SNOW-1313)', async () => {
    fetchMock.mockImplementation(() => Promise.resolve({
      ok: false,
      status: 504,
      headers: new Headers({ 'X-SW-Offline-Miss': '1' }),
      text: () => Promise.resolve(''),
    }));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc', name: 'Lac des Vaux' });
    await settle();
    expect(sheet.textContent).toContain('Lac des Vaux');
    expect(sheet.querySelector('[data-testid="place-sheet-not-downloaded"]').textContent)
      .toBe("This day isn't downloaded for offline use.");
  });

  it('says a resort is unavailable', async () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    fetchMock.mockImplementation(() => Promise.reject(new Error('offline')));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    expect(sheet.textContent).toContain('Place details are unavailable offline.');
  });
});

describe('a slow server, online (21 Dec 2026)', () => {
  /** The worker's 504 after its budget ran out online: no offline-miss header. */
  const timedOut = () => Promise.resolve({
    ok: false,
    status: 504,
    headers: new Headers({ 'X-SW-Cache': 'miss' }),
    text: () => Promise.resolve(''),
  });

  it("says a resort couldn't load, under its name, never that the day isn't downloaded", async () => {
    fetchMock.mockImplementation(timedOut);
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'st-moritz', name: 'St. Moritz' });
    await settle();
    expect(sheet.textContent).toContain('St. Moritz');
    expect(sheet.querySelector('[data-testid="place-sheet-unreachable"]').textContent)
      .toBe("Couldn't load this.");
    expect(sheet.textContent).not.toContain("isn't downloaded");
    expect(sheet.textContent).not.toContain('offline');
  });

  it('reads the sheet again from Try again', async () => {
    fetchMock.mockImplementationOnce(timedOut);
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'st-moritz', name: 'St. Moritz' });
    await settle();
    fetchMock.mockImplementation(() => answer('<p>St. Moritz body</p>'));
    sheet.querySelector('[data-sheet-retry]').click();
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(sheet.textContent).toContain('St. Moritz body');
  });

  it("keeps a saved pin's name and saved time, and offers a retry", async () => {
    fetchMock.mockImplementation(timedOut);
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc', name: 'Lac des Vaux' });
    await settle();
    expect(sheet.textContent).toContain('Lac des Vaux');
    expect(sheet.querySelector('[data-sheet-retry]')).not.toBeNull();
    expect(sheet.textContent).not.toContain("isn't downloaded");
  });
});

describe('the forecast link (SNOW-1313)', () => {
  afterEach(() => {
    delete window.pwaWeatherDetail;
  });

  it('opens the weather sheet on the map\'s current day and does not navigate', async () => {
    const open = vi.fn(() => Promise.resolve(true));
    window.pwaWeatherDetail = { open };
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const link = /** @type {HTMLAnchorElement} */ (sheet.querySelector('[data-forecast-short-id]'));
    const click = new MouseEvent('click', { bubbles: true, cancelable: true });

    link.dispatchEvent(click);

    expect(click.defaultPrevented).toBe(true);
    expect(open).toHaveBeenCalledWith('Ab3dE', '2026-10-30');
  });

  it('leaves the link to navigate without the weather sheet, or on a modified click', async () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const link = /** @type {HTMLAnchorElement} */ (sheet.querySelector('[data-forecast-short-id]'));
    // Whether the sheet took the click, read once it has run; then the
    // navigation jsdom cannot make is stopped.
    const taken = [];
    const record = (ev) => {
      taken.push(ev.defaultPrevented);
      ev.preventDefault();
    };
    document.addEventListener('click', record);
    link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));

    const open = vi.fn();
    window.pwaWeatherDetail = { open };
    link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, metaKey: true }));
    document.removeEventListener('click', record);

    expect(taken).toEqual([false, false]);
    expect(open).not.toHaveBeenCalled();
  });
});

describe('while open', () => {
  it('re-reads the body when the favourites change', async () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('turns the resort star at once and holds it until the save lands', async () => {
    vi.useFakeTimers();
    const canQueue = vi.spyOn(window.MapSheet, 'canQueueMutations').mockReturnValue(true);
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    const star = /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-resort-star]'));
    star.click();
    expect(star.getAttribute('aria-pressed')).toBe('true');
    expect(star.querySelector('svg').getAttribute('fill')).toBe('currentColor');
    vi.runAllTimers();
    expect(star.disabled).toBe(true);
    canQueue.mockRestore();
    vi.useRealTimers();
  });

  it('leaves the star alone on a device that cannot queue the save', async () => {
    const canQueue = vi.spyOn(window.MapSheet, 'canQueueMutations').mockReturnValue(false);
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    const star = /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-resort-star]'));
    star.click();
    expect(star.getAttribute('aria-pressed')).toBe('false');
    expect(star.querySelector('svg').getAttribute('fill')).toBe('none');
    canQueue.mockRestore();
  });

  it('shares the pin\'s composed text', async () => {
    const shareOrCopy = vi.fn(() => Promise.resolve('shared'));
    window.pwaShare = { shareOrCopy };
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    /** @type {HTMLElement} */ (sheet.querySelector('[data-favourite-share]')).click();
    expect(shareOrCopy).toHaveBeenCalledWith('Lac des Vaux - https://w3w.co/a.b.c', undefined, 'text');
    delete window.pwaShare;
  });

  it('re-reads the body once after a rename', async () => {
    window.pwaRowRenameCommit = {
      handleClick: (_ev, opts) => opts.onCommitted(),
    };
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const calls = fetchMock.mock.calls.length;
    /** @type {HTMLElement} */ (sheet.querySelector('[data-row-rename]')).click();
    expect(fetchMock.mock.calls.length).toBe(calls + 1);
    delete window.pwaRowRenameCommit;
  });

  it('deletes after the confirm, then announces and closes', async () => {
    vi.stubGlobal('confirm', vi.fn(() => true));
    const changed = vi.fn();
    document.addEventListener('snowdesk:favourites-changed', changed, { once: true });
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const form = /** @type {HTMLFormElement} */ (sheet.querySelector('form[data-row-remove]'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchMock).toHaveBeenLastCalledWith('/favourites/abc/delete/', expect.objectContaining({
      method: 'POST',
      headers: { 'HX-Request': 'true', 'X-CSRFToken': 'tok' },
    }));
    await settle();
    expect(changed).toHaveBeenCalled();
    expect(window.pwaPlaceSheet.isOpen()).toBe(false);
  });

  it('posts with the session\'s cookie token over a kept body\'s stale one (SNOW-1313)', async () => {
    vi.stubGlobal('confirm', vi.fn(() => true));
    // SNOW-1541: the cookie the page names, not Django's old csrftoken.
    document.head.insertAdjacentHTML(
      'beforeend', '<meta name="csrf-cookie-name" content="snowdesk_csrftoken">',
    );
    document.cookie = 'csrftoken=stale';
    document.cookie = 'snowdesk_csrftoken=fresh';
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const form = /** @type {HTMLFormElement} */ (sheet.querySelector('form[data-row-remove]'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchMock).toHaveBeenLastCalledWith('/favourites/abc/delete/', expect.objectContaining({
      headers: { 'HX-Request': 'true', 'X-CSRFToken': 'fresh' },
    }));
    document.cookie = 'csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
    document.cookie = 'snowdesk_csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
    document.querySelector('meta[name="csrf-cookie-name"]').remove();
    await settle();
  });

  it('keeps the pin when the confirm is declined', async () => {
    vi.stubGlobal('confirm', vi.fn(() => false));
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    const calls = fetchMock.mock.calls.length;
    const form = /** @type {HTMLFormElement} */ (sheet.querySelector('form[data-row-remove]'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchMock.mock.calls.length).toBe(calls);
    expect(window.pwaPlaceSheet.isOpen()).toBe(true);
  });
});

// SNOW-1239: the timeline plays five frames a second; the sheet must not
// fetch for each.
describe('during playback', () => {
  /** @param {boolean} playing */
  const announceState = (playing) => {
    window.snowdeskMapState.isPlaying = playing;
    document.dispatchEvent(new CustomEvent('snowdesk:timelapse-state', { detail: { playing } }));
  };
  const frame = (date) =>
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date, source: 'timelapse' },
    }));
  const band = () => sheet.querySelector('[data-sheet-playback-band]');
  /** A fetch that never answers, and rejects as an abort when aborted. */
  const hang = () =>
    fetchMock.mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    }));

  it('holds a Try again pressed during playback until the stop (21 Dec 2026)', async () => {
    fetchMock.mockImplementation(() => Promise.resolve({
      ok: false, status: 504, headers: new Headers(), text: () => Promise.resolve(''),
    }));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' });
    await settle();
    const retry = sheet.querySelector('[data-sheet-retry]');
    fetchMock.mockClear();
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
    announceState(true);
    retry.click();
    await settle();
    expect(fetchMock).not.toHaveBeenCalled();
    announceState(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('fetches nothing for a hundred frames, then once for the last day', async () => {
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    fetchMock.mockClear();
    announceState(true);
    for (let i = 0; i < 100; i += 1) frame(`2026-02-${String((i % 28) + 1).padStart(2, '0')}`);
    frame('2026-03-15');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(band()?.textContent).toContain('Playback in progress');
    // The body's own peek row stays the peek.
    expect(band()?.hasAttribute('data-sheet-peek')).toBe(false);
    announceState(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/?d=2026-03-15');
    expect(band()).toBeNull();
  });

  it('reloads for a day picked by hand, and the stop that follows adds none', async () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    announceState(true);
    frame('2026-01-02');
    fetchMock.mockClear();
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: '2026-01-20', source: 'scrubber' },
    }));
    announceState(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/favourite/abc/?d=2026-01-20');
  });

  it('opens on the band alone during playback, and loads when it stops', async () => {
    announceState(true);
    expect(window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' })).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(band()?.hasAttribute('data-sheet-peek')).toBe(true);
    announceState(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await settle();
    expect(sheet.textContent).toContain('Lac des Vaux');
  });

  it('holds a favourites change until playback stops', async () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    announceState(true);
    fetchMock.mockClear();
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    expect(fetchMock).not.toHaveBeenCalled();
    announceState(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('aborts the request a newer open supersedes, and on close', () => {
    hang();
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    expect(fetchMock.mock.calls[0][1].signal.aborted).toBe(true);
    window.pwaPlaceSheet.close();
    expect(fetchMock.mock.calls[1][1].signal.aborted).toBe(true);
  });

  it('aborts on Escape, and a late answer does not paint', async () => {
    let resolveLate;
    fetchMock.mockImplementation(() => new Promise((resolve) => { resolveLate = resolve; }));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(fetchMock.mock.calls[0][1].signal.aborted).toBe(true);
    resolveLate({ ok: true, text: () => Promise.resolve(RESORT_BODY) });
    await settle();
    expect(sheet.textContent).not.toContain('Verbier');
  });

  it('shows no failure line for an aborted request', async () => {
    hang();
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    announceState(true);
    await settle();
    expect(sheet.textContent).not.toContain('unavailable offline');
    expect(band()).not.toBeNull();
  });
});

describe("the resort star, painted from the map's favourites (SNOW-1318)", () => {
  // The body as the server renders it for every reader: a disabled outline.
  const NEUTRAL_STAR_BODY = `
    <div data-testid="place-sheet-body" data-place-kind="resort">
      <div data-sheet-peek><h2 data-row-label>Verbier</h2>
        <button type="button" data-resort-star data-resort-slug="verbier"
                data-favourited="false" data-favourite-uuid=""
                data-label-save="Save resort" data-label-remove="Remove from saved places"
                aria-pressed="false" aria-label="Save resort" title="Save resort" disabled>
          <svg fill="none"></svg>
        </button>
      </div>
    </div>
  `;

  /** A stand-in for map.js's accessor. */
  const stubResorts = ({ state = null } = {}) => {
    const resorts = {
      stateFor: vi.fn(() => state),
      load: vi.fn(() => Promise.resolve()),
    };
    window.pwaFavouritedResorts = resorts;
    return resorts;
  };

  const openVerbier = async () => {
    fetchMock.mockImplementation(() => answer(NEUTRAL_STAR_BODY));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' });
    await settle();
  };

  const star = () => /** @type {?HTMLButtonElement} */ (sheet.querySelector('[data-resort-star]'));

  afterEach(() => {
    delete window.pwaFavouritedResorts;
  });

  it('leaves the disabled outline as rendered without the map', async () => {
    await openVerbier();
    expect(star().disabled).toBe(true);
  });

  it('keeps the outline disabled while the feed is unread, and asks for it', async () => {
    const resorts = stubResorts({ state: null });
    // The feed is still in flight.
    resorts.load.mockImplementation(() => new Promise(() => {}));
    await openVerbier();
    expect(star().disabled).toBe(true);
    expect(resorts.stateFor).toHaveBeenCalledWith('verbier');
    expect(resorts.load).toHaveBeenCalled();
  });

  it('enables the outline once the feed cannot be read at all', async () => {
    const resorts = stubResorts({ state: null });
    let settleLoad;
    resorts.load.mockImplementation(() => new Promise((resolve) => { settleLoad = resolve; }));
    await openVerbier();
    expect(star().disabled).toBe(true);
    // Network and overlay cache both failed: load settles, still no state.
    settleLoad();
    await settle();
    expect(star().disabled).toBe(false);
    expect(star().getAttribute('data-favourited')).toBe('false');
    expect(star().querySelector('svg').getAttribute('fill')).toBe('none');
  });

  it('paints an unsaved resort as an enabled outline', async () => {
    stubResorts({ state: { favourited: false, uuid: '' } });
    await openVerbier();
    expect(star().disabled).toBe(false);
    expect(star().getAttribute('aria-pressed')).toBe('false');
    expect(star().getAttribute('aria-label')).toBe('Save resort');
    expect(star().querySelector('svg').getAttribute('fill')).toBe('none');
  });

  it('paints a saved resort filled, with its uuid for the removal', async () => {
    stubResorts({ state: { favourited: true, uuid: 'fav-1' } });
    await openVerbier();
    expect(star().disabled).toBe(false);
    expect(star().getAttribute('data-favourited')).toBe('true');
    expect(star().getAttribute('data-favourite-uuid')).toBe('fav-1');
    expect(star().getAttribute('aria-pressed')).toBe('true');
    expect(star().getAttribute('aria-label')).toBe('Remove from saved places');
    expect(star().getAttribute('title')).toBe('Remove from saved places');
    expect(star().querySelector('svg').getAttribute('fill')).toBe('currentColor');
  });

  it('holds a queued save filled and disabled', async () => {
    stubResorts({ state: { favourited: true, uuid: '' } });
    await openVerbier();
    expect(star().disabled).toBe(true);
    expect(star().getAttribute('aria-busy')).toBe('true');
    expect(star().querySelector('svg').getAttribute('fill')).toBe('currentColor');
  });

  it('repaints when the map has read the favourites', async () => {
    const resorts = stubResorts({ state: null });
    await openVerbier();
    resorts.stateFor.mockReturnValue({ favourited: true, uuid: 'fav-1' });
    document.dispatchEvent(new CustomEvent('snowdesk:favourited-resorts-changed'));
    expect(star().disabled).toBe(false);
    expect(star().getAttribute('data-favourite-uuid')).toBe('fav-1');
    expect(star().hasAttribute('aria-busy')).toBe(false);
  });

  it('repaints, and does not re-read a resort body, when the favourites change', async () => {
    const resorts = stubResorts({ state: { favourited: false, uuid: '' } });
    await openVerbier();
    fetchMock.mockClear();
    resorts.stateFor.mockReturnValue({ favourited: true, uuid: 'fav-2' });
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(star().getAttribute('data-favourite-uuid')).toBe('fav-2');
  });

  it("says a resort's day the device does not hold is not downloaded", async () => {
    stubResorts({ state: null });
    fetchMock.mockImplementation(() => Promise.resolve({
      ok: false,
      status: 504,
      headers: new Headers({ 'X-SW-Offline-Miss': '1' }),
    }));
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' });
    await settle();
    expect(sheet.textContent).toContain('Verbier');
    expect(sheet.querySelector('[data-testid="place-sheet-not-downloaded"]').textContent)
      .toBe("This day isn't downloaded for offline use.");
  });
});

// The Conditions switch is the map, not the data (Hugo, 30 Nov 2026): the
// sheet reads the map's day in either mode, and a mode change asks it for
// nothing. SNOW-1422 read today in Terrain; that is gone.
describe('with Conditions off', () => {
  const TODAY = '2026-02-12';
  let terrain;
  let scrubber;

  /** Announce a mode change, as map_mode.js does. */
  const enterMode = (mode) => {
    terrain = mode === 'terrain';
    document.dispatchEvent(new CustomEvent('snowdesk:map-mode-changed', { detail: { mode } }));
  };

  beforeEach(() => {
    terrain = true;
    scrubber = document.createElement('div');
    scrubber.id = 'season-scrubber';
    scrubber.dataset.today = TODAY;
    document.body.appendChild(scrubber);
    window.pwaMapMode = { isTerrain: () => terrain, toConditionsToday: vi.fn() };
    // The map shows another day than today.
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-02-10' } }));
    fetchMock.mockImplementation(() => answer(RESORT_BODY));
  });

  afterEach(() => {
    scrubber.remove();
    delete window.pwaMapMode;
  });

  it("asks for the map's day, not today", () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/?d=2026-02-10');
  });

  it('asks nothing when Conditions is switched with the sheet open', async () => {
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc' });
    await settle();
    fetchMock.mockClear();

    enterMode('dated');
    await settle();
    enterMode('terrain');
    await settle();

    expect(window.pwaPlaceSheet.isOpen()).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(window.pwaMapMode.toConditionsToday).not.toHaveBeenCalled();
  });

  it("follows the map's day, as with Conditions on", async () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    await settle();
    fetchMock.mockClear();

    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-02-11' } }));
    await settle();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/resort/verbier/?d=2026-02-11');
  });
});

// SNOW-1504: map.js draws the one resort the reader asked for while its
// sheet is the one open, so the sheet says whenever it moves.
describe('snowdesk:place-sheet-changed', () => {
  /** @type {Array<?{kind: string, id: string}>} */
  let seen;
  const record = (/** @type {Event} */ ev) => seen.push(/** @type {CustomEvent} */ (ev).detail);

  beforeEach(() => {
    seen = [];
    document.addEventListener('snowdesk:place-sheet-changed', record);
  });

  afterEach(() => {
    document.removeEventListener('snowdesk:place-sheet-changed', record);
  });

  it('names each place it opens, and the next one it switches to', () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier', name: 'Verbier' });
    window.pwaPlaceSheet.open({ kind: 'favourite', id: 'abc-123' });
    expect(seen).toEqual([
      { kind: 'resort', id: 'verbier' },
      { kind: 'favourite', id: 'abc-123' },
    ]);
  });

  it('says null when it closes', () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    seen = [];
    window.pwaPlaceSheet.close();
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every((detail) => detail === null)).toBe(true);
  });

  it('says null when it closes by another route than close()', () => {
    window.pwaPlaceSheet.open({ kind: 'resort', id: 'verbier' });
    seen = [];
    // The route overlays.js takes for Escape, an outside tap or another
    // overlay opening: the element is hidden, then the sheet is told.
    sheet.setAttribute('hidden', '');
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: sheet } }));
    expect(seen).toEqual([null]);
  });

  it('says nothing for a place it declines', () => {
    window.pwaPlaceSheet.open({ kind: 'observation', id: 'abc-123' });
    expect(seen).toEqual([]);
  });
});

describe('a listed place (SNOW-1608)', () => {
  it('fetches the place by its short id', () => {
    expect(window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN', name: 'Bruson' })).toBe(true);
    expect(fetchMock.mock.calls[0][0]).toBe('/partials/place-sheet/place/Br5sN/');
  });

  it('keeps the place\'s name offline', async () => {
    fetchMock.mockImplementation(() => Promise.reject(new Error('offline')));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN', name: 'Bruson' });
    await settle();
    expect(sheet.textContent).toContain('Bruson');
  });

  it('queues the save with the short id and turns the star', async () => {
    const canQueue = vi.spyOn(window.MapSheet, 'canQueueMutations').mockReturnValue(true);
    const enqueue = vi.fn(() => Promise.resolve());
    window.pwaMutationQueue = { enqueue };
    const pending = vi.fn();
    document.addEventListener('snowdesk:favourite-pending', pending);
    fetchMock.mockImplementation(() => answer(PLACE_BODY));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN' });
    await settle();
    const star = /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-place-star]'));
    star.click();
    expect(enqueue).toHaveBeenCalledTimes(1);
    const [request] = enqueue.mock.calls[0];
    expect(request.url).toBe('/favourites/partials/place/save/');
    expect(request.headers['HX-Request']).toBe('true');
    expect(new URLSearchParams(request.body).get('short_id')).toBe('Br5sN');
    expect(pending.mock.calls[0][0].detail).toEqual({ lat: 46.06, lon: 7.22, name: 'Bruson' });
    expect(star.getAttribute('aria-pressed')).toBe('true');
    expect(star.disabled).toBe(true);
    document.removeEventListener('snowdesk:favourite-pending', pending);
    delete window.pwaMutationQueue;
    canQueue.mockRestore();
  });

  it('gives the star back when the server refuses the save for good', async () => {
    const changed = vi.fn();
    document.addEventListener('snowdesk:favourites-changed', changed);
    document.dispatchEvent(new CustomEvent('pwa:mutation-failed-permanent', {
      detail: { url: '/favourites/partials/place/save/', status: 409 },
    }));
    expect(changed).toHaveBeenCalledTimes(1);
    document.dispatchEvent(new CustomEvent('pwa:mutation-failed-permanent', {
      detail: { url: '/favourites/partials/location/save/' },
    }));
    expect(changed).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:favourites-changed', changed);
  });

  it('saves nothing on a device that cannot queue it', async () => {
    const canQueue = vi.spyOn(window.MapSheet, 'canQueueMutations').mockReturnValue(false);
    const enqueue = vi.fn(() => Promise.resolve());
    window.pwaMutationQueue = { enqueue };
    fetchMock.mockImplementation(() => answer(PLACE_BODY));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN' });
    await settle();
    const star = /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-place-star]'));
    star.click();
    expect(enqueue).not.toHaveBeenCalled();
    expect(star.getAttribute('aria-pressed')).toBe('false');
    delete window.pwaMutationQueue;
    canQueue.mockRestore();
  });

  it('unsaves through the favourite\'s delete, then announces', async () => {
    const saved = PLACE_BODY
      .replace('data-delete-url=""', 'data-delete-url="/favourites/partials/abc/delete/"')
      .replace('data-favourited="false"', 'data-favourited="true"');
    fetchMock.mockImplementation(() => answer(saved));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN' });
    await settle();
    const changed = vi.fn();
    document.addEventListener('snowdesk:favourites-changed', changed);
    fetchMock.mockImplementation(() => Promise.resolve({ ok: true, text: () => Promise.resolve('') }));
    /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-place-star]')).click();
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/favourites/partials/abc/delete/', expect.objectContaining({ method: 'POST' }),
    );
    await settle();
    expect(changed).toHaveBeenCalled();
    document.removeEventListener('snowdesk:favourites-changed', changed);
  });
});


// SNOW-1610: a listed place's facts, with an Add and its inline form, and a
// signed-out reader's Add as the sign-in link.
const SUGGEST_BODY = `
  <div data-testid="place-sheet-body" data-place-kind="place">
    <div data-sheet-peek><h2>Bruson</h2></div>
    <dl>
      <div data-testid="resort-facts-lifts"><dt>Lifts</dt><dd>Not known yet
        <button type="button" data-suggest-toggle aria-controls="place-suggest-lifts"
                aria-expanded="false">Add</button>
        <form id="place-suggest-lifts" action="/partials/place-sheet/place/Br5sN/suggest/"
              method="post" hidden data-place-suggest-form>
          <input type="hidden" name="field" value="LIFTS">
          <input name="value" type="number">
          <input name="source" type="text">
          <button type="submit">Send</button>
        </form>
      </dd></div>
    </dl>
  </div>
`;

const SIGNED_OUT_BODY = `
  <div data-testid="place-sheet-body" data-place-kind="place">
    <div data-sheet-peek><h2>Bruson</h2></div>
    <a href="/accounts/sign-in/" data-signin-url="/accounts/sign-in/" data-suggest-signin>Add</a>
  </div>
`;

describe('suggestions for a place (SNOW-1610)', () => {
  /** @type {HTMLElement} */
  let toastEl;

  beforeEach(() => {
    toastEl = document.createElement('div');
    toastEl.id = 'map-sheet-toast';
    toastEl.className = 'hidden';
    toastEl.innerHTML = '<span data-toast-body></span>';
    document.body.appendChild(toastEl);
  });

  afterEach(() => {
    toastEl.remove();
  });

  /** Open the place and return its form once the body has painted. */
  const openForm = async () => {
    fetchMock.mockImplementation(() => answer(SUGGEST_BODY));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN', name: 'Bruson' });
    await settle();
    return /** @type {HTMLFormElement} */ (sheet.querySelector('[data-place-suggest-form]'));
  };

  it('opens and closes the form with Add', async () => {
    const form = await openForm();
    const toggle = /** @type {HTMLButtonElement} */ (sheet.querySelector('[data-suggest-toggle]'));
    expect(form.hidden).toBe(true);
    toggle.click();
    expect(form.hidden).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(form.querySelector('input[name="value"]'));
    toggle.click();
    expect(form.hidden).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('posts the form with HX-Request and re-reads the sheet on success', async () => {
    const form = await openForm();
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="value"]')).value = '12';
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="source"]')).value = 'Lift map';
    fetchMock.mockClear();
    fetchMock
      .mockImplementationOnce(() => Promise.resolve({ ok: true, status: 201, json: () => Promise.resolve({ ok: true }) }))
      .mockImplementationOnce(() => answer(SUGGEST_BODY.replace('Not known yet', '12 You · unchecked')));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();
    await settle();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/partials/place-sheet/place/Br5sN/suggest/');
    expect(init.method).toBe('POST');
    expect(init.headers['HX-Request']).toBe('true');
    const body = new URLSearchParams(init.body);
    expect([body.get('field'), body.get('value'), body.get('source')]).toEqual(['LIFTS', '12', 'Lift map']);
    expect(fetchMock.mock.calls[1][0]).toBe('/partials/place-sheet/place/Br5sN/');
    expect(sheet.textContent).toContain('You · unchecked');
  });

  it("toasts the server's message on a refusal and re-reads nothing", async () => {
    const form = await openForm();
    fetchMock.mockClear();
    fetchMock.mockImplementationOnce(() => Promise.resolve({
      ok: false,
      status: 429,
      json: () => Promise.resolve({ error: 'limit', message: 'Try again tomorrow.' }),
    }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(toastEl.textContent).toContain('Try again tomorrow.');
    expect(/** @type {HTMLButtonElement} */ (form.querySelector('button[type="submit"]')).disabled).toBe(false);
  });

  it('toasts its own line when the network fails', async () => {
    const form = await openForm();
    fetchMock.mockImplementationOnce(() => Promise.reject(new Error('offline')));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();
    expect(toastEl.textContent).toContain('Could not send this');
  });

  it("binds a signed-out reader's Add to the live map url", async () => {
    const bindNext = vi.fn();
    window.snowdeskSigninCta = { bindNext };
    fetchMock.mockImplementation(() => answer(SIGNED_OUT_BODY));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'Br5sN', name: 'Bruson' });
    await settle();
    const link = sheet.querySelector('[data-suggest-signin]');
    expect(bindNext).toHaveBeenCalledWith(link, '/accounts/sign-in/');
    delete window.snowdeskSigninCta;
  });
});

describe('what the open sheet was opened with (SNOW-1759)', () => {
  it('is a copy while the sheet is open, and nothing once it is not', () => {
    const place = { kind: 'resort', id: 'verbier', name: 'Verbier', lngLat: [7.2, 46.1] };
    window.pwaPlaceSheet.open(place);
    expect(window.pwaPlaceSheet.current()).toEqual(place);
    expect(window.pwaPlaceSheet.current()).not.toBe(place);
    window.pwaPlaceSheet.close();
    expect(window.pwaPlaceSheet.current()).toBeNull();
  });
});

describe("a listed place's star, filled from a guest's device (SNOW-1760)", () => {
  const PLACE_BODY = `
    <div data-testid="place-sheet-body" data-place-kind="place">
      <div data-sheet-peek><h2 data-row-label>Trient</h2>
        <button type="button" data-place-star data-short-id="abc" data-favourited="false"
                data-label-remove="Remove from saved places" aria-pressed="false"><svg fill="none"></svg></button>
      </div>
    </div>`;

  /** Open Trient with these rows on the device. */
  const openTrient = async (rows, onDevice = true) => {
    window.pwaSavedPlaces = {
      onDevice: () => onDevice,
      list: async () => rows,
      removeUrl: (id) => `/f/${id}/delete/`,
      request: (...args) => fetchMock(...args),
    };
    fetchMock.mockImplementation(() => answer(PLACE_BODY));
    window.pwaPlaceSheet.open({ kind: 'place', id: 'abc', name: 'Trient' });
    await settle();
    await settle();
    return sheet.querySelector('[data-place-star]');
  };

  afterEach(() => {
    delete window.pwaSavedPlaces;
  });

  it('shows a place the guest has saved, ready to remove', async () => {
    const star = await openTrient([{ id: 'save-1', kind: 'place', ref: 'abc' }]);
    expect(star.getAttribute('aria-pressed')).toBe('true');
    expect(star.getAttribute('data-delete-url')).toBe('/f/save-1/delete/');
    expect(star.getAttribute('aria-label')).toBe('Remove from saved places');
    expect(star.querySelector('svg').getAttribute('fill')).toBe('currentColor');
  });

  it('leaves one they have not saved, and an account\'s, as the server drew it', async () => {
    const other = await openTrient([{ id: 'save-2', kind: 'place', ref: 'xyz' }]);
    expect(other.getAttribute('aria-pressed')).toBe('false');
    window.pwaPlaceSheet.close?.();
    const accounts = await openTrient([{ id: 'save-1', kind: 'place', ref: 'abc' }], false);
    expect(accounts.getAttribute('aria-pressed')).toBe('false');
  });
});
