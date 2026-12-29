/*
 * static/js/bulletin_day_nav.js — change day on a bulletin page by arrow key
 * or swipe.
 *
 * The page's nav container carries ``data-prev-url`` / ``data-next-url``
 * (public/bulletin.html). ArrowLeft and a swipe to the right open the day
 * before; ArrowRight and a swipe to the left open the day after. Keys are
 * ignored while a form field has focus, and a swipe shorter than 50 px is
 * ignored.
 *
 * Moved out of an inline script in bulletin.html by SNOW-1772, which also
 * removed the danger-calendar sheet whose open state used to suppress it,
 * so Vitest can hold the behaviour (tests/js/test_bulletin_day_nav.js).
 */

(function bulletinDayNavInit() {
  'use strict';

  var SWIPE_MIN_PX = 50;

  /**
   * Whether a form field has focus, so arrow keys belong to it.
   *
   * @param {Document} doc The document.
   * @returns {boolean} True while an input, textarea or select is focused.
   */
  function inputFocused(doc) {
    var tag = (doc.activeElement || {}).tagName || '';
    return ['INPUT', 'TEXTAREA', 'SELECT'].indexOf(tag.toUpperCase()) !== -1;
  }

  /**
   * Bind the arrow-key and swipe handlers for the page's prev/next day.
   *
   * @param {Document} doc The document holding the nav container.
   * @param {function(string): void} navigate Opens a URL.
   * @returns {boolean} False when the page has no prev/next container.
   */
  function bind(doc, navigate) {
    var el = doc.querySelector('[data-prev-url],[data-next-url]');
    if (!el) return false;
    var prevUrl = el.dataset.prevUrl || null;
    var nextUrl = el.dataset.nextUrl || null;

    function go(url) {
      if (url) navigate(url);
    }

    doc.addEventListener('keydown', function (e) {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      if (inputFocused(doc)) return;
      e.preventDefault();
      go(e.key === 'ArrowLeft' ? prevUrl : nextUrl);
    });

    var touchStartX = null;
    doc.addEventListener(
      'touchstart',
      function (e) {
        touchStartX = e.touches[0].clientX;
      },
      { passive: true },
    );
    doc.addEventListener(
      'touchend',
      function (e) {
        if (touchStartX === null) return;
        var delta = touchStartX - e.changedTouches[0].clientX;
        touchStartX = null;
        if (Math.abs(delta) < SWIPE_MIN_PX) return;
        go(delta > 0 ? nextUrl : prevUrl);
      },
      { passive: true },
    );
    return true;
  }

  window.pwaBulletinDayNav = { bind: bind };

  /** Bind against the live page, navigating by location. */
  function start() {
    bind(document, function (url) {
      window.location.href = url;
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
