/*
 * tests/js/test_route_rail_suunto.js — the route sheet's Download GPX and
 * Send to Suunto (static/js/route_rail.js; Hugo, 2026-12-09).
 *
 * Download GPX gets routes:gpx for the open route written onto its href.
 * Send to Suunto posts to suunto:send for the open route with the CSRF
 * token and HX-Request, and puts the toast the server answers into
 * #suunto-send-toast, where static/js/overlays.js arms its auto-dismiss:
 * through htmx's swap where htmx is loaded, by hand with `htmx:load`
 * announced where it is not. It is disabled while the send is in flight
 * and offline, and a failed send leaves it ready to try again. Both are
 * owner items: hidden for a pending share, an SAC tour not yet saved and
 * a trip.
 *
 * Its own suite because route_rail.js reads its menu once, at load: the
 * markup below is the hooks of templates/includes/_route_rail.html and
 * _route_rail_menu_items.html with both flags on and Suunto connected;
 * tests/public/test_route_rail.py holds the partials to them.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_profile.js';

const UUID = '11111111-2222-3333-4444-555555555555';
const NIL = '00000000-0000-0000-0000-000000000000';

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden
             data-route-plan-trip-url="/trips/new/"
             data-route-gpx-url-template="/routes/${NIL}/route.gpx"
             data-route-suunto-send-url-template="/suunto/partials/routes/${NIL}/send/">
      <h2 id="route-rail-eyebrow">Route</h2>
      <span data-route-rail-name></span>
      <p data-route-rail-meta></p>
      <div data-route-rail-actions>
        <ul role="menu">
          <li><button role="menuitem" data-route-rail-centre>Zoom to route</button></li>
          <li data-route-rail-owner aria-hidden="true"></li>
          <li data-route-rail-owner><a role="menuitem" data-route-rail-plan-trip>Plan a trip</a></li>
          <li data-route-rail-owner><button role="menuitem" data-route-rail-share>Share line</button></li>
          <li data-route-rail-owner data-route-rail-share-trip-item><button role="menuitem" data-route-rail-share-trip>Share trip</button></li>
          <li data-route-rail-owner><a role="menuitem" download data-route-rail-gpx>Download GPX</a></li>
          <li data-route-rail-owner><button type="button" role="menuitem" data-route-rail-suunto-send>Send to Suunto</button></li>
          <li data-route-rail-owner aria-hidden="true"></li>
          <li data-route-rail-owner><button role="menuitem" data-row-rename data-route-rename="">Rename</button></li>
          <li data-route-rail-owner><button role="menuitem" data-route-rail-delete>Delete</button></li>
        </ul>
      </div>
      <svg data-route-rail-lane></svg>
      <div data-route-rail-ticks></div>
      <form data-route-rail-csrf hidden>
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
      </form>
    </section>
  </div>
  <div id="suunto-send-toast" aria-live="polite"></div>
`;

window.ResizeObserver = class {
  observe() {}

  disconnect() {}
};

await import('../../static/js/overlays.js');
await import('../../static/js/route_rail.js');

const rail = document.getElementById('route-rail');
const slot = document.getElementById('suunto-send-toast');
const gpx = rail.querySelector('[data-route-rail-gpx]');
const send = rail.querySelector('[data-route-rail-suunto-send]');

// What suunto:send answers: the shared toast, already visible, timed.
const TOAST = '<div id="sent" data-overlay data-overlay-hide="class" data-toast-timeout="4000" class="flex">Sent to Suunto</div>';

/**
 * A short owned route's routes-GeoJSON feature.
 *
 * @param {object} [overrides] Properties replacing the defaults.
 * @returns {object}
 */
function feature(overrides = {}) {
  return {
    type: 'Feature',
    geometry: {
      type: 'LineString',
      coordinates: [[7.4, 46.1, 1500], [7.401, 46.1, 1550], [7.402, 46.1, 1600]],
    },
    properties: { uuid: UUID, name: 'Mont Fort', distance_m: 160, ...overrides },
  };
}

/** @returns {string[]} The menu items a reader can see, by their label. */
function visibleMenuItems() {
  return Array.from(rail.querySelectorAll('[role="menuitem"]'))
    .filter((item) => !item.closest('li').hidden)
    .map((item) => item.textContent.trim());
}

