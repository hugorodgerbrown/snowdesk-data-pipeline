/*
 * static/js/map_sheet.js — Shared sheet controller, toast and mutation-
 * storage guard for the map's bottom sheets (SNOW-608).
 *
 * ``favourites.js`` and ``report.js`` drive two sheets that sit on the same
 * page and behave identically: the same open/focus cycle, the same four
 * ways to close (Escape, click-outside, a [data-action="dismiss"] control,
 * a programmatic close), the same teardown, the same failure toast and the
 * same "can this device queue a mutation?" check. They implemented all of
 * it twice, which is how the two surfaces ended up wording the same
 * failure differently — one saying a favourite could not be removed, the
 * other that something went wrong. Finding D4 in
 * ``docs/code-reviews/2026-08-03-js-review.md`` has the correspondence.
 *
 * Three exports on ``window.MapSheet``:
 *
 *   attach(el, options)   → a controller for one sheet element.
 *   toast(message, opts?) → reveal the shared failure toast; `{sticky: true}`
 *                           keeps it up until dismissed or replaced.
 *   canQueueMutations()   → false when this device cannot persist a
 *                           queued mutation.
 *
 * Loaded once from ``public/map.html`` ahead of both surface partials
 * (all three are ``defer``, so document order is execution order).
 *
 * Sheet lifecycle
 * ---------------
 * ``attach`` wires the three dismissal routes the two modules shared, so a
 * caller only supplies what genuinely differs: the trigger it must not
 * treat as an outside click, and any work to do before the sheet is
 * revealed.
 *
 * SNOW-658: it also registers the sheet with
 * ``window.pwaMapOverlays`` (static/js/map_overlay_exclusivity.js) under
 * the sheet's own DOM id, and announces every open through it — so
 * opening either sheet closes the layers menu, the downloads sheet and
 * the place sheet, and each of those closes this one. Both
 * sheets get that from ``attach``; neither names a sibling.
 *
 * The teardown — deactivate the place-picker, empty the sheet — runs on
 * every route, including a dismissal that ``overlays.js`` handled. That
 * shared handler (SNOW-486) hides a ``[data-overlay]`` element on any
 * ``[data-action="dismiss"]`` click and dispatches ``overlay:dismissed``;
 * it knows nothing about the place-picker, so the controller listens for
 * that event and finishes the job. Hiding is deliberately not repeated
 * there — the element is already hidden by the time the event fires.
 *
 * WHO CLOSED IT (SNOW-1759). A close the reader chose on the sheet itself —
 * the ×, Escape or a drag down — ends with ``snowdesk:sheet-dismissed`` from
 * the sheet. A close by its owner, by another surface opening or by a tap
 * outside does not. phone_tabs.js brings back what a panel covered on it.
 *
 * Detents (SNOW-1097)
 * --------------------
 * Below the ``sm`` breakpoint a sheet whose partial declares ``detents``
 * (includes/_overlay_sheet.html) rests at peek, half or full rather than
 * growing with its content. ``bindDetents`` is that behaviour, and
 * ``attach`` calls it for every sheet that declares detents, so a sheet
 * driven by ``attach`` needs nothing more than the template parameter. A
 * sheet with its own open/close (the route sheet) calls
 * ``window.MapSheet.bindDetents`` itself and drives the returned
 * controller from its own open and close.
 *
 * What the binding does, and only on a phone:
 *
 *   - opens the sheet at its ``initial`` detent; PEEK is one height for
 *     every sheet (``--map-sheet-peek``, Hugo, 15 Nov 2026), and HALF and
 *     FULL fit the content (SNOW-1099), HALF down to a ``data-sheet-half``
 *     element or the content's end, capped at half the screen, FULL to the
 *     content's end, capped at the room under the date row;
 *   - lets the handle and any ``data-sheet-drag`` header drag it, and on
 *     release settles at the detent ``pwaSheetDetentsCore.settle`` picks:
 *     one level up or down from the detent the drag began at, in the
 *     drag's direction (a flick's own, when it is one; SNOW-1524) — or
 *     closes it, for a drag down from the lowest detent;
 *   - lets a finger anywhere on the body drag it too (Hugo, 25 Oct 2026),
 *     as Google and Apple Maps do: below the tallest detent an up or down
 *     drag moves the sheet, while a sideways one is left to the content;
 *     at the tallest detent the body scrolls, and a pull down at the top
 *     of the scroll takes the sheet down with it. Fields, menus and
 *     anything marked ``data-sheet-no-drag`` keep their own press, and a
 *     mouse keeps the handle and the header only;
 *   - turns a press on the handle (a click, Enter or Space), or a tap on a
 *     ``data-sheet-drag`` header away from its controls, into a step up to
 *     the next detent, so the three states are reachable without a drag;
 *   - leaves any detent the sheet names in ``data-detents-reserved`` to the
 *     content's own code: a tap or a drag never settles there, only
 *     ``set`` does (the route panel's FULL, its terrain data);
 *   - after every settle, pads the map camera's bottom edge by the sheet's
 *     height, so a fly-to lands above the sheet rather than behind it. The
 *     map's furniture does not move or fold: the sheet slides up over it.
 *     The padding is
 *     applied with the map's view held still (the centre is moved to the
 *     point already under the new padded centre), so a settle never jolts
 *     the ground the reader is looking at;
 *   - puts the handle back as the first child whenever a content swap
 *     removed it, and re-fits the resting detent after one, or after any
 *     child changes height in place (a ResizeObserver; never mid-drag), or
 *     after a <details> inside it opens or folds, which grows the sheet and
 *     never shrinks it until new content or the next open (SNOW-1577);
 *
 * Two rules hold ACROSS sheets, because every detent sheet docks to the same
 * foot of the screen (2026-10-19): opening one closes any other that is open
 * (the route sheet included, which window.pwaMapOverlays does not reach),
 * and the camera padding and the root's `data-map-sheet` have one writer
 * here — each sheet reports its lift and detent, and the tallest lift wins,
 * re-applied by one moveend watcher. Per-sheet watchers used to fight each
 * other's padding until the stack overflowed and the map stopped answering.
 *
 * The card variant (SNOW-1486)
 * ----------------------------
 * A sheet whose partial passes ``card`` (``data-sheet-card``: the four
 * Saved sheets) is the inset card every sheet on a phone shares
 * (docs/decisions/one-sheet-design-on-a-phone.md), not an object sheet.
 * Its detents bind as above, with five differences: HALF is half the
 * screen and FULL the room up to just under the date row (placeCardTop),
 * whatever the content; it marks no
 * `data-map-sheet` and wants no camera lift, so nothing on the map hides
 * or moves for it; it drags from the handle and a ``data-sheet-drag``
 * header only, so a finger on the list scrolls it; it stays out of the
 * one-detent-sheet-at-a-time rule and the object sheets' hand-over, which
 * pwaMapOverlays covers for it; and its detent hands off only to another
 * card (a Saved tab switch keeps the height). Content that marks
 * ``data-sheet-fit`` (a form, a confirmation) turns the drag and the
 * handle's press off: map.css sizes the sheet to that content. An object
 * sheet does the same while a SHOWN child marks ``data-sheet-fit`` (the
 * route panel's edit, SNOW-1536): a task there is a form panel, with no
 * drag and no drag-to-close, and the detents come back once it hides.
 *
 * At ``sm`` and up the binding does nothing visible: every height rule is
 * inside a phone media query in static/css/map.css, and the padding and the
 * root mark are reset to nothing. The rules themselves are pure and live in
 * static/js/sheet_detents_core.js. If that module is not on the page (most
 * Vitest suites import this file alone) ``bindDetents`` returns null and the
 * sheet behaves exactly as it did before detents existed.
 *
 * Toast
 * -----
 * One server-rendered ``includes/_toast.html`` instance
 * (``#map-sheet-toast``, included once by map.html), revealed with the
 * caller's text rather than built from ``createElement`` in two places.
 * That makes the markup, the tokens and the ARIA roles the partial's
 * business rather than this module's, and leaves the "×" to
 * ``overlays.js``'s delegated handler like every other toast on the site.
 *
 * The auto-dismiss timer is owned here rather than delegated to the
 * partial's ``timeout`` option, because that timer is armed by a
 * MutationObserver watching for the toast becoming visible — a second
 * message while the toast is already up changes only its text, so no
 * observer fires and the first message's timer would still be the one
 * running.
 *
 * ``options.action`` (SNOW-1536) puts one button in the toast beside the
 * message, for a change that can be taken back: the route edit's
 * "Start removed · Undo". It needs the partial's ``action_slot``; a press
 * hides the toast and runs the action once, and the next message without
 * one hides the button again.
 */

