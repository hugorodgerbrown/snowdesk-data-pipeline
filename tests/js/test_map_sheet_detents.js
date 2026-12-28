/*
 * tests/js/test_map_sheet_detents.js — the phone detents map_sheet.js binds
 * to a sheet that declares them (SNOW-1097).
 *
 * The rules (nearest detent, flick, close threshold) are covered in
 * test_sheet_detents_core.js; this file covers the binding: a sheet opens at
 * its initial detent, the handle steps through the declared detents, a drag
 * settles or closes, the handle survives a content swap, content can narrow
 * the detents in force (`data-sheet-detents`), the map camera is padded
 * (and not while it is moving), the root is marked while the sheet is open,
 * nothing publishes a lift for the furniture (it is covered, not moved), and
 * a sheet with no detents is left exactly as it was, and half and full fit
 * their content (SNOW-1099).
 *
 * jsdom lays nothing out, so every height the binding reads is stubbed on
 * the element (`getBoundingClientRect`) and jsdom's own `innerHeight` (768)
 * stands in for the phone's. `matchMedia` is absent in jsdom, which the
 * binding reads as a phone — the only width at which detents do anything.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/sheet_detents_core.js';
import '../../static/js/map_sheet.js';

/**
 * Build a sheet fixture and attach a controller to it.
 *
 * @param {string|null} detents The `data-detents` value, or null for none.
 * @param {string} [initial]
 * @returns {{ sheet: HTMLElement, handle: HTMLElement|null, controller: any }}
 */
function attachSheet(detents, initial = '') {
  const attrs = detents ? `data-detents="${detents}" data-detent-initial="${initial}"` : '';
  const handle = detents ? '<button type="button" data-sheet-handle aria-label="Resize panel"></button>' : '';
  document.body.innerHTML = `
    <div id="map"></div>
    <div id="test-sheet" data-overlay hidden tabindex="-1" ${attrs}>${handle}</div>
  `;
  const sheet = /** @type {HTMLElement} */ (document.getElementById('test-sheet'));
  stubHeight(sheet, 400);
  const controller = window.MapSheet.attach(sheet);
  return { sheet, handle: sheet.querySelector('[data-sheet-handle]'), controller };
}

/**
 * Pretend the sheet is `height` px tall, docked at the viewport's foot.
 *
 * @param {HTMLElement} el
 * @param {number} height
 */
function stubHeight(el, height) {
  el.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ top: 768 - height, bottom: 768, height, left: 0, right: 0, width: 0 });
}

/**
 * Dispatch a pointer event jsdom will deliver whether or not it implements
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

beforeEach(() => {
  document.body.innerHTML = '';
  document.documentElement.style.removeProperty('--map-sheet-lift');
  delete globalThis.MAP;
});

afterEach(() => {
  delete globalThis.MAP;
});

describe('opening', () => {
  it('rests at the initial detent', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('re-reads the initial detent at every open', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'peek');
    sheet.setAttribute('data-detent-initial', 'half');
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('rests at the lowest declared detent with no initial', () => {
    const { sheet, controller } = attachSheet('half,full');
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('gives every sheet the one shared peek height', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'peek');
    const summary = document.createElement('div');
    summary.setAttribute('data-sheet-peek', '');
    summary.getBoundingClientRect = () => /** @type {DOMRect} */ ({ bottom: 768 - 400 + 90 });
    sheet.appendChild(summary);
    controller.open();
    // jsdom reads no CSS token, so the 92 px fallback (the title row) stands
    // for --map-sheet-peek; what the sheet holds no longer moves it.
    expect(sheet.style.getPropertyValue('--sheet-peek-height')).toBe('92px');
  });

  it('leaves a sheet with no detents untouched', () => {
    const { sheet, controller } = attachSheet(null);
    controller.open();
    expect(sheet.hasAttribute('data-detent')).toBe(false);
    expect(window.MapSheet.bindDetents(sheet)).toBeNull();
  });
});

describe('the handle', () => {
  it('steps up through the declared detents and wraps', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'peek');
    controller.open();
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });

  // SNOW-1524: a sheet opened from the map starts at half, so the first
  // press goes to full, then peek, then half again.
  it('from half, the opening detent, cycles full → peek → half', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a tap on a draggable header steps up too (2026-10-19)', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'peek');
    controller.open();
    const header = document.createElement('div');
    header.setAttribute('data-sheet-drag', '');
    header.innerHTML = '<span>Region name</span><button type="button">Pin</button>';
    sheet.appendChild(header);
    /** @type {HTMLElement} */ (header.querySelector('span')).click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    // A control in the header keeps its own press.
    /** @type {HTMLElement} */ (header.querySelector('button')).click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a tap on content outside a draggable header does nothing', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'peek');
    controller.open();
    const body = document.createElement('p');
    sheet.appendChild(body);
    body.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });

  it('is put back after a content swap removes it', async () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'peek');
    controller.open();
    sheet.innerHTML = '<p>new content</p>';
    await Promise.resolve();
    expect(sheet.firstElementChild?.hasAttribute('data-sheet-handle')).toBe(true);
    expect(sheet.textContent).toContain('new content');
  });
});

