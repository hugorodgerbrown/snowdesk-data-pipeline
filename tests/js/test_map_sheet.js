/*
 * tests/js/test_map_sheet.js — Vitest unit tests for static/js/map_sheet.js
 * (SNOW-608).
 *
 * The three pieces `favourites.js` and `report.js` used to implement twice:
 * the sheet's open/close/teardown cycle, the shared failure toast, and the
 * "can this device queue a mutation?" guard.
 *
 * `map_sheet.js` is a browser IIFE with no exports — importing it for side
 * effects publishes `window.MapSheet` and wires its two delegated
 * `document` listeners. Because those listeners are wired once at import
 * time, and `attach()` adds a further set per call, each test builds its
 * fixture fresh and attaches inside the test rather than in a shared
 * `beforeEach`; a stale controller left listening on `document` would
 * otherwise act on the next test's markup.
 *
 * The auto-dismiss timer is driven with Vitest's fake timers rather than a
 * real six-second wait.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/map_sheet.js';

/** The toast markup `includes/_toast.html` renders for `#map-sheet-toast`. */
const TOAST_HTML = `
  <div id="map-sheet-toast" role="alert" data-testid="toast" data-kind="warning"
       data-overlay data-overlay-hide="class"
       class="hidden fixed bottom-4">
    <span data-toast-body></span>
    <button type="button" data-action="dismiss" aria-label="Dismiss">×</button>
  </div>
`;

/**
 * Build a sheet fixture plus its trigger, and attach a controller to it.
 *
 * @param {{ triggerSelector?: string, onBeforeOpen?: function(): void }} [options]
 * @returns {{ sheet: HTMLElement, controller: any }}
 */
function attachSheet(options) {
  document.body.innerHTML = `
    <button id="sheet-trigger" type="button">open</button>
    <div id="map"><div id="map-canvas">map</div></div>
    <div id="outside">elsewhere</div>
    <div id="test-sheet" data-overlay hidden tabindex="-1"></div>
    ${TOAST_HTML}
  `;
  const sheet = document.getElementById('test-sheet');
  const controller = window.MapSheet.attach(
    sheet,
    options || { triggerSelector: '#sheet-trigger' },
  );
  return { sheet, controller };
}

beforeEach(() => {
  document.body.innerHTML = '';
  delete window.PlacePicker;
  delete window.pwaDb;
  delete window.pwaMutationQueue;
  delete window.pwaOverlayBounds;
});

afterEach(() => {
  vi.useRealTimers();
});

describe('attach — open', () => {
  it('reveals the sheet and moves focus to it', () => {
    const { sheet, controller } = attachSheet();

    controller.open();

    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(document.activeElement).toBe(sheet);
    expect(controller.isOpen()).toBe(true);
  });

  it('runs onBeforeOpen before the sheet is revealed', () => {
    let hiddenWhenCalled = null;
    const { sheet, controller } = attachSheet({
      triggerSelector: '#sheet-trigger',
      onBeforeOpen: () => {
        hiddenWhenCalled = sheet.hasAttribute('hidden');
      },
    });

    controller.open();

    // The shared registry uses this to close whatever else is open, so it
    // must land before the sheet is on screen, not after.
    expect(hiddenWhenCalled).toBe(true);
  });

  it('places the sheet inside the map area on the way in (SNOW-658)', () => {
    // The geometry itself belongs to static/js/map_overlay_bounds.js and is
    // covered in tests/js/test_map_overlay_sheet_position.js. What this
    // controller owns is making the call, once the sheet is unhidden — a
    // hidden element has no box, and the sheets it drives would otherwise
    // open over the season scrubber and the roundel column.
    const positionSheet = vi.fn();
    window.pwaOverlayBounds = { positionSheet };
    const { sheet, controller } = attachSheet();

    controller.open();

    expect(positionSheet).toHaveBeenCalledWith(sheet);
  });

  it('opens without the bounds module on the page', () => {
    // Every other page that includes a sheet surface loads it, but a missing
    // module must not stop the sheet opening — an unplaced sheet still falls
    // back to the partial's own corner.
    const { sheet, controller } = attachSheet();

    controller.open();

    expect(sheet.hasAttribute('hidden')).toBe(false);
  });
});

