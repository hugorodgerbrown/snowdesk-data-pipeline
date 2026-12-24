/*
 * tests/js/test_trip_share.js — the trip page's share URL builders
 * (SNOW-821).
 *
 * `trip_share.js` does two things worth asserting without a browser: it
 * substitutes a uuid into a server-supplied URL template, and it refuses to
 * build a URL from a missing half. Everything else it does is
 * `window.pwaShare`'s, which has its own tests.
 *
 * The templates come from the PAGE (`data-trip-share-url`), never from a
 * string in this module — a JS module must not know how the project spells
 * its URLs — so these builders take the template as an argument and that is
 * the contract under test.
 *
 * SNOW-834 adds the third: WHERE an outcome is announced. The trips list
 * renders a toast per kind and the trip page renders none, so the same
 * click has to say the same thing in two different surfaces — and must
 * never paint a failure in the success palette.
 *
 * SNOW-1572 added Share track, which SNOW-1733 replaced with Share line: it
 * asks for the line's one permanent link from its own template and hands it
 * to the same sheet, titled with the trip's name; the trip's own Share is
 * untouched by it. SNOW-1584 moved both into the trip page's "…" menu.
 *
 * SNOW-1596 brings Stop sharing back, in the Shared trip band: a row per
 * link, hidden on a successful revoke (the band too, once no row is
 * left), un-hidden on a successful mint, and kept on a failed revoke.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/trip_share.js';

const core = self.pwaTripShareCore;

const UUID = '11111111-2222-3333-4444-555555555555';
const SHARE_TEMPLATE = '/trips/__UUID__/share/';

describe('shareUrlFor', () => {
  it('substitutes the uuid into the server-supplied template', () => {
    expect(core.shareUrlFor(SHARE_TEMPLATE, UUID)).toBe(
      `/trips/${UUID}/share/`
    );
  });

  it('returns an empty string when either half is missing', () => {
    // A missing template means the page did not render the attribute, and
    // a missing uuid means the button did not carry one. Building
    // `/trips/undefined/share/` and POSTing it would be worse than doing
    // nothing.
    expect(core.shareUrlFor('', UUID)).toBe('');
    expect(core.shareUrlFor(SHARE_TEMPLATE, '')).toBe('');
    expect(core.shareUrlFor(null, null)).toBe('');
  });
});

describe('announcing an outcome', () => {
  /** Markup for a page carrying the trips list's toast group. */
  const TOASTS = `
    <div data-toast-group="trip" data-kind="success" id="ok" class="hidden">
      <span data-toast-body></span>
    </div>
    <div data-toast-group="trip" data-kind="error" id="bad" class="hidden">
      <span data-toast-body></span>
    </div>`;

  const BUTTON = `
    <div data-trip-share-url="${SHARE_TEMPLATE}">
      <input name="csrfmiddlewaretoken" value="tok">
      <button data-trip-share="${UUID}">Share</button>
    </div>`;

  /**
   * Press Share and let the click's promise chain settle.
   * @returns {Promise<void>}
   */
  async function pressShare() {
    document.querySelector('[data-trip-share]').dispatchEvent(
      new MouseEvent('click', { bubbles: true })
    );
    // Two turns: createShare resolves, then shareOrCopy does.
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  }

  /**
   * Stub the shared share helper with a fixed outcome.
   * @param {string} outcome 'copied', 'shared' or 'failed'.
   */
  function stubShare(outcome) {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://x/trips/s/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve(outcome)),
    };
  }

  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('writes a clipboard outcome into the success toast', async () => {
    document.body.innerHTML = BUTTON + TOASTS;
    stubShare('copied');

    await pressShare();

    const toast = document.getElementById('ok');
    expect(toast.classList.contains('hidden')).toBe(false);
    expect(toast.querySelector('[data-toast-body]').textContent).toBe(
      'Link copied.'
    );
  });

  it('writes a failure into the error toast, not the success one', async () => {
    // The reason the toasts are a group and not one element: a failure
    // painted in the success palette reads as a success.
    document.body.innerHTML = BUTTON + TOASTS;
    stubShare('failed');

    await pressShare();

    expect(document.getElementById('bad').classList.contains('hidden')).toBe(
      false
    );
    expect(document.getElementById('ok').classList.contains('hidden')).toBe(
      true
    );
  });

  it('hides the rest of the group when it shows one', async () => {
    // The trips list opens with the success toast already shown, having
    // just confirmed a create. A share that then fails must replace it
    // rather than stack on top of it — both are fixed to the same spot.
    document.body.innerHTML = BUTTON + TOASTS;
    document.getElementById('ok').classList.remove('hidden');
    stubShare('failed');

    await pressShare();

    expect(document.getElementById('ok').classList.contains('hidden')).toBe(
      true
    );
  });

  it('says nothing at all when the sheet was taken', async () => {
    // A user who shared has seen the sheet; a user who CANCELLED has
    // declined, and telling either that a link was copied contradicts them.
    document.body.innerHTML = BUTTON + TOASTS;
    stubShare('shared');

    await pressShare();

    expect(document.getElementById('ok').classList.contains('hidden')).toBe(
      true
    );
    expect(document.getElementById('bad').classList.contains('hidden')).toBe(
      true
    );
  });

  it('falls back to the trip page\'s state paragraph', async () => {
    // The trip page renders no toast: the paragraph under the buttons is
    // already what describes the link's state.
    document.body.innerHTML =
      BUTTON + '<p data-testid="trip-share-state">old</p>';
    stubShare('copied');

    await pressShare();

    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe('Link copied.');
  });

  it("unhides the trip page's status line it writes into (SNOW-1570)", async () => {
    // The line is hidden while empty, so an empty one leaves no gap.
    document.body.innerHTML =
      BUTTON + '<p data-testid="trip-share-state" hidden></p>';
    stubShare('copied');

    await pressShare();

    const line = document.querySelector('[data-testid="trip-share-state"]');
    expect(line.textContent).toBe('Link copied.');
    expect(line.hidden).toBe(false);
  });
});


