/*
 * tests/js/test_route_draw_signed_out.js — a draft stamped with an account
 * survives a sign-out or an expired session (SNOW-1262).
 *
 * route_draw_core.js's draftState calls it 'hidden': someone's draft while
 * no one is signed in. It is neither destroyed nor shown nor overwritten —
 * only a DIFFERENT signed-in account discards it (test_route_draw_offline.js).
 * This file loads the real queue with no <meta name="pwa-user-id">, so the
 * principal is the anonymous null; even an acknowledgement for the draft's
 * key leaves it alone until its owner is back.
 *
 * SNOW-1761: a guest's own Save keeps the route on the device, through
 * window.pwaSavedRoutes, stubbed here and covered in test_device_routes.js.
 */

import { describe, expect, it, vi } from 'vitest';

const CREATE_URL = '/routes/drawn/';
const DRAFT_KEY = 'snowdesk.route-draft';
const POINTS = [[7, 46], [7, 46.001]];

document.body.innerHTML = `
  <div id="route-draw-sheet" hidden></div>
  <form id="route-draw-config" hidden data-preview-url="" data-create-url="${CREATE_URL}"
        data-signin-url="/signin/" data-save-eligible="true">
    <input name="csrfmiddlewaretoken" value="csrf-token">
  </form>
  <div id="route-draw-crosshair" hidden></div>
  <div id="map"></div>
  <template id="route-draw-template">
    <p data-route-draw-hint></p>
    <p data-route-draw-stats></p>
    <p data-route-draw-notice hidden></p>
    <button type="button" data-route-draw-undo>Undo</button>
    <button type="button" data-route-draw-add>Add point</button>
    <form data-route-draw-save>
      <input id="route-draw-name">
      <button type="submit" data-route-draw-submit>Save</button>
    </form>
    <button type="button" data-route-draw-clear>Start over</button>
  </template>`;

const STAMPED = JSON.stringify({
  v: 1, points: POINTS, name: 'Mont Fort', taps: [0, 1], key: 'k-1', sent: 'abc', principal: 'me',
});
localStorage.setItem(DRAFT_KEY, STAMPED);
await import('../../static/js/i18n_strings.js');
await import('../../static/js/db.js');
await window.pwaDb.put('meta:app', {
  key: 'mutations.ack:k-1',
  value: { kind: 'route-create', uuid: 'u', at: Date.now() },
});
await import('../../static/js/mutation_queue_core.js');
await import('../../static/js/mutation_queue.js');
await import('../../static/js/route_draw_core.js');
const toast = vi.fn();
const sheet = document.getElementById('route-draw-sheet');
let drawController = null;
window.MapSheet = {
  toast,
  attach: (el, options) => {
    let open = false;
    drawController = {
      open: () => {
        open = true;
        el.hidden = false;
      },
      close: () => {
        if (!open) return;
        open = false;
        el.hidden = true;
        options.onTeardown();
      },
      isOpen: () => open,
    };
    return drawController;
  },
};
const sources = new Map();
window.snowdeskMapState = {
  map: {
    getSource: (id) => sources.get(id) || null,
    addSource: (id) => sources.set(id, { setData: () => {} }),
    addLayer: () => {},
    removeLayer: () => {},
    removeSource: (id) => sources.delete(id),
    getStyle: () => ({ layers: [], sources: {} }),
    getContainer: () => document.getElementById('map'),
    on: () => {},
    off: () => {},
    getZoom: () => 10,
    getCenter: () => ({ lng: 7, lat: 46 }),
    unproject: () => ({ lng: 7, lat: 46 }),
  },
};
await import('../../static/js/route_draw.js');

const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

describe('drawing as a guest (SNOW-1753)', () => {
  it('starts without asking to sign in', async () => {
    const href = window.location.href;
    window.pwaRouteDraw.start();
    await settle();
    expect(sheet.hidden).toBe(false);
    expect(sheet.querySelector('[data-route-draw-add]')).not.toBeNull();
    expect(window.location.href).toBe(href);
    drawController.close();
  });
});

describe('a stamped draft with no one signed in', () => {
  it('is kept exactly as stored, through load and queue changes', async () => {
    await settle();
    document.dispatchEvent(new CustomEvent('pwa:mutation-queue-changed'));
    await settle();

    expect(localStorage.getItem(DRAFT_KEY)).toBe(STAMPED);
  });

  it('is not shown in draw mode, and drawing does not overwrite it', async () => {
    window.pwaRouteDraw.start();
    await settle();

    expect(sheet.querySelector('[data-route-draw-stats]').textContent).toBe('No points yet.');
    sheet.querySelector('#route-draw-name').value = 'Another';
    sheet.querySelector('#route-draw-name').dispatchEvent(new Event('input'));
    expect(localStorage.getItem(DRAFT_KEY)).toBe(STAMPED);
    drawController.close();
  });
});

describe('a guest\'s Save (SNOW-1761)', () => {
  /** Open draw mode on a guest's own two-point draft, and press Save. */
  async function save(answer, points = POINTS) {
    localStorage.setItem(DRAFT_KEY, JSON.stringify({ v: 1, points, name: 'Mine', taps: [0, 1], principal: null }));
    window.pwaSavedRoutes = { onDevice: () => true, saveLine: vi.fn(answer) };
    window.pwaRowFocus = { reveal: vi.fn() };
    toast.mockClear();
    window.pwaRouteDraw.start();
    await settle();
    sheet
      .querySelector('[data-route-draw-save]')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();
  }

  it('keeps the line on the device, clears the draft and shows it', async () => {
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    await save(async () => ({ status: 'saved', row: { id: 'r' }, told: true }));

    expect(window.pwaSavedRoutes.saveLine).toHaveBeenCalledWith(
      expect.objectContaining({ points: POINTS, name: 'Mine', bounds: [7, 46, 7, 46.001] }),
    );
    expect(JSON.parse(localStorage.getItem(DRAFT_KEY) || '{"points":[]}').points).toEqual([]);
    expect(sheet.hidden).toBe(true);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(window.pwaRowFocus.reveal).toHaveBeenCalledTimes(1);
    expect(toast).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', changed);
  });

  it('keeps a line no account would take as a draft, and says so', async () => {
    const long = [[7, 46], [7, 47]];
    await save(async () => ({ status: 'saved', row: { id: 'r' }, told: true }), long);

    expect(window.pwaSavedRoutes.saveLine).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith(expect.stringMatching(/too long/));
    expect(JSON.parse(localStorage.getItem(DRAFT_KEY)).points).toEqual(long);
    expect(sheet.hidden).toBe(false);
    drawController.close();
  });

  it.each([
    ['is full', async () => ({ status: 'full', row: null, told: false }), /limit/],
    ['refuses the write', async () => { throw new Error('private browsing'); }, /couldn't be saved/],
  ])('keeps the draft when the device %s', async (_when, answer, words) => {
    await save(answer);

    expect(toast).toHaveBeenCalledWith(expect.stringMatching(words));
    expect(JSON.parse(localStorage.getItem(DRAFT_KEY)).points).toEqual(POINTS);
    expect(sheet.hidden).toBe(false);
    drawController.close();
  });
});