afterEach(() => {
  window.pwaRouteRail.close();
  slot.innerHTML = '';
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('the menu', () => {
  it('offers Download GPX and Send to Suunto after Share, before Rename', () => {
    window.pwaRouteRail.open(feature());

    expect(visibleMenuItems()).toEqual([
      'Zoom to route',
      'Plan a trip',
      'Share line',
      'Download GPX',
      'Send to Suunto',
      'Rename',
      'Delete',
    ]);
  });

  it('writes the open route onto Download GPX', () => {
    window.pwaRouteRail.open(feature());

    expect(gpx.getAttribute('href')).toBe(`/routes/${UUID}/route.gpx`);
    expect(gpx.hasAttribute('download')).toBe(true);
  });

  it('hides both for a pending share', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));

    expect(visibleMenuItems()).toEqual(['Zoom to route']);
  });

  it('hides both for an SAC tour not yet saved', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, tour: true, tour_uuid: 'abc' }));

    expect(visibleMenuItems()).toEqual(['Zoom to route']);
  });

  it("hides both on a trip's panel, even the organiser's", () => {
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      trip_kind: 'tour',
      urls: { plan: '/trips/new/?trip=t', share: '/trips/t/share/', gpx: '/trips/t/tour.gpx' },
    }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip', 'Share trip']);
  });
});

describe('Send to Suunto', () => {
  it('posts for the open route with the CSRF token and HX-Request', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, text: () => Promise.resolve(TOAST) });
    vi.stubGlobal('fetch', fetchMock);
    window.pwaRouteRail.open(feature());

    send.click();
    await vi.waitFor(() => expect(slot.querySelector('#sent')).not.toBeNull());

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`/suunto/partials/routes/${UUID}/send/`);
    expect(init.method).toBe('POST');
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(init.headers['HX-Request']).toBe('true');
  });

  it('puts the answer through htmx where htmx is loaded', async () => {
    const swap = vi.fn();
    vi.stubGlobal('htmx', { swap });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, text: () => Promise.resolve(TOAST) }));
    window.pwaRouteRail.open(feature());

    send.click();
    await vi.waitFor(() => expect(swap).toHaveBeenCalled());

    expect(swap).toHaveBeenCalledWith(slot, TOAST, expect.objectContaining({ swapStyle: 'innerHTML' }));
  });

  it('arms the toast it puts in by hand, which then dismisses itself', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, text: () => Promise.resolve(TOAST) }));
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    window.pwaRouteRail.open(feature());

    send.click();
    await vi.waitFor(() => expect(slot.querySelector('#sent')).not.toBeNull());
    const toastEl = slot.querySelector('#sent');
    expect(toastEl.classList.contains('hidden')).toBe(false);
    // Armed on htmx:load (static/js/overlays.js), so its timeout runs.
    vi.advanceTimersByTime(4000);

    expect(toastEl.classList.contains('hidden')).toBe(true);
  });

  it('is disabled while the send is in flight, and ready again after', async () => {
    let answer;
    vi.stubGlobal('fetch', vi.fn(() => new Promise((resolve) => { answer = resolve; })));
    window.pwaRouteRail.open(feature());

    send.click();
    expect(send.disabled).toBe(true);
    answer({ ok: true, status: 200, text: () => Promise.resolve(TOAST) });

    await vi.waitFor(() => expect(send.disabled).toBe(false));
  });

  it('says "Not sent" when the request fails, and can be tried again', async () => {
    const message = vi.fn();
    vi.stubGlobal('MapSheet', { toast: message });
    const fetchMock = vi.fn().mockRejectedValue(new Error('offline'));
    vi.stubGlobal('fetch', fetchMock);
    window.pwaRouteRail.open(feature());

    send.click();
    await vi.waitFor(() => expect(message).toHaveBeenCalledWith('Not sent. Try again.'));
    await vi.waitFor(() => expect(send.disabled).toBe(false));
    send.click();

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('is disabled offline, and posts nothing', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('pwaConnectivity', { isOnline: () => false });
    window.pwaRouteRail.open(feature());

    expect(send.disabled).toBe(true);
    send.click();

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