describe("the trip page's … menu (SNOW-1572, SNOW-1584)", () => {
  const LINE_TEMPLATE = '/l/trip/__UUID__/share/';

  /** The trip page's root, and its "…" menu holding both share items. */
  const PAGE = `
    <div data-trip-share-url="${SHARE_TEMPLATE}"
         data-trip-line-share-url="${LINE_TEMPLATE}">
      <input name="csrfmiddlewaretoken" value="tok">
      <p data-testid="trip-share-state" hidden></p>
    </div>
    <div data-overflow-menu>
      <button data-overflow-trigger aria-expanded="true">…</button>
      <ul id="trip-page-actions-menu" role="menu">
        <li role="none">
          <button role="menuitem" data-trip-line-share="${UUID}"
                  data-share-title="Pigne">
            <svg aria-hidden="true"></svg>
            <span>Share line</span>
          </button>
        </li>
        <li role="none">
          <button role="menuitem" data-trip-share="${UUID}">
            <svg aria-hidden="true"></svg>
            <span>Share trip</span>
          </button>
        </li>
      </ul>
    </div>`;

  /** Let a click's promise chain settle. */
  async function settle() {
    for (let turn = 0; turn < 4; turn += 1) await Promise.resolve();
  }

  beforeEach(() => {
    document.body.innerHTML = PAGE;
  });

  it("Share line asks for the line's link and shares it titled", async () => {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://x/l/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve('shared')),
    };

    // A press lands on the item's label, inside the menu item.
    document
      .querySelector('[data-trip-line-share] span')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settle();

    expect(window.pwaShare.createShare).toHaveBeenCalledWith(
      `/l/trip/${UUID}/share/`,
      'tok'
    );
    expect(window.pwaShare.shareOrCopy).toHaveBeenCalledWith(
      'https://x/l/abc/',
      'Pigne'
    );
  });

  it("Share trip mints the trip's own link and hands it to the sheet", async () => {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://x/trips/s/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve('shared')),
    };

    document
      .querySelector('[data-trip-share] span')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settle();

    expect(window.pwaShare.createShare).toHaveBeenCalledTimes(1);
    expect(window.pwaShare.createShare).toHaveBeenCalledWith(
      `/trips/${UUID}/share/`,
      'tok'
    );
    expect(window.pwaShare.shareOrCopy).toHaveBeenCalledWith(
      'https://x/trips/s/abc/',
      undefined
    );
  });

  it('says a copied link in the status line under the title', async () => {
    window.pwaShare = {
      createShare: () => Promise.resolve('https://x/l/abc/'),
      shareOrCopy: () => Promise.resolve('copied'),
    };

    document.querySelector('[data-trip-line-share]').click();
    await settle();

    const line = document.querySelector('[data-testid="trip-share-state"]');
    expect(line.textContent).toBe('Link copied.');
    expect(line.hidden).toBe(false);
  });

  it('says when the link could not be made', async () => {
    window.pwaShare = {
      createShare: () => Promise.reject(new Error('offline')),
      shareOrCopy: vi.fn(),
    };

    document.querySelector('[data-trip-line-share]').click();
    await settle();

    expect(window.pwaShare.shareOrCopy).not.toHaveBeenCalled();
    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe("That link couldn't be created. Try again.");
  });

});

