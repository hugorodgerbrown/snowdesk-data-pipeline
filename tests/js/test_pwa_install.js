/*
 * tests/js/test_pwa_install.js — Vitest tests for the install card's DOM
 * layer, static/js/pwa_install.js (SNOW-649; install moments since
 * SNOW-1513; one card since SNOW-1589).
 *
 * The decision itself is pwa_install_core.js's and has its own tests
 * (test_pwa_install_core.js). These drive the module through the page:
 * the environment it reads (sign-in meta, the phone breakpoint, standalone
 * mode, the network indicator, the mid-task markers), its
 * window.pwaInstall entry points, the buttons it delegates, the alerts
 * switch's htmx swap and the installed app's first-launch card.
 *
 * The module binds document and window listeners at load, and boot work
 * (counting the visit, the visit moment, a new trip's moment, the first-
 * launch card) runs then too, so each test builds its page and imports a
 * fresh copy; the listeners each copy added are removed afterwards.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/pwa_install_core.js';

const DAY_MS = 24 * 60 * 60 * 1000;
const PHONE_QUERY = '(max-width: 639.98px)';
const IPHONE_UA =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1';
const ANDROID_UA =
  'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36';

const PAGE = `
  <div data-network-indicator data-network-state="online"></div>
  <div id="pwa-install-card" class="hidden" data-overlay data-overlay-hide="class">
    <p data-pwa-install-why="download" hidden>Downloads need the installed app.</p>
    <p data-pwa-install-why="download-guest" hidden>Downloads need the installed app and a free account.</p>
    <div data-pwa-install-why="saves" data-signin-url="/account/sign-in/" hidden><a id="pwa-install-signin" href="/account/sign-in/">Sign in</a></div>
    <p data-pwa-install-foot="ios" hidden>Tap Share then Add to Home Screen</p>
    <div data-pwa-install-foot="prompt" hidden><button id="pwa-install-accept">Install</button></div>
    <p data-pwa-install-foot="generic" hidden>Open your browser's menu</p>
  </div>
`;

/** @type {Array<[EventTarget, string, EventListener, any]>} */
let listeners = [];
let env;

/** Record every listener the module adds, so afterEach can remove it. */
function trackListeners() {
  for (const target of [document, window]) {
    const original = target.addEventListener.bind(target);
    vi.spyOn(target, 'addEventListener').mockImplementation((type, fn, opts) => {
      listeners.push([target, type, fn, opts]);
      original(type, fn, opts);
    });
  }
}

/**
 * Build the page and the environment, then load a fresh module.
 * @param {object} [overrides]
 */
async function boot(overrides = {}) {
  env = {
    signedIn: true,
    phone: true,
    standalone: false,
    ua: IPHONE_UA,
    visits: [Date.now() - DAY_MS],
    extraHtml: '',
    ...overrides,
  };
  document.head.innerHTML = `<meta name="pwa-user-id" content="${env.signedIn ? 'u-1' : ''}">`;
  document.body.innerHTML = PAGE + env.extraHtml;
  localStorage.setItem('pwa.install.visits', JSON.stringify(env.visits));
  window.matchMedia = (query) => ({
    matches:
      query === PHONE_QUERY ? env.phone : query.includes('standalone') ? env.standalone : false,
  });
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(env.ua);
  if (env.ua === IPHONE_UA) {
    Object.defineProperty(navigator, 'standalone', { configurable: true, value: env.standalone });
  }
  trackListeners();
  vi.resetModules();
  await import('../../static/js/pwa_install.js');
}

/** @returns {Event} a beforeinstallprompt with a controllable choice. */
function installPromptEvent(outcome = 'accepted') {
  const evt = new Event('beforeinstallprompt', { cancelable: true });
  evt.prompt = vi.fn();
  evt.userChoice = Promise.resolve({ outcome });
  return evt;
}

/** @returns {Array<[string, object]>} the pwa.install.prompted calls. */
function prompted() {
  return window.pwaTelemetry.emit.mock.calls.filter((c) => c[0] === 'pwa.install.prompted');
}

