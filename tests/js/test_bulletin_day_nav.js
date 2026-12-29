/*
 * tests/js/test_bulletin_day_nav.js — Vitest tests for
 * static/js/bulletin_day_nav.js (SNOW-1772).
 *
 * The bulletin page changes day by arrow key and by swipe. The module
 * self-binds on import against an empty page (no container, so nothing
 * binds); each test builds the page's nav container and binds a fresh
 * document with a navigate spy.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/bulletin_day_nav.js';

const PREV = '/ch-4115/valais/2026-03-14/';
const NEXT = '/ch-4115/valais/2026-03-16/';

/**
 * A fresh document holding the bulletin page's nav container.
 *
 * @param {string} attrs The container's data attributes.
 * @returns {Document} The document.
 */
function page(attrs) {
  const doc = document.implementation.createHTMLDocument('bulletin');
  doc.body.innerHTML = `<div ${attrs}><input type="text" id="field"></div>`;
  return doc;
}

/**
 * Dispatch a touch event carrying one point at ``x``.
 *
 * @param {Document} doc The document.
 * @param {string} type touchstart or touchend.
 * @param {number} x The point's clientX.
 * @returns {void}
 */
function touch(doc, type, x) {
  const event = new Event(type, { bubbles: true });
  const points = [{ clientX: x }];
  Object.defineProperty(event, 'touches', { value: points });
  Object.defineProperty(event, 'changedTouches', { value: points });
  doc.dispatchEvent(event);
}

/**
 * Dispatch a keydown for ``key``.
 *
 * @param {Document} doc The document.
 * @param {string} key The key name.
 * @returns {void}
 */
function press(doc, key) {
  doc.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
}

let navigate;

beforeEach(() => {
  navigate = vi.fn();
});

describe('arrow keys', () => {
  it('ArrowLeft opens the day before and ArrowRight the day after', () => {
    const doc = page(`data-prev-url="${PREV}" data-next-url="${NEXT}"`);
    window.pwaBulletinDayNav.bind(doc, navigate);

    press(doc, 'ArrowLeft');
    press(doc, 'ArrowRight');

    expect(navigate.mock.calls).toEqual([[PREV], [NEXT]]);
  });

  it('leaves the keys to a focused form field', () => {
    // Focus needs the live document: a detached one never takes it.
    const doc = document;
    doc.body.innerHTML = `<div data-prev-url="${PREV}" data-next-url="${NEXT}"><input type="text" id="field"></div>`;
    window.pwaBulletinDayNav.bind(doc, navigate);
    doc.getElementById('field').focus();

    press(doc, 'ArrowLeft');

    expect(navigate).not.toHaveBeenCalled();
  });

  it('does nothing towards a day the page has no link for', () => {
    const doc = page(`data-prev-url="${PREV}"`);
    window.pwaBulletinDayNav.bind(doc, navigate);

    press(doc, 'ArrowRight');

    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('swipe', () => {
  it('a swipe left opens the day after, a swipe right the day before', () => {
    const doc = page(`data-prev-url="${PREV}" data-next-url="${NEXT}"`);
    window.pwaBulletinDayNav.bind(doc, navigate);

    touch(doc, 'touchstart', 300);
    touch(doc, 'touchend', 200);
    touch(doc, 'touchstart', 100);
    touch(doc, 'touchend', 220);

    expect(navigate.mock.calls).toEqual([[NEXT], [PREV]]);
  });

  it('ignores a swipe shorter than 50 px', () => {
    const doc = page(`data-prev-url="${PREV}" data-next-url="${NEXT}"`);
    window.pwaBulletinDayNav.bind(doc, navigate);

    touch(doc, 'touchstart', 300);
    touch(doc, 'touchend', 260);

    expect(navigate).not.toHaveBeenCalled();
  });
});

it('binds nothing on a page without the prev/next container', () => {
  expect(window.pwaBulletinDayNav.bind(page(''), navigate)).toBe(false);
});