describe('attach — close and teardown', () => {
  it('hides the sheet, empties it and deactivates the place-picker', () => {
    const deactivate = vi.fn();
    window.PlacePicker = { deactivate };
    const { sheet, controller } = attachSheet();
    controller.open();
    sheet.innerHTML = '<p>form</p>';

    controller.close();

    expect(sheet.hasAttribute('hidden')).toBe(true);
    expect(sheet.innerHTML).toBe('');
    expect(deactivate).toHaveBeenCalledTimes(1);
  });

  it('runs the teardown on overlay:dismissed without re-hiding', () => {
    const deactivate = vi.fn();
    window.PlacePicker = { deactivate };
    const { sheet, controller } = attachSheet();
    controller.open();
    sheet.innerHTML = '<p>form</p>';

    // overlays.js has already hidden the element by the time it dispatches.
    sheet.setAttribute('hidden', '');
    sheet.dispatchEvent(
      new CustomEvent('overlay:dismissed', {
        bubbles: true,
        detail: { overlay: sheet },
      }),
    );

    expect(sheet.innerHTML).toBe('');
    expect(deactivate).toHaveBeenCalledTimes(1);
  });

  it('ignores an overlay:dismissed for a different overlay', () => {
    const { sheet, controller } = attachSheet();
    controller.open();
    sheet.innerHTML = '<p>form</p>';

    const other = document.getElementById('outside');
    other.dispatchEvent(
      new CustomEvent('overlay:dismissed', {
        bubbles: true,
        detail: { overlay: other },
      }),
    );

    expect(sheet.innerHTML).toBe('<p>form</p>');
  });

  it('closes on Escape only while open', () => {
    const { sheet, controller } = attachSheet();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(sheet.hasAttribute('hidden')).toBe(true);

    controller.open();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('ignores other keys', () => {
    const { sheet, controller } = attachSheet();
    controller.open();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));

    expect(sheet.hasAttribute('hidden')).toBe(false);
  });
});

