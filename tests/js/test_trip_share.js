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
 * SNOW-1572 adds Share track: it mints from its own template and hands the
 * Explorer's link to the same sheet, and the trip's own Share is untouched
 * by it. SNOW-1584 moved both into the trip page's "…" menu and removed
 * Stop sharing, so the fixtures are the menu's markup and nothing here
 * revokes.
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
  const TRACK_TEMPLATE = '/trips/__UUID__/track-share/';

  /** The trip page's root, and its "…" menu holding both share items. */
  const PAGE = `
    <div data-trip-share-url="${SHARE_TEMPLATE}"
         data-trip-track-share-url="${TRACK_TEMPLATE}">
      <input name="csrfmiddlewaretoken" value="tok">
      <p data-testid="trip-share-state" hidden></p>
    </div>
    <div data-overflow-menu>
      <button data-overflow-trigger aria-expanded="true">…</button>
      <ul id="trip-page-actions-menu" role="menu">
        <li role="none">
          <button role="menuitem" data-trip-share="${UUID}">
            <svg aria-hidden="true"></svg>
            <span>Share trip</span>
          </button>
        </li>
        <li role="none">
          <button role="menuitem" data-trip-track-share="${UUID}">
            <svg aria-hidden="true"></svg>
            <span>Share track</span>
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

  it("Share track mints the track's link and hands it to the share sheet", async () => {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://gpx.test/t/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve('shared')),
    };

    // A press lands on the item's label, inside the menu item.
    document
      .querySelector('[data-trip-track-share] span')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settle();

    expect(window.pwaShare.createShare).toHaveBeenCalledWith(
      `/trips/${UUID}/track-share/`,
      'tok'
    );
    expect(window.pwaShare.shareOrCopy).toHaveBeenCalledWith(
      'https://gpx.test/t/abc/'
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
      'https://x/trips/s/abc/'
    );
  });

  it('says a copied link in the status line under the title', async () => {
    window.pwaShare = {
      createShare: () => Promise.resolve('https://gpx.test/t/abc/'),
      shareOrCopy: () => Promise.resolve('copied'),
    };

    document.querySelector('[data-trip-track-share]').click();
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

    document.querySelector('[data-trip-track-share]').click();
    await settle();

    expect(window.pwaShare.shareOrCopy).not.toHaveBeenCalled();
    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe("That link couldn't be created. Try again.");
  });

  it('exports no revoke builder: Stop sharing is gone', () => {
    expect(core.revokeUrlFor).toBeUndefined();
  });
});
