/*
 * tests/js/test_map_help_menu.js — Vitest unit tests for
 * static/js/map_help_menu.js (SNOW-1230).
 *
 * The "?" roundel opens a small menu now: show the welcome again, turn help
 * mode on, test 3D on this device (SNOW-1456), or go to the help pages. help mode hands the roundel's press to
 * this module as 'snowdesk:map-help-menu-requested'; these cases dispatch
 * that event directly and pin what each item asks for. SNOW-1486: on a
 * phone its header's × closes it, and so does a drag down on its handle
 * past the distance a Saved sheet closes at; a short one springs back.
 * SNOW-1771: with the phone's bar its Walkthrough opens map_help.js's tour.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

function buildFixture() {
  document.body.innerHTML = `
    <button id="map-help-toggle" type="button">?</button>
    <div id="map-help-menu" hidden>
     <div class="map-tour-offer-card">
      <div data-help-menu-drag>
        <div data-sheet-handle aria-hidden="true"></div>
        <span>Help</span>
        <button type="button" data-action="help-menu-close">×</button>
      </div>
      <button type="button" data-help-menu="welcome">Where to start</button>
      <button type="button" data-help-menu="tour">Walkthrough</button>
      <button type="button" data-help-menu="controls">Controls on the map</button>
      <button type="button" data-help-menu="help-mode">Map tour</button>
      <button type="button" data-help-menu="test-3d">Test 3D on this device</button>
      <button type="button" data-help-menu="relief-tuning">Tune the relief</button>
      <button type="button" data-help-menu="layer-tuning">Tune the overlays</button>
      <button type="button" data-help-menu="key">Map key</button>
      <a href="#help" data-help-menu="pages">Help pages</a>
     </div>
    </div>
    <button id="basemap-toggle" type="button">Layers</button>
  `;
}

const $ = (id) => document.getElementById(id);
const menu = () => $('map-help-menu');
const request = () => document.dispatchEvent(new CustomEvent('snowdesk:map-help-menu-requested'));

let added = [];
const realAdd = document.addEventListener.bind(document);

beforeEach(async () => {
  buildFixture();
  window.pwaTelemetry = { emit: vi.fn() };
  vi.resetModules();
  delete window.pwaMapOverlays;
  await import('../../static/js/map_overlay_exclusivity.js');
  document.addEventListener = (...args) => {
    added.push(args);
    realAdd(...args);
  };
  await import('../../static/js/map_help_menu.js');
  document.addEventListener = realAdd;
});

afterEach(() => {
  added.forEach((args) => document.removeEventListener(...args));
  added = [];
  delete window.pwaTelemetry;
});

describe('opening and closing', () => {
  it('is closed at first, and says what it controls', () => {
    expect(menu().hidden).toBe(true);
    expect($('map-help-toggle').getAttribute('aria-controls')).toBe('map-help-menu');
    expect($('map-help-toggle').getAttribute('aria-expanded')).toBe('false');
  });

  it('toggles on each press of the "?"', () => {
    request();
    expect(menu().hidden).toBe(false);
    expect($('map-help-toggle').getAttribute('aria-expanded')).toBe('true');
    request();
    expect(menu().hidden).toBe(true);
  });

  it('closes on its one header ×, and on Escape', () => {
    request();
    menu().querySelector('[data-action="help-menu-close"]').click();
    expect(menu().hidden).toBe(true);
    // SNOW-1523: the shared header's × is the only one, at every width, and
    // it hands focus back to the "?" that opened the menu.
    expect(menu().querySelectorAll('button[data-action="help-menu-close"]').length).toBe(1);
    expect(document.activeElement).toBe($('map-help-toggle'));

    request();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(menu().hidden).toBe(true);
  });

  it('fades in again on the next open after a switch skipped its fade', () => {
    request();
    const card = /** @type {HTMLElement} */ (menu().querySelector('.map-tour-offer-card'));
    card.style.animation = 'none';
    request();
    expect(card.style.animation).toBe('');
  });

  it('closes when another overlay opens', () => {
    request();
    window.pwaMapOverlays.opening('basemap-menu');
    expect(menu().hidden).toBe(true);
  });
});

