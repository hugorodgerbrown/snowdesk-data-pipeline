/*
 * tests/js/test_pwa_install.js — Vitest tests for the install prompts'
 * DOM layer, static/js/pwa_install.js (SNOW-649; install moments since
 * SNOW-1513).
 *
 * The decision itself is pwa_install_core.js's and has its own tests
 * (test_pwa_install_core.js). These drive the module through the page:
 * the environment it reads (sign-in meta, the phone breakpoint, standalone
 * mode, the network indicator, the mid-task markers), its
 * window.pwaInstall.offer() entry point, the buttons it delegates, the
 * alerts switch's htmx swap and the installed app's first-launch card.
 *
 * The module binds document and window listeners at load, and boot work
 * (counting the visit, the visit moment, a new trip's slot, the first-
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
  <div id="pwa-install-banner" class="hidden" data-overlay data-overlay-hide="class">
    <button id="pwa-install-accept">Install</button>
  </div>
  <div id="pwa-install-download" class="hidden" data-overlay data-overlay-hide="class">
    <p id="pwa-install-download-title"></p>
    <p>Install the app to open it with one tap and hear when its bulletin changes.</p>
    <button id="pwa-install-download-accept">Install</button>
  </div>
  <div id="pwa-install-ios" class="hidden" data-overlay data-overlay-hide="class">
    <p data-pwa-install-pitch></p>
    <p data-pwa-install-guide-part="ios">Tap the Share icon</p>
    <p data-pwa-install-guide-part="generic" hidden>Open your browser's menu</p>
  </div>
  <template id="pwa-install-nudge-template">
    <p data-pwa-install-nudge>
      <span data-pwa-install-nudge-text></span>
      <button type="button" data-pwa-install=""></button>
    </p>
  </template>
  <div id="slot" data-pwa-install-slot="saved" hidden></div>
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

const isHidden = (id) => document.getElementById(id).classList.contains('hidden');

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
  document.documentElement.removeAttribute('data-map-welcome-settled');
  window.matchMedia = () => ({ matches: false });
});

describe('offer()', () => {
  it('renders the nudge into its anchor and emits prompted with the moment', async () => {
    await boot();
    const slot = document.getElementById('slot');
    expect(window.pwaInstall.offer('saved', { anchor: slot })).toBe(true);
    expect(slot.textContent).toContain('Get told when its bulletin changes.');
    expect(slot.textContent).toContain('Install the app.');
    expect(slot.hidden).toBe(false);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'pwa.install.prompted',
      expect.objectContaining({ moment: 'saved', platform: 'ios' }),
    );
  });

  it('refuses a second moment in the same visit', async () => {
    await boot();
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(true);
    expect(window.pwaInstall.offer('download', { area: 'Verbier' })).toBe(false);
    expect(isHidden('pwa-install-download')).toBe(true);
    expect(prompted()).toHaveLength(1);
  });

  it('refuses every moment on a first visit', async () => {
    await boot({ visits: [] });
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(false);
    expect(window.pwaInstall.offer('download', { area: 'Verbier' })).toBe(false);
  });

  it('shows nothing to a signed-out reader', async () => {
    await boot({ signedIn: false });
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(false);
  });

  it('reveals nothing at desktop width', async () => {
    await boot({ phone: false, ua: ANDROID_UA, visits: [1, 2].map((n) => Date.now() - n * DAY_MS) });
    const evt = installPromptEvent();
    window.dispatchEvent(evt);
    expect(evt.defaultPrevented).toBe(true);
    expect(isHidden('pwa-install-banner')).toBe(true);
    expect(window.pwaInstall.offer('download', { area: 'Verbier' })).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(false);
    expect(prompted()).toHaveLength(0);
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
    'the welcome card': () => {
      const card = document.createElement('div');
      card.id = 'map-tour-offer';
      document.body.appendChild(card);
    },
  };

  it.each(Object.keys(MID_TASK))('%s blocks every moment but menu', async (label) => {
    await boot();
    MID_TASK[label]();
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(false);
    expect(window.pwaInstall.offer('download', { area: 'Verbier' })).toBe(false);
    expect(window.pwaInstall.offer('menu')).toBe(true);
  });

  it('a hidden sheet, an object sheet or a finished download framing does not', async () => {
    await boot();
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div data-overlay hidden></div>' +
        '<div data-overlay data-detents="peek,half,full"></div>' +
        '<div data-overlay data-run-state="done"></div>',
    );
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(true);
  });

  it('offline blocks every moment', async () => {
    await boot();
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    expect(window.pwaInstall.offer('saved', { anchor: '#slot' })).toBe(false);
  });

  it('forced offline mode blocks every moment', async () => {
    await boot();
    document.querySelector('[data-network-indicator]').setAttribute('data-network-state', 'offline');
    expect(window.pwaInstall.offer('download', { area: 'Verbier' })).toBe(false);
  });
});

describe('the visit moment', () => {
  it('opens the iPhone guide on the third visit, leading with alerts', async () => {
    await boot({ visits: [2, 1].map((n) => Date.now() - n * DAY_MS) });
    expect(isHidden('pwa-install-ios')).toBe(false);
    expect(document.querySelector('[data-pwa-install-pitch]').textContent).toBe(
      'Snowdesk tells you when the bulletin changes for your places.',
    );
    expect(prompted()[0][1]).toMatchObject({ moment: 'visit' });
  });

  it('stays shut on the second visit', async () => {
    await boot({ visits: [Date.now() - DAY_MS] });
    expect(isHidden('pwa-install-ios')).toBe(true);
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

  it('reveals the Android banner once the browser offers its prompt', async () => {
    await boot({ ua: ANDROID_UA, visits: [2, 1].map((n) => Date.now() - n * DAY_MS) });
    expect(isHidden('pwa-install-banner')).toBe(true);
    window.dispatchEvent(installPromptEvent());
    expect(isHidden('pwa-install-banner')).toBe(false);
  });

  it('a dismissed visit banner starts the 30-day cool-off', async () => {
    await boot({ visits: [2, 1].map((n) => Date.now() - n * DAY_MS) });
    const guide = document.getElementById('pwa-install-ios');
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: guide } }));
    expect(Number(localStorage.getItem('pwa.install.dismissed_at'))).toBeGreaterThan(0);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'pwa.install.dismissed',
      expect.objectContaining({ moment: 'visit' }),
    );
  });

  it('holds back within the cool-off', async () => {
    localStorage.setItem('pwa.install.dismissed_at', String(Date.now() - 29 * DAY_MS));
    await boot({ visits: [2, 1].map((n) => Date.now() - n * DAY_MS) });
    expect(isHidden('pwa-install-ios')).toBe(true);
  });

  it('never asks inside the installed app', async () => {
    await boot({ standalone: true, visits: [2, 1].map((n) => Date.now() - n * DAY_MS) });
    expect(isHidden('pwa-install-ios')).toBe(true);
  });
});

describe('the install buttons', () => {
  it('a [data-pwa-install] click opens the iPhone guide', async () => {
    await boot({ extraHtml: '<button id="how" data-pwa-install="alerts">Show me how</button>' });
    document.getElementById('how').click();
    expect(isHidden('pwa-install-ios')).toBe(false);
    expect(document.querySelector('[data-pwa-install-guide-part="ios"]').hidden).toBe(false);
  });

  it('on Android, opens the browser prompt', async () => {
    await boot({ ua: ANDROID_UA, extraHtml: '<button id="how" data-pwa-install="saved">Install</button>' });
    const evt = installPromptEvent();
    window.dispatchEvent(evt);
    document.getElementById('how').click();
    expect(evt.prompt).toHaveBeenCalled();
  });

  it('with no prompt to defer, opens the generic guide leading with the app', async () => {
    await boot({ ua: ANDROID_UA, extraHtml: '<button id="how" data-pwa-install="saved">Install</button>' });
    document.getElementById('how').click();
    expect(isHidden('pwa-install-ios')).toBe(false);
    expect(document.querySelector('[data-pwa-install-guide-part="generic"]').hidden).toBe(false);
    expect(document.querySelector('[data-pwa-install-guide-part="ios"]').hidden).toBe(true);
    expect(document.querySelector('[data-pwa-install-pitch]').textContent).toContain(
      'Map, Today and Saved one tap apart',
    );
  });

  it('the menu item still works after a dismissal and a prompt this visit', async () => {
    localStorage.setItem('pwa.install.dismissed_at', String(Date.now()));
    sessionStorage.setItem('pwa.install.prompted_this_visit', '1');
    await boot({ extraHtml: '<button id="menu" data-pwa-install="menu">Install the app</button>' });
    document.getElementById('menu').click();
    expect(isHidden('pwa-install-ios')).toBe(false);
    expect(prompted()[0][1]).toMatchObject({ moment: 'menu' });
  });
});

describe('the alerts moment', () => {
  const SWITCH = `
    <div data-region-alerts-switch>
      <input type="checkbox" name="alerts" checked>
      <div data-pwa-install-slot="alerts"></div>
    </div>`;

  /** @param {string} verb */
  function swap(verb) {
    const target = document.querySelector('[data-region-alerts-switch]');
    target.dispatchEvent(
      new CustomEvent('htmx:afterSwap', { bubbles: true, detail: { requestConfig: { verb }, target } }),
    );
  }

  it('switching alerts on renders the iPhone nudge under the switch', async () => {
    await boot({ extraHtml: SWITCH });
    swap('post');
    const slot = document.querySelector('[data-pwa-install-slot="alerts"]');
    expect(slot.textContent).toContain('Alerts on iPhone need the app');
    expect(slot.querySelector('[data-pwa-install="alerts"]').textContent).toBe('Show me how');
  });

  it('loading the switch already on does not', async () => {
    await boot({ extraHtml: SWITCH });
    swap('get');
    expect(document.querySelector('[data-pwa-install-slot="alerts"]').textContent).toBe('');
  });

  it('is iPhone only', async () => {
    await boot({ ua: ANDROID_UA, extraHtml: SWITCH });
    swap('post');
    expect(document.querySelector('[data-pwa-install-slot="alerts"]').textContent).toBe('');
  });
});

