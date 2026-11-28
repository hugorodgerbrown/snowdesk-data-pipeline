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
 * SNOW-1572 adds the track's pair: Share track mints from its own template,
 * hands the Explorer's link to the same sheet and shows the trip page's
 * "Shared track" line; Stop sharing the track posts to its own template and
 * reloads; and the trip's own Share is untouched by either.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/trip_share.js';

const core = self.pwaTripShareCore;

const UUID = '11111111-2222-3333-4444-555555555555';
const SHARE_TEMPLATE = '/trips/__UUID__/share/';
const REVOKE_TEMPLATE = '/trips/__UUID__/share/revoke/';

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

describe('revokeUrlFor', () => {
  it('substitutes into its own template, not the share one', () => {
    // Separate templates rather than one plus a suffix: the two paths are
    // reversed independently server-side, so appending "revoke/" here
    // would be this module inventing a URL shape.
    expect(core.revokeUrlFor(REVOKE_TEMPLATE, UUID)).toBe(
      `/trips/${UUID}/share/revoke/`
    );
  });

  it('returns an empty string when either half is missing', () => {
    expect(core.revokeUrlFor('', UUID)).toBe('');
    expect(core.revokeUrlFor(REVOKE_TEMPLATE, '')).toBe('');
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


describe("a recorded trip's Share track (SNOW-1572)", () => {
  const TRACK_TEMPLATE = '/trips/__UUID__/track-share/';
  const TRACK_REVOKE_TEMPLATE = '/trips/__UUID__/track-share/revoke/';

  /** The trip page's root, its Share menu and its hidden track line. */
  const PAGE = `
    <div data-trip-share-url="${SHARE_TEMPLATE}"
         data-trip-share-revoke-url="${REVOKE_TEMPLATE}"
         data-trip-track-share-url="${TRACK_TEMPLATE}"
         data-trip-track-share-revoke-url="${TRACK_REVOKE_TEMPLATE}">
      <input name="csrfmiddlewaretoken" value="tok">
      <button data-trip-share="${UUID}">Share trip</button>
      <button data-trip-track-share="${UUID}">Share track</button>
      <p data-testid="trip-share-state" hidden></p>
    </div>
    <div data-trip-track-share-state hidden>
      <button data-trip-track-share-revoke="${UUID}">Stop sharing the track</button>
    </div>`;

  /** Let a click's promise chain settle. */
  async function settle() {
    for (let turn = 0; turn < 4; turn += 1) await Promise.resolve();
  }

  beforeEach(() => {
    document.body.innerHTML = PAGE;
  });

  it("mints the track's link and hands it to the share sheet", async () => {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://gpx.test/t/abc/')),
      shareOrCopy: vi.fn(() => Promise.resolve('shared')),
    };

    document.querySelector('[data-trip-track-share]').click();
    await settle();

    expect(window.pwaShare.createShare).toHaveBeenCalledWith(
      `/trips/${UUID}/track-share/`,
      'tok'
    );
    expect(window.pwaShare.shareOrCopy).toHaveBeenCalledWith(
      'https://gpx.test/t/abc/'
    );
  });

  it('shows the "Shared track" line once the link exists', async () => {
    window.pwaShare = {
      createShare: () => Promise.resolve('https://gpx.test/t/abc/'),
      shareOrCopy: () => Promise.resolve('copied'),
    };

    document.querySelector('[data-trip-track-share]').click();
    await settle();

    expect(document.querySelector('[data-trip-track-share-state]').hidden).toBe(
      false
    );
    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe('Link copied.');
  });

  it('keeps the line hidden when the link could not be made', async () => {
    window.pwaShare = {
      createShare: () => Promise.reject(new Error('offline')),
      shareOrCopy: vi.fn(),
    };

    document.querySelector('[data-trip-track-share]').click();
    await settle();

    expect(document.querySelector('[data-trip-track-share-state]').hidden).toBe(
      true
    );
    expect(
      document.querySelector('[data-testid="trip-share-state"]').textContent
    ).toBe("That link couldn't be created. Try again.");
  });

  it("leaves Share trip on the trip's own link", async () => {
    window.pwaShare = {
      createShare: vi.fn(() => Promise.resolve('https://x/trips/s/abc/')),
      shareOrCopy: () => Promise.resolve('shared'),
    };

    document.querySelector('[data-trip-share]').click();
    await settle();

    expect(window.pwaShare.createShare).toHaveBeenCalledTimes(1);
    expect(window.pwaShare.createShare).toHaveBeenCalledWith(
      `/trips/${UUID}/share/`,
      'tok'
    );
    expect(document.querySelector('[data-trip-track-share-state]').hidden).toBe(
      true
    );
  });

  it("Stop sharing the track posts to the track's revoke and reloads", async () => {
    const fetchMock = vi.fn(() => Promise.resolve({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    const reload = vi.fn();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...window.location, reload },
    });

    document.querySelector('[data-trip-track-share-revoke]').click();
    await settle();

    expect(fetchMock).toHaveBeenCalledWith(
      `/trips/${UUID}/track-share/revoke/`,
      expect.objectContaining({ method: 'POST' })
    );
    expect(reload).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});