describe('attach — click-outside', () => {
  /**
   * @param {string} id - Element to click.
   */
  function clickOn(id) {
    document
      .getElementById(id)
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
  }

  it('closes on a click elsewhere on the page', () => {
    const { sheet, controller } = attachSheet();
    controller.open();

    clickOn('outside');

    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('stays open for a click inside the sheet', () => {
    const { sheet, controller } = attachSheet();
    controller.open();
    sheet.innerHTML = '<button id="in-sheet" type="button">save</button>';

    clickOn('in-sheet');

    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('stays open when the click swaps the clicked node out of the sheet', () => {
    // The Today card's day menu: picking a day repaints the title, menu
    // and all, during the click, so the target is gone by the time the
    // click reaches the document.
    const { sheet, controller } = attachSheet();
    controller.open();
    sheet.innerHTML = '<span id="slot"><button id="pick" type="button">Tomorrow</button></span>';
    const pick = document.getElementById('pick');
    pick.addEventListener('click', () => {
      document.getElementById('slot').replaceChildren('Tomorrow Wed 2 Dec');
    });

    pick.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('stays open for a click on the map or the trigger', () => {
    const { sheet, controller } = attachSheet();
    controller.open();

    // The map: the user is panning to position a pin.
    clickOn('map-canvas');
    expect(sheet.hasAttribute('hidden')).toBe(false);

    // The trigger: its own handler owns the open, so treating this as an
    // outside click would close what was just opened.
    clickOn('sheet-trigger');
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('stays open for a row that opened it from another panel', () => {
    // The region sheet's resort row opens the resort sheet inside the
    // click; the same click must not then read as one outside it.
    const { sheet, controller } = attachSheet();
    document.getElementById('outside').innerHTML = `
      <a id="row" href="/resorts/nendaz/" data-panel-open="resort">Nendaz</a>
      <button id="back" type="button" data-panel-back>Back</button>`;
    controller.open();

    clickOn('row');
    expect(sheet.hasAttribute('hidden')).toBe(false);
    clickOn('back');
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('leaves the tab bar and the Saved tabs to their own scripts', () => {
    // SNOW-1476, SNOW-1479: a tab opens or swaps panels itself; read as an
    // outside click, it would close the panel it was about to swap from.
    const { sheet, controller } = attachSheet();
    document.getElementById('outside').innerHTML = `
      <button id="tab" type="button" data-app-tab="saved">Saved</button>
      <fieldset data-saved-tabs><input id="chip" type="radio"></fieldset>`;
    controller.open();

    clickOn('tab');
    expect(sheet.hasAttribute('hidden')).toBe(false);
    clickOn('chip');
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('stays open for a click on a file input outside it (SNOW-1734)', () => {
    // routes.js opens the native picker with a programmatic click on a
    // hidden file input outside the sheet; that click bubbles here and
    // must not close the sheet the upload's card will be written into.
    const { sheet, controller } = attachSheet();
    document.getElementById('outside').innerHTML = `
      <form hidden><input id="file-input" type="file"></form>
      <input id="text-input" type="text">`;
    controller.open();

    document.getElementById('file-input').click();
    expect(sheet.hasAttribute('hidden')).toBe(false);

    // Any other control outside still closes it.
    clickOn('text-input');
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  /** Put the four Saved roundels on the page. */
  function savedRoundels() {
    document.getElementById('outside').innerHTML = `
      <button id="favourite-add-btn" data-saved-choice="places" type="button"></button>
      <button id="route-add-btn" data-saved-choice="routes" type="button"></button>
      <button id="trips-btn" data-saved-choice="trips" type="button"></button>
      <button id="report-btn" data-saved-choice="observations" type="button"></button>
      <button id="map-custom-download-control" data-saved-choice="downloads" type="button"></button>
      <button id="map-saved-star" type="button"></button>`;
  }

  it('leaves every Saved rail button to a Saved sheet (SNOW-1518, SNOW-1520)', () => {
    // Each roundel opens or switches Saved itself (Trips over Places
    // switches after its click), and the star only unfolds the row.
    const { sheet, controller } = attachSheet({ triggerSelector: '#sheet-trigger', savedTab: true });
    savedRoundels();
    controller.open();

    for (const id of [
      'favourite-add-btn', 'route-add-btn', 'trips-btn', 'report-btn',
      'map-custom-download-control', 'map-saved-star',
    ]) {
      clickOn(id);
      expect(sheet.hasAttribute('hidden'), id).toBe(false);
    }
  });

  it('closes on a Saved roundel when it is not a Saved sheet', () => {
    const { sheet, controller } = attachSheet();
    savedRoundels();
    controller.open();

    clickOn('map-custom-download-control');

    expect(sheet.hasAttribute('hidden')).toBe(true);
  });
});

describe('a toast with an action (SNOW-1536)', () => {
  const ACTION_HTML = TOAST_HTML.replace(
    '<span data-toast-body></span>',
    '<span data-toast-body></span><button type="button" data-toast-action hidden></button>',
  );

  afterEach(() => {
    vi.useRealTimers();
  });

  it('labels and shows the button, and a press hides the toast and runs it once', () => {
    vi.useFakeTimers();
    document.body.innerHTML = ACTION_HTML;
    const toast = document.getElementById('map-sheet-toast');
    const button = toast.querySelector('[data-toast-action]');
    const onPress = vi.fn();

    window.MapSheet.toast('Start removed', { action: { label: 'Undo', onPress } });

    expect(button.hidden).toBe(false);
    expect(button.textContent).toBe('Undo');
    button.click();
    button.click();
    expect(onPress).toHaveBeenCalledTimes(1);
    expect(toast.classList.contains('hidden')).toBe(true);
  });

  it('hides the button again for the next message without one', () => {
    vi.useFakeTimers();
    document.body.innerHTML = ACTION_HTML;
    const toast = document.getElementById('map-sheet-toast');
    const onPress = vi.fn();

    window.MapSheet.toast('Start removed', { action: { label: 'Undo', onPress } });
    window.MapSheet.toast('Could not save this pin on this device.');

    const button = toast.querySelector('[data-toast-action]');
    expect(button.hidden).toBe(true);
    button.click();
    expect(onPress).not.toHaveBeenCalled();
  });
});

describe('toast', () => {
  it('reveals the shared toast with the message and hides it after 6s', () => {
    vi.useFakeTimers();
    document.body.innerHTML = TOAST_HTML;
    const toast = document.getElementById('map-sheet-toast');

    window.MapSheet.toast('Could not save this pin on this device.');

    expect(toast.classList.contains('hidden')).toBe(false);
    expect(toast.querySelector('[data-toast-body]').textContent).toBe(
      'Could not save this pin on this device.',
    );

    vi.advanceTimersByTime(5999);
    expect(toast.classList.contains('hidden')).toBe(false);
    vi.advanceTimersByTime(1);
    expect(toast.classList.contains('hidden')).toBe(true);
  });

  it('restarts the timer for a second message shown while the first is up', () => {
    vi.useFakeTimers();
    document.body.innerHTML = TOAST_HTML;
    const toast = document.getElementById('map-sheet-toast');

    window.MapSheet.toast('first');
    vi.advanceTimersByTime(5000);
    window.MapSheet.toast('second');

    // The second message gets its own full window — this is the case the
    // partial's own data-toast-timeout controller cannot cover, since a
    // text change fires no mutation it observes.
    vi.advanceTimersByTime(1000);
    expect(toast.classList.contains('hidden')).toBe(false);
    expect(toast.querySelector('[data-toast-body]').textContent).toBe('second');

    vi.advanceTimersByTime(5000);
    expect(toast.classList.contains('hidden')).toBe(true);
  });

  it('drops the pending timer when the toast is dismissed by hand', () => {
    vi.useFakeTimers();
    document.body.innerHTML = TOAST_HTML;
    const toast = document.getElementById('map-sheet-toast');

    window.MapSheet.toast('first');
    // overlays.js hides it and announces the dismissal.
    toast.classList.add('hidden');
    toast.dispatchEvent(
      new CustomEvent('overlay:dismissed', {
        bubbles: true,
        detail: { overlay: toast },
      }),
    );

    window.MapSheet.toast('second');
    vi.advanceTimersByTime(3000);

    // Without the cancel, the first message's timer would fire here and cut
    // the second message short.
    expect(toast.classList.contains('hidden')).toBe(false);
  });

  it('keeps a sticky message up with no timer, dropping an earlier one\'s (SNOW-1463)', () => {
    vi.useFakeTimers();
    document.body.innerHTML = TOAST_HTML;
    const toast = document.getElementById('map-sheet-toast');

    window.MapSheet.toast('first');
    vi.advanceTimersByTime(3000);
    window.MapSheet.toast('3D is running slowly here', { sticky: true });

    vi.advanceTimersByTime(60000);
    expect(toast.classList.contains('hidden')).toBe(false);
    expect(toast.querySelector('[data-toast-body]').textContent).toBe('3D is running slowly here');

    // The next ordinary message is timed as usual.
    window.MapSheet.toast('second');
    vi.advanceTimersByTime(6000);
    expect(toast.classList.contains('hidden')).toBe(true);
  });

  it('is a no-op when the partial is absent', () => {
    document.body.innerHTML = '<div id="test-sheet"></div>';

    expect(() => window.MapSheet.toast('nothing to show it in')).not.toThrow();
  });
});

describe('canQueueMutations', () => {
  it('is false with no mutation queue', () => {
    window.pwaDb = { isResetRequired: () => false };

    expect(window.MapSheet.canQueueMutations()).toBe(false);
  });

  it('is false with no IndexedDB wrapper', () => {
    window.pwaMutationQueue = { enqueue: vi.fn() };

    expect(window.MapSheet.canQueueMutations()).toBe(false);
  });

  it('is false in the terminal Reset-Required state', () => {
    window.pwaMutationQueue = { enqueue: vi.fn() };
    window.pwaDb = { isResetRequired: () => true };

    expect(window.MapSheet.canQueueMutations()).toBe(false);
  });

  it('is true when both are present and the DB is usable', () => {
    window.pwaMutationQueue = { enqueue: vi.fn() };
    window.pwaDb = { isResetRequired: () => false };

    expect(window.MapSheet.canQueueMutations()).toBe(true);
  });

  it('is true when the wrapper predates isResetRequired', () => {
    window.pwaMutationQueue = { enqueue: vi.fn() };
    window.pwaDb = {};

    expect(window.MapSheet.canQueueMutations()).toBe(true);
  });
});

// SNOW-1195: the calendar spares object sheets (the ones that declare
// detents), so attach() has to say which kind each sheet is.
describe('attach — registration', () => {
  afterEach(() => {
    delete window.pwaMapOverlays;
  });

  it.each([
    [true, 'data-detents="peek half full"'],
    [false, ''],
    // SNOW-1486: a Saved card declares detents and is not an object sheet.
    [false, 'data-detents="half,full" data-sheet-card'],
  ])('registers objectSheet %s for a sheet with %j', (expected, attrs) => {
    const register = vi.fn();
    window.pwaMapOverlays = { register };
    document.body.innerHTML = `<div id="object-sheet" ${attrs} hidden tabindex="-1"></div>`;

    window.MapSheet.attach(document.getElementById('object-sheet'), {});

    expect(register).toHaveBeenCalledWith(
      'object-sheet',
      expect.objectContaining({ objectSheet: expected }),
    );
  });
});

describe('the card top (Today and Saved share it)', () => {
  /**
   * Put the date row in, at a foot of `bottom` px, and say whether the
   * viewport is a phone (DESKTOP_QUERY unmatched).
   */
  function row(bottom, phone = true) {
    document.body.innerHTML = `
      <div id="map-utility-cluster"></div>
      <div id="card" data-overlay hidden tabindex="-1" data-sheet-card data-detents="half,full"></div>`;
    document.getElementById('map-utility-cluster').getBoundingClientRect = () => ({ bottom });
    window.matchMedia = vi.fn((q) => ({ matches: q.includes('min-width') ? !phone : false }));
  }

  afterEach(() => {
    delete window.matchMedia;
    document.documentElement.style.removeProperty('--map-sheet-top');
  });

  it('measures the date row foot, plus the gap, as a card opens on a phone', () => {
    row(108);
    window.MapSheet.attach(document.getElementById('card')).open();
    expect(document.documentElement.style.getPropertyValue('--map-sheet-top')).toBe('116px');
  });

  it('measures again on a resize', () => {
    row(108);
    window.MapSheet.attach(document.getElementById('card')).open();
    document.getElementById('map-utility-cluster').getBoundingClientRect = () => ({ bottom: 140 });
    window.dispatchEvent(new Event('resize'));
    expect(document.documentElement.style.getPropertyValue('--map-sheet-top')).toBe('148px');
  });

  it('leaves the CSS fallback off a phone', () => {
    row(108, false);
    document.documentElement.style.setProperty('--map-sheet-top', '99px');
    window.MapSheet.attach(document.getElementById('card')).open();
    expect(document.documentElement.style.getPropertyValue('--map-sheet-top')).toBe('');
  });
});

describe('who closed it (SNOW-1759)', () => {
  /** Attach, count the sheet's own word, and open it. */
  function watched() {
    const { sheet, controller } = attachSheet();
    const said = vi.fn();
    sheet.addEventListener('snowdesk:sheet-dismissed', said);
    controller.open();
    return { sheet, controller, said };
  }

  it('says so after Escape, and after the ×, with the sheet already torn down', () => {
    const { sheet, controller, said } = watched();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(said).toHaveBeenCalledTimes(1);
    controller.open();
    sheet.innerHTML = '<p>body</p>';
    said.mockImplementation(() => expect(sheet.innerHTML).toBe(''));
    sheet.setAttribute('hidden', '');
    document.dispatchEvent(new CustomEvent('overlay:dismissed', { detail: { overlay: sheet } }));
    expect(said).toHaveBeenCalledTimes(2);
  });

  it('says nothing when its owner or a tap outside closes it', () => {
    const { sheet, controller, said } = watched();
    controller.close();
    controller.open();
    document.getElementById('outside').click();
    expect(sheet.hasAttribute('hidden')).toBe(true);
    expect(said).not.toHaveBeenCalled();
  });
});
