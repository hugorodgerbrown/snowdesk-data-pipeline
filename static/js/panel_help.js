// @ts-check
/*
 * static/js/panel_help.js — turning a phone subject panel over to its help
 * and back (SNOW-1757).
 *
 * A panel (public/partials/_subject_surfaces.html) has two sides in its
 * sheet. `data-panel-side="front"` is the panel; "back" is how it works
 * (_subject_help.html). One side is `hidden`, so nothing in it can be read or
 * reached. phone_tabs.js clones both in as the panel opens, so a panel always
 * opens on its front.
 *
 *   - THE "?" TURNS IT (`[data-panel-turn]`, on both sides).
 *   - THE "?" STAYS UNDER THE THUMB: the back stands exactly as tall as the
 *     front it turned from, and its words scroll, so a second tap in the same
 *     place turns it back (SNOW-1766). `data-sheet-height-held` names the
 *     detent map_sheet.js then leaves alone; a drag still reaches the others.
 *     The front comes back at the detent and the place in the list it was
 *     left at. A panel at its peek has no room for words, so it rises to half
 *     first and stays there.
 *   - NOTHING ELSE CHANGES. No switch, no layer, and the map stays put.
 *   - THE TURN IS TWO QUARTERS (`data-panel-turning`, static/css/map.css):
 *     the sheet turns edge-on, the sides swap, and it turns back. A timer
 *     swaps them, not the animation's end, so a missed event cannot leave a
 *     panel half turned. A reader who asked for less motion gets the swap
 *     alone.
 *   - THE KEYBOARD GOES WITH IT: to the back's title, which a screen reader
 *     then says, and to the front's "?" on the way back.
 *
 * `window.pwaPanelHelp.turnToFront()` is for whatever takes a reader off the
 * back without the "?": Back, another tab, an alert (phone_tabs.js).
 */