// SNOW-1516: the menu is the "?"'s panel, so `aria-expanded` — what
// map.css inverts the roundel on — is true exactly while it is open.
describe("the roundel's open state (SNOW-1516)", () => {
  const expanded = () => $('map-help-toggle').getAttribute('aria-expanded');

  it('goes back to false on the menu\'s ×', () => {
    request();
    expect(expanded()).toBe('true');
    menu().querySelector('[data-action="help-menu-close"]').click();
    expect(expanded()).toBe('false');
  });

  it('goes back to false when another overlay opens', () => {
    request();
    window.pwaMapOverlays.opening('basemap-menu');
    expect(expanded()).toBe('false');
  });

  it('goes back to false once an item is chosen, help mode included', () => {
    request();
    menu().querySelector('[data-help-menu="help-mode"]').click();
    expect(expanded()).toBe('false');
  });
});

describe('the items', () => {
  it('"Where to start" asks for the first-visit card', () => {
    const welcome = vi.fn();
    document.addEventListener('snowdesk:map-welcome-requested', welcome);
    request();

    menu().querySelector('[data-help-menu="welcome"]').click();

    expect(welcome).toHaveBeenCalledTimes(1);
    expect(menu().hidden).toBe(true);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.help_menu.chosen', { choice: 'welcome' });
    document.removeEventListener('snowdesk:map-welcome-requested', welcome);
  });

  it('"Controls on the map" opens its card once the press has finished (SNOW-1756)', async () => {
    window.pwaPhoneGuide = { open: vi.fn() };
    request();

    menu().querySelector('[data-help-menu="controls"]').click();

    expect(menu().hidden).toBe(true);
    expect(window.pwaPhoneGuide.open).not.toHaveBeenCalled();
    await new Promise((r) => setTimeout(r, 0));
    expect(window.pwaPhoneGuide.open).toHaveBeenCalledWith('controls', 'menu');
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.help_menu.chosen', { choice: 'controls' });
    delete window.pwaPhoneGuide;
  });

  it('"Walkthrough" opens the walkthrough of the menus (SNOW-1771)', async () => {
    window.pwaMapHelp = { open: vi.fn(() => true), isOpen: () => false };
    window.pwaPhoneGuide = { open: vi.fn() };
    request();

    menu().querySelector('[data-help-menu="tour"]').click();

    expect(menu().hidden).toBe(true);
    await new Promise((r) => setTimeout(r, 0));
    expect(window.pwaMapHelp.open).toHaveBeenCalledOnce();
    expect(window.pwaMapHelp.open).toHaveBeenCalledWith('menu');
    expect(window.pwaPhoneGuide.open).not.toHaveBeenCalled();
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.help_menu.chosen', { choice: 'tour' });
    delete window.pwaMapHelp;
    delete window.pwaPhoneGuide;
  });

  it('"Map tour" asks for help mode', () => {
    const helpMode = vi.fn();
    document.addEventListener('snowdesk:map-help-mode-requested', helpMode);
    request();

    menu().querySelector('[data-help-menu="help-mode"]').click();

    expect(helpMode).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:map-help-mode-requested', helpMode);
  });

  it('"Test 3D on this device" asks for the 3D test\'s panel', () => {
    const test3d = vi.fn();
    document.addEventListener('snowdesk:map-3d-test-requested', test3d);
    request();

    menu().querySelector('[data-help-menu="test-3d"]').click();

    expect(test3d).toHaveBeenCalledTimes(1);
    expect(menu().hidden).toBe(true);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.help_menu.chosen', { choice: 'test-3d' });
    document.removeEventListener('snowdesk:map-3d-test-requested', test3d);
  });

  it('"Tune the relief" asks for the staff tuning panel', () => {
    const tune = vi.fn();
    document.addEventListener('snowdesk:map-relief-tuning-requested', tune);
    request();

    menu().querySelector('[data-help-menu="relief-tuning"]').click();

    expect(tune).toHaveBeenCalledTimes(1);
    expect(menu().hidden).toBe(true);
    document.removeEventListener('snowdesk:map-relief-tuning-requested', tune);
  });

  it('"Tune the overlays" asks for the staff overlay panel', () => {
    const tune = vi.fn();
    document.addEventListener('snowdesk:map-layer-tuning-requested', tune);
    request();

    menu().querySelector('[data-help-menu="layer-tuning"]').click();

    expect(tune).toHaveBeenCalledTimes(1);
    expect(menu().hidden).toBe(true);
    document.removeEventListener('snowdesk:map-layer-tuning-requested', tune);
  });

  it('the help pages link is recorded and closes the menu', () => {
    request();

    menu().querySelector('[data-help-menu="pages"]').click();

    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.help_menu.chosen', { choice: 'pages' });
    expect(menu().hidden).toBe(true);
  });
});