const cardShown = () => !document.getElementById('pwa-install-card').classList.contains('hidden');
/** @returns {string} the one foot showing. */
const foot = () =>
  [...document.querySelectorAll('[data-pwa-install-foot]')]
    .filter((el) => !el.hidden)
    .map((el) => el.getAttribute('data-pwa-install-foot'))
    .join(',');
const THIRD_VISIT = () => [2, 1].map((n) => Date.now() - n * DAY_MS);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.pwaTelemetry = { emit: vi.fn() };
});

/** Remove the loaded copy's listeners and the spies boot() set. */
function unload() {
  for (const [target, type, fn, opts] of listeners) target.removeEventListener(type, fn, opts);
  listeners = [];
  vi.restoreAllMocks();
}

afterEach(() => {
  unload();
  delete navigator.standalone;
  delete window.pwaTelemetry;
  delete window.PlacePicker;
  delete window.pwaDb;
  delete window.pwaAlertsOptin;
  document.documentElement.removeAttribute('data-route-drawing');
  document.documentElement.removeAttribute('data-map-tour-pending');
  window.matchMedia = () => ({ matches: false });
});

describe('offer()', () => {
  it('opens the card and emits prompted with the moment', async () => {
    await boot();
    expect(window.pwaInstall.offer('saved')).toBe(true);
    expect(cardShown()).toBe(true);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'pwa.install.prompted',
      expect.objectContaining({ moment: 'saved', platform: 'ios' }),
    );
  });

  it('refuses a second moment in the same visit', async () => {
    await boot();
    expect(window.pwaInstall.offer('saved')).toBe(true);
    expect(window.pwaInstall.offer('alerts')).toBe(false);
    expect(prompted()).toHaveLength(1);
  });

  it('refuses every reader-unasked moment on a first visit', async () => {
    await boot({ visits: [] });
    expect(window.pwaInstall.offer('saved')).toBe(false);
    expect(cardShown()).toBe(false);
  });

  it('shows nothing unasked to a signed-out reader', async () => {
    await boot({ signedIn: false });
    expect(window.pwaInstall.offer('saved')).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(false);
  });

  it('reveals nothing at desktop width', async () => {
    await boot({ phone: false, ua: ANDROID_UA, visits: THIRD_VISIT() });
    const evt = installPromptEvent();
    window.dispatchEvent(evt);
    expect(evt.defaultPrevented).toBe(true);
    expect(cardShown()).toBe(false);
    expect(window.pwaInstall.offer('download')).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(false);
    expect(prompted()).toHaveLength(0);
  });
});

describe('why the card is here (SNOW-1767)', () => {
  const why = () =>
    [...document.querySelectorAll('[data-pwa-install-why]')]
      .filter((el) => !el.hidden)
      .map((el) => el.getAttribute('data-pwa-install-why'));
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  const store = (...rows) => ({ list: () => Promise.resolve(rows) });

  afterEach(() => {
    delete window.pwaSavedPlaces;
    delete window.pwaSavedRoutes;
    delete window.snowdeskSigninCta;
  });

  it('tells an account that a download needs the app', async () => {
    await boot();
    window.pwaSavedPlaces = store({ id: 'p' });
    window.pwaInstall.offer('download');
    await settle();
    expect(why()).toEqual(['download']);
  });

  it('tells a guest it needs an account too', async () => {
    await boot({ signedIn: false });
    window.pwaSavedPlaces = store();
    window.pwaInstall.offer('download');
    await settle();
    expect(why()).toEqual(['download-guest']);
  });

  it.each(['pwaSavedPlaces', 'pwaSavedRoutes'])(
    'tells an iPhone guest whose saves are in %s to sign in first',
    async (name) => {
      await boot({ signedIn: false });
      window[name] = store({ id: 'x' });
      window.snowdeskSigninCta = { bindNext: vi.fn() };
      window.pwaInstall.offer('download');
      await vi.waitFor(() => expect(why()).toEqual(['download-guest', 'saves']));
      expect(window.snowdeskSigninCta.bindNext).toHaveBeenCalledWith(
        document.getElementById('pwa-install-signin'), '/account/sign-in/',
      );
    },
  );

  it('says nothing of saves on Android, whose app has them', async () => {
    await boot({ signedIn: false, ua: ANDROID_UA });
    window.pwaSavedPlaces = store({ id: 'p' });
    window.pwaInstall.offer('download');
    await settle();
    expect(why()).toEqual(['download-guest']);
  });

  it('gives no reason for the menu, and clears the last one', async () => {
    await boot();
    window.pwaInstall.offer('download');
    window.pwaInstall.offer('menu');
    expect(why()).toEqual([]);
  });
});

