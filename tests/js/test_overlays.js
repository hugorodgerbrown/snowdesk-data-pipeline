/*
 * tests/js/test_overlays.js — Vitest unit tests for static/js/overlays.js
 * (SNOW-486, SNOW-496).
 *
 * Ports tests/e2e/test_overlay_dismiss.py's single case onto the Vitest +
 * jsdom harness — the shared dismiss primitive needs no live MapLibre map,
 * login session, or geolocation grant; a bare `[data-overlay]` fixture with
 * a nested `[data-action="dismiss"]` control is enough to exercise the
 * delegated click handler, the two hide idioms, the `data-overlay-persist`
 * write, and the bubbling `overlay:dismissed` event.
 *
 * `overlays.js` is a browser IIFE with no exports — importing it for side
 * effects (it self-wires a delegated `document` click listener at import
 * time) is enough.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/overlays.js';

/**
 * Build a `[data-overlay]` fixture using the ATTRIBUTE hide idiom (the
 * default — map-internal overlays/sheets: #map-help-overlay,
 * #favourite-sheet, #report-sheet).
 */
function attributeOverlayFixture() {
  document.body.innerHTML = `
    <div id="report-sheet" data-overlay data-overlay-persist="snowdesk.report.dismissed=1">
      <button type="button" data-action="dismiss">×</button>
    </div>
  `;
  return document.getElementById('report-sheet');
}

/**
 * Build a `[data-overlay]` fixture using the CLASS hide idiom
 * (`data-overlay-hide="class"` — shell-chrome banners/toasts/modals).
 */
function classOverlayFixture() {
  document.body.innerHTML = `
    <div id="sw-update-banner" data-overlay data-overlay-hide="class">
      <button type="button" data-action="dismiss">×</button>
    </div>
  `;
  return document.getElementById('sw-update-banner');
}

beforeEach(() => {
  document.body.innerHTML = '';
  try {
    localStorage.clear();
  } catch (_e) {
    // Ignore.
  }
});

describe('dismiss click — attribute idiom', () => {
  it('hides the overlay via the hidden attribute and fires overlay:dismissed', () => {
    const overlay = attributeOverlayFixture();
    let detailOverlay = null;
    document.addEventListener('overlay:dismissed', (e) => {
      detailOverlay = e.detail.overlay;
    });

    overlay.querySelector('[data-action="dismiss"]').click();

    expect(overlay.hasAttribute('hidden')).toBe(true);
    expect(detailOverlay).toBe(overlay);
  });

  it('persists the data-overlay-persist declaration to localStorage', () => {
    const overlay = attributeOverlayFixture();
    overlay.querySelector('[data-action="dismiss"]').click();

    expect(localStorage.getItem('snowdesk.report.dismissed')).toBe('1');
  });
});

describe('dismiss click — class idiom', () => {
  it('hides the overlay via the Tailwind hidden class', () => {
    const overlay = classOverlayFixture();
    overlay.querySelector('[data-action="dismiss"]').click();

    expect(overlay.classList.contains('hidden')).toBe(true);
    expect(overlay.hasAttribute('hidden')).toBe(false);
  });
});

describe('dismiss click — no [data-overlay] ancestor', () => {
  it('is a silent no-op', () => {
    document.body.innerHTML = '<button type="button" data-action="dismiss">×</button>';
    expect(() => document.querySelector('[data-action="dismiss"]').click()).not.toThrow();
  });
});

// Note: the controller's LOAD-TIME scan (`querySelectorAll` at IIFE-load
// time) is not covered here, because it runs before any test fixture
// exists. The `htmx:load` path below is: it is how a toast swapped in after
// load (SNOW-1535, Send to Suunto's answer) gets its timer.

describe('toast auto-dismiss — a toast htmx swaps in (SNOW-1535)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /**
   * Swap a visible, timed toast into a slot and fire htmx's `htmx:load` on
   * it, as htmx does for each element it settles.
   */
  function swapInToast(timeout = 4000) {
    document.body.innerHTML = '<div id="suunto-send-toast"></div>';
    const slot = document.getElementById('suunto-send-toast');
    slot.innerHTML = `
      <div data-testid="toast" data-overlay data-overlay-hide="class"
           data-toast-timeout="${timeout}" class="flex fixed">
        <span data-toast-body>Sent to Suunto</span>
      </div>`;
    const toast = slot.querySelector('[data-toast-timeout]');
    toast.dispatchEvent(
      new CustomEvent('htmx:load', { bubbles: true, detail: { elt: toast } }),
    );
    return toast;
  }

  it('hides a visible toast once its timeout has passed', () => {
    const toast = swapInToast(4000);
    vi.advanceTimersByTime(3999);
    expect(toast.classList.contains('hidden')).toBe(false);
    vi.advanceTimersByTime(1);
    expect(toast.classList.contains('hidden')).toBe(true);
  });

  it('finds the toast inside the element htmx loaded', () => {
    document.body.innerHTML = `
      <div id="wrapper">
        <div data-overlay data-overlay-hide="class" data-toast-timeout="1000"
             class="flex"></div>
      </div>`;
    const wrapper = document.getElementById('wrapper');
    wrapper.dispatchEvent(
      new CustomEvent('htmx:load', { bubbles: true, detail: { elt: wrapper } }),
    );
    vi.advanceTimersByTime(1000);
    expect(wrapper.firstElementChild.classList.contains('hidden')).toBe(true);
  });

  it('leaves a toast that is still hidden alone', () => {
    document.body.innerHTML = `
      <div id="t" data-overlay data-overlay-hide="class" data-toast-timeout="1000"
           class="flex hidden"></div>`;
    const toast = document.getElementById('t');
    toast.dispatchEvent(
      new CustomEvent('htmx:load', { bubbles: true, detail: { elt: toast } }),
    );
    toast.classList.remove('hidden');
    // Shown later: the observer arms it then, not before.
    return Promise.resolve().then(() => {
      vi.advanceTimersByTime(1000);
      expect(toast.classList.contains('hidden')).toBe(true);
    });
  });

  it('watches an element met twice only once', () => {
    const toast = swapInToast(2000);
    toast.dispatchEvent(
      new CustomEvent('htmx:load', { bubbles: true, detail: { elt: toast } }),
    );
    vi.advanceTimersByTime(2000);
    expect(toast.classList.contains('hidden')).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });
});