describe("the phone app's Help tab", () => {
  it('"Map key" opens the (i) card once the press has finished', async () => {
    window.pwaMapLegend = { open: vi.fn() };
    request();

    menu().querySelector('[data-help-menu="key"]').click();

    expect(menu().hidden).toBe(true);
    expect(window.pwaMapLegend.open).not.toHaveBeenCalled();
    await new Promise((r) => setTimeout(r, 0));
    expect(window.pwaMapLegend.open).toHaveBeenCalledTimes(1);
    delete window.pwaMapLegend;
  });

  it('opens and closes the menu through pwaMapHelpMenu', () => {
    window.pwaMapHelpMenu.open();
    expect(window.pwaMapHelpMenu.isOpen()).toBe(true);
    window.pwaMapHelpMenu.close();
    expect(menu().hidden).toBe(true);
  });
});

/**
 * Dispatch a pointer event jsdom delivers whether or not it implements
 * PointerEvent.
 *
 * @param {Element} target
 * @param {string} type
 * @param {number} clientY
 * @param {number} timeStamp
 */
function pointer(target, type, clientY, timeStamp) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperties(event, {
    clientY: { value: clientY },
    pointerId: { value: 1 },
    timeStamp: { value: timeStamp },
  });
  target.dispatchEvent(event);
}

describe('the phone card (SNOW-1486)', () => {
  // The drag is a phone's gesture: below 640px the header is the handle.
  let originalMatchMedia;
  beforeEach(() => {
    originalMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn((query) => ({ matches: query === '(max-width: 639.98px)' }));
  });
  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  /** Open the menu with its card 300 px tall. */
  function openAt300() {
    request();
    const card = menu().querySelector('.map-tour-offer-card');
    card.getBoundingClientRect = () => /** @type {DOMRect} */ ({ top: 400, bottom: 700, height: 300 });
    return { card, handle: menu().querySelector('[data-sheet-handle]') };
  }

  it("closes on the header's ×", () => {
    request();
    menu().querySelector('[data-action="help-menu-close"]').click();
    expect(menu().hidden).toBe(true);
  });

  it('closes on a drag down the handle past half its height', () => {
    const { card, handle } = openAt300();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 500, 500);
    expect(card.style.transform).toBe('translateY(100px)');
    pointer(handle, 'pointermove', 580, 1000);
    pointer(handle, 'pointerup', 580, 1000);
    expect(menu().hidden).toBe(true);
    expect(card.style.transform).toBe('');
  });

  it('holds the pointer from the handle press', () => {
    const { handle } = openAt300();
    const captured = vi.fn();
    handle.setPointerCapture = captured;
    pointer(handle, 'pointerdown', 400, 0);
    expect(captured).toHaveBeenCalledWith(1);
  });

  it('springs back from a short drag', () => {
    const { card, handle } = openAt300();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 440, 500);
    pointer(handle, 'pointermove', 480, 1000);
    pointer(handle, 'pointerup', 480, 1000);
    expect(menu().hidden).toBe(false);
    expect(card.style.transform).toBe('');
  });

  it('closes on a short fast flick down, as a sheet does', async () => {
    await import('../../static/js/sheet_detents_core.js');
    try {
      const { handle } = openAt300();
      pointer(handle, 'pointerdown', 400, 0);
      pointer(handle, 'pointermove', 410, 10);
      pointer(handle, 'pointermove', 500, 50);
      pointer(handle, 'pointerup', 500, 50);
      expect(menu().hidden).toBe(true);
    } finally {
      delete window.pwaSheetDetentsCore;
    }
  });

  it('takes no drag from 640px, where the header is no handle', () => {
    window.matchMedia = vi.fn(() => ({ matches: false }));
    const { card, handle } = openAt300();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 580, 500);
    expect(card.style.transform).toBe('');
    pointer(handle, 'pointerup', 580, 1000);
    expect(menu().hidden).toBe(false);
  });

  it('ignores a drag that starts on the menu rows', () => {
    openAt300();
    const row = menu().querySelector('[data-help-menu="welcome"]');
    pointer(row, 'pointerdown', 400, 0);
    pointer(row, 'pointermove', 700, 500);
    pointer(row, 'pointerup', 700, 500);
    expect(menu().hidden).toBe(false);
  });
});
