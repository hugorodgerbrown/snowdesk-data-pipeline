/*
 * tests/js/test_route_edit_sheet.js — Edit route on a phone is a form panel
 * (static/js/route_rail.js, route_edit.js and map_sheet.js together,
 * SNOW-1536; design rule 6).
 *
 * The route panel is an object sheet with detents. While its edit panel
 * shows, the sheet stands at half and is a form panel: a drag on the handle
 * neither moves it nor closes it (which would cancel the cut), and a tap on
 * the handle does not step it. Once the edit ends — Cancel here — the
 * sheet's detents are back: it returns to the detent it stood at, and a
 * drag down from the lowest closes it again.
 *
 * The real map_sheet.js binds the detents, so the drag is the one a phone
 * makes; test_route_edit.js covers the edit itself against a stub.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/sheet_detents_core.js';
import '../../static/js/map_sheet.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_profile.js';
import '../../static/js/route_edit_core.js';

const UUID = '11111111-2222-3333-4444-555555555555';
const NIL = '00000000-0000-0000-0000-000000000000';

const PROFILE = `
  <div class="relative">
    <svg data-route-rail-lane></svg>
    <div data-route-rail-readout hidden>
      <span data-route-rail-dot></span>
      <span data-route-rail-elevation></span>
      <span data-route-rail-distance></span>
    </div>
  </div>
  <div data-route-rail-ticks></div>`;

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden
             data-detents="peek,half,full" data-detent-initial="peek">
      <button type="button" data-sheet-handle aria-label="Resize panel"></button>
      <div data-row-renameable>
        <span data-row-label data-route-rail-name></span>
        <p data-route-rail-meta></p>
        <ul role="menu">
          <li data-route-rail-owner><button role="menuitem" data-route-rail-edit>Edit route</button></li>
          <li data-route-rail-owner data-route-rail-edited>
            <button role="menuitem" data-route-rail-restore>Restore original</button>
          </li>
        </ul>
        <div data-route-rail-claim hidden></div>
      </div>
      <div data-route-rail-body>${PROFILE}</div>
      <div data-route-edit hidden data-sheet-half="fit" data-sheet-fit
           data-route-edit-url-template="/routes/${NIL}/edit/"
           data-route-restore-url-template="/routes/${NIL}/restore/">
        <h2 data-route-edit-name></h2>
        <button type="button" data-route-edit-cancel>×</button>
        <input type="radio" name="route-edit-side" value="start" checked>
        <input type="radio" name="route-edit-side" value="end">
        <div data-sheet-no-drag>${PROFILE}</div>
        <span data-route-edit-hint>Drag the cut</span>
        <span data-route-edit-snap hidden><span data-route-edit-snap-text></span></span>
        <button type="button" data-action="route-edit-cancel">Cancel</button>
        <button type="button" data-action="route-edit-apply">Remove</button>
      </div>
    </section>
  </div>
`;

window.ResizeObserver = class {
  observe() {}

  disconnect() {}
};
window.pwaConnectivity = { isOnline: () => true };

await import('../../static/js/route_rail.js');
await import('../../static/js/route_edit.js');

const rail = /** @type {HTMLElement} */ (document.getElementById('route-rail'));
const handle = /** @type {HTMLElement} */ (rail.querySelector('[data-sheet-handle]'));
rail.getBoundingClientRect = () =>
  /** @type {DOMRect} */ ({ top: 368, bottom: 768, height: 400, left: 0, right: 0, width: 0 });

/** @returns {object} A 40-segment route over 1 km, climbing then descending. */
function feature() {
  const coordinates = Array.from({ length: 41 }, (_, i) => [
    7.4 + i * 0.000324,
    46.1,
    i <= 20 ? 1500 + i * 10 : 1700 - (i - 20) * 10,
  ]);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates },
    properties: {
      uuid: UUID,
      name: 'Mont Fort',
      distance_m: 1000,
      edited: false,
      slope: { points: [], angles: new Array(40).fill(20) },
      legs: [
        { i: 1, from: 0, to: 19, climbing: true },
        { i: 2, from: 20, to: 39, climbing: false },
      ],
    },
  };
}

/**
 * Drag the handle from one height to another, as a finger would.
 *
 * @param {number} from
 * @param {number} to
 */
function dragHandle(from, to) {
  for (const [type, y, t] of [
    ['pointerdown', from, 0],
    ['pointermove', to, 1000],
    ['pointerup', to, 1000],
  ]) {
    const event = new Event(/** @type {string} */ (type), { bubbles: true, cancelable: true });
    Object.defineProperties(event, {
      clientY: { value: y },
      pointerId: { value: 1 },
      timeStamp: { value: t },
    });
    handle.dispatchEvent(event);
  }
}

afterEach(() => {
  if (window.pwaRouteEdit.active()) window.pwaRouteEdit.cancel();
  window.pwaRouteRail.close();
  vi.restoreAllMocks();
});

describe('Edit route on a phone sheet', () => {
  it('is a form panel: no drag, no drag-to-close, no detent step', () => {
    window.pwaRouteRail.open(feature());
    expect(rail.getAttribute('data-detent')).toBe('peek');

    /** @type {HTMLElement} */ (rail.querySelector('[data-route-rail-edit]')).click();

    expect(window.pwaRouteEdit.active()).toBe(true);
    expect(rail.getAttribute('data-detent')).toBe('half');
    dragHandle(400, 790);
    expect(rail.hidden).toBe(false);
    expect(rail.getAttribute('data-detent')).toBe('half');
    expect(window.pwaRouteEdit.active()).toBe(true);
    handle.click();
    expect(rail.getAttribute('data-detent')).toBe('half');
  });

  it('gives the detents back when the edit ends', () => {
    window.pwaRouteRail.open(feature());
    /** @type {HTMLElement} */ (rail.querySelector('[data-route-rail-edit]')).click();

    /** @type {HTMLElement} */ (rail.querySelector('[data-action="route-edit-cancel"]')).click();

    expect(window.pwaRouteEdit.active()).toBe(false);
    // Back where it stood when Edit route opened.
    expect(rail.getAttribute('data-detent')).toBe('peek');
    handle.click();
    expect(rail.getAttribute('data-detent')).not.toBe('peek');
    // And a drag down from the lowest detent closes it again.
    window.pwaRouteRail.open(feature());
    dragHandle(400, 790);
    expect(rail.hidden).toBe(true);
  });
});