describe('the download moment', () => {
  it('opens the card on every tap, signed out, on a first visit and after a prompt', async () => {
    sessionStorage.setItem('pwa.install.prompted_this_visit', '1');
    localStorage.setItem('pwa.install.dismissed_at', String(Date.now()));
    await boot({ signedIn: false, visits: [] });
    expect(window.pwaInstall.downloadsNeedApp()).toBe(true);
    expect(window.pwaInstall.offer('download')).toBe(true);
    expect(window.pwaInstall.offer('download')).toBe(true);
    expect(cardShown()).toBe(true);
    expect(prompted()).toHaveLength(2);
  });

  it('never stamps the once-per-visit key', async () => {
    await boot();
    window.pwaInstall.offer('download');
    expect(sessionStorage.getItem('pwa.install.prompted_this_visit')).toBeNull();
  });

  it('is not needed on desktop or in the installed app', async () => {
    await boot({ phone: false });
    expect(window.pwaInstall.downloadsNeedApp()).toBe(false);
    unload();
    await boot({ standalone: true });
    expect(window.pwaInstall.downloadsNeedApp()).toBe(false);
    expect(window.pwaInstall.offer('download')).toBe(false);
  });
});

describe('mid-task and offline', () => {
  const MID_TASK = {
    'route drawing': () => document.documentElement.setAttribute('data-route-drawing', ''),
    'placing a pin': () => {
      window.PlacePicker = { isActive: () => true };
    },
    'an open form panel': () => {
      const sheet = document.createElement('div');
      sheet.setAttribute('data-overlay', '');
      document.body.appendChild(sheet);
    },
    'a form in an open card sheet': () => {
      const sheet = document.createElement('div');
      sheet.setAttribute('data-overlay', '');
      sheet.setAttribute('data-detents', 'peek,half,full');
      sheet.innerHTML = '<form data-sheet-fit></form>';
      document.body.appendChild(sheet);
    },
    'the first-launch intro': () => {
      const card = document.createElement('div');
      card.id = 'map-intro';
      document.body.appendChild(card);
    },
    'a card about the phone\'s bar': () => {
      const card = document.createElement('div');
      card.id = 'phone-guide-sheet';
      card.setAttribute('data-detents', 'full');
      document.body.appendChild(card);
    },
    'the phone\'s walkthrough of the menus (SNOW-1771)': () => {
      const tour = document.createElement('div');
      tour.id = 'map-help-overlay';
      document.body.appendChild(tour);
    },
    'a walkthrough owed but not yet open (SNOW-1771)': () => {
      document.documentElement.setAttribute('data-map-tour-pending', '');
    },
  };

  it.each(Object.keys(MID_TASK))('%s blocks every moment but menu and download', async (label) => {
    await boot();
    MID_TASK[label]();
    expect(window.pwaInstall.offer('saved')).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(true);
    expect(window.pwaInstall.offer('download')).toBe(true);
  });

  it('a hidden sheet, an object sheet or a finished download framing does not', async () => {
    await boot();
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div data-overlay hidden></div>' +
        '<div data-overlay data-detents="peek,half,full"></div>' +
        '<div data-overlay data-run-state="done"></div>',
    );
    expect(window.pwaInstall.offer('saved')).toBe(true);
  });

  it('offline blocks the moments that are not asked for', async () => {
    await boot();
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    expect(window.pwaInstall.offer('saved')).toBe(false);
  });

  it('forced offline mode blocks them too', async () => {
    await boot();
    document.querySelector('[data-network-indicator]').setAttribute('data-network-state', 'offline');
    expect(window.pwaInstall.offer('saved')).toBe(false);
  });
});