describe('a reserved detent (2026-10-31)', () => {
  /** @returns {ReturnType<typeof attachSheet>} */
  function reservedSheet() {
    const attached = attachSheet('peek,half,full', 'half');
    attached.sheet.setAttribute('data-detents-reserved', 'full');
    attached.controller.open();
    return attached;
  }

  it('is never reached by the handle, which steps peek and half', () => {
    const { sheet, handle } = reservedSheet();
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });

  it('is never reached by a drag up, which stops at half', () => {
    const { sheet, handle } = reservedSheet();
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 350, 500);
    pointer(handle, 'pointermove', 200, 1000);
    pointer(handle, 'pointerup', 200, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('is opened by the content’s own set, and a tap steps back down', () => {
    // The route panel binds its own detents and drives them (route_rail.js).
    document.body.innerHTML = `
      <div id="map"></div>
      <section id="rail" data-detents="peek,half,full" data-detents-reserved="full"
               data-detent-initial="half"><button type="button" data-sheet-handle></button></section>
    `;
    const sheet = /** @type {HTMLElement} */ (document.getElementById('rail'));
    stubHeight(sheet, 400);
    const detents = window.MapSheet.bindDetents(sheet);
    const handle = /** @type {HTMLElement} */ (sheet.querySelector('[data-sheet-handle]'));
    detents.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    detents.set('full');
    expect(sheet.getAttribute('data-detent')).toBe('full');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });
});

describe('dragging', () => {
  it('settles a drag up one detent above where it began', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    // From half, a slow 300 px drag up: one detent up, full.
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 350, 500);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
    pointer(handle, 'pointermove', 200, 1000);
    pointer(handle, 'pointerup', 200, 1000);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  // SNOW-1524: the next detent in the drag's direction, from the start.
  it('steps a short slow drag up from half to full, not back to half', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 470, 1000);
    pointer(handle, 'pointerup', 470, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('steps a short slow drag down from half to peek', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 530, 1000);
    pointer(handle, 'pointerup', 530, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('peek');
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('steps a drag down from full one detent, not to the close', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'full');
    controller.open();
    pointer(handle, 'pointerdown', 100, 0);
    pointer(handle, 'pointermove', 700, 1000);
    pointer(handle, 'pointerup', 700, 1000);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('closes on a drag down from peek, the lowest detent', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'peek');
    controller.open();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 790, 1000);
    pointer(handle, 'pointerup', 790, 1000);
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('does not drag or close while a shown task marks it fit (SNOW-1536)', () => {
    const { sheet, handle, controller } = attachSheet('half,full', 'half');
    const task = document.createElement('div');
    task.setAttribute('data-sheet-fit', '');
    sheet.appendChild(task);
    controller.open();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 700, 500);
    pointer(handle, 'pointerup', 700, 500);
    expect(sheet.hasAttribute('hidden')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');

    // Hidden, the task is no longer the sheet's: the drag closes again.
    task.hidden = true;
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 700, 500);
    pointer(handle, 'pointerup', 700, 500);
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('closes the sheet on a drag below the lowest detent', () => {
    const { sheet, handle, controller } = attachSheet('half,full', 'half');
    // SNOW-1759: the reader closed it, and the sheet says so.
    let said = 0;
    sheet.addEventListener('snowdesk:sheet-dismissed', () => { said += 1; });
    controller.open();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 700, 500);
    pointer(handle, 'pointerup', 700, 500);
    expect(sheet.hasAttribute('hidden')).toBe(true);
    expect(sheet.hasAttribute('data-detent')).toBe(false);
    expect(said).toBe(1);
  });

  it('does not also step the detent from the click a drag ends with', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    // A short drag up steps half to full (SNOW-1524); the click it ends
    // with would wrap full to peek, and must not.
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 480, 500);
    pointer(handle, 'pointerup', 480, 500);
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('leaves the handle live after a drag by a header', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    const header = document.createElement('div');
    header.setAttribute('data-sheet-drag', '');
    sheet.appendChild(header);
    pointer(header, 'pointerdown', 500, 0);
    pointer(header, 'pointermove', 480, 500);
    pointer(header, 'pointerup', 480, 500);
    expect(sheet.getAttribute('data-detent')).toBe('full');
    pointer(handle, 'pointerdown', 300, 2000);
    pointer(handle, 'pointerup', 300, 2000);
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });

  it('does not step the detent from the click a header drag ends with', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    const header = document.createElement('div');
    header.setAttribute('data-sheet-drag', '');
    sheet.appendChild(header);
    pointer(header, 'pointerdown', 500, 0);
    pointer(header, 'pointermove', 480, 500);
    pointer(header, 'pointerup', 480, 500);
    header.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('ignores a pointer that never moves past the slop', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 498, 10);
    pointer(handle, 'pointerup', 498, 10);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });
});

/**
 * Dispatch a pointer event with both axes and a pointer type, as a finger
 * on the sheet's body sends it.
 *
 * @param {Element} target
 * @param {string} type
 * @param {{ x?: number, y: number, t: number, kind?: string }} at
 */
function finger(target, type, { x = 100, y, t, kind = 'touch' }) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperties(event, {
    clientX: { value: x },
    clientY: { value: y },
    pointerId: { value: 1 },
    pointerType: { value: kind },
    timeStamp: { value: t },
  });
  target.dispatchEvent(event);
}

/**
 * Dispatch a cancelable touchmove at one point.
 *
 * @param {Element} target
 * @param {number} x
 * @param {number} y
 * @returns {Event}
 */