(function panelHelpInit() {
  'use strict';

  // Each quarter of the turn; map.css's panel-turn-* runs as long.
  const QUARTER_MS = 110;

  /** @type {WeakMap<HTMLElement, { detent: string, scroll: number }>} How each front was left. */
  const left = new WeakMap();
  /** @type {{ finish: () => void, timer: number }|null} A turn that has not swapped yet. */
  let turning = null;

  /** @returns {boolean} */
  function reducedMotion() {
    return !!window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  }

  /**
   * @param {HTMLElement} sheet
   * @param {'front'|'back'} side
   * @returns {HTMLElement[]}
   */
  function partsOf(sheet, side) {
    return Array.from(sheet.querySelectorAll('[data-panel-side="' + side + '"]'));
  }

  /**
   * @param {HTMLElement} sheet
   * @returns {boolean}
   */
  function onBack(sheet) {
    return partsOf(sheet, 'back').some((part) => !part.hidden);
  }

  /**
   * The part of a side that scrolls: its header is the other one.
   *
   * @param {HTMLElement} sheet
   * @param {'front'|'back'} side
   * @returns {HTMLElement|undefined}
   */
  function scrollerOf(sheet, side) {
    return partsOf(sheet, side).find((part) => !part.hasAttribute('data-sheet-drag'));
  }

  /**
   * Show one side in place of the other.
   *
   * @param {HTMLElement} sheet
   * @param {'front'|'back'} side
   * @returns {void}
   */
  function show(sheet, side) {
    // Closed during the turn: the sides went with it.
    if (sheet.hidden || !partsOf(sheet, side).length) return;
    if (side === 'back') {
      // Measured from the front, before the sides swap.
      if (sheet.getAttribute('data-detent') === 'peek') window.pwaPhoneTabs?.rest('half');
      sheet.setAttribute('data-sheet-height-held', sheet.getAttribute('data-detent') || 'half');
      left.set(sheet, {
        detent: sheet.getAttribute('data-detent') || '',
        scroll: scrollerOf(sheet, 'front')?.scrollTop || 0,
      });
    }
    partsOf(sheet, 'front').forEach((part) => { part.hidden = side !== 'front'; });
    partsOf(sheet, 'back').forEach((part) => { part.hidden = side !== 'back'; });
    const was = left.get(sheet);
    if (side === 'front') {
      sheet.removeAttribute('data-sheet-height-held');
      window.pwaPhoneTabs?.rest(was?.detent || 'half');
    }
    const scroller = scrollerOf(sheet, side);
    if (scroller) scroller.scrollTop = side === 'back' ? 0 : was?.scroll || 0;
    focusOn(sheet, side);
  }

  /**
   * @param {HTMLElement} sheet
   * @param {'front'|'back'} side
   * @returns {void}
   */
  function focusOn(sheet, side) {
    const wanted = side === 'back' ? '[role="heading"]' : '[data-panel-turn]';
    // Avalanche and Weather have a front header for each of their two views.
    const target = /** @type {HTMLElement[]} */ (
      partsOf(sheet, side).flatMap((part) => Array.from(part.querySelectorAll(wanted)))
    ).find((el) => !el.closest('[hidden]'));
    target?.focus({ preventScroll: true });
  }

  /**
   * Turn a panel to a side.
   *
   * @param {HTMLElement} sheet
   * @param {'front'|'back'} side
   * @param {boolean} [atOnce] Swap now, with no animation.
   * @returns {void}
   */
  function turn(sheet, side, atOnce) {
    if (atOnce) {
      // Whoever asked measures the panel next (MapSheet.handOff), so it takes
      // its new height now, not over the sheet's height transition.
      const was = sheet.style.transition;
      sheet.style.transition = 'none';
      show(sheet, side);
      void sheet.offsetHeight;
      sheet.style.transition = was;
      return;
    }
    if (reducedMotion()) {
      show(sheet, side);
      return;
    }
    sheet.setAttribute('data-panel-turning', 'away');
    // Each opening fills the sheet afresh, so this is the one being turned.
    const opening = partsOf(sheet, side)[0];
    const finish = function () {
      if (turning) window.clearTimeout(turning.timer);
      turning = null;
      // Closed during the turn, and perhaps opened again on its front.
      if (!opening || !sheet.contains(opening) || sheet.hidden) {
        sheet.removeAttribute('data-panel-turning');
        return;
      }
      show(sheet, side);
      sheet.setAttribute('data-panel-turning', 'back');
      window.setTimeout(function () {
        if (sheet.getAttribute('data-panel-turning') === 'back') sheet.removeAttribute('data-panel-turning');
      }, QUARTER_MS);
    };
    turning = { finish: finish, timer: window.setTimeout(finish, QUARTER_MS) };
  }

  /** @returns {HTMLElement|null} The open panel's sheet. */
  function openSheet() {
    const tab = window.pwaPhoneTabs?.openTab();
    const sheet = tab ? document.getElementById('subject-' + tab + '-sheet') : null;
    return sheet && !sheet.hidden ? sheet : null;
  }

  /**
   * Turn the open panel to its front, if it is on its back.
   *
   * @param {{ atOnce?: boolean }} [options] `atOnce` for a panel about to
   *   close or fill: no animation, and done when this returns.
   * @returns {boolean} Whether it was on its back.
   */
  function turnToFront(options) {
    turning?.finish();
    const sheet = openSheet();
    if (!sheet || !onBack(sheet)) return false;
    turn(sheet, 'front', options?.atOnce);
    return true;
  }

  document.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    const button = target?.closest('[data-panel-turn]');
    const sheet = /** @type {HTMLElement|null} */ (button?.closest('[data-overlay]') || null);
    if (!sheet) return;
    // A second tap during the turn is the first one's: let it finish.
    if (turning) return;
    turn(sheet, onBack(sheet) ? 'front' : 'back');
  });

  window.pwaPanelHelp = Object.freeze({ turnToFront: turnToFront });
}());
