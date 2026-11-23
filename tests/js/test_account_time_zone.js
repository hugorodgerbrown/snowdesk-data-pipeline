/*
 * tests/js/test_account_time_zone.js — the account's time zone from the
 * browser (SNOW-1551), run in jsdom against the markup the partials render.
 *
 *   - sign-up: the hidden input takes the browser's zone;
 *   - a blank saved zone posts `auto` and shows nothing;
 *   - a different zone reveals the notice, worded from the strings
 *     <template> ("London" in it, "Keep Zurich time" on the button);
 *   - Update posts `set`, Keep posts `decline`, and either hides it;
 *   - a declined zone, a matching zone, or one already answered this
 *     session stays silent.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const URL = '/account/settings/time-zone/';

/**
 * Render the notice partial's markup.
 *
 * @param {{saved?: string, declined?: string}} zones
 */
function renderNotice({ saved = '', declined = '' } = {}) {
  document.body.innerHTML = `
    <div id="account-time-zone" data-url="${URL}"
         data-saved-zone="${saved}" data-declined-zone="${declined}">
      <div id="account-time-zone-notice" class="hidden fixed">
        <p id="account-time-zone-notice-title">Your device is in a different time zone.</p>
        <p id="account-time-zone-notice-body">Use it for Snowdesk emails?</p>
        <button type="button" id="account-time-zone-update">Update</button>
        <button type="button" data-action="dismiss">Keep Zurich time</button>
      </div>
    </div>
    <template id="account-time-zone-strings-template">
      <span data-string="title">Your device is on %(zone)s time.</span>
      <span data-string="body">Use %(zone)s time for Snowdesk emails?</span>
    </template>`;
}

/**
 * Stub the browser's zone and fetch, then load the module.
 *
 * @param {string} zone
 */
async function load(zone) {
  vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(
    /** @type {any} */ (
      () => ({ resolvedOptions: () => ({ timeZone: zone }) })
    ),
  );
  self.pwaCsrf = { token: () => 'tok' };
  globalThis.fetch = vi.fn(async () => ({ ok: true, status: 204 }));
  vi.resetModules();
  await import('../../static/js/account_time_zone.js');
}

/** @returns {Record<string, string>} the one fetch's form body */
function postedBody() {
  expect(globalThis.fetch).toHaveBeenCalledTimes(1);
  const [url, init] = globalThis.fetch.mock.calls[0];
  expect(url).toBe(URL);
  expect(init.method).toBe('POST');
  expect(init.headers['X-Requested-With']).toBe('fetch');
  expect(init.headers['X-CSRFToken']).toBe('tok');
  return Object.fromEntries(new URLSearchParams(init.body));
}

function notice() {
  return document.getElementById('account-time-zone-notice');
}

describe('account_time_zone', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    delete self.pwaCsrf;
  });

  it('fills the sign-up form with the browser zone', async () => {
    document.body.innerHTML =
      '<form><input type="hidden" name="time_zone" data-browser-time-zone value=""></form>';
    await load('Europe/London');
    expect(document.querySelector('input[name="time_zone"]').value).toBe(
      'Europe/London',
    );
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('auto-posts a blank zone and shows nothing', async () => {
    renderNotice({ saved: '' });
    await load('Europe/London');
    expect(postedBody()).toEqual({
      action: 'auto',
      time_zone: 'Europe/London',
    });
    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('offers a different zone in the template words', async () => {
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    expect(notice().classList.contains('hidden')).toBe(false);
    expect(
      document.getElementById('account-time-zone-notice-title').textContent,
    ).toBe('Your device is on London time.');
    expect(
      document.getElementById('account-time-zone-notice-body').textContent,
    ).toBe('Use London time for Snowdesk emails?');
    expect(
      document.querySelector('[data-action="dismiss"]').textContent,
    ).toBe('Keep Zurich time');
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('names a multi-word city with spaces', async () => {
    renderNotice({ saved: 'Europe/Zurich' });
    await load('America/New_York');
    expect(
      document.getElementById('account-time-zone-notice-title').textContent,
    ).toBe('Your device is on New York time.');
  });

  it('Update posts set and hides the notice', async () => {
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    document.getElementById('account-time-zone-update').click();
    expect(postedBody()).toEqual({ action: 'set', time_zone: 'Europe/London' });
    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('Keep posts decline and hides the notice', async () => {
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    document.querySelector('[data-action="dismiss"]').click();
    expect(postedBody()).toEqual({
      action: 'decline',
      time_zone: 'Europe/London',
    });
    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('stays silent for a declined zone', async () => {
    renderNotice({ saved: 'Europe/Zurich', declined: 'Europe/London' });
    await load('Europe/London');
    expect(notice().classList.contains('hidden')).toBe(true);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('does nothing when the zones match', async () => {
    renderNotice({ saved: 'Europe/London' });
    await load('Europe/London');
    expect(notice().classList.contains('hidden')).toBe(true);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('is not offered twice in one session, from a cached page', async () => {
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    document.querySelector('[data-action="dismiss"]').click();
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    expect(notice().classList.contains('hidden')).toBe(true);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("does not let one account's answer silence another's offer", async () => {
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = 'account-a';
    document.head.appendChild(meta);
    try {
      renderNotice({ saved: 'Europe/Zurich' });
      await load('Europe/London');
      document.querySelector('[data-action="dismiss"]').click();
      meta.content = 'account-b';
      renderNotice({ saved: 'Europe/Zurich' });
      await load('Europe/London');
      expect(notice().classList.contains('hidden')).toBe(false);
    } finally {
      meta.remove();
    }
  });

  it('offers a different zone even after another was answered', async () => {
    window.sessionStorage.setItem('snowdesk.timeZone.answered', 'Asia/Tokyo');
    renderNotice({ saved: 'Europe/Zurich' });
    await load('Europe/London');
    expect(notice().classList.contains('hidden')).toBe(false);
  });
});