describe('the visit moment', () => {
  it('opens the card on the third visit, with the iPhone steps', async () => {
    await boot({ visits: THIRD_VISIT() });
    expect(cardShown()).toBe(true);
    expect(foot()).toBe('ios');
    expect(prompted()[0][1]).toMatchObject({ moment: 'visit' });
  });

  it('stays shut on the second visit', async () => {
    await boot({ visits: [Date.now() - DAY_MS] });
    expect(cardShown()).toBe(false);
  });

  it('counts a session once, however many pages it loads', async () => {
    await boot({ visits: [] });
    expect(JSON.parse(localStorage.getItem('pwa.install.visits'))).toHaveLength(1);
    for (const [target, type, fn, opts] of listeners) target.removeEventListener(type, fn, opts);
    listeners = [];
    vi.resetModules();
    await import('../../static/js/pwa_install.js');
    expect(JSON.parse(localStorage.getItem('pwa.install.visits'))).toHaveLength(1);
  });

  it('on Android, waits for the browser prompt and then shows Install', async () => {
    await boot({ ua: ANDROID_UA, visits: THIRD_VISIT() });
    expect(cardShown()).toBe(false);
    window.dispatchEvent(installPromptEvent());
    expect(cardShown()).toBe(true);
    expect(foot()).toBe('prompt');
  });

  it('a dismissed visit card starts the 30-day cool-off', async () => {
    await boot({ visits: THIRD_VISIT() });
    const card = document.getElementById('pwa-install-card');
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: card } }));
    expect(Number(localStorage.getItem('pwa.install.dismissed_at'))).toBeGreaterThan(0);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'pwa.install.dismissed',
      expect.objectContaining({ moment: 'visit' }),
    );
  });

  it('any other dismissal starts no cool-off', async () => {
    await boot();
    window.pwaInstall.offer('download');
    const card = document.getElementById('pwa-install-card');
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: card } }));
    expect(localStorage.getItem('pwa.install.dismissed_at')).toBeNull();
  });

  it('holds back within the cool-off', async () => {
    localStorage.setItem('pwa.install.dismissed_at', String(Date.now() - 29 * DAY_MS));
    await boot({ visits: THIRD_VISIT() });
    expect(cardShown()).toBe(false);
  });

  it('never asks inside the installed app', async () => {
    await boot({ standalone: true, visits: THIRD_VISIT() });
    expect(cardShown()).toBe(false);
  });
});

describe('the feet and buttons', () => {
  it('a [data-pwa-install] click opens the card', async () => {
    await boot({ extraHtml: '<button id="how" data-pwa-install="alerts">Show me how</button>' });
    document.getElementById('how').click();
    expect(cardShown()).toBe(true);
    expect(foot()).toBe('ios');
  });

  it('on Android, Install runs the browser prompt', async () => {
    await boot({ ua: ANDROID_UA });
    const evt = installPromptEvent();
    window.dispatchEvent(evt);
    window.pwaInstall.offer('download');
    expect(foot()).toBe('prompt');
    document.getElementById('pwa-install-accept').click();
    expect(evt.prompt).toHaveBeenCalled();
    expect(cardShown()).toBe(false);
  });

  it('with no prompt to defer, shows the browser-menu line', async () => {
    await boot({ ua: ANDROID_UA });
    window.pwaInstall.offer('download');
    expect(foot()).toBe('generic');
  });

  it('the menu item still works after a dismissal and a prompt this visit', async () => {
    localStorage.setItem('pwa.install.dismissed_at', String(Date.now()));
    sessionStorage.setItem('pwa.install.prompted_this_visit', '1');
    await boot({ extraHtml: '<button id="menu" data-pwa-install="menu">Install the app</button>' });
    document.getElementById('menu').click();
    expect(cardShown()).toBe(true);
    expect(prompted()[0][1]).toMatchObject({ moment: 'menu' });
  });
});

