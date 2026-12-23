// @ts-check
/*
 * static/js/intro_carousel.js — the intro's swiping cards and their dots
 * (SNOW-1730, moved out of map_intro.js).
 *
 * The intro (public/partials/_map_intro.html) is shown in two places: over
 * the map (#map-intro, static/js/map_intro.js) and as the phone homepage
 * (#home-intro, static/js/home_intro.js). Both carry the same carousel: a
 * CSS scroll-snap list of cards ([data-intro-cards] > [data-intro-card])
 * with one dot button a card ([data-intro-dot]). This module keeps the
 * dots, and aria-current, on the card the list is snapped to as it moves,
 * and scrolls the list to a dot's card when one is pressed, for a mouse
 * with no sideways scroll.
 *
 * The list comes to rest on 'scrollend', or, in a browser without it
 * (older Safari), once it has been still for SETTLE_MS. Either way the
 * caller's onSettle hears the card it rests on: map_intro.js reports it as
 * 'map.intro.card'. A fling that passes cards reports only the last.
 *
 * Exports (frozen `self.pwaIntroCarousel`):
 *
 *   SETTLE_MS                                    the pause that counts as rest
 *   snappedIndex(scrollLeft, stride, count, maxScroll)  the card it is on
 *   attach(root, {reducedMotion, onSettle})      → {current, moveTo, reset,
 *                                                   scrollToCard, cancel}
 *
 * Loaded before map_intro.js in static/js/bundles/map_surfaces.txt, and by
 * public/home.html's extra_js before home_intro.js.
 */

(function () {
  'use strict';

  /**
   * How long the list must be still, where the browser has no 'scrollend',
   * before the card it is on counts as the one it came to rest on.
   */
  const SETTLE_MS = 150;

  /**
   * The card a scroll-snap carousel is on: the nearest whole stride,
   * clamped to the cards there are. A card narrower than the list means
   * the last card can never scroll to the start, so a list scrolled to
   * its end is on the last card.
   *
   * @param {number} scrollLeft The list's scroll offset.
   * @param {number} stride One card's width plus the gap.
   * @param {number} count How many cards there are.
   * @param {number} [maxScroll] The furthest the list scrolls
   *   (scrollWidth - clientWidth); unknown when omitted.
   * @returns {number} 0-based index.
   */
  function snappedIndex(scrollLeft, stride, count, maxScroll) {
    if (!(count > 0)) return 0;
    if (!(stride > 0)) return 0;
    if (typeof maxScroll === 'number' && maxScroll > 0 && scrollLeft >= maxScroll - 1) {
      return count - 1;
    }
    const index = Math.round(Math.max(0, scrollLeft) / stride);
    return Math.min(count - 1, index);
  }

  /**
   * @typedef {Object} CarouselOptions
   * @property {boolean} [reducedMotion] A dot jumps to its card, no smooth scroll.
   * @property {(index: number) => void} [onSettle] Hears the 0-based card
   *   the list comes to rest on.
   */

  /**
   * @typedef {Object} Carousel
   * @property {() => number} current The 0-based card the list is on.
   * @property {(index: number) => void} moveTo Put the dots on card `index`.
   * @property {() => void} reset Back to the first card, at once.
   * @property {(index: number) => void} scrollToCard Scroll to card `index`.
   * @property {() => void} cancel Drop a rest not yet heard.
   */

  /**
   * Bind the carousel inside `root`.
   *
   * @param {Element} root The intro.
   * @param {CarouselOptions} [options]
   * @returns {Carousel}
   */
  function attach(root, options) {
    const opts = options || {};
    const list = /** @type {HTMLElement|null} */ (root.querySelector('[data-intro-cards]'));
    const cards = /** @type {HTMLElement[]} */ (Array.from(root.querySelectorAll('[data-intro-card]')));
    const dots = Array.from(root.querySelectorAll('[data-intro-dot]'));
    // Read as the carousel binds: a browser has scrollend or it does not.
    const hasScrollEnd = 'onscrollend' in window;

    let current = 0;

    /**
     * Put the dots on card `index`, as the list moves.
     *
     * @param {number} index
     */
    const moveTo = (index) => {
      current = index;
      dots.forEach((dot, i) => {
        dot.classList.toggle('map-intro-dot--on', i === index);
        if (i === index) dot.setAttribute('aria-current', 'true');
        else dot.removeAttribute('aria-current');
      });
    };

    /** The card the list is on, from its scroll offset. */
    const readSnap = () => {
      if (!list || !cards.length) return;
      const stride = cards.length > 1
        ? cards[1].offsetLeft - cards[0].offsetLeft
        : list.clientWidth;
      moveTo(snappedIndex(
        list.scrollLeft,
        stride,
        cards.length,
        list.scrollWidth - list.clientWidth,
      ));
    };

    /** @type {ReturnType<typeof setTimeout>|undefined} */
    let settleTimer;

    /** Drop a rest the list has not yet come to. */
    const cancel = () => {
      clearTimeout(settleTimer);
      settleTimer = undefined;
    };

    /** The list has come to rest: say which card it is on. */
    const settle = () => {
      cancel();
      readSnap();
      if (opts.onSettle) opts.onSettle(current);
    };

    if (list) {
      list.addEventListener('scroll', () => {
        readSnap();
        if (hasScrollEnd) return;
        clearTimeout(settleTimer);
        settleTimer = setTimeout(settle, SETTLE_MS);
      }, { passive: true });
      list.addEventListener('scrollend', settle);
    }

    /**
     * Scroll the list to card `index` (a dot's press); the dots follow the
     * scroll, and the card is heard once the list comes to rest.
     *
     * @param {number} index
     */
    const scrollToCard = (index) => {
      const card = cards[index];
      if (!list || !card || !cards[0]) return;
      const left = card.offsetLeft - cards[0].offsetLeft;
      if (typeof list.scrollTo === 'function') {
        list.scrollTo({ left: left, behavior: opts.reducedMotion ? 'auto' : 'smooth' });
      } else {
        list.scrollLeft = left;
      }
    };
    dots.forEach((dot, i) => dot.addEventListener('click', () => scrollToCard(i)));

    /** Back to the first card, at once. */
    const reset = () => {
      if (list) list.scrollLeft = 0;
      moveTo(0);
    };

    return {
      current: () => current,
      moveTo: moveTo,
      reset: reset,
      scrollToCard: scrollToCard,
      cancel: cancel,
    };
  }

  self.pwaIntroCarousel = Object.freeze({
    SETTLE_MS,
    snappedIndex,
    attach,
  });
})();
