/*
 * tests/js/test_alerts_optin.js — the settings page's push opt-in, run
 * end to end in jsdom: an existing browser subscription is registered
 * again, naming the endpoint pwaDb remembers as the one it replaces, and
 * the new endpoint is stored for next time (SNOW-1494).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/alerts_optin_core.js';

/**
 * Stub the browser push surface, the pwaDb store and fetch, then load
 * alerts_optin.js so it binds to the row on the page.
 *
 * @param {string|undefined} stored the endpoint meta:app remembers
 * @param {string} current the endpoint the browser hands out now
 */
async function loadWith(stored, current) {
  document.body.innerHTML =
    '<div data-alerts-optin><p data-alerts-optin-status></p>' +
    '<button data-alerts-optin-enable hidden></button>' +
    '<button data-alerts-optin-test hidden></button></div>';
  const sub = {
    toJSON: () => ({ endpoint: current, keys: { p256dh: 'p', auth: 'a' } }),
  };
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: {
      ready: Promise.resolve({
        pushManager: { getSubscription: async () => sub },
      }),
    },
  });
  window.PushManager = function PushManager() {};
  globalThis.Notification = { permission: 'granted' };
  const rows = new Map(
    stored === undefined
      ? []
      : [['push.endpoint', { key: 'push.endpoint', value: stored }]],
  );
  self.pwaDb = {
    get: vi.fn(async (_store, key) => rows.get(key)),
    put: vi.fn(async (_store, row) => {
      rows.set(row.key, row);
    }),
  };
  globalThis.fetch = vi.fn(async () => ({ ok: true }));
  vi.resetModules();
  await import('../../static/js/alerts_optin.js');
  await vi.waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
  await vi.waitFor(() =>
    expect(rows.get('push.endpoint')?.value).toBe(current),
  );
  return JSON.parse(globalThis.fetch.mock.calls[0][1].body);
}

describe('alerts_optin registration', () => {
  beforeEach(() => {
    delete self.pwaDb;
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('names the stored endpoint as the one it replaces and stores the new one', async () => {
    const body = await loadWith(
      'https://push.example/old',
      'https://push.example/new',
    );
    expect(body.endpoint).toBe('https://push.example/new');
    expect(body.replaces).toBe('https://push.example/old');
  });

  it('sends no replaces when nothing was stored', async () => {
    const body = await loadWith(undefined, 'https://push.example/new');
    expect(body).not.toHaveProperty('replaces');
  });

  it('sends no replaces when the endpoint is unchanged', async () => {
    const body = await loadWith(
      'https://push.example/same',
      'https://push.example/same',
    );
    expect(body).not.toHaveProperty('replaces');
  });
});

describe('alerts_optin on an iPhone in Safari (SNOW-1513)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('offers the Show me how guide button instead of a Turn on', async () => {
    document.body.innerHTML =
      '<div data-alerts-optin><p data-alerts-optin-status></p>' +
      '<button data-alerts-optin-enable hidden></button>' +
      '<button data-alerts-optin-test hidden></button>' +
      '<button data-alerts-optin-guide data-pwa-install="alerts" hidden></button></div>';
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(
      'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1',
    );
    vi.resetModules();
    await import('../../static/js/alerts_optin.js');
    const guide = document.querySelector('[data-alerts-optin-guide]');
    expect(guide.hidden).toBe(false);
    expect(document.querySelector('[data-alerts-optin-enable]').hidden).toBe(true);
    expect(document.querySelector('[data-alerts-optin-status]').textContent).toBe(
      'Alerts on iPhone need the app.',
    );
  });
});

describe('window.pwaAlertsOptin.enable (SNOW-1513)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    delete self.pwaDb;
  });

  /** Load alerts_optin.js with no settings row, as base.html does. */
  async function loadBare(permissionAfter) {
    document.head.innerHTML = '<meta name="vapid-public-key" content="AQID">';
    document.body.innerHTML = '';
    const sub = {
      toJSON: () => ({ endpoint: 'https://push.example/new', keys: { p256dh: 'p', auth: 'a' } }),
    };
    const subscribe = vi.fn(async () => sub);
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { ready: Promise.resolve({ pushManager: { subscribe } }) },
    });
    window.PushManager = function PushManager() {};
    globalThis.Notification = {
      permission: 'default',
      requestPermission: vi.fn(async () => permissionAfter),
    };
    globalThis.fetch = vi.fn(async () => ({ ok: true }));
    vi.resetModules();
    await import('../../static/js/alerts_optin.js');
    return { subscribe };
  }

  it('asks permission, subscribes and registers the device', async () => {
    const { subscribe } = await loadBare('granted');
    await expect(window.pwaAlertsOptin.enable()).resolves.toBe(true);
    expect(Notification.requestPermission).toHaveBeenCalled();
    expect(subscribe).toHaveBeenCalled();
    expect(globalThis.fetch).toHaveBeenCalledWith('/account/push/register/', expect.anything());
  });

  it('resolves false, registering nothing, when permission is refused', async () => {
    const { subscribe } = await loadBare('denied');
    await expect(window.pwaAlertsOptin.enable()).resolves.toBe(false);
    expect(subscribe).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