describe('the alerts moment', () => {
  const SWITCH = `
    <div data-region-alerts-switch>
      <input type="checkbox" name="alerts" checked>
    </div>
    <div id="elsewhere"></div>`;

  /**
   * @param {string} verb
   * @param {string} [selector]
   */
  function swap(verb, selector = '[data-region-alerts-switch]') {
    const target = document.querySelector(selector);
    target.dispatchEvent(
      new CustomEvent('htmx:afterSwap', { bubbles: true, detail: { requestConfig: { verb }, target } }),
    );
  }

  it('switching alerts on opens the card on an iPhone', async () => {
    await boot({ extraHtml: SWITCH });
    swap('post');
    expect(cardShown()).toBe(true);
    expect(prompted()[0][1]).toMatchObject({ moment: 'alerts' });
  });

  it('loading the switch already on does not', async () => {
    await boot({ extraHtml: SWITCH });
    swap('get');
    expect(cardShown()).toBe(false);
  });

  it('another POST on the page does not', async () => {
    await boot({ extraHtml: SWITCH });
    swap('post', '#elsewhere');
    expect(cardShown()).toBe(false);
  });

  it('is iPhone only', async () => {
    await boot({ ua: ANDROID_UA, extraHtml: SWITCH });
    swap('post');
    expect(cardShown()).toBe(false);
  });
});

describe('a new trip', () => {
  it('asks for its moment on load', async () => {
    await boot({ extraHtml: '<span hidden data-pwa-install-auto="saved"></span>' });
    expect(cardShown()).toBe(true);
    expect(prompted()[0][1]).toMatchObject({ moment: 'saved' });
  });
});