(function () {
  'use strict';

  // Matches the 6s both surfaces used before this module existed.
  var TOAST_TIMEOUT_MS = 6000;

  var TOAST_ID = 'map-sheet-toast';

  /** @type {number|undefined} */
  var toastTimer;

  /** The shown toast's action, run once by a press on its button. */
  /** @type {?function(): void} */
  var toastAction = null;

  /**
   * Reveal the shared toast with ``message``.
   *
   * A no-op when the partial is absent — the module loads on any page that
   * includes it, and a missing toast must not break the caller's flow (the
   * callers are all failure paths already).
   *
   * ``options.sticky`` arms no timer, for a line that asks something
   * (map_view_3d.js's slow prompt, SNOW-1463): it stays until the "×", a
   * choice, or the next message replaces it. Any timer still running for
   * an earlier message is dropped either way.
   *
   * ``options.action`` adds a button: ``{label, onPress}`` (see above).
   *
   * @param {string} message
   * @param {{sticky?: boolean, action?: {label: string, onPress: function(): void}}} [options]
   */
  function toast(message, options) {
    var el = document.getElementById(TOAST_ID);
    if (!el) return;

    var body = el.querySelector('[data-toast-body]');
    if (body) body.textContent = message;

    var actionEl = /** @type {HTMLButtonElement|null} */ (el.querySelector('[data-toast-action]'));
    var action = options && options.action ? options.action : null;
    toastAction = action ? action.onPress : null;
    if (actionEl) {
      actionEl.textContent = action ? action.label : '';
      actionEl.hidden = !action;
      if (!actionEl.hasAttribute('data-toast-action-bound')) {
        actionEl.setAttribute('data-toast-action-bound', '');
        actionEl.addEventListener('click', function () {
          var run = toastAction;
          toastAction = null;
          el.classList.add('hidden');
          if (toastTimer) clearTimeout(toastTimer);
          toastTimer = undefined;
          if (run) run();
        });
      }
    }

    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = undefined;
    el.classList.remove('hidden');
    if (options && options.sticky) return;
    toastTimer = setTimeout(function () {
      el.classList.add('hidden');
      toastTimer = undefined;
    }, TOAST_TIMEOUT_MS);
  }

  // A manual "×" is handled by overlays.js, which hides the toast without
  // knowing about the timer above. Drop it so a later reveal is not cut
  // short by a timer armed for the message the user already dismissed.
  document.addEventListener('overlay:dismissed', function (event) {
    var el = event.detail && event.detail.overlay;
    if (!el || el.id !== TOAST_ID) return;
    if (toastTimer) {
      clearTimeout(toastTimer);
      toastTimer = undefined;
    }
  });

  /**
   * Whether a mutation enqueued now would actually be persisted.
   *
   * ``pwaMutationQueue.enqueue()`` is defensively non-fatal: with IndexedDB
   * missing, or in the terminal Reset-Required state, it drops the
   * operation and still resolves (the SNOW-375/376 contract). Awaiting it
   * therefore cannot tell a caller whether anything was stored, so every
   * caller checks up front instead and shows a toast rather than an
   * optimistic confirmation for work that was never queued.
   *
   * @returns {boolean}
   */
  function canQueueMutations() {
    if (!window.pwaMutationQueue) return false;
    if (typeof window.pwaDb !== 'object') return false;
    if (
      typeof window.pwaDb.isResetRequired === 'function' &&
      window.pwaDb.isResetRequired()
    ) {
      return false;
    }
    return true;
  }

  // Tailwind's `sm` breakpoint — the width at which a sheet stops being a
  // bottom dock and becomes the inset desktop panel. Detents exist only
  // below it; static/css/map.css's phone query is the same line.
  var DESKTOP_QUERY = '(min-width: 640px)';

  // PEEK when static/css/map.css's --map-sheet-peek cannot be read (it
  // always can on a phone): one height for every sheet (Hugo, 15 Nov 2026).
  var PEEK_FALLBACK_PX = 92;

  // A scroll region a sheet's content lays out in (a scroll_body sheet's
  // list, the Today cards): a flex child that grows to fill the sheet and
  // scrolls past it, so its box says neither how tall its content is nor
  // how much it overflows.
  var SCROLLER_SELECTOR = '[data-panel-scroll], .flex-1.overflow-y-auto';

  /**
   * Every sheet's PEEK, in px: --map-sheet-peek (static/css/map.css).
   *
   * @returns {number}
   */
  function sheetPeek() {
    var value = parseFloat(window.getComputedStyle(document.documentElement).getPropertyValue('--map-sheet-peek'));
    return Number.isFinite(value) && value > 0 ? value : PEEK_FALLBACK_PX;
  }

  /**
   * How much taller a scroll region's content is than its box: positive
   * when it overflows, negative when the box is stretched past it.
   *
   * @param {Element} scroller
   * @returns {number}
   */
  function scrollerSlack(scroller) {
    var box = scroller.getBoundingClientRect();
    if (scroller.scrollHeight > scroller.clientHeight + 1) return scroller.scrollHeight - scroller.clientHeight;
    var bottom = box.top;
    Array.prototype.forEach.call(scroller.children, function (child) {
      var rect = child.getBoundingClientRect();
      if (rect.height > 0 && rect.bottom > bottom) bottom = rect.bottom;
    });
    var padding = parseFloat(window.getComputedStyle(scroller).paddingBottom) || 0;
    return Math.min(0, bottom + padding - box.bottom);
  }

  /**
   * Run `fn` once two animation frames have painted (at once without rAF).
   *
   * @param {function(): void} fn
   */
  function afterTwoFrames(fn) {
    if (typeof window.requestAnimationFrame !== 'function') {
      fn();
      return;
    }
    window.requestAnimationFrame(function () {
      window.requestAnimationFrame(fn);
    });
  }

  // Space kept below the peek element's bottom edge, matching the sheet's
  // own top padding so the summary sits centred in what shows. The sheet's
  // computed bottom padding wins when larger: on a phone with a home
  // indicator it carries the safe-area inset, and a peek that ignored it
  // would put its one row under the indicator.
  var PEEK_BOTTOM_GAP_PX = 16;

  // A pointer that travels less than this is a press, not a drag — the
  // handle's click then steps to the next detent instead.
  var DRAG_SLOP_PX = 4;

  // A finger on the sheet's BODY must travel further before it is read as
  // a drag, and the axis it travelled most along decides what it is: up or
  // down moves the sheet, sideways is left to the content (a scroller, the
  // route profile's scrub). Four pixels is too little to tell the two apart.
  var BODY_SLOP_PX = 8;

  // A click this soon after a body drag ends is the drag's own, landing on
  // whatever link or button the finger lifted over; it is swallowed.
  var BODY_CLICK_GRACE_MS = 400;

  // Content that keeps a press to itself on a phone sheet: fields, menus,
  // and anything that marks itself `data-sheet-no-drag` (the weather
  // timeline, which scrubs the hour on any movement).
  var BODY_NO_DRAG = 'input, select, textarea, [contenteditable="true"], [role="menu"], [role="slider"], [data-sheet-no-drag]';

  // Only the last stretch of a drag says how fast it was released.
  var VELOCITY_WINDOW_MS = 100;

  // How long a desktop panel takes to grow or shrink to new content — the
  // CSS transition in static/css/map.css's `[data-sheet-morphing]` rule. The
  // inline height is let go a little after it, so the panel is back to
  // fitting its content even when no transitionend arrives.
  var MORPH_MS = 240;
  var MORPH_RELEASE_MS = MORPH_MS + 60;

  // The longest a sheet handed over from another waits at the other's
  // height for its body before settling on what it has (a loading line).
  // A backstop for a body that never comes, not a budget for a slow one:
  // let go sooner, a sheet whose fetch outran it fell to its loading line
  // and grew again when the body landed, so it moved twice (Today after
  // Help on staging, 16 Nov 2026, with an 800ms wait). A failed fetch
  // paints its error, which lets go at once.
  var HOLD_MS = 5000;

  /** @returns {boolean} */
  function isPhone() {
    if (typeof window.matchMedia !== 'function') return true;
    return !window.matchMedia(DESKTOP_QUERY).matches;
  }

  // The gap between the date row's foot and a card's top, on a phone.
  var CARD_TOP_GAP_PX = 8;

  /**
   * On a phone, measure the date row's foot into --map-sheet-top, the one top
   * every map sheet stops under, cards and object sheets alike (static/css/map.css,
   * "One sheet design on a phone"). The row's height above it follows the
   * nav, which varies, so CSS alone cannot place it. Off a phone, or with
   * no row, the CSS fallback stands.
   *
   * @returns {void}
   */
  function placeCardTop() {
    var root = document.documentElement;
    var row = document.getElementById('map-utility-cluster');
    if (!row || !isPhone()) {
      root.style.removeProperty('--map-sheet-top');
      return;
    }
    var bottom = row.getBoundingClientRect().bottom;
    if (bottom > 0) root.style.setProperty('--map-sheet-top', Math.round(bottom + CARD_TOP_GAP_PX) + 'px');
  }

  placeCardTop();
  window.addEventListener('resize', placeCardTop);

  /** @returns {boolean} Whether the reader asked for less motion. */
  function reducedMotion() {
    return typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  /** @returns {any} The MapLibre map, when the map bundle has made one. */
  function getMap() {
    return typeof MAP !== 'undefined' ? MAP : null;
  }

  /**
   * Pad the map camera's bottom edge by `bottom` px without moving what the
   * reader sees: the centre moves to the point already under the new padded
   * centre, so only the camera's notion of "the middle" changes.
   *
   * @param {number} bottom
   */
  function padMapBottom(bottom) {
    var map = getMap();
    if (!map || typeof map.getPadding !== 'function') return;
    var padding = map.getPadding() || {};
    if ((padding.bottom || 0) === bottom) return;
    // A jumpTo now would cancel a flight in progress — a search pick frames
    // its region just as the sheet's content lands and re-fits PEEK. The
    // sheet's moveend watcher puts the padding on once the camera rests.
    if (typeof map.isMoving === 'function' && map.isMoving()) return;
    var next = {
      top: padding.top || 0,
      left: padding.left || 0,
      right: padding.right || 0,
      bottom: bottom,
    };
    var canvas = typeof map.getContainer === 'function' ? map.getContainer() : null;
    if (!canvas || typeof map.unproject !== 'function') {
      map.setPadding(next);
      return;
    }
    var width = canvas.clientWidth;
    var height = canvas.clientHeight;
    var centre = map.unproject([
      next.left + (width - next.left - next.right) / 2,
      next.top + (height - next.top - next.bottom) / 2,
    ]);
    map.jumpTo({ center: centre, padding: next });
  }

  // ONE OWNER FOR WHAT SHEETS DO TO THE PAGE (2026-10-19). Every bound sheet
  // used to write the camera's bottom padding and the root's
  // `data-map-sheet` itself, and each kept a moveend watcher that put ITS
  // padding back when the camera came to rest — a closed sheet's being 0.
  // With two sheets bound (any session that had opened a route and then a
  // region), the first camera move set off a loop: one watcher's jumpTo
  // ended a move, the other's answered it, and so on until the browser's
  // stack overflowed inside MapLibre's handler manager, which then stopped
  // answering touches for good. So a sheet now only REPORTS what it needs
  // (its lift, its detent) and this module writes one answer for all of
  // them: the tallest lift, from one watcher, which a jumpTo of its own
  // cannot re-trigger because the second pass finds the padding already
  // matching.

  /** @type {Map<HTMLElement, number>} The camera lift each open sheet wants. */
  var lifts = new Map();
  /** @type {Map<HTMLElement, string>} The detent each open sheet rests at. */
  var restingDetents = new Map();
  /** @type {Map<HTMLElement, string>} The detent each open card sheet rests at. */
  var cardDetents = new Map();
  /** @type {Array<{ el: HTMLElement, close: (function(): void)|undefined }>} */
  var boundSheets = [];
  /** The map the shared moveend watcher is on, so a new map gets one too. */
  var watchedMap = null;

  /**
   * Forget entries for sheets no longer in the document (a test fixture
   * replaced, a surface re-rendered), so they cannot hold the padding up.
   *
   * @param {Map<HTMLElement, any>} registry
   */
  function prune(registry) {
    registry.forEach(function (_value, el) {
      if (!el.isConnected) registry.delete(el);
    });
  }

  /** Pad the camera's foot by the tallest lift any open sheet wants. */
  function applyMapPadding() {
    prune(lifts);
    var bottom = 0;
    lifts.forEach(function (lift) {
      if (lift > bottom) bottom = lift;
    });
    padMapBottom(bottom);
  }

  /**
   * Record the camera lift one sheet wants (0 for none) and re-apply.
   *
   * @param {HTMLElement} el
   * @param {number} lift
   */
  function setLift(el, lift) {
    if (lift > 0) lifts.set(el, lift);
    else lifts.delete(el);
    watchCamera();
    applyMapPadding();
  }

  /**
   * Put the sheets' padding back after a camera move that replaced it.
   * fitBounds and friends take a padding of their own and leave it on the
   * map, which would let every later centring land under the sheet; a
   * deferred write (the camera was moving) lands here too. One watcher per
   * map, whatever the number of sheets.
   */
  function watchCamera() {
    var map = getMap();
    if (!map || map === watchedMap || typeof map.on !== 'function') return;
    watchedMap = map;
    map.on('moveend', function () {
      if (!isPhone()) return;
      applyMapPadding();
    });
  }

  /**
   * Mark the root with the detent while a detent sheet is open on a phone,
   * for any rule that needs to know a sheet is up. Nothing on the map
   * moves for it — the sheet slides up over the furniture (Hugo, 16 Oct).
   * A sheet closing clears only its own entry, so it cannot unmark the root
   * under another sheet still open.
   *
   * A card sheet (SNOW-1486) is recorded apart and never marks the root:
   * nothing on the map hides for it.
   *
   * @param {HTMLElement} el
   * @param {string|null} detent
   * @param {boolean} [card]
   */
  function markSheet(el, detent, card) {
    var registry = card ? cardDetents : restingDetents;
    registry.delete(el);
    if (detent) registry.set(el, detent);
    prune(registry);
    if (card) return;
    var latest = null;
    restingDetents.forEach(function (value) {
      latest = value;
    });
    if (latest) document.documentElement.setAttribute('data-map-sheet', latest);
    else document.documentElement.removeAttribute('data-map-sheet');
  }

  /**
   * The detent a sheet opening next should rest at, when the reader got
   * there from another panel (Hugo, 25 Oct 2026): a phone sheet read at
   * FULL that hands over to the next place's panel — a row in it, or the
   * back pill — opens that panel at FULL too, not at its peek. Recorded by
   * ``handOff`` while the old sheet is still up (its close forgets its
   * detent), and taken by the next sheet to open; a hand-off nothing opens
   * for within a few seconds (a resort the map has no pin for, which goes
   * to its page) is dropped rather than left to surprise a later tap.
   *
   * A card sheet's detent goes only to another card (SNOW-1486): a Saved
   * tab switch keeps its height, while a Places row opening the region
   * sheet still opens it at its own first detent.
   *
   * A card also hands over the HEIGHT it stood at (Hugo, 16 Nov 2026: a
   * Saved → Today switch "closes, then reopens"): the card coming opens
   * at that height and holds it until its body lands, then moves once to
   * its own fit, rather than shrinking to its loading line and growing back.
   *
   * @type {{ detent: string, at: number, card: boolean, height: number }|null}
   */
  var handedOff = null;
  var HAND_OFF_MS = 5000;

  /**
   * Remember the detent the open detent sheet rests at, for the panel the
   * reader is about to open from it.
   *
   * @returns {boolean} whether there was an open sheet to hand off.
   */
  function handOff() {
    prune(restingDetents);
    prune(cardDetents);
    var latest = null;
    var card = false;
    /** @type {HTMLElement|null} */
    var from = null;
    restingDetents.forEach(function (value, key) {
      latest = value;
      from = key;
    });
    cardDetents.forEach(function (value, key) {
      latest = value;
      from = key;
      card = true;
    });
    // The "?" menu is a card with no detents: it hands over its height alone.
    var help = document.getElementById('map-help-menu');
    if (!latest && help && !help.hasAttribute('hidden') && isPhone()) {
      from = /** @type {HTMLElement|null} */ (help.querySelector('.map-tour-offer-card')) || help;
      card = true;
    }
    var height = from ? Math.round(/** @type {HTMLElement} */ (from).getBoundingClientRect().height) : 0;
    handedOff = latest || height > 0
      ? { detent: latest || '', at: Date.now(), card: card, height: height }
      : null;
    return !!handedOff;
  }

  /**
   * The handed-off detent, once: null when there is none, it went stale or
   * it came from the other kind of sheet.
   *
   * @param {boolean} card Whether the sheet taking it is a card sheet.
   * @returns {{ detent: string, height: number }|null}
   */
  function takeHandOff(card) {
    var taken = handedOff;
    handedOff = null;
    if (!taken || Date.now() - taken.at > HAND_OFF_MS) return null;
    if (taken.card !== card) return null;
    return { detent: taken.detent, height: taken.height };
  }

  // The longest a card handed a height holds it for its body to land: the
  // same backstop as an object sheet's (HOLD_MS).
  var CARD_HOLD_MS = HOLD_MS;

  /**
   * ONE BOTTOM SHEET AT A TIME ON A PHONE (2026-10-19). Every detent sheet
   * docks to the same foot of the screen, so a second one opening lands on
   * top of the first — the region sheet's peek sat over the route sheet's.
   * AND ONE LEFT COLUMN ON A DESKTOP (2026-10-21): the detent sheets are the
   * region, place and weather sheets and the route panel, and from 640px
   * all four dock in the column under the search pill, so a second one
   * there would land on the first just the same. The rule holds at every
   * width.
   * window.pwaMapOverlays cannot settle this: the route sheet stays out of
   * it on purpose (route_rail.js, "its own lifetime"), so nothing it
   * announces would close it and it announces nothing. The rule is stated
   * here instead, where every detent sheet is bound: opening one closes
   * every other through its owner's own close, so each teardown runs.
   *
   * @param {HTMLElement} el The sheet that is opening.
   */
  function closeOtherSheets(el) {
    boundSheets = boundSheets.filter(function (entry) {
      return entry.el.isConnected;
    });
    boundSheets.forEach(function (entry) {
      if (entry.el === el || entry.el.hasAttribute('hidden') || !entry.close) return;
      entry.close();
    });
  }

  /**
   * The height of the detent sheet open now, other than `el`: 0 when none
   * is. Read by a sheet about to open, BEFORE pwaMapOverlays closes the
   * other one, so the new sheet can take over at the height the old one
   * stood at instead of the reader watching one drop and the next rise.
   *
   * @param {HTMLElement} el The sheet that is opening.
   * @returns {number}
   */
  function openSheetHeight(el) {
    var height = 0;
    /** @param {Element|null} other */
    function read(other) {
      if (!other || other === el || !other.isConnected || other.hasAttribute('hidden')) return;
      height = Math.max(height, other.getBoundingClientRect().height);
    }
    boundSheets.forEach(function (entry) {
      read(entry.el);
    });
    // A card or the "?" menu hands over too (Hugo, 16 Nov 2026: every
    // switch between sheets swaps in place).
    cardDetents.forEach(function (_detent, other) {
      read(other);
    });
    var help = document.getElementById('map-help-menu');
    if (help && !help.hasAttribute('hidden')) read(help.querySelector('.map-tour-offer-card'));
    return height;
  }

  /**
   * Give one sheet the phone detents its partial declares.
   *
   * @param {HTMLElement} el - The sheet container, carrying `data-detents`.
   * @param {{ onClose?: function(): void, onDragClosed?: function(): void }} [options]
   *   ``onClose`` — how the sheet closes when a drag pulls it below its
   *   lowest detent. The owner's own close, so its teardown runs as usual.
   *   ``onDragClosed`` — runs after that close, for a drag only.
   * @returns {{ open: function({ from?: number }=): void, reset: function(): void, set: function(string): void, current: function(): (string|null) }|null}
   *   Null when the sheet declares no detents or the core is absent.
   */
  function bindDetents(el, options) {
    var core = window.pwaSheetDetentsCore;
    if (!core || !el) return null;
    var declared = core.parseDetents(el.getAttribute('data-detents'));
    if (!declared.length) return null;
    // The detents in force: the declared ones, narrowed by the content when
    // it marks an element `data-sheet-detents` (a bare map pin's sheet drops
    // FULL — there is nothing to reveal).
    var detents = declared;
    // Detents only the content's own code may open (`set`), never a tap on
    // the handle or a drag (`data-detents-reserved`, Hugo, 2026-10-31): the
    // route panel's FULL is its terrain data, opened by its own control.
    /**
     * The detents a tap or a drag may reach. HALF only counts when the
     * content is taller than half the screen: below that, FULL already
     * shows all of it, so the levels above PEEK are the content's.
     *
     * @returns {Array<string>}
     */
    function reachable() {
      var reserved = core.parseDetents(el.getAttribute('data-detents-reserved'));
      var open = detents.filter(function (name) {
        return reserved.indexOf(name) === -1;
      });
      if (open.indexOf('half') !== -1 && open.indexOf('full') !== -1 && isOpen()) {
        var measured = heights();
        if (measured.full <= measured.half + 1) {
          open = open.filter(function (name) {
            return name !== 'half';
          });
        }
      }
      return open.length ? open : detents;
    }
    var opts = options || {};
    var handle = /** @type {HTMLElement|null} */ (el.querySelector('[data-sheet-handle]'));
    var initial = core.initialDetent(detents, el.getAttribute('data-detent-initial'));
    // SNOW-1486: the inset card (the Saved sheets), not an object sheet.
    var card = el.hasAttribute('data-sheet-card');

    /** @type {string|null} */
    var current = null;
    /** @type {{ id: number, startX: number, startY: number, startHeight: number, startDetent: string|null, moved: boolean, body: boolean, samples: Array<{t: number, h: number}> }|null} */
    var drag = null;
    var suppressClick = false;
    // When a body drag ended: the click that follows it is swallowed.
    var bodyDragEndedAt = -Infinity;
    // A FOLD NEVER SHRINKS THE SHEET (SNOW-1577; Hugo, 29 Nov 2026: "Show
    // to content, then open a card and it resizes. Close the same card and
    // it stays tall"). Once a <details> inside the sheet is opened or
    // folded, re-fits may grow the sheet and never shrink it, so it does
    // not hop up and down under the reader's finger. A content swap, a
    // close or the next open fits the content afresh.
    var holdGrowth = false;
    // A card sheet is not one of the detent sheets docked at the foot: it
    // neither closes them nor is closed by them here (pwaMapOverlays does).
    if (!card) boundSheets.push({ el: el, close: opts.onClose });

    /**
     * Whether the content marks itself `data-sheet-fit` (SNOW-1486): a form
     * or a confirmation, which map.css sizes to its content. The drag and
     * the handle's press are off then, so a typed name is never lost.
     *
     * An object sheet turns into a form panel the same way while a task
     * shows inside it (SNOW-1536: the route panel's Edit route): no drag,
     * no drag-to-close, no detent step, until the task is hidden again and
     * the sheet's own detents come back. Only a SHOWN task counts, because
     * the route panel carries its edit panel hidden the rest of the time.
     *
     * @returns {boolean}
     */
    function fitted() {
      if (card) return !!el.querySelector('[data-sheet-fit]');
      return !!el.querySelector('[data-sheet-fit]:not([hidden])');
    }

    function isOpen() {
      return !el.hasAttribute('hidden');
    }

    /** The bottom of the sheet's own box, from the viewport's bottom. */
    function bottomOffset() {
      return Math.max(0, window.innerHeight - el.getBoundingClientRect().bottom);
    }

    function fullHeight() {
      var max = parseFloat(window.getComputedStyle(el).maxHeight);
      return Number.isFinite(max) && max > 0 ? max : window.innerHeight;
    }

    /**
     * The sheet height that ends just below a viewport y: the distance from
     * the sheet's top, plus whatever it has scrolled, plus the gap the
     * bottom padding keeps and the border under it. Without the border a
     * card is a pixel short of its content, and its list shows a scrollbar
     * with nothing to scroll to.
     *
     * @param {number} bottom
     * @returns {number}
     */
    function heightTo(bottom) {
      var top = el.getBoundingClientRect().top;
      var style = window.getComputedStyle(el);
      var padding = parseFloat(style.paddingBottom);
      var gap = Number.isFinite(padding) ? Math.max(PEEK_BOTTOM_GAP_PX, padding) : PEEK_BOTTOM_GAP_PX;
      var border = parseFloat(style.borderBottomWidth) || 0;
      return Math.round(bottom - top + el.scrollTop + gap + border);
    }

    /** PEEK is one height for every sheet, whatever the content. */
    function peekHeight() {
      return Math.min(sheetPeek(), fullHeight());
    }

    /**
     * The height the whole content needs: down to the lowest child that has
     * a box (a `display: none` child has none; a `visibility: hidden` one
     * keeps its place and counts). Null before anything is laid out.
     *
     * @returns {?number}
     */
    function contentHeight() {
      var bottom = -Infinity;
      Array.prototype.forEach.call(el.children, function (child) {
        var box = child.getBoundingClientRect();
        if (box.height > 0 && box.bottom > bottom) bottom = box.bottom;
      });
      if (!Number.isFinite(bottom)) return null;
      // A scroll region's box is the sheet's height, not its content's:
      // add what it hides, take off what it stretches past.
      var slack = 0;
      Array.prototype.forEach.call(el.querySelectorAll(SCROLLER_SELECTOR), function (scroller) {
        var outer = scroller.parentElement && scroller.parentElement.closest(SCROLLER_SELECTOR);
        if (!outer || !el.contains(outer)) slack += scrollerSlack(scroller);
      });
      var measured = heightTo(bottom) + Math.round(slack);
      return measured > 0 ? measured : null;
    }

    /**
     * HALF FITS ITS CONTENT (Hugo, 16 Oct), up to half the screen: down to
     * the element the content marks `data-sheet-half` when it marks one
     * (the route sheet stops under its profile), else to the end of the
     * content. A sheet with less to say than half a screen stops where it
     * ends rather than showing a band of empty card.
     *
     * A marker that reads `data-sheet-half="fit"` is capped at FULL's room
     * instead of half the screen: the route sheet's HALF is the point
     * header under a peek that already holds the profile, which on a short
     * phone runs past half the screen, and a non-staff route sheet has no
     * FULL to reveal what a half-screen cap would clip.
     */
    function halfHeight() {
      var marker = firstShownHalfMarker();
      var cap = marker && marker.getAttribute('data-sheet-half') === 'fit'
        ? fullHeight()
        : Math.round(window.innerHeight * 0.5);
      var measured = marker ? heightTo(marker.getBoundingClientRect().bottom) : contentHeight();
      return measured && measured > 0 ? Math.min(cap, measured) : cap;
    }

    /**
     * The first `data-sheet-half` element that has a box. Content may mark
     * one per alternative (the resort forecast marks the today tile in each
     * Base / Mid / Summit pane, and only the chosen pane is displayed), so
     * a hidden one must not stand for the shown one. None shown (the chosen
     * point has no forecast, so its pane has no today tile) is no marker:
     * half then fits the content, rather than a hidden "fit" marker
     * lifting it to FULL's room.
     *
     * @returns {Element|null}
     */
    function firstShownHalfMarker() {
      var markers = el.querySelectorAll('[data-sheet-half]');
      for (var i = 0; i < markers.length; i++) {
        if (markers[i].getBoundingClientRect().height > 0) return markers[i];
      }
      return null;
    }

    /** FULL fits its content too, up to the room under the date row. */
    function fullFitHeight() {
      var cap = fullHeight();
      var measured = contentHeight();
      return measured ? Math.min(cap, measured) : cap;
    }

    /**
     * Every sheet's heights, card or object sheet alike (Hugo, 15 Nov
     * 2026): PEEK one height for all, HALF and FULL fitting the content up
     * to half the screen and up to the room under the date row, its
     * max-height (--map-sheet-room). A sheet whose content overflows is
     * exactly that tall at FULL.
     *
     * @returns {Record<string, number>}
     */
    function heights() {
      return {
        peek: peekHeight(),
        half: halfHeight(),
        full: fullFitHeight(),
      };
    }

    /**
     * The root mark and the camera padding for the detent the sheet now
     * rests at. The map's furniture does not move: the sheet covers it. At
     * full the map is covered too, so the padding is left at the previous
     * detent's, which means a drag back down does not move the camera twice.
     */
    function applySurroundings() {
      if (!isOpen() || !current || !isPhone()) {
        markSheet(el, null, card);
        setLift(el, 0);
        return;
      }
      markSheet(el, current, card);
      // A card covers what it covers: no camera lift (SNOW-1486).
      if (card || current === 'full') return;
      setLift(el, Math.round(heights()[current] + bottomOffset()));
    }

    /** @param {string} name */
    function set(name) {
      if (detents.indexOf(name) === -1) return;
      current = name;
      // The detent goes on first: content may show or hide with it, and
      // the height is measured from what the detent shows.
      el.setAttribute('data-detent', name);
      fit(name);
      applySurroundings();
    }

    /**
     * A card's heights, measured with the card stood at its full room.
     *
     * A card's scroll region stretches to the card, so what it measures
     * depends on the height the card stands at: read where a card still
     * gliding stands, it under-read and chased its fit up a few pixels a
     * frame (its children resize with it, and each resize re-fits). Stood
     * at its room for the read, the card reads its content the same at any
     * height. Nothing paints in between, and a glide under way carries on
     * from where it stood: the card is pinned there with no transition
     * before the transition comes back. A scroll region with nothing left to
     * scroll at that room goes to its top, so each is put back where the
     * reader had it (SNOW-1751).
     *
     * @returns {{ peek: number, half: number, full: number }}
     */
    function heightsAtRoom() {
      var height = el.style.height;
      var transition = el.style.transition;
      var standing = el.getBoundingClientRect().height;
      var scrolled = Array.prototype.map.call(
        el.querySelectorAll(SCROLLER_SELECTOR),
        function (scroller) { return { el: scroller, top: scroller.scrollTop }; }
      );
      el.style.transition = 'none';
      el.style.height = 'var(--map-sheet-room)';
      var measured = heights();
      if (standing > 0) {
        el.style.height = standing + 'px';
        void el.offsetHeight;
        scrolled.forEach(function (/** @type {{el: Element, top: number}} */ was) {
          if (was.el.scrollTop !== was.top) was.el.scrollTop = was.top;
        });
      }
      el.style.transition = transition;
      el.style.height = height;
      return measured;
    }

    /**
     * Write the measured height of one detent onto the sheet.
     *
     * @param {string} name
     */
    function fit(name) {
      // A phone panel on its help keeps the height of the front it turned
      // from (panel_help.js), whatever the length of the words.
      if (el.getAttribute('data-sheet-height-held') === name) return;
      var measured = card ? heightsAtRoom() : heights();
      if (!Object.prototype.hasOwnProperty.call(measured, name)) return;
      var value = measured[name] + 'px';
      var prop = '--sheet-' + name + '-height';
      // Unchanged writes are skipped: the resize observer below fires on
      // this sheet's own children, and a no-op write must not loop it. So
      // is a change of a pixel or less: a stretched scroll region measures
      // from the sheet's own height, and sub-pixel rounding would flip it
      // between two values every frame (an empty Saved list did).
      var held = parseFloat(el.style.getPropertyValue(prop));
      if (Number.isFinite(held) && Math.abs(held - measured[name]) <= 1) return;
      // After a fold, a shorter fit keeps the height the sheet stands at.
      if (holdGrowth && name !== 'peek' && Number.isFinite(held) && measured[name] < held) return;
      el.style.setProperty(prop, value);
    }

    /**
     * @param {{ from?: number }} [options]
     *   ``from`` — the height another sheet, now closing, stood at: a card
     *   holds it until its body lands, as for a card's hand-off.
     */
    function open(options) {
      if (!card) closeOtherSheets(el);
      restoreHandle();
      syncAllowed();
      // From another panel, the height the reader had it at; the content
      // arriving later can still bring it down (the observer below) when
      // it does not allow that height.
      var carried = takeHandOff(card);
      holdGrowth = false;
      // Re-read at every open: a sheet that serves two kinds of content
      // can ask for a different first detent per kind (the place sheet
      // opens a resort at HALF, a saved pin at PEEK; Hugo, 27 Oct 2026).
      initial = core.initialDetent(detents, el.getAttribute('data-detent-initial'));
      // A sheet marked `data-detent-initial-wins` opens at its own first
      // detent even from a switch: Downloads opens at FULL, which fits its
      // content (Hugo, 19 Nov 2026). The handed height is still held until
      // its body lands, so the switch swaps in place before it grows.
      var keepsOwn = el.hasAttribute('data-detent-initial-wins');
      var detent = carried && !keepsOwn && detents.indexOf(carried.detent) !== -1 ? carried.detent : null;
      // A card's first detent lands at once, not by a height transition:
      // the browser holds the height the card stood at before it (the
      // 50dvh cap, or its bare loading line) as the start, and animating
      // from there grew the card from the foot of the screen, or to half
      // the screen and back, on every first open.
      var landing = card && !current;
      if (landing) el.style.transition = 'none';
      set(detent || /** @type {string} */ (initial));
      // Back on once two frames have painted: the owner's own changes on
      // the way in (the loading line, the card marks) land with it.
      if (landing) afterTwoFrames(function () { el.style.removeProperty('transition'); });
      var from = (carried && carried.height) || (options && options.from) || 0;
      if (card && from > 0 && isPhone() && !reducedMotion()) holdCard(from);
    }

    // A CARD SWITCH SWAPS IN PLACE (Hugo, 16 Nov 2026). The card coming
    // stands at the height the card going stood at until its body lands,
    // then the height transition carries it once to its own fit. A drag or
    // a close lets go at once.
    //
    // THE BODY HAS LANDED when nothing is still on its way: no HTMX request
    // from inside the card is in flight, and no element marked
    // `data-sheet-loading` (a loading line an owner fills by a plain fetch,
    // Today's) is left in it. It is read once the open's own task is over,
    // so what the owner paints on the way in counts: a body painted at once
    // (a visitor's sign-in prompt, an empty list) lets go on the next
    // frame, and a request started on the way in is waited for. Before
    // this the hold waited for the first change to the content after that
    // task, which a body painted at once never makes, so a signed-out Saved
    // stood still until the backstop (staging, 16 Nov 2026). A failed
    // request lets go as a landed one does. CARD_HOLD_MS is the backstop
    // for a body that never comes, and nothing should reach it.
    var cardHold = { on: false, armed: false, timer: 0 };
    // The requests swapping into this card, by their XHR. Heard on the
    // document and picked by their target: `htmx.ajax()` with a target and
    // no source (favourites.js, trips_panel.js, panel_rows_cache.js) fires
    // its events on document.body, not on the target (htmx 2.0.4). Keyed by
    // the XHR so a request whose target has left the card still clears.
    /** @type {Set<unknown>} */
    var loadsInFlight = new Set();
    document.addEventListener('htmx:beforeSend', function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      var target = detail && detail.target;
      if (target instanceof Node && el.contains(target)) loadsInFlight.add(detail.xhr || detail);
    });
    document.addEventListener('htmx:afterRequest', function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || !loadsInFlight.delete(detail.xhr || detail)) return;
      releaseCardWhenLanded();
    });
    /** Whether any of the body is still on its way. */
    function bodyOnItsWay() {
      return loadsInFlight.size > 0 || !!el.querySelector('[data-sheet-loading]');
    }
    /** @param {number} height */
    function holdCard(height) {
      // Already shown at its own detent by now (the owner reveals it before
      // the detent lands): jump to the held height, never animate to it.
      el.style.transition = 'none';
      el.style.height = height + 'px';
      void el.offsetHeight;
      el.style.removeProperty('transition');
      cardHold.on = true;
      cardHold.armed = false;
      clearTimeout(cardHold.timer);
      setTimeout(function () {
        cardHold.armed = true;
        releaseCardWhenLanded();
      }, 0);
      cardHold.timer = window.setTimeout(function () {
        if (!cardHold.on) return;
        // A body that never came: say so, so a sheet that leans on this
        // is found rather than felt as a five-second stall.
        console.warn('[MapSheet] #' + el.id + ' held for its body until the backstop');
        releaseCard();
      }, CARD_HOLD_MS);
    }
    function releaseCard() {
      if (!cardHold || !cardHold.on) return;
      cardHold.on = false;
      clearTimeout(cardHold.timer);
      el.style.removeProperty('height');
    }
    function releaseCardWhenLanded() {
      if (!cardHold || !cardHold.on || !cardHold.armed || bodyOnItsWay()) return;
      var later = typeof window.requestAnimationFrame === 'function'
        ? window.requestAnimationFrame
        : function (fn) { fn(); };
      later(function () {
        if (!bodyOnItsWay()) releaseCard();
      });
    }

    function reset() {
      releaseCard();
      current = null;
      drag = null;
      suppressClick = false;
      el.removeAttribute('data-detent');
      el.removeAttribute('data-sheet-dragging');
      el.removeAttribute('data-sheet-height-held');
      el.style.removeProperty('--sheet-drag-height');
      el.style.removeProperty('--sheet-half-height');
      el.style.removeProperty('--sheet-full-height');
      holdGrowth = false;
      markSheet(el, null, card);
      setLift(el, 0);
    }

    /** Re-read the content's `data-sheet-detents`, if it marks one. */
    function syncAllowed() {
      var marker = el.querySelector('[data-sheet-detents]');
      if (!marker) {
        detents = declared;
        return;
      }
      var allowed = core.parseDetents(marker.getAttribute('data-sheet-detents'));
      var narrowed = declared.filter(function (name) {
        return allowed.indexOf(name) !== -1;
      });
      detents = narrowed.length ? narrowed : declared;
    }

    function restoreHandle() {
      if (handle && !el.contains(handle)) el.insertBefore(handle, el.firstChild);
    }

    // Every caller fills the sheet by replacing its children (innerHTML, an
    // HTMX swap), which takes the handle with them. Put it back, and re-fit
    // the resting detent to the new content.
    if (typeof MutationObserver === 'function') {
      new MutationObserver(function () {
        restoreHandle();
        syncAllowed();
        releaseCardWhenLanded();
        if (!current || !isOpen()) return;
        // New content that no longer allows the detent the sheet rests at
        // (FULL, for a day with no bulletin) brings it down to the highest
        // it does allow.
        if (detents.indexOf(current) === -1) set(detents[detents.length - 1]);
        else set(current);
        observeChildren();
      }).observe(el, { childList: true });
    }

    // Content that changes height IN PLACE (the route sheet's point header
    // replacing its title, a readout filling in) re-fits the detent the
    // sheet rests at; a swap is the observer above's. Not while a finger
    // holds the sheet: the drag height wins until it settles.
    var resizes = typeof ResizeObserver === 'function'
      ? new ResizeObserver(function () {
        if (!current || !isOpen() || el.hasAttribute('data-sheet-dragging')) return;
        fit(current);
        applySurroundings();
      })
      : null;
    function observeChildren() {
      if (!resizes) return;
      resizes.disconnect();
      Array.prototype.forEach.call(el.children, function (child) {
        resizes.observe(child);
      });
    }
    observeChildren();

    // Rows loaded INTO A NESTED SCROLLER (Today's cards replacing "Loading
    // today…", a Saved list filling in) change the scroller's scroll height
    // and not its box, so neither observer above sees them; the upper
    // detents fit the content, so re-fit once per frame on any deeper
    // change. Only the fit runs: the handle and the allowed detents are the
    // direct-children observer's.
    var refitQueued = false;
    function queueRefit() {
      if (refitQueued) return;
      refitQueued = true;
      var run = function () {
        refitQueued = false;
        if (!current || !isOpen() || el.hasAttribute('data-sheet-dragging')) return;
        fit(current);
        applySurroundings();
      };
      if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(run);
      else run();
    }
    if (typeof MutationObserver === 'function') {
      new MutationObserver(function (records) {
        for (var i = 0; i < records.length; i += 1) {
          if (records[i].target !== el) {
            // New content (Today's cards for another day) fits afresh.
            holdGrowth = false;
            releaseCardWhenLanded();
            queueRefit();
            return;
          }
        }
      }).observe(el, { childList: true, subtree: true, characterData: true });
    }

    // A <details> opened or folded in place (a Today card, SNOW-1577)
    // changes no child list and, inside a nested scroller, no child's box,
    // so neither observer above sees it. `toggle` does not bubble: listen
    // in the capture phase. The re-fit grows the sheet and never shrinks it
    // (holdGrowth, above).
    el.addEventListener('toggle', function (event) {
      if (!(event.target instanceof Element) || event.target.tagName !== 'DETAILS') return;
      holdGrowth = true;
      queueRefit();
    }, true);

    /**
     * Route a pointer's later events to `node`, where the browser allows it.
     *
     * @param {Element|null} node
     * @param {number} pointerId
     */
    function capture(node, pointerId) {
      if (!node || !node.setPointerCapture) return;
      try {
        node.setPointerCapture(pointerId);
      } catch (_error) {
        // A synthetic or already-released pointer cannot be captured; the
        // drag still works while the pointer stays on the sheet.
      }
    }

    /** @param {EventTarget|null} target */
    function isDragSurface(target) {
      var node = /** @type {HTMLElement|null} */ (target);
      if (!node || !node.closest) return false;
      if (handle && handle.contains(node)) return true;
      var header = node.closest('[data-sheet-drag]');
      if (!header || !el.contains(header)) return false;
      // A control inside a draggable header keeps its own press; a label
      // is its input's (the Saved tabs, SNOW-1486).
      return !node.closest('button, a, input, select, textarea, label, [role="menu"]');
    }

    /** Whether the sheet rests at the tallest detent it allows. */
    function atTop() {
      return current === detents[detents.length - 1];
    }

    /**
     * The scrollers between a press and the sheet, the sheet included:
     * every element on that path whose content overflows a box that
     * scrolls. Only the tallest detent scrolls (static/css/map.css), so
     * below it this is empty in practice.
     *
     * @param {Element} node
     * @returns {Array<Element>}
     */
    function scrollersFrom(node) {
      /** @type {Array<Element>} */
      var found = [];
      /** @type {Element|null} */
      var at = node;
      while (at && el.contains(at)) {
        if (at.scrollHeight > at.clientHeight + 1) {
          var overflow = window.getComputedStyle(at).overflowY;
          if (overflow === 'auto' || overflow === 'scroll') found.push(at);
        }
        if (at === el) break;
        at = at.parentElement;
      }
      return found;
    }

    /**
     * Whether a press on the sheet's body may become a drag of the sheet
     * (Hugo, 25 Oct 2026): any touch on a phone, not a mouse, which has the
     * wheel for the content and the handle for the sheet, and not on a
     * field, a menu or content that keeps its press. At the tallest detent
     * the body scrolls, so a press on content already scrolled down is the
     * start of a scroll, never a drag: only at the top of the scroll does a
     * pull down take the sheet with it.
     *
     * @param {PointerEvent} event
     */
    function isBodyDragStart(event) {
      if (event.pointerType === 'mouse') return false;
      var node = /** @type {HTMLElement|null} */ (event.target);
      if (!node || !node.closest || !el.contains(node)) return false;
      if (node.closest(BODY_NO_DRAG)) return false;
      if (!atTop()) return true;
      return !scrollersFrom(node).some(function (scroller) {
        return scroller.scrollTop > 0;
      });
    }

    el.addEventListener('pointerdown', function (event) {
      // A new press starts a new gesture: a suppression left by a drag
      // whose finger lifted off the handle (no click followed) ends here.
      suppressClick = false;
      if (!current || !isPhone() || drag || fitted()) return;
      var body = false;
      if (!isDragSurface(event.target)) {
        // A card drags from its handle and header only: the list scrolls.
        if (card || !isBodyDragStart(event)) return;
        body = true;
      }
      // A handle or header press holds the pointer from the start: the
      // card's handle sits at its top edge, so the first move of a pull up
      // leaves the sheet, and an uncaptured mouse would then drag nothing
      // and click the map behind (SNOW-1486). Capturing on the pressed
      // node keeps a tap's click on the handle, which steps the detent.
      if (!body) capture(/** @type {Element|null} */ (event.target), event.pointerId);
      var now = event.timeStamp || Date.now();
      var startHeight = el.getBoundingClientRect().height;
      drag = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        startHeight: startHeight,
        // The detent the drag leaves, which settle() steps one level from
        // in the drag's direction (SNOW-1524).
        startDetent: current,
        moved: false,
        body: body,
        samples: [{ t: now, h: startHeight }],
      };
    });

    el.addEventListener('pointermove', function (event) {
      if (!drag || event.pointerId !== drag.id) return;
      var dy = drag.startY - event.clientY;
      if (!drag.moved) {
        if (drag.body) {
          var dx = event.clientX - drag.startX;
          if (Math.max(Math.abs(dx), Math.abs(dy)) < BODY_SLOP_PX) return;
          // Sideways is the content's; and at the tallest detent a push up
          // over content with more below it is a scroll, not a drag.
          var sideways = Math.abs(dx) > Math.abs(dy);
          var scrollsOn = dy > 0 && atTop() && scrollersFrom(/** @type {Element} */ (event.target)).some(function (scroller) {
            return scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 1;
          });
          if (sideways || scrollsOn) {
            drag = null;
            return;
          }
        } else if (Math.abs(dy) < DRAG_SLOP_PX) {
          return;
        }
        drag.moved = true;
        // A body drag captures the pointer on the sheet itself, so content
        // with a gesture of its own (the route profile's scrub) stops
        // hearing a finger that is now moving the sheet.
        if (drag.body) capture(el, event.pointerId);
        releaseCard();
        el.setAttribute('data-sheet-dragging', '');
      }
      var height = core.clampHeight(drag.startHeight + dy, fullHeight());
      el.style.setProperty('--sheet-drag-height', height + 'px');
      var now = event.timeStamp || Date.now();
      drag.samples.push({ t: now, h: height });
      while (drag.samples.length > 2 && now - drag.samples[0].t > VELOCITY_WINDOW_MS) {
        drag.samples.shift();
      }
      event.preventDefault();
    });

    /** @param {PointerEvent} event */
    function endDrag(event) {
      if (!drag || event.pointerId !== drag.id) return;
      var finished = drag;
      drag = null;
      if (!finished.moved) return;
      // A drag ends in a click on whatever it began on — the handle or a
      // header, both of which step the sheet on a click (below) — so it
      // swallows that one. The next pointerdown clears it either way.
      suppressClick = true;
      if (finished.body) bodyDragEndedAt = performance.now();
      var first = finished.samples[0];
      var last = finished.samples[finished.samples.length - 1];
      var elapsed = last.t - first.t;
      var velocity = elapsed > 0 ? (last.h - first.h) / elapsed : 0;
      el.removeAttribute('data-sheet-dragging');
      el.style.removeProperty('--sheet-drag-height');
      var next = core.settle({
        detents: reachable(),
        heights: heights(),
        height: last.h,
        velocity: event.type === 'pointercancel' ? 0 : velocity,
        // Directional settling is for object sheets only (SNOW-1524's scope
        // leaves the Saved, Today and roundel cards alone): a card passes no
        // start, so it keeps the nearest-detent rule.
        start: card ? undefined : finished.startDetent,
        startHeight: card ? undefined : finished.startHeight,
      });
      if (next === 'close') {
        if (opts.onClose) opts.onClose();
        if (opts.onDragClosed) opts.onDragClosed();
        return;
      }
      if (next) set(next);
    }

    el.addEventListener('pointerup', endDrag);
    el.addEventListener('pointercancel', endDrag);

    // The browser must not pan under a body drag. Below the tallest detent
    // the sheet's `touch-action: pan-x` (static/css/map.css) already keeps
    // vertical pans away; at the tallest one the body scrolls, so a drag
    // that moves the sheet, and a pull down at the top of the scroll that
    // is about to, cancel their touchmoves here. Pointer events fire before
    // the touchmove of the same movement, so `moved` is already decided.
    // Pulling down is cancelled before the slop is crossed because by then
    // the browser may have started an overscroll it will not give back.
    el.addEventListener(
      'touchmove',
      function (event) {
        if (!drag || !drag.body || !event.cancelable) return;
        if (drag.moved) {
          event.preventDefault();
          return;
        }
        var touch = event.touches && event.touches[0];
        if (!touch) return;
        var down = touch.clientY - drag.startY;
        if (down > 0 && down >= Math.abs(touch.clientX - drag.startX)) event.preventDefault();
      },
      { passive: false },
    );

    // A body drag that lifts over a link or a button does not press it.
    el.addEventListener(
      'click',
      function (event) {
        if (performance.now() - bodyDragEndedAt > BODY_CLICK_GRACE_MS) return;
        bodyDragEndedAt = -Infinity;
        event.preventDefault();
        event.stopPropagation();
      },
      true,
    );

    // A press on the handle, or a tap on a header the content marks
    // draggable (not on a control inside it), steps up a detent and back
    // to the lowest from the top (2026-10-19). The handle is a 36px bar;
    // the header is the row a reader actually aims at, and it already
    // took a drag, so a tap that did nothing read as a sheet that does not
    // open. The handle is also the keyboard's way in: Enter and Space on
    // it are clicks.
    el.addEventListener('click', function (event) {
      var target = /** @type {Node|null} */ (event.target);
      var onHandle = !!(handle && target && handle.contains(target));
      if (!onHandle && (!isPhone() || !isDragSurface(target))) return;
      if (suppressClick) {
        suppressClick = false;
        return;
      }
      if (!current || fitted()) return;
      var next = core.nextDetent(reachable(), current);
      if (next) set(next);
    });

    window.addEventListener('resize', function () {
      if (!current) return;
      fit(current);
      applySurroundings();
    });

    /**
     * Rest at a detent for content the owner has just swapped in: measured
     * afresh, so a height kept after a fold (holdGrowth) or held for a body
     * on its way does not outlive the content it was for.
     *
     * @param {string} name
     */
    function rest(name) {
      holdGrowth = false;
      releaseCard();
      set(name);
    }

    return {
      open: open,
      reset: reset,
      rest: rest,
      set: set,
      current: function () {
        return current;
      },
    };
  }

  /**
   * The Saved rail's buttons (public/partials/_map_saved_rail.html,
   * SNOW-1520): its five roundels, each `data-saved-choice`, and the star
   * that opens them as a row on a short viewport. Each roundel opens or
   * switches Saved itself (static/js/saved_panel.js), and the star only
   * unfolds the row, so a Saved sheet reads none of them as a tap outside
   * it: Trips switching Places to Trips, or the star showing the row over
   * an open Saved, would otherwise see the sheet closed by that tap.
   */
  var SAVED_ROUNDELS = '[data-saved-choice], #map-saved-star';

  /**
   * Wire one sheet element and return its controller.
   *
   * @param {HTMLElement} el - The sheet container ([data-overlay], hidden).
   * @param {{ triggerSelector?: string, savedTab?: boolean, onBeforeOpen?: function(): void, onTeardown?: function(): void }} [options]
   *   ``triggerSelector`` — the control that opens the sheet. Its own click
   *   handler does the opening, so a click on it must not also be read as
   *   an outside click and close what just opened.
   *   ``savedTab`` — the sheet is one of Saved's five tabs: every Saved
   *   roundel (SAVED_ROUNDELS) is one of its triggers too.
   *   ``onBeforeOpen`` — runs before the sheet is revealed.
   *   ``onTeardown`` — runs after every close, by whichever route (Escape,
   *   click-outside, the ×, a drag below peek, another overlay opening).
   *   SNOW-1239: the object sheets abort their request in flight here, so
   *   an answer for a sheet already closed never lands in it.
   * @returns {{ open: function({ awaiting?: boolean }=): void, close: function(): void, isOpen: function(): boolean, detent: function(string): void, pending: function({ keep?: Element|null }=): void, element: HTMLElement }}
   */
  function attach(el, options) {
    var opts = options || {};

    function isOpen() {
      return !el.hasAttribute('hidden');
    }

    // SNOW-1097: null unless the partial declared detents.
    var detents = bindDetents(el, { onClose: close, onDragClosed: announceDismissed });
    // An object sheet: one with detents that is not the inset card
    // (SNOW-1486). Only those keep their content up while the next loads,
    // carry a desktop panel's height across a swap and take over from
    // another open sheet's height; a card renders on a desktop as before.
    var objectSheet = el.hasAttribute('data-detents') && !el.hasAttribute('data-sheet-card');
    var objectDetents = !!detents && objectSheet;

    // ONE PANEL, NEW CONTENT (Hugo, 27 Oct 2026). Tapping from one resort,
    // region or weather point to the next used to empty the open sheet down
    // to a loading line and grow it again when the answer landed, so the
    // panel bobbed down and up between every two places. Now the owner
    // marks the open sheet `pending` and keeps what it shows, dimmed, until
    // the new body replaces it in one swap; a phone sheet then glides from
    // one detent height to the next (its height is a CSS transition), and a
    // desktop panel, which is as tall as its content and so has no height
    // to transition, is carried from its old height to its new one here
    // (`morph`). Only the object sheets do this — the ones with detents.
    var lastHeight = 0;
    var morphTimer = 0;
    var holding = false;
    var holdTimer = 0;

    /** Let go of a morph's inline height: the panel fits its content again. */
    function endMorph() {
      clearTimeout(morphTimer);
      el.removeAttribute('data-sheet-morphing');
      el.style.removeProperty('height');
    }

    /**
     * Carry a desktop panel from `from` px to the height its content now
     * needs. Nothing on a phone, where the detent heights transition in CSS,
     * or for a reader who asked for less motion.
     *
     * @param {number} from
     */
    function morph(from) {
      if (!(from > 0) || isPhone() || reducedMotion()) return;
      endMorph();
      var to = el.getBoundingClientRect().height;
      if (Math.abs(to - from) < 2) return;
      el.style.height = from + 'px';
      // The start height is laid out before the transition is switched on
      // and the end height set, or the browser sees one change, not two.
      void el.offsetHeight;
      el.setAttribute('data-sheet-morphing', '');
      el.style.height = to + 'px';
      morphTimer = window.setTimeout(endMorph, MORPH_RELEASE_MS);
    }

    /**
     * Dim what the open sheet shows while the next item's body is fetched,
     * keeping `keep` (and the handle) at full strength — the region sheet
     * repaints its peek row for the new region at once and keeps that.
     *
     * @param {Element} parent
     * @param {Element|null} keep
     */
    function markStale(parent, keep) {
      Array.prototype.forEach.call(parent.children, function (child) {
        if (child.hasAttribute('data-sheet-handle') || child === keep) return;
        if (keep && child.contains(keep)) {
          markStale(child, keep);
          return;
        }
        child.setAttribute('data-sheet-stale', '');
      });
    }

    /**
     * The open sheet is about to show something else: keep the current
     * content up, dimmed, until the swap. (map_panel_trail.js scrolls it
     * back to the top when the swap brings another place.)
     *
     * @param {{ keep?: Element|null }} [options]
     */
    function pending(options) {
      if (!isOpen()) return;
      var o = options || {};
      el.setAttribute('data-sheet-pending', '');
      el.setAttribute('aria-busy', 'true');
      markStale(el, o.keep || null);
    }

    function clearPending() {
      el.removeAttribute('data-sheet-pending');
      el.removeAttribute('aria-busy');
      Array.prototype.forEach.call(el.querySelectorAll('[data-sheet-stale]'), function (node) {
        node.removeAttribute('data-sheet-stale');
      });
    }

    // What is dimmed belongs to the place the reader has left: its star,
    // Share, Rename and Delete still name that place, so they act on
    // nothing until the swap (a press on one is swallowed here, before
    // favourites.js's document handler or the owner's own sees it). The ×
    // still closes the sheet. map.css takes the pointer off them too, so a
    // finger on them drags the sheet as it would anywhere else.
    /** @param {Event} event */
    function swallowStale(event) {
      if (!el.hasAttribute('data-sheet-pending')) return;
      var target = /** @type {Element|null} */ (event.target instanceof Element ? event.target : null);
      if (!target || !target.closest('[data-sheet-stale]')) return;
      if (target.closest('[data-action="dismiss"]')) return;
      event.preventDefault();
      event.stopPropagation();
    }
    if (objectDetents) {
      el.addEventListener('click', swallowStale, true);
      el.addEventListener('submit', swallowStale, true);
    }

    if (objectDetents && typeof ResizeObserver === 'function') {
      new ResizeObserver(function () {
        lastHeight = isOpen() ? el.getBoundingClientRect().height : 0;
      }).observe(el);
    }

    // Every owner fills the sheet by replacing its children, so a swap is a
    // childList change. The height the panel had is the ResizeObserver's
    // last reading (layout already holds the new content by now), or, mid
    // morph, the height the transition has reached.
    var swaps = objectDetents && typeof MutationObserver === 'function'
      ? new MutationObserver(function () {
        if (!isOpen()) return;
        if (holding) {
          releaseHold();
          return;
        }
        clearPending();
        morph(el.hasAttribute('data-sheet-morphing') ? el.getBoundingClientRect().height : lastHeight);
      })
      : null;
    if (swaps) swaps.observe(el, { childList: true });

    /**
     * Everything a close does beyond hiding. Split out because a dismissal
     * routed through overlays.js has already hidden the element.
     */
    function teardown() {
      window.PlacePicker?.deactivate();
      holding = false;
      clearTimeout(holdTimer);
      endMorph();
      el.innerHTML = '';
      clearPending();
      el.removeAttribute('data-sheet-handover');
      lastHeight = 0;
      if (detents) detents.reset();
      if (opts.onTeardown) opts.onTeardown();
    }

    /**
     * Stop holding a handed-over sheet at the old sheet's height: the phone
     * detent's own height takes over through its transition, and a desktop
     * panel is carried to its content's.
     */
    function releaseHold() {
      if (!holding) return;
      holding = false;
      clearTimeout(holdTimer);
      if (isPhone()) {
        el.style.removeProperty('height');
        return;
      }
      morph(el.getBoundingClientRect().height);
    }

    /**
     * @param {{ awaiting?: boolean }} [options]
     *   ``awaiting`` — the owner has asked for the body and shows a loading
     *   line meanwhile. A sheet handed over from another one then holds the
     *   other's height until the body lands (or HOLD_MS passes), so the
     *   loading line does not shrink it to a sliver first.
     */
    function open(options) {
      // HANDED OVER, NOT DROPPED AND RAISED (Hugo, 27 Oct 2026). From a
      // resort to a weather point, or a region to a resort, one object sheet
      // closes as another opens. Read the height the open one stands at
      // before the announcement below closes it, and open this one from
      // there: it resizes to its own height rather than the reader watching
      // one panel slide away and the next slide up from the foot.
      var from = objectDetents && !isOpen() ? openSheetHeight(el) : 0;
      if (reducedMotion()) from = 0;
      // A card opening over another sheet takes over from it as well: no
      // first-open rise, and its height held until its body lands.
      var cardFrom = detents && !objectSheet && !isOpen() && isPhone() && !reducedMotion()
        ? openSheetHeight(el)
        : 0;
      if (cardFrom > 0) el.removeAttribute('data-tab-open');
      var handover = from > 0 && isPhone();
      var hold = from > 0 && !!(options && options.awaiting);
      // SNOW-658: only one overlay is open over the map at a time. Announce
      // BEFORE the sheet is revealed, so the surface being replaced is gone
      // by the time this one is on screen.
      window.pwaMapOverlays?.opening(el.id);
      if (opts.onBeforeOpen) opts.onBeforeOpen();
      if (el.hasAttribute('data-detents')) placeCardTop();
      if (handover) {
        // No slide from the foot (map.css's @starting-style skips a sheet
        // handed over), and the old sheet's height to start from.
        el.setAttribute('data-sheet-handover', '');
        el.style.height = from + 'px';
      }
      el.removeAttribute('hidden');
      // SNOW-658: on desktop the sheet is a floating card, and
      // includes/_overlay_sheet.html can only put it in a fixed viewport
      // corner — which is where the season scrubber and the bottom-right
      // roundel column already are. window.pwaOverlayBounds measures the room
      // those leave (the same measurement the layers menu makes) and insets
      // the sheet into it. Opt-in per sheet rather than a sweep over
      // [data-overlay]: the same partial renders inline in the component
      // library. A no-op below the `sm` breakpoint, where the bottom dock is
      // the right shape.
      window.pwaOverlayBounds?.positionSheet(el);
      if (detents) detents.open({ from: cardFrom });
      // A sheet landing at PEEK has nothing to wait for: peek is the title
      // row (--map-sheet-peek), whatever the body, so it neither holds the
      // old height nor glides down from it. A glide is a height
      // transition, which runs on the main thread, and the work a region
      // pick starts held it at the old height as a tall empty card for up
      // to two seconds on staging (16 Nov 2026). It drops in place instead.
      var atPeek = handover && el.getAttribute('data-detent') === 'peek';
      if (atPeek) hold = false;
      // What the owner painted before opening (its loading line) and the
      // handle put back on the way in are not the body landing.
      if (swaps) swaps.takeRecords();
      if (hold) {
        // The body is on its way: stay at the old height until it lands.
        if (!handover) el.style.height = from + 'px';
        holding = true;
        holdTimer = window.setTimeout(releaseHold, HOLD_MS);
      } else if (atPeek) {
        el.style.transition = 'none';
        el.style.removeProperty('height');
        void el.offsetHeight;
        afterTwoFrames(function () { el.style.removeProperty('transition'); });
      } else if (handover) {
        // Laid out at the old height, then let go: the detent's own height
        // takes over through the sheet's height transition.
        void el.offsetHeight;
        el.style.removeProperty('height');
      } else if (from > 0) {
        morph(from);
      }
      el.focus();
    }

    function close() {
      el.setAttribute('hidden', '');
      teardown();
    }


    /** Say the reader closed this sheet themselves (SNOW-1759). */
    function announceDismissed() {
      el.dispatchEvent(new CustomEvent('snowdesk:sheet-dismissed', { bubbles: true }));
    }

    document.addEventListener('overlay:dismissed', function (event) {
      if ((event.detail && event.detail.overlay) !== el) return;
      teardown();
      announceDismissed();
    });

    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      if (!isOpen()) return;
      close();
      announceDismissed();
    });

    // Click-outside closes — except while the user is working the map or
    // the place-picker to position a pin, and except on the trigger, whose
    // own handler owns the open.
    document.addEventListener('click', function (event) {
      if (!isOpen()) return;
      var target = /** @type {HTMLElement} */ (event.target);
      if (!target || !target.closest) return;
      if (el.contains(target)) return;
      // A node taken out of the page during this click was replaced by
      // whatever it did, so where it was cannot be told: the Today card's
      // day menu swaps its own title, menu and all, when it picks a day
      // (Hugo, 1 Dec 2026: "When I select tomorrow the sheet closes"). A
      // swap in place never reads as a tap outside.
      if (!target.isConnected) return;
      if (opts.triggerSelector && target.closest(opts.triggerSelector)) return;
      if (opts.savedTab && target.closest(SAVED_ROUNDELS)) return;
      if (target.closest('#map')) return;
      if (target.closest('[data-place-picker]')) return;
      // A row that opens another map panel, or the back pill, hands over
      // to that panel (map_panel_trail.js). The region sheet's own resort
      // handler opens the resort sheet DURING this click, so without this
      // the newly open sheet read the tap as one outside it and closed
      // straight away (Hugo, 25 Oct 2026).
      if (target.closest('[data-panel-open], [data-panel-back]')) return;
      // SNOW-1476: the installed phone app's tab bar and the Saved tabs
      // open and close the panels themselves (static/js/app_tabbar.js,
      // static/js/saved_panel.js); a tap there is not a tap outside to
      // close on.
      if (target.closest('[data-app-tab], [data-saved-tabs]')) return;
      // SNOW-1771: the phone's walkthrough opens the Avalanche panel from its
      // own Next and Back (map_help.js "show-panel"), DURING this click; the
      // panel read the same click as a tap outside it and closed at once.
      // The tour's card is not outside the panel it is showing.
      if (target.closest('#map-help-overlay')) return;
      // SNOW-1734: a panel's add button opens the native file picker by a
      // programmatic click on a hidden file input that sits outside the
      // sheet (routes.js, #route-upload-input). That click bubbles here;
      // it is the panel's own doing, not a tap outside, and closing on it
      // left the upload's card written into a hidden sheet.
      if (target.matches && target.matches('input[type="file"]')) return;
      close();
    });

    // SNOW-658: one mechanism for "only one overlay at a time", registered
    // here rather than by each caller — both sheets reach the map through
    // this controller, so this is the one place that knows they are map
    // overlays at all.
    //
    // SNOW-1195: a sheet that declares detents is an object sheet — the
    // region, place and weather sheets. The calendar spares those, so a
    // change of day reloads the sheet rather than closing it.
    window.pwaMapOverlays?.register(el.id, {
      isOpen: isOpen,
      close: close,
      objectSheet: objectSheet,
    });

    /**
     * Rest a phone sheet at a named detent, as a drag there would (the
     * resort walkthrough raises the place sheet to show the row it asks
     * for, SNOW-1231; a phone panel turned over to its help rests at FULL,
     * SNOW-1757). Nothing on a desktop, or for a sheet without it.
     *
     * @param {string} name
     * @returns {void}
     */
    function detent(name) {
      if (detents && isOpen() && isPhone()) detents.rest(name);
    }

    return {
      open: open,
      close: close,
      isOpen: isOpen,
      detent: detent,
      pending: pending,
      element: el,
    };
  }

  // How long the "?" card's glide from a handed-over height runs: the
  // detent sheets' own height transition (map.css, the phone card block).
  var TAKE_OVER_MS = 240;

  /**
   * Show a card with no detents (the "?" menu) in the place of the sheet
   * that just handed off (Hugo, 16 Nov 2026: a switch swaps in place). It
   * skips its own fade-in, which showed the map through it, starts at the
   * height the sheet going stood at, and glides once to its own. With no
   * hand-off, or off a phone, it opens as it is.
   *
   * @param {HTMLElement} el The card, already shown.
   */
  function takeOver(el) {
    // From either kind of sheet: the "?" card has no detent to carry, only
    // a height, so a peeking region or resort hands over as well as a card.
    var taken = handedOff;
    handedOff = null;
    if (taken && Date.now() - taken.at > HAND_OFF_MS) taken = null;
    if (!taken || !taken.height || !isPhone()) return;
    el.style.animation = 'none';
    if (reducedMotion()) return;
    var own = el.getBoundingClientRect().height;
    if (!own || Math.abs(own - taken.height) <= 1) return;
    el.style.transition = 'none';
    el.style.height = taken.height + 'px';
    void el.offsetHeight;
    el.style.transition = 'height ' + TAKE_OVER_MS + 'ms cubic-bezier(0.32, 0.72, 0, 1)';
    el.style.height = own + 'px';
    window.setTimeout(function () {
      el.style.removeProperty('transition');
      el.style.removeProperty('height');
    }, TAKE_OVER_MS + 40);
  }

  window.MapSheet = {
    attach: attach,
    bindDetents: bindDetents,
    handOff: handOff,
    takeOver: takeOver,
    toast: toast,
    canQueueMutations: canQueueMutations,
  };
}());