function touchmove(target, x, y) {
  const event = new Event('touchmove', { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'touches', { value: [{ clientX: x, clientY: y }] });
  target.dispatchEvent(event);
  return event;
}

/**
 * Make an element a scroller of `content` px in a `box` px window,
 * scrolled to `top`.
 *
 * @param {HTMLElement} el
 * @param {{ box: number, content: number, top: number }} size
 */
function stubScroller(el, { box, content, top }) {
  el.style.overflowY = 'auto';
  Object.defineProperty(el, 'clientHeight', { configurable: true, value: box });
  Object.defineProperty(el, 'scrollHeight', { configurable: true, value: content });
  el.scrollTop = top;
  Object.defineProperty(el, 'scrollTop', { configurable: true, writable: true, value: top });
}

describe('dragging by the body (Hugo, 25 Oct 2026)', () => {
  /**
   * @param {string} detents
   * @param {string} initial
   */
  function withBody(detents, initial) {
    const fixture = attachSheet(detents, initial);
    const body = document.createElement('p');
    body.textContent = 'Danger level 3';
    fixture.sheet.appendChild(body);
    fixture.controller.open();
    return { ...fixture, body };
  }

  it('a swipe up anywhere on the body grows the sheet', () => {
    const { sheet, body } = withBody('peek,half,full', 'half');
    finger(body, 'pointerdown', { y: 500, t: 0 });
    finger(body, 'pointermove', { y: 350, t: 500 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
    finger(body, 'pointermove', { y: 200, t: 1000 });
    finger(body, 'pointerup', { y: 200, t: 1000 });
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('a swipe down on the body closes from the lowest detent', () => {
    const { sheet, body } = withBody('half,full', 'half');
    finger(body, 'pointerdown', { y: 400, t: 0 });
    finger(body, 'pointermove', { y: 700, t: 500 });
    finger(body, 'pointerup', { y: 700, t: 500 });
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('waits for more than the handle’s slop before deciding', () => {
    const { sheet, body } = withBody('peek,half,full', 'half');
    finger(body, 'pointerdown', { y: 500, t: 0 });
    finger(body, 'pointermove', { y: 494, t: 10 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
  });

  it('leaves a sideways swipe to the content', () => {
    const { sheet, body } = withBody('peek,half,full', 'half');
    finger(body, 'pointerdown', { x: 100, y: 500, t: 0 });
    finger(body, 'pointermove', { x: 160, y: 480, t: 100 });
    finger(body, 'pointermove', { x: 220, y: 300, t: 200 });
    finger(body, 'pointerup', { x: 220, y: 300, t: 200 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a mouse does not drag by the body', () => {
    const { sheet, body } = withBody('peek,half,full', 'half');
    finger(body, 'pointerdown', { y: 500, t: 0, kind: 'mouse' });
    finger(body, 'pointermove', { y: 300, t: 100, kind: 'mouse' });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
  });

  it('a field, or content marked data-sheet-no-drag, keeps its press', () => {
    const { sheet } = withBody('peek,half,full', 'half');
    const field = document.createElement('input');
    const track = document.createElement('div');
    track.setAttribute('data-sheet-no-drag', '');
    track.appendChild(document.createElement('span'));
    sheet.append(field, track);
    for (const target of [field, /** @type {Element} */ (track.firstChild)]) {
      finger(target, 'pointerdown', { y: 500, t: 0 });
      finger(target, 'pointermove', { y: 300, t: 100 });
      expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
      finger(target, 'pointerup', { y: 300, t: 100 });
    }
  });

  it('at full, content scrolled down scrolls rather than drags', () => {
    const { sheet, body } = withBody('peek,half,full', 'full');
    stubScroller(sheet, { box: 600, content: 1200, top: 120 });
    finger(body, 'pointerdown', { y: 300, t: 0 });
    finger(body, 'pointermove', { y: 500, t: 100 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
  });

  it('at full, a pull down from the top of the scroll takes the sheet down', () => {
    const { sheet, body } = withBody('peek,half,full', 'full');
    stubScroller(sheet, { box: 600, content: 1200, top: 0 });
    finger(body, 'pointerdown', { y: 300, t: 0 });
    // The pull is cancelled before the slop, so no overscroll starts.
    expect(touchmove(body, 100, 304).defaultPrevented).toBe(true);
    finger(body, 'pointermove', { y: 400, t: 500 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
    expect(touchmove(body, 100, 400).defaultPrevented).toBe(true);
    finger(body, 'pointermove', { y: 450, t: 1000 });
    finger(body, 'pointerup', { y: 450, t: 1000 });
    expect(sheet.getAttribute('data-detent')).not.toBe('full');
  });

  it('at full, a push up over more content scrolls it', () => {
    const { sheet, body } = withBody('peek,half,full', 'full');
    stubScroller(sheet, { box: 600, content: 1200, top: 0 });
    finger(body, 'pointerdown', { y: 500, t: 0 });
    expect(touchmove(body, 100, 496).defaultPrevented).toBe(false);
    finger(body, 'pointermove', { y: 400, t: 100 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(touchmove(body, 100, 400).defaultPrevented).toBe(false);
  });

  it('a drag that lifts over a link does not follow it', () => {
    const { sheet } = withBody('peek,half,full', 'half');
    const link = document.createElement('a');
    link.href = '#resort';
    sheet.appendChild(link);
    const followed = vi.fn();
    link.addEventListener('click', followed);
    finger(link, 'pointerdown', { y: 500, t: 0 });
    finger(link, 'pointermove', { y: 300, t: 100 });
    finger(link, 'pointerup', { y: 300, t: 100 });
    link.click();
    expect(followed).not.toHaveBeenCalled();
    // The next tap is a tap.
    link.click();
    expect(followed).toHaveBeenCalledTimes(1);
  });

  it('a tap on a link in the body still follows it', () => {
    const { sheet } = withBody('peek,half,full', 'half');
    const link = document.createElement('a');
    link.href = '#resort';
    sheet.appendChild(link);
    const followed = vi.fn();
    link.addEventListener('click', followed);
    finger(link, 'pointerdown', { y: 500, t: 0 });
    finger(link, 'pointerup', { y: 500, t: 50 });
    link.click();
    expect(followed).toHaveBeenCalledTimes(1);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });
});

describe('Saved › Downloads, a card that scrolls its own list (SNOW-1518)', () => {
  /**
   * The Downloads shape: the Saved header's two drag rows (the star,
   * "Saved" and ×, then the tabs, + and "…"), over an inner
   * `[data-panel-scroll]` list, the sheet itself not scrolling
   * (`scroll_body`).
   */
  function withDownloads() {
    const fixture = attachSheet('peek,half,full', 'half');
    fixture.sheet.insertAdjacentHTML(
      'beforeend',
      `<div data-sheet-drag>
         <div><span data-title>Saved</span><button type="button" data-action="dismiss">×</button></div>
         <div data-sheet-drag data-saved-tab-row>
           <fieldset data-saved-tabs><label><input type="radio" name="saved-tab" value="downloads" checked></label></fieldset>
           <button type="button" data-panel-add>+</button>
         </div>
       </div>
       <div data-panel-scroll><p data-row>Verbier</p></div>`,
    );
    fixture.controller.open();
    const q = (/** @type {string} */ sel) => /** @type {HTMLElement} */ (fixture.sheet.querySelector(sel));
    return {
      ...fixture,
      title: q('[data-title]'),
      tabRow: q('[data-saved-tab-row]'),
      plus: q('[data-panel-add]'),
      list: q('[data-panel-scroll]'),
      row: q('[data-row]'),
    };
  }

  it('opens at half, the card the other Saved tabs open at', () => {
    const { sheet } = withDownloads();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a tap on the title row steps up; the + keeps its press', () => {
    const { sheet, title, plus } = withDownloads();
    plus.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    title.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('drags by the tab row, as by the handle', () => {
    const { sheet, tabRow } = withDownloads();
    pointer(tabRow, 'pointerdown', 500, 0);
    pointer(tabRow, 'pointermove', 300, 500);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
    pointer(tabRow, 'pointermove', 200, 1000);
    pointer(tabRow, 'pointerup', 200, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('at full, its list scrolled down scrolls rather than drags', () => {
    const { sheet, list, row, handle } = withDownloads();
    /** @type {HTMLElement} */ (handle).click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
    stubScroller(list, { box: 400, content: 1200, top: 200 });
    finger(row, 'pointerdown', { y: 300, t: 0 });
    finger(row, 'pointermove', { y: 500, t: 100 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
  });

  it('at full, a pull down from the top of its list takes the sheet down', () => {
    const { sheet, list, row, handle } = withDownloads();
    /** @type {HTMLElement} */ (handle).click();
    stubScroller(list, { box: 400, content: 1200, top: 0 });
    finger(row, 'pointerdown', { y: 300, t: 0 });
    finger(row, 'pointermove', { y: 400, t: 500 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
    finger(row, 'pointermove', { y: 450, t: 1000 });
    finger(row, 'pointerup', { y: 450, t: 1000 });
    expect(sheet.getAttribute('data-detent')).not.toBe('full');
  });
});

describe('the map around the sheet', () => {
  it('pads the camera by the sheet height and marks the root, then clears both', () => {
    const jumpTo = vi.fn();
    const listeners = { moveend: [] };
    let padding = { top: 0, bottom: 0, left: 0, right: 0 };
    globalThis.MAP = {
      getPadding: () => padding,
      setPadding: (next) => {
        padding = next;
      },
      getContainer: () => ({ clientWidth: 400, clientHeight: 768 }),
      unproject: ([x, y]) => ({ x, y }),
      on: (name, fn) => listeners[name].push(fn),
      jumpTo: (options) => {
        jumpTo(options);
        padding = options.padding;
      },
    };
    const { controller } = attachSheet('peek,half,full', 'half');
    controller.open();

    // Half is 384 px of jsdom's 768, docked flush to the foot.
    expect(jumpTo).toHaveBeenCalledWith({
      center: { x: 200, y: 192 },
      padding: { top: 0, left: 0, right: 0, bottom: 384 },
    });
    // The furniture is covered, not moved: nothing publishes a lift.
    expect(document.documentElement.style.getPropertyValue('--map-sheet-lift')).toBe('');

    // A fit that brings its own padding is undone when the camera rests.
    padding = { top: 60, left: 40, right: 40, bottom: 40 };
    listeners.moveend.forEach((fn) => fn());
    expect(padding.bottom).toBe(384);

    expect(document.documentElement.getAttribute('data-map-sheet')).toBe('half');

    controller.close();
    expect(padding.bottom).toBe(0);
    expect(document.documentElement.hasAttribute('data-map-sheet')).toBe(false);
  });
});

describe('two sheets on one map (2026-10-19)', () => {
  /**
   * Two detent sheets in one document, each attached, plus a MAP whose
   * jumpTo ends a move synchronously — as MapLibre's does — so a watcher
   * that answers its own moveend would recurse here as it did on a phone.
   */
  function twoSheets() {
    document.body.innerHTML = `
      <div id="map"></div>
      <div id="sheet-a" data-overlay hidden tabindex="-1" data-detents="peek,half" data-detent-initial="half"></div>
      <div id="sheet-b" data-overlay hidden tabindex="-1" data-detents="peek,half" data-detent-initial="half"></div>
    `;
    const a = /** @type {HTMLElement} */ (document.getElementById('sheet-a'));
    const b = /** @type {HTMLElement} */ (document.getElementById('sheet-b'));
    stubHeight(a, 400);
    stubHeight(b, 600);
    const listeners = { moveend: [] };
    let padding = { top: 0, bottom: 0, left: 0, right: 0 };
    let depth = 0;
    let maxDepth = 0;
    globalThis.MAP = {
      getPadding: () => padding,
      setPadding: (next) => {
        padding = next;
      },
      getContainer: () => ({ clientWidth: 400, clientHeight: 768 }),
      unproject: ([x, y]) => ({ x, y }),
      on: (name, fn) => listeners[name].push(fn),
      jumpTo: (options) => {
        padding = options.padding;
        depth += 1;
        maxDepth = Math.max(maxDepth, depth);
        if (depth < 50) listeners.moveend.forEach((fn) => fn());
        depth -= 1;
      },
    };
    return {
      a,
      b,
      ca: window.MapSheet.attach(a),
      cb: window.MapSheet.attach(b),
      padding: () => padding,
      moveend: () => listeners.moveend.forEach((fn) => fn()),
      maxDepth: () => maxDepth,
    };
  }

  it('opening one closes the other, so they never stack', () => {
    const t = twoSheets();
    t.ca.open();
    t.cb.open();
    expect(t.a.hasAttribute('hidden')).toBe(true);
    expect(t.b.hasAttribute('hidden')).toBe(false);
  });

  it('a camera move does not set the sheets fighting over the padding', () => {
    const t = twoSheets();
    t.ca.open();
    t.ca.close();
    t.cb.open();
    t.moveend();
    // One jumpTo answers a move, and its own moveend finds nothing to do.
    expect(t.maxDepth()).toBeLessThan(3);
    expect(t.padding().bottom).toBe(384);
  });

  it('opening one closes the other at a desktop width too (2026-10-21)', () => {
    // From 640px the detent sheets share the left column under the search
    // pill, so they would stack there as they do on a phone's foot.
    window.matchMedia = /** @type {any} */ ((query) => ({ matches: query.includes('min-width') }));
    try {
      const t = twoSheets();
      t.ca.open();
      t.cb.open();
      expect(t.a.hasAttribute('hidden')).toBe(true);
      expect(t.b.hasAttribute('hidden')).toBe(false);
    } finally {
      // @ts-ignore jsdom has none; the binding reads its absence as a phone.
      delete window.matchMedia;
    }
  });
});

describe('detents the content allows', () => {
  it('skips a detent the content does not allow', async () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'peek');
    sheet.insertAdjacentHTML('beforeend', '<div data-sheet-detents="peek,half"></div>');
    controller.open();
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('peek');
  });

  it('brings the sheet down when new content drops the detent it rests at', async () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'full');
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('full');
    sheet.innerHTML = '<div data-sheet-detents="peek,half"></div>';
    await Promise.resolve();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    expect(handle).not.toBeNull();
  });

  it('falls back to the declared detents when the content allows none of them', () => {
    const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
    sheet.insertAdjacentHTML('beforeend', '<div data-sheet-detents="bogus"></div>');
    controller.open();
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });
});

describe('a camera in flight', () => {
  it('defers the padding until the camera rests, so a fly-to is not cancelled', () => {
    const jumpTo = vi.fn();
    const listeners = { moveend: [] };
    let padding = { top: 0, bottom: 0, left: 0, right: 0 };
    let moving = true;
    globalThis.MAP = {
      getPadding: () => padding,
      setPadding: (next) => {
        padding = next;
      },
      getContainer: () => ({ clientWidth: 400, clientHeight: 768 }),
      unproject: ([x, y]) => ({ x, y }),
      isMoving: () => moving,
      on: (name, fn) => listeners[name].push(fn),
      jumpTo: (options) => {
        jumpTo(options);
        padding = options.padding;
      },
    };
    const { controller } = attachSheet('peek,half,full', 'half');
    controller.open();
    expect(jumpTo).not.toHaveBeenCalled();

    moving = false;
    listeners.moveend.forEach((fn) => fn());
    expect(padding.bottom).toBe(384);

    // A close while a flight runs is cleared when it lands.
    moving = true;
    controller.close();
    expect(padding.bottom).toBe(384);
    moving = false;
    listeners.moveend.forEach((fn) => fn());
    expect(padding.bottom).toBe(0);
  });
});

/**
 * Append a child that pretends to end `bottom` px below the sheet's top.
 *
 * @param {HTMLElement} sheet
 * @param {number} bottom
 * @param {string} [attrs]
 * @returns {HTMLElement}
 */
function childEndingAt(sheet, bottom, attrs = '') {
  sheet.insertAdjacentHTML('beforeend', `<div ${attrs}></div>`);
  const child = /** @type {HTMLElement} */ (sheet.lastElementChild);
  // The stubbed sheet's top sits 400 px above jsdom's 768 px foot.
  child.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ top: 368, bottom: 368 + bottom, height: bottom, left: 0, right: 0, width: 0 });
  return child;
}

describe('fitting the content (SNOW-1099)', () => {
  it('stops half under the marked element', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    childEndingAt(sheet, 150, 'data-sheet-half');
    childEndingAt(sheet, 300);
    controller.open();
    // 150 px to the marker's foot, plus the 16 px gap below it.
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('166px');
  });

  it('skips a half marker with no box for the first shown one', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    // A hidden alternative (an unchosen forecast point's pane) comes first.
    childEndingAt(sheet, 0, 'data-sheet-half');
    childEndingAt(sheet, 180, 'data-sheet-half');
    childEndingAt(sheet, 300);
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('196px');
  });

  it('fits the content when every half marker is hidden', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    // The chosen point has no forecast: only hidden panes carry markers.
    childEndingAt(sheet, 0, 'data-sheet-half="fit"');
    childEndingAt(sheet, 200);
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('216px');
  });

  it('counts the border under the content, or the list scrolls by it', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    sheet.style.borderBottom = '1px solid';
    childEndingAt(sheet, 200);
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('217px');
  });

  it('stops half at the end of the content when nothing is marked', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    childEndingAt(sheet, 120);
    childEndingAt(sheet, 200);
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('216px');
  });

  it('never takes half above half the screen', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    childEndingAt(sheet, 600, 'data-sheet-half');
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('384px');
  });

  it('lets a "fit" half marker run past half the screen, up to full', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    childEndingAt(sheet, 500, 'data-sheet-half="fit"');
    controller.open();
    // Past the 384 px half-screen cap: 500 px plus the 16 px gap.
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('516px');
  });

  it('stops full at the end of the content, past the half marker', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'full');
    childEndingAt(sheet, 150, 'data-sheet-half');
    childEndingAt(sheet, 500);
    controller.open();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('516px');
  });

  it('re-fits the resting detent when content changes height in place', () => {
    /** @type {Array<function(): void>} */
    const callbacks = [];
    const observed = new Set();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        /** @param {function(): void} fn */
        constructor(fn) {
          callbacks.push(fn);
        }
        /** @param {Element} el */
        observe(el) {
          observed.add(el);
        }
        disconnect() {
          observed.clear();
        }
      },
    );
    try {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      const header = childEndingAt(sheet, 100);
      controller.open();
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('116px');

      // A child added before attach is observed; the header grows by 40 px.
      header.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ top: 368, bottom: 508, height: 140, left: 0, right: 0, width: 0 });
      callbacks.forEach((fn) => fn());
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('156px');

      // A phone panel on its help holds the height, whatever its words need.
      header.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ top: 368, bottom: 548, height: 180, left: 0, right: 0, width: 0 });
      sheet.setAttribute('data-sheet-height-held', 'half');
      callbacks.forEach((fn) => fn());
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('156px');
      sheet.removeAttribute('data-sheet-height-held');
      callbacks.forEach((fn) => fn());
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('196px');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('ignores a change of a pixel or less, so rounding never loops it', () => {
    /** @type {Array<function(): void>} */
    const callbacks = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        /** @param {function(): void} fn */
        constructor(fn) {
          callbacks.push(fn);
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      const header = childEndingAt(sheet, 100);
      controller.open();
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('116px');
      header.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ top: 368, bottom: 469, height: 101, left: 0, right: 0, width: 0 });
      callbacks.forEach((fn) => fn());
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('116px');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('re-fits when rows load into a nested scroller', async () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    const scroller = childEndingAt(sheet, 100, 'data-panel-scroll');
    let scrollHeight = 100;
    Object.defineProperty(scroller, 'scrollHeight', { get: () => scrollHeight });
    Object.defineProperty(scroller, 'clientHeight', { get: () => 100 });
    scroller.innerHTML = '<p>Loading today…</p>';
    const loading = /** @type {HTMLElement} */ (scroller.firstElementChild);
    loading.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ top: 368, bottom: 468, height: 100, left: 0, right: 0, width: 0 });
    controller.open();
    // Let the observers take the records from building the fixture first.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('116px');

    // Today's cards replace "Loading today…": the scroller's box stays,
    // its content grows by 60 px, and no direct child of the sheet changes.
    scrollHeight = 160;
    scroller.innerHTML = '<p>Loaded</p>';
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('176px');
  });

  it('holds the drag height while a finger is on the sheet', () => {
    /** @type {Array<function(): void>} */
    const callbacks = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        /** @param {function(): void} fn */
        constructor(fn) {
          callbacks.push(fn);
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      const { sheet, handle, controller } = attachSheet('peek,half,full', 'half');
      const header = childEndingAt(sheet, 100);
      controller.open();
      pointer(handle, 'pointerdown', 500, 0);
      pointer(handle, 'pointermove', 450, 100);
      header.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ top: 368, bottom: 508, height: 140, left: 0, right: 0, width: 0 });
      callbacks.forEach((fn) => fn());
      expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('116px');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('clears the fitted heights on close', () => {
    const { sheet, controller } = attachSheet('peek,half,full', 'half');
    childEndingAt(sheet, 150);
    controller.open();
    controller.close();
    expect(sheet.style.getPropertyValue('--sheet-half-height')).toBe('');
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('');
  });
});

describe('a fold inside the sheet (SNOW-1577)', () => {
  /**
   * A sheet at FULL whose one child is a scroller holding a <details>; the
   * scroller's content is `content()` px tall, its box 100 px.
   *
   * @param {function(): number} content
   */
  function foldSheet(content) {
    const { sheet, controller } = attachSheet('peek,half,full', 'full');
    const scroller = childEndingAt(sheet, 100, 'data-panel-scroll');
    Object.defineProperty(scroller, 'scrollHeight', { get: () => content() });
    Object.defineProperty(scroller, 'clientHeight', { get: () => 100 });
    scroller.innerHTML = '<details><summary>Basel</summary><p>Wind slab</p></details>';
    const details = /** @type {HTMLDetailsElement} */ (scroller.querySelector('details'));
    fillsBox(details);
    return { sheet, controller, scroller, details };
  }

  /**
   * Pretend `el` fills the scroller's 100 px box; what runs past it is the
   * scroller's scrollHeight.
   *
   * @param {Element} el
   */
  function fillsBox(el) {
    el.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ top: 368, bottom: 468, height: 100, left: 0, right: 0, width: 0 });
  }

  /** Let the observers and the queued re-fit run. */
  const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

  it('grows when a card opens, and stays tall when it folds (Hugo, 29 Nov 2026)', async () => {
    let content = 100;
    const { sheet, controller, details } = foldSheet(() => content);
    controller.open();
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('116px');

    content = 260;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('276px');

    content = 100;
    details.open = false;
    details.dispatchEvent(new Event('toggle'));
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('276px');
  });

  it('fits the content afresh on the next open', async () => {
    const { sheet, controller, details } = foldSheet(() => 260);
    controller.open();
    details.dispatchEvent(new Event('toggle'));
    await settle();
    // Closing empties the sheet; the next open fills it again, folded.
    controller.close();
    const again = childEndingAt(sheet, 100, 'data-panel-scroll');
    Object.defineProperty(again, 'scrollHeight', { get: () => 100 });
    Object.defineProperty(again, 'clientHeight', { get: () => 100 });
    again.innerHTML = '<details><summary>Basel</summary></details>';
    fillsBox(/** @type {Element} */ (again.firstElementChild));
    controller.open();
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('116px');
  });

  it('fits new content afresh, shorter included', async () => {
    let content = 260;
    const { sheet, controller, scroller, details } = foldSheet(() => content);
    controller.open();
    details.dispatchEvent(new Event('toggle'));
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('276px');
    // Another day's cards replace these.
    content = 100;
    scroller.innerHTML = '<p>Another day</p>';
    fillsBox(/** @type {Element} */ (scroller.firstElementChild));
    await settle();
    expect(sheet.style.getPropertyValue('--sheet-full-height')).toBe('116px');
  });
});

describe('handing the height over to the next panel (Hugo, 25 Oct 2026)', () => {
  /**
   * Two sheets that open at PEEK, each with a handle that steps it up.
   *
   * @param {string} [detentsB] What the second sheet declares.
   */
  function twoPanels(detentsB = 'peek,half,full') {
    const handle = '<button type="button" data-sheet-handle aria-label="Resize panel"></button>';
    document.body.innerHTML = `
      <div id="map"></div>
      <div id="sheet-a" data-overlay hidden tabindex="-1" data-detents="peek,half,full" data-detent-initial="peek">${handle}</div>
      <div id="sheet-b" data-overlay hidden tabindex="-1" data-detents="${detentsB}" data-detent-initial="peek">${handle}</div>
    `;
    const a = /** @type {HTMLElement} */ (document.getElementById('sheet-a'));
    const b = /** @type {HTMLElement} */ (document.getElementById('sheet-b'));
    stubHeight(a, 400);
    stubHeight(b, 400);
    const ca = window.MapSheet.attach(a);
    const cb = window.MapSheet.attach(b);
    ca.open();
    // The handle steps PEEK → HALF → FULL.
    a.querySelector('[data-sheet-handle]').click();
    a.querySelector('[data-sheet-handle]').click();
    return { a, b, cb };
  }

  it('opens the next panel at FULL when the reader was at FULL', () => {
    const t = twoPanels();
    expect(t.a.getAttribute('data-detent')).toBe('full');
    window.MapSheet.handOff();
    t.cb.open();
    expect(t.b.getAttribute('data-detent')).toBe('full');
  });

  it('opens at the panel’s own initial detent without a hand-off', () => {
    const t = twoPanels();
    t.cb.open();
    expect(t.b.getAttribute('data-detent')).toBe('peek');
  });

  it('takes a hand-off once', () => {
    const t = twoPanels();
    window.MapSheet.handOff();
    t.cb.open();
    t.cb.close();
    t.cb.open();
    expect(t.b.getAttribute('data-detent')).toBe('peek');
  });

  it('drops a hand-off nothing opened for in time', () => {
    vi.useFakeTimers();
    try {
      const t = twoPanels();
      window.MapSheet.handOff();
      vi.advanceTimersByTime(6000);
      t.cb.open();
      expect(t.b.getAttribute('data-detent')).toBe('peek');
    } finally {
      vi.useRealTimers();
    }
  });

  it('falls back to the initial detent when the next panel has no such height', () => {
    const t = twoPanels('peek,half');
    window.MapSheet.handOff();
    t.cb.open();
    expect(t.b.getAttribute('data-detent')).toBe('peek');
  });

  // Hugo, 19 Nov 2026: Downloads opens fitted to its content, from a
  // Saved tab switch too.
  it('keeps its own initial detent when it marks `data-detent-initial-wins`', () => {
    const t = twoPanels();
    t.b.setAttribute('data-detent-initial', 'full');
    t.b.setAttribute('data-detent-initial-wins', '');
    // The reader had the first panel at HALF: a press past FULL wraps to PEEK.
    t.a.querySelector('[data-sheet-handle]').click();
    t.a.querySelector('[data-sheet-handle]').click();
    expect(t.a.getAttribute('data-detent')).toBe('half');
    window.MapSheet.handOff();
    t.cb.open();
    expect(t.b.getAttribute('data-detent')).toBe('full');
  });
});

describe('one panel, new content (Hugo, 27 Oct 2026)', () => {
  /**
   * `matchMedia` answering for a width and for reduced motion apart: the
   * desktop cases need `min-width` to match and `reduce` not to.
   *
   * @param {{ desktop?: boolean, reduce?: boolean }} answers
   */
  function media({ desktop = false, reduce = false }) {
    window.matchMedia = /** @type {any} */ ((query) => ({
      matches: query.includes('reduce') ? reduce : query.includes('min-width') ? desktop : false,
    }));
  }

  /** A ResizeObserver jsdom lacks, whose callbacks the test fires. */
  function stubResizeObserver() {
    /** @type {Array<function(): void>} */
    const callbacks = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        /** @param {function(): void} fn */
        constructor(fn) {
          callbacks.push(fn);
        }
        observe() {}
        disconnect() {}
      },
    );
    return () => callbacks.forEach((fn) => fn());
  }

  /**
   * The old panel open at 400 px and a second one about to take over.
   *
   * @param {string} [initialB] The detent the second one opens at.
   */
  function twoPanels(initialB = 'peek') {
    const handle = '<button type="button" data-sheet-handle aria-label="Resize panel"></button>';
    document.body.innerHTML = `
      <div id="map"></div>
      <div id="sheet-a" data-overlay hidden tabindex="-1" data-detents="peek,half,full" data-detent-initial="half">${handle}</div>
      <div id="sheet-b" data-overlay hidden tabindex="-1" data-detents="peek,half,full" data-detent-initial="${initialB}">${handle}</div>
    `;
    const a = /** @type {HTMLElement} */ (document.getElementById('sheet-a'));
    const b = /** @type {HTMLElement} */ (document.getElementById('sheet-b'));
    stubHeight(a, 400);
    stubHeight(b, 120);
    const ca = window.MapSheet.attach(a);
    const cb = window.MapSheet.attach(b);
    ca.open();
    return { a, b, ca, cb };
  }

  afterEach(() => {
    // @ts-ignore jsdom has none; the binding reads its absence as a phone.
    delete window.matchMedia;
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  describe('pending', () => {
    it('dims every child but the handle and what it keeps, until the swap', async () => {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      sheet.insertAdjacentHTML('beforeend', '<header><h2 id="name">Old</h2><p id="meta">meta</p></header><section id="body">body</section>');
      controller.open();
      controller.pending({ keep: document.getElementById('name') });
      expect(sheet.getAttribute('aria-busy')).toBe('true');
      expect(document.getElementById('body').hasAttribute('data-sheet-stale')).toBe(true);
      expect(document.getElementById('meta').hasAttribute('data-sheet-stale')).toBe(true);
      expect(document.getElementById('name').hasAttribute('data-sheet-stale')).toBe(false);
      expect(sheet.querySelector('header').hasAttribute('data-sheet-stale')).toBe(false);
      expect(sheet.querySelector('[data-sheet-handle]').hasAttribute('data-sheet-stale')).toBe(false);

      sheet.innerHTML = '<section>new</section>';
      await Promise.resolve();
      expect(sheet.hasAttribute('data-sheet-pending')).toBe(false);
      expect(sheet.hasAttribute('aria-busy')).toBe(false);
    });

    it('swallows a press on a dimmed control, but not on the × or after the swap', async () => {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      sheet.insertAdjacentHTML('beforeend', '<header><h2 id="name">Old</h2><button id="star">Save</button><button id="x" data-action="dismiss">×</button></header>');
      controller.open();
      const seen = [];
      document.addEventListener('click', (ev) => seen.push(/** @type {Element} */ (ev.target).id));
      controller.pending({ keep: document.getElementById('name') });
      document.getElementById('star').click();
      document.getElementById('x').click();
      expect(seen).toEqual(['x']);

      sheet.innerHTML = '<button id="star">Save</button>';
      await Promise.resolve();
      document.getElementById('star').click();
      expect(seen).toEqual(['x', 'star']);
    });

    it('does nothing to a closed sheet', () => {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      controller.pending();
      expect(sheet.hasAttribute('data-sheet-pending')).toBe(false);
    });
  });

  describe('on a desktop the panel is carried to its new height', () => {
    it('pins the old height, then the new one, and lets go after', async () => {
      vi.useFakeTimers();
      media({ desktop: true });
      const resize = stubResizeObserver();
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      controller.open();
      resize();
      stubHeight(sheet, 220);
      sheet.innerHTML = '<p>Shorter</p>';
      await Promise.resolve();
      expect(sheet.hasAttribute('data-sheet-morphing')).toBe(true);
      expect(sheet.style.height).toBe('220px');
      vi.advanceTimersByTime(400);
      expect(sheet.hasAttribute('data-sheet-morphing')).toBe(false);
      expect(sheet.style.height).toBe('');
    });

    it('stays put for a reader who asked for less motion', async () => {
      media({ desktop: true, reduce: true });
      const resize = stubResizeObserver();
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      controller.open();
      resize();
      stubHeight(sheet, 220);
      sheet.innerHTML = '<p>Shorter</p>';
      await Promise.resolve();
      expect(sheet.hasAttribute('data-sheet-morphing')).toBe(false);
      expect(sheet.style.height).toBe('');
    });

    it('opens a panel that takes over another at the other one\'s height', () => {
      media({ desktop: true });
      const t = twoPanels();
      t.cb.open();
      expect(t.a.hasAttribute('hidden')).toBe(true);
      expect(t.b.hasAttribute('data-sheet-morphing')).toBe(true);
      expect(t.b.style.height).toBe('120px');
    });
  });

  describe('on a phone a sheet takes over from the one it replaces', () => {
    it('skips the slide from the foot and lets go of the old height at once', () => {
      const t = twoPanels();
      t.cb.open();
      expect(t.b.hasAttribute('data-sheet-handover')).toBe(true);
      expect(t.b.style.height).toBe('');
    });

    it('holds the old height while its body is on its way, until it lands', async () => {
      const t = twoPanels('half');
      t.b.innerHTML = '<p data-sheet-peek>Loading…</p>';
      t.cb.open({ awaiting: true });
      await Promise.resolve();
      // The loading line it opened on, and the handle put back, are not it.
      expect(t.b.style.height).toBe('400px');
      t.b.innerHTML = '<p data-sheet-peek>The body</p>';
      await Promise.resolve();
      expect(t.b.style.height).toBe('');
    });

    it('waits out a slow body at the old height, letting go only when one never comes', () => {
      vi.useFakeTimers();
      try {
        const t = twoPanels('half');
        t.cb.open({ awaiting: true });
        expect(t.b.style.height).toBe('400px');
        // A body two seconds away is still waited for: no fall to the
        // loading line and back up when it lands.
        vi.advanceTimersByTime(2000);
        expect(t.b.style.height).toBe('400px');
        vi.advanceTimersByTime(3100);
        expect(t.b.style.height).toBe('');
      } finally {
        vi.useRealTimers();
      }
    });

    it('drops straight to peek in place, with nothing to wait for (16 Nov 2026)', async () => {
      const t = twoPanels();
      t.b.innerHTML = '<p data-sheet-peek>Loading…</p>';
      t.cb.open({ awaiting: true });
      // No hold and no glide: peek is the title row, whatever the body.
      expect(t.b.getAttribute('data-detent')).toBe('peek');
      expect(t.b.hasAttribute('data-sheet-handover')).toBe(true);
      expect(t.b.style.height).toBe('');
      expect(t.b.style.transition).toBe('none');
      await new Promise((resolve) => setTimeout(resolve, 80));
      expect(t.b.style.transition).toBe('');
    });

    it('hands a peeking sheet\'s height to the "?" card, which has no detents (16 Nov 2026)', () => {
      const t = twoPanels();
      // The region (or resort) sheet rests at peek, the title row.
      t.cb.open();
      stubHeight(t.b, 92);
      expect(window.MapSheet.handOff()).toBe(true);
      t.cb.close();
      const help = document.createElement('div');
      document.body.appendChild(help);
      stubHeight(help, 472);
      const observer = new MutationObserver(() => {});
      observer.observe(help, { attributes: true, attributeFilter: ['style'], attributeOldValue: true });
      window.MapSheet.takeOver(help);
      const before = observer.takeRecords().map((record) => record.oldValue || '');
      observer.disconnect();
      // It started at the peek's 92px, then glides to its own 472px.
      expect(before.some((style) => style.includes('height: 92px'))).toBe(true);
      expect(help.style.animation).toBe('none');
      expect(help.style.height).toBe('472px');
      expect(help.style.transition).toContain('height');
    });

    it('says there was nothing to hand off when no sheet is open', () => {
      document.body.innerHTML = '<div id="map"></div>';
      expect(window.MapSheet.handOff()).toBe(false);
    });

    it('slides up as before when nothing was open', () => {
      const { sheet, controller } = attachSheet('peek,half,full', 'half');
      controller.open({ awaiting: true });
      expect(sheet.hasAttribute('data-sheet-handover')).toBe(false);
      expect(sheet.style.height).toBe('');
    });

    it('forgets the hand-over on close', () => {
      const t = twoPanels();
      t.cb.open({ awaiting: true });
      t.cb.close();
      expect(t.b.hasAttribute('data-sheet-handover')).toBe(false);
      expect(t.b.style.height).toBe('');
    });
  });
});

describe('the card variant (SNOW-1486)', () => {
  /**
   * A Saved sheet: half and full, opening at half, marked as the card.
   *
   * @param {string} [id]
   * @param {string} [content] Markup after the handle.
   * @returns {{ sheet: HTMLElement, handle: HTMLElement, controller: any }}
   */
  function cardSheet(id = 'card-sheet', content = '') {
    const host = document.createElement('div');
    host.innerHTML = `
      <div id="${id}" data-overlay hidden tabindex="-1" data-detents="half,full"
           data-detent-initial="half" data-sheet-card>
        <button type="button" data-sheet-handle aria-label="Resize panel"></button>
        ${content}
      </div>`;
    const sheet = /** @type {HTMLElement} */ (host.firstElementChild);
    document.body.appendChild(sheet);
    // Half of jsdom's 768.
    stubHeight(sheet, 384);
    const controller = window.MapSheet.attach(sheet);
    return {
      sheet,
      handle: /** @type {HTMLElement} */ (sheet.querySelector('[data-sheet-handle]')),
      controller,
    };
  }

  beforeEach(() => {
    document.body.innerHTML = '<div id="map"></div>';
  });

  it('opens at half and marks neither the root nor the camera', () => {
    const jumpTo = vi.fn();
    const setPadding = vi.fn();
    globalThis.MAP = {
      getPadding: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
      setPadding,
      getContainer: () => ({ clientWidth: 400, clientHeight: 768 }),
      unproject: ([x, y]) => ({ x, y }),
      on: () => {},
      jumpTo,
    };
    const { sheet, controller } = cardSheet();
    controller.open();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    expect(document.documentElement.hasAttribute('data-map-sheet')).toBe(false);
    expect(jumpTo).not.toHaveBeenCalled();
    expect(setPadding).not.toHaveBeenCalled();
  });

  it('the handle drags it from half to full, the room under the date row', () => {
    const { sheet, handle, controller } = cardSheet();
    // map.css caps the card at --map-sheet-room; say 620 px here.
    sheet.style.maxHeight = '620px';
    controller.open();
    // 384 + 200 = 584: nearest full, 620 (the cap), not half's 384.
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 400, 500);
    pointer(handle, 'pointermove', 300, 1000);
    pointer(handle, 'pointerup', 300, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('keeps the nearest-detent rule: a short slow drag down from full stays at full (SNOW-1524 review)', () => {
    const { sheet, handle, controller } = cardSheet();
    sheet.style.maxHeight = '620px';
    controller.open();
    pointer(handle, 'pointerdown', 500, 0);
    pointer(handle, 'pointermove', 300, 1000);
    pointer(handle, 'pointerup', 300, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('full');
    stubHeight(sheet, 620);
    // 620 - 40 = 580: nearest full. Directional settling (object sheets
    // only) would have stepped it down to half.
    pointer(handle, 'pointerdown', 300, 0);
    pointer(handle, 'pointermove', 320, 500);
    pointer(handle, 'pointermove', 340, 1000);
    pointer(handle, 'pointerup', 340, 1000);
    expect(sheet.getAttribute('data-detent')).toBe('full');
  });

  it('holds the pointer from the handle press, so a pull up off the top edge still drags', () => {
    const { handle, controller } = cardSheet();
    controller.open();
    const captured = vi.fn();
    handle.setPointerCapture = captured;
    pointer(handle, 'pointerdown', 500, 0);
    expect(captured).toHaveBeenCalledWith(1);
  });

  it('a drag down from half closes it', () => {
    const { sheet, handle, controller } = cardSheet();
    controller.open();
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 700, 500);
    pointer(handle, 'pointerup', 700, 500);
    expect(sheet.hasAttribute('hidden')).toBe(true);
  });

  it('drags from its header too', () => {
    const { sheet, controller } = cardSheet('card-sheet', '<div data-sheet-drag><span>Saved items</span></div>');
    controller.open();
    const title = /** @type {HTMLElement} */ (sheet.querySelector('[data-sheet-drag] span'));
    pointer(title, 'pointerdown', 500, 0);
    pointer(title, 'pointermove', 400, 500);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(true);
  });

  it('leaves a finger on the list to scroll it', () => {
    const { sheet, controller } = cardSheet('card-sheet', '<ul><li>Verbier</li></ul>');
    controller.open();
    const row = /** @type {HTMLElement} */ (sheet.querySelector('li'));
    finger(row, 'pointerdown', { y: 500, t: 0 });
    finger(row, 'pointermove', { y: 350, t: 500 });
    finger(row, 'pointerup', { y: 350, t: 500 });
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a tap on a tab in the header does not step the detent', () => {
    const { sheet, controller } = cardSheet(
      'card-sheet',
      '<div data-sheet-drag><label><input type="radio" name="t"><span>Routes</span></label></div>',
    );
    controller.open();
    /** @type {HTMLElement} */ (sheet.querySelector('label span')).click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
  });

  it('a fit content turns the handle inert', () => {
    const { sheet, handle, controller } = cardSheet('card-sheet', '<form data-sheet-fit><input name="name"></form>');
    controller.open();
    handle.click();
    expect(sheet.getAttribute('data-detent')).toBe('half');
    pointer(handle, 'pointerdown', 400, 0);
    pointer(handle, 'pointermove', 700, 500);
    pointer(handle, 'pointerup', 700, 500);
    expect(sheet.hasAttribute('data-sheet-dragging')).toBe(false);
    expect(sheet.hasAttribute('hidden')).toBe(false);
  });

  it('hands its detent to the next card, not to an object sheet', () => {
    const a = cardSheet('card-a');
    const b = cardSheet('card-b');
    a.controller.open();
    a.handle.click();
    expect(a.sheet.getAttribute('data-detent')).toBe('full');
    window.MapSheet.handOff();
    a.controller.close();
    b.controller.open();
    expect(b.sheet.getAttribute('data-detent')).toBe('full');

    b.handle.click();
    b.handle.click();
    expect(b.sheet.getAttribute('data-detent')).toBe('full');
    const object = document.createElement('div');
    object.innerHTML = `<div id="object" data-overlay hidden tabindex="-1" data-detents="peek,half,full" data-detent-initial="peek"></div>`;
    const objectSheet = /** @type {HTMLElement} */ (object.firstElementChild);
    document.body.appendChild(objectSheet);
    stubHeight(objectSheet, 160);
    const controller = window.MapSheet.attach(objectSheet);
    window.MapSheet.handOff();
    b.controller.close();
    controller.open();
    expect(objectSheet.getAttribute('data-detent')).toBe('peek');
  });

  /**
   * Open card-b as a switch from card-a, which stood at 332px.
   *
   * @param {string} [content] Markup card-b's owner paints on the way in.
   */
  function switchCards(content = '') {
    const a = cardSheet('card-a');
    const b = cardSheet('card-b');
    a.controller.open();
    stubHeight(a.sheet, 332);
    window.MapSheet.handOff();
    a.controller.close();
    b.controller.open();
    if (content) b.sheet.insertAdjacentHTML('beforeend', content);
    return b;
  }
  const frames = () => new Promise((resolve) => setTimeout(resolve, 60));

  it('a card switch holds the height the last card stood at while a loading line is up', async () => {
    const b = switchCards('<p data-sheet-loading>Loading…</p>');
    await frames();
    expect(b.sheet.style.height).toBe('332px');
    // The body replacing the line: one move to its own fit.
    b.sheet.querySelector('[data-sheet-loading]').replaceWith(Object.assign(document.createElement('div'), { textContent: 'Rows' }));
    await frames();
    expect(b.sheet.style.height).toBe('');
  });

  it('a card switch holds while an HTMX request from inside it is in flight, landed or failed', async () => {
    const b = switchCards('<div data-rows><p>Loading…</p></div>');
    const rows = b.sheet.querySelector('[data-rows]');
    // htmx.ajax() with a target and no source fires on document.body, the
    // target in the detail (htmx 2.0.4); another card's request is not it.
    const xhr = {};
    const other = {};
    const fire = (type, detail) => document.body.dispatchEvent(new CustomEvent(type, { bubbles: true, detail }));
    fire('htmx:beforeSend', { target: rows, xhr });
    fire('htmx:beforeSend', { target: document.body, xhr: other });
    await frames();
    expect(b.sheet.style.height).toBe('332px');
    // A failed request swaps nothing, and lets go all the same.
    fire('htmx:afterRequest', { target: rows, xhr });
    await frames();
    expect(b.sheet.style.height).toBe('');
  });

  it('a card switch lets go at once of a body painted on the way in (a sign-in prompt)', async () => {
    const b = switchCards('<p>Sign in to save places</p>');
    expect(b.sheet.style.height).toBe('332px');
    await frames();
    expect(b.sheet.style.height).toBe('');
  });

  it('a card switch waits out a slow body, and warns if the backstop lets go', () => {
    vi.useFakeTimers();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    try {
      const b = switchCards('<p data-sheet-loading>Loading today…</p>');
      // Today's cards two seconds away on a slow phone: still held.
      vi.advanceTimersByTime(2000);
      expect(b.sheet.style.height).toBe('332px');
      expect(warn).not.toHaveBeenCalled();
      // Only a body that never comes lets go on the clock, and says so.
      vi.advanceTimersByTime(3100);
      expect(b.sheet.style.height).toBe('');
      expect(warn).toHaveBeenCalledWith('[MapSheet] #card-b held for its body until the backstop');
    } finally {
      warn.mockRestore();
      vi.useRealTimers();
    }
  });

  it('a card first opens at its fit, with no height transition from the cap', async () => {
    const card = cardSheet();
    /** @type {string[]} */
    const transitions = [];
    const setAttribute = card.sheet.setAttribute.bind(card.sheet);
    card.sheet.setAttribute = (name, value) => {
      if (name === 'data-detent') transitions.push(card.sheet.style.transition);
      setAttribute(name, value);
    };
    card.controller.open();
    // The detent landed while the transition was off; it stays off for the
    // first frames the owner paints on the way in, then comes back.
    expect(transitions[0]).toBe('none');
    expect(card.sheet.style.transition).toBe('none');
    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(card.sheet.style.transition).toBe('');
  });

  it('measures a card at its room, whatever height it stands at', () => {
    const card = cardSheet();
    /** @type {string[]} */
    const heldAt = [];
    const child = document.createElement('div');
    child.getBoundingClientRect = () => {
      heldAt.push(card.sheet.style.height);
      return /** @type {DOMRect} */ ({ top: 600, bottom: 700, height: 100, left: 0, right: 0, width: 0 });
    };
    card.sheet.appendChild(child);
    card.sheet.style.height = '40px';
    card.controller.open();
    expect(heldAt.length).toBeGreaterThan(0);
    expect(heldAt.every((height) => height === 'var(--map-sheet-room)')).toBe(true);
    // The read leaves the height it found.
    expect(card.sheet.style.height).toBe('40px');
  });

  it('puts a scroll region back where the reader had it after the read (SNOW-1751)', () => {
    const card = cardSheet();
    const list = document.createElement('div');
    list.setAttribute('data-panel-scroll', '');
    // As a browser does: at the card's room there is nothing to scroll.
    let top = 249;
    Object.defineProperty(list, 'scrollTop', {
      get: () => (card.sheet.style.height === 'var(--map-sheet-room)' ? (top = 0) : top),
      set: (to) => { top = to; },
    });
    list.getBoundingClientRect = () => {
      void list.scrollTop;
      return /** @type {DOMRect} */ ({ top: 600, bottom: 700, height: 100, left: 0, right: 0, width: 0 });
    };
    card.sheet.appendChild(list);
    // A card on the screen has a height; a hidden one is not put back.
    card.sheet.getBoundingClientRect = () => /** @type {DOMRect} */ (
      { top: 400, bottom: 780, height: 380, left: 0, right: 0, width: 0 }
    );
    card.controller.open();
    expect(top).toBe(249);
  });

  it('a card with no detents takes over at the height handed to it, without its fade', async () => {
    const a = cardSheet('card-a');
    a.controller.open();
    stubHeight(a.sheet, 332);
    window.MapSheet.handOff();
    a.controller.close();
    const help = document.createElement('div');
    document.body.appendChild(help);
    stubHeight(help, 300);
    window.MapSheet.takeOver(help);
    expect(help.style.animation).toBe('none');
    expect(help.style.height).toBe('300px');
    expect(help.style.transition).toContain('height');
    await new Promise((resolve) => setTimeout(resolve, 320));
    expect(help.style.height).toBe('');
    expect(help.style.transition).toBe('');
  });

  it('leaves a card with no detents alone when nothing was handed to it', () => {
    const help = document.createElement('div');
    document.body.appendChild(help);
    stubHeight(help, 300);
    window.MapSheet.takeOver(help);
    expect(help.style.animation).toBe('');
    expect(help.style.height).toBe('');
  });

  it('a card opening over an object sheet takes its height and does not rise', () => {
    document.body.innerHTML += `<div id="object" data-overlay hidden tabindex="-1" data-detents="peek,half,full"></div>`;
    const objectSheet = /** @type {HTMLElement} */ (document.getElementById('object'));
    stubHeight(objectSheet, 160);
    window.MapSheet.attach(objectSheet).open();
    const card = cardSheet();
    card.sheet.setAttribute('data-tab-open', '');
    card.controller.open();
    expect(card.sheet.style.height).toBe('160px');
    expect(card.sheet.hasAttribute('data-tab-open')).toBe(false);
  });

  it('does not close an open object sheet as it opens', () => {
    document.body.innerHTML += `<div id="object" data-overlay hidden tabindex="-1" data-detents="peek,half,full"></div>`;
    const objectSheet = /** @type {HTMLElement} */ (document.getElementById('object'));
    stubHeight(objectSheet, 160);
    const object = window.MapSheet.attach(objectSheet);
    object.open();
    const card = cardSheet();
    card.controller.open();
    expect(objectSheet.hasAttribute('hidden')).toBe(false);
  });
});