describe('the first-launch card', () => {
  const CARD = `
    <div id="pwa-first-launch" class="hidden" data-overlay data-overlay-hide="class">
      <button id="pwa-first-launch-accept">Turn on</button>
    </div>`;

  /** A pwaDb stand-in holding meta:app rows. */
  function fakeDb(rows = new Map()) {
    return {
      rows,
      get: vi.fn(async (_store, key) => rows.get(key)),
      put: vi.fn(async (_store, row) => {
        rows.set(row.key, row);
      }),
    };
  }

  /**
   * @param {object} opts
   * @returns {Promise<any>} the db stand-in
   */
  async function launch({
    standalone = true,
    permission = 'default',
    done = false,
    registered = false,
  } = {}) {
    const rows = new Map();
    if (done) rows.set('pwa.install.first_launch_done', { value: true });
    if (registered) rows.set('push.subscribed_before', { value: true });
    const db = fakeDb(rows);
    window.pwaDb = db;
    globalThis.Notification = { permission };
    await boot({ standalone, extraHtml: CARD });
    await vi.waitFor(() => expect(db.get).toHaveBeenCalled()).catch(() => {});
    await Promise.resolve();
    return db;
  }

  const card = () => document.getElementById('pwa-first-launch');

  it('shows in the installed app while permission is default', async () => {
    await launch();
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it.each([
    ['in the browser', { standalone: false }],
    ['once answered', { done: true }],
    ['once permission is granted and the device registered', { permission: 'granted', registered: true }],
    ['once permission is refused', { permission: 'denied' }],
  ])('stays hidden %s', async (_label, opts) => {
    await launch(opts);
    await new Promise((r) => setTimeout(r, 0));
    expect(card().classList.contains('hidden')).toBe(true);
  });

  it('comes back when permission was granted but registration never finished', async () => {
    await launch({ permission: 'granted' });
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('marks itself answered when permission is granted and the device registered', async () => {
    const db = await launch({ permission: 'granted', registered: true });
    await vi.waitFor(() => expect(db.rows.get('pwa.install.first_launch_done')?.value).toBe(true));
  });

  it('Skip writes first_launch_done', async () => {
    const db = await launch();
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: card() } }));
    expect(db.rows.get('pwa.install.first_launch_done')?.value).toBe(true);
  });

  it('a successful Turn on writes it', async () => {
    const db = await launch();
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
    window.pwaAlertsOptin = { enable: vi.fn(async () => true) };
    document.getElementById('pwa-first-launch-accept').click();
    await vi.waitFor(() => expect(db.rows.get('pwa.install.first_launch_done')?.value).toBe(true));
    expect(window.pwaAlertsOptin.enable).toHaveBeenCalled();
  });

  it('a refused permission writes it', async () => {
    const db = await launch();
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
    window.pwaAlertsOptin = {
      enable: vi.fn(async () => {
        Notification.permission = 'denied';
        return false;
      }),
    };
    document.getElementById('pwa-first-launch-accept').click();
    await vi.waitFor(() => expect(db.rows.get('pwa.install.first_launch_done')?.value).toBe(true));
  });

  it('a dialog closed unanswered writes nothing', async () => {
    const db = await launch();
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
    window.pwaAlertsOptin = { enable: vi.fn(async () => false) };
    document.getElementById('pwa-first-launch-accept').click();
    await vi.waitFor(() => expect(window.pwaAlertsOptin.enable).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(db.put).not.toHaveBeenCalled();
  });

  it('a failed registration writes nothing', async () => {
    const db = await launch();
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
    window.pwaAlertsOptin = { enable: vi.fn(async () => Promise.reject(new Error('register'))) };
    document.getElementById('pwa-first-launch-accept').click();
    await vi.waitFor(() => expect(window.pwaAlertsOptin.enable).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(db.put).not.toHaveBeenCalled();
  });

  it('waits for the first-launch intro to close (SNOW-1729)', async () => {
    const welcome = '<div id="map-intro"></div>';
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({ standalone: true, extraHtml: CARD + welcome });
    await new Promise((r) => setTimeout(r, 0));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('map-intro').setAttribute('hidden', '');
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('waits for the card that follows the intro on a phone (SNOW-1756)', async () => {
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({
      standalone: true,
      extraHtml: `${CARD}<div id="map-intro"></div><div id="phone-guide-sheet" hidden></div>`,
    });
    // The card opens as the intro goes, before anything else can.
    document.getElementById('map-intro').hidden = true;
    document.getElementById('phone-guide-sheet').hidden = false;
    await new Promise((r) => setTimeout(r, 0));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('phone-guide-sheet').hidden = true;
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('waits for the walkthrough that follows the intro on a phone (SNOW-1771)', async () => {
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({
      standalone: true,
      extraHtml: `${CARD}<div id="map-intro"></div><div id="map-help-overlay" hidden></div>`,
    });
    // The walkthrough opens as the intro goes.
    document.getElementById('map-intro').hidden = true;
    document.getElementById('map-help-overlay').hidden = false;
    await new Promise((r) => setTimeout(r, 0));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('map-help-overlay').hidden = true;
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('waits for the walkthrough phone_guide.js opens from a timer as the intro goes (SNOW-1771)', async () => {
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({
      standalone: true,
      extraHtml: `${CARD}<div id="map-intro"></div><div id="map-help-overlay" hidden></div>`,
    });
    // As on the first launch: the intro hides, and phone_guide.js opens the
    // walkthrough a task later (setTimeout(openOwed, 0)), not in the same one.
    document.getElementById('map-intro').hidden = true;
    setTimeout(() => { document.getElementById('map-help-overlay').hidden = false; }, 0);
    await new Promise((r) => setTimeout(r, 10));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('map-help-overlay').hidden = true;
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('waits while the walkthrough is owed, and for it once it opens (SNOW-1771)', async () => {
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    const root = document.documentElement;
    root.setAttribute('data-map-tour-pending', '');
    await boot({
      standalone: true,
      extraHtml: `${CARD}<div id="map-help-overlay" hidden></div>`,
    });
    await new Promise((r) => setTimeout(r, 10));
    expect(card().classList.contains('hidden')).toBe(true);
    // map_help.js has run: the walkthrough opens, then the hold goes.
    document.getElementById('map-help-overlay').hidden = false;
    root.removeAttribute('data-map-tour-pending');
    await new Promise((r) => setTimeout(r, 10));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('map-help-overlay').hidden = true;
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('shows once a walkthrough that was owed is passed over (SNOW-1771)', async () => {
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    const root = document.documentElement;
    root.setAttribute('data-map-tour-pending', '');
    await boot({ standalone: true, extraHtml: CARD });
    await new Promise((r) => setTimeout(r, 10));
    expect(card().classList.contains('hidden')).toBe(true);
    root.removeAttribute('data-map-tour-pending');
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('does not wait for an intro that did not open', async () => {
    const welcome = '<div id="map-intro" hidden></div>';
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({ standalone: true, extraHtml: CARD + welcome });
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });
});