describe('a new trip', () => {
  it('asks for its own slot on load', async () => {
    await boot({
      extraHtml: '<div id="trip" data-pwa-install-slot="saved" data-pwa-install-auto></div>',
    });
    expect(document.getElementById('trip').textContent).toContain(
      'Get told when its bulletin changes.',
    );
  });
});

describe('the copy', () => {
  it('the download banner names the area', async () => {
    await boot();
    window.pwaInstall.offer('download', { area: 'Verbier' });
    expect(isHidden('pwa-install-download')).toBe(false);
    const banner = document.getElementById('pwa-install-download').textContent;
    expect(banner).toContain('Verbier is ready offline');
    expect(banner).toContain('one tap');
    expect(banner).toContain('bulletin changes');
  });

  it('an unnamed area still reads', async () => {
    await boot();
    window.pwaInstall.offer('download', { area: '' });
    expect(document.getElementById('pwa-install-download-title').textContent).toBe(
      'Your area is ready offline',
    );
  });

  it('no pitch claims downloads work only, or last longer, in the app', async () => {
    const pitches = [];
    for (const ua of [IPHONE_UA, ANDROID_UA]) {
      await boot({ ua, extraHtml: '<button id="how" data-pwa-install="saved"></button>' });
      document.getElementById('how').click();
      pitches.push(document.querySelector('[data-pwa-install-pitch]').textContent);
      unload();
    }
    expect(pitches[0]).toContain('bulletin changes');
    expect(pitches[1]).toContain('one tap apart');
    for (const text of pitches) {
      expect(text).not.toMatch(/either way/i);
      expect(text).not.toMatch(/storage|longer|evict/i);
    }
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

  it('waits for the welcome card to close', async () => {
    const welcome = '<div id="map-tour-offer"></div>';
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({ standalone: true, extraHtml: CARD + welcome });
    await new Promise((r) => setTimeout(r, 0));
    expect(card().classList.contains('hidden')).toBe(true);
    document.getElementById('map-tour-offer').setAttribute('hidden', '');
    document.documentElement.setAttribute('data-map-welcome-settled', '');
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });

  it('waits while the welcome card is still pending, hidden but not yet decided', async () => {
    const welcome = '<div id="map-tour-offer" hidden></div>';
    window.pwaDb = fakeDb();
    globalThis.Notification = { permission: 'default' };
    await boot({ standalone: true, extraHtml: CARD + welcome });
    await new Promise((r) => setTimeout(r, 10));
    expect(card().classList.contains('hidden')).toBe(true);
    document.documentElement.setAttribute('data-map-welcome-settled', '');
    await vi.waitFor(() => expect(card().classList.contains('hidden')).toBe(false));
  });
});