describe('the Shared trip band (SNOW-1596)', () => {
  const LINE_TEMPLATE = '/l/trip/__UUID__/share/';
  const REVOKE_TEMPLATE = '/trips/__UUID__/share/revoke/';
  const LINE_REVOKE_TEMPLATE = '/l/trip/__UUID__/stop/';

  /**
   * The band, then the page root, the status line and the menu.
   * @param {{trip: boolean, line: boolean}} live Which rows show.
   * @returns {string}
   */
  function page(live) {
    const hidden = (shown) => (shown ? '' : 'hidden');
    return `
      <div data-trip-share-band ${hidden(live.trip || live.line)}>
        <div data-trip-share-band-row="trip" ${hidden(live.trip)}>
          <span>Shared trip</span>
          <button type="button" data-trip-share-revoke="${UUID}">Stop sharing</button>
        </div>
        <div data-trip-share-band-row="line" ${hidden(live.line)}>
          <span>Shared line</span>
          <button type="button" data-trip-line-share-revoke="${UUID}">Stop sharing</button>
        </div>
      </div>
      <div data-trip-share-url="${SHARE_TEMPLATE}"
           data-trip-share-revoke-url="${REVOKE_TEMPLATE}"
           data-trip-line-share-url="${LINE_TEMPLATE}"
           data-trip-line-share-revoke-url="${LINE_REVOKE_TEMPLATE}">
        <input name="csrfmiddlewaretoken" value="tok">
        <p id="trip-page-status" data-testid="trip-share-state" hidden></p>
      </div>
      <button data-trip-share="${UUID}">Share trip</button>
      <button data-trip-line-share="${UUID}">Share line</button>`;
  }

  const band = () => document.querySelector('[data-trip-share-band]');
  const row = (kind) =>
    document.querySelector(`[data-trip-share-band-row="${kind}"]`);
  const status = () => document.getElementById('trip-page-status');

  /** Let a click's promise chain settle. */
  async function settle() {
    for (let turn = 0; turn < 4; turn += 1) await Promise.resolve();
  }

  /**
   * Stub fetch with one answer.
   * @param {boolean} ok Whether the revoke succeeds.
   */
  function stubFetch(ok) {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok,
        json: () => Promise.resolve(ok ? { revoked: true } : {}),
      })
    );
  }

  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it("Stop sharing POSTs to the trip's revoke URL, hides its row and says so", async () => {
    document.body.innerHTML = page({ trip: true, line: false });
    stubFetch(true);

    document.querySelector('[data-trip-share-revoke]').click();
    await settle();

    expect(globalThis.fetch).toHaveBeenCalledWith(
      `/trips/${UUID}/share/revoke/`,
      { method: 'POST', headers: { 'X-CSRFToken': 'tok' } }
    );
    expect(row('trip').hidden).toBe(true);
    expect(band().hidden).toBe(true);
    expect(status().textContent).toBe('Trip no longer shared.');
    expect(status().hidden).toBe(false);
  });

  it('revoking one of two rows leaves the other row and the band', async () => {
    document.body.innerHTML = page({ trip: true, line: true });
    stubFetch(true);

    document.querySelector('[data-trip-line-share-revoke]').click();
    await settle();

    expect(globalThis.fetch).toHaveBeenCalledWith(
      `/l/trip/${UUID}/stop/`,
      expect.objectContaining({ method: 'POST' })
    );
    expect(row('line').hidden).toBe(true);
    expect(row('trip').hidden).toBe(false);
    expect(band().hidden).toBe(false);
    expect(status().textContent).toBe('Line no longer shared.');
  });

  it('revoking the last row hides the band', async () => {
    document.body.innerHTML = page({ trip: false, line: true });
    stubFetch(true);

    document.querySelector('[data-trip-line-share-revoke]').click();
    await settle();

    expect(row('line').hidden).toBe(true);
    expect(band().hidden).toBe(true);
  });

  it('a failed revoke keeps the row and says it could not stop sharing', async () => {
    document.body.innerHTML = page({ trip: true, line: false });
    stubFetch(false);

    document.querySelector('[data-trip-share-revoke]').click();
    await settle();

    expect(row('trip').hidden).toBe(false);
    expect(band().hidden).toBe(false);
    expect(status().textContent).toBe(
      "Couldn't stop sharing. Try again."
    );
  });

  it('a network failure keeps the row too', async () => {
    document.body.innerHTML = page({ trip: false, line: true });
    globalThis.fetch = vi.fn(() => Promise.reject(new Error('offline')));

    document.querySelector('[data-trip-line-share-revoke]').click();
    await settle();

    expect(row('line').hidden).toBe(false);
    expect(status().textContent).toBe(
      "Couldn't stop sharing. Try again."
    );
  });

  it.each([
    ['trip', '[data-trip-share]'],
    ['line', '[data-trip-line-share]'],
  ])(
    'a successful %s mint un-hides its row and the band',
    async (kind, selector) => {
      document.body.innerHTML = page({ trip: false, line: false });
      window.pwaShare = {
        createShare: vi.fn(() => Promise.resolve('https://x/abc/')),
        shareOrCopy: vi.fn(() => Promise.resolve('shared')),
      };

      document.querySelector(selector).click();
      await settle();

      const other = kind === 'trip' ? 'line' : 'trip';
      expect(row(kind).hidden).toBe(false);
      expect(row(other).hidden).toBe(true);
      expect(band().hidden).toBe(false);
    }
  );

  it('a failed mint leaves the band hidden', async () => {
    document.body.innerHTML = page({ trip: false, line: false });
    window.pwaShare = {
      createShare: () => Promise.reject(new Error('offline')),
      shareOrCopy: vi.fn(),
    };

    document.querySelector('[data-trip-share]').click();
    await settle();

    expect(row('trip').hidden).toBe(true);
    expect(band().hidden).toBe(true);
  });

  it('a mint where there is no band is a no-op for it', async () => {
    // The Saved rows and the trips list carry Share with no band.
    document.body.innerHTML = `
      <div data-trip-share-url="${SHARE_TEMPLATE}">
        <input name="csrfmiddlewaretoken" value="tok">
        <p data-testid="trip-share-state" hidden></p>
      </div>
      <button data-trip-share="${UUID}">Share trip</button>`;
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://x/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve('copied')),
    };

    document.querySelector('[data-trip-share]').click();
    await settle();

    expect(window.pwaShare.shareOrCopy).toHaveBeenCalled();
    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe('Link copied.');
  });

  it('builds the revoke path from its own template', () => {
    expect(core.shareUrlFor(REVOKE_TEMPLATE, UUID)).toBe(
      `/trips/${UUID}/share/revoke/`
    );
  });
});
