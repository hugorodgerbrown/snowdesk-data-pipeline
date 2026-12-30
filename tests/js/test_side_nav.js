/*
 * tests/js/test_side_nav.js — static/js/side_nav.js (SNOW-1774): the fold
 * and its memory, the sidebar's Help, and where the map starts.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const KEY = 'snowdesk.side_nav';
const root = document.documentElement;
const $ = (id) => document.getElementById(id);

let measure;

/** @param {{ nav?: string|null }} [options] */
async function load({ nav = 'names' } = {}) {
  if (nav) root.setAttribute('data-side-nav', nav);
  vi.resetModules();
  await import('../../static/js/side_nav.js');
}

beforeEach(() => {
  localStorage.clear();
  document.body.innerHTML = `
    <nav class="site-nav"><button id="side-nav-toggle"></button></nav>
    <button id="side-nav-help" aria-expanded="false"></button>
    <div id="map"><button id="map-help-toggle" aria-expanded="false"></button></div>`;
  vi.stubGlobal('ResizeObserver', class {
    constructor(fn) { measure = fn; }

    observe() {}
  });
});

afterEach(() => {
  root.removeAttribute('data-side-nav');
  root.removeAttribute('style');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('the fold', () => {
  it('folds to icons and back, and is kept on this device', async () => {
    await load();
    const resized = vi.fn();
    window.addEventListener('resize', resized);
    $('side-nav-toggle').click();
    expect(root.getAttribute('data-side-nav')).toBe('icons');
    expect(localStorage.getItem(KEY)).toBe('icons');
    expect(resized).toHaveBeenCalledOnce();
    $('side-nav-toggle').click();
    expect(root.getAttribute('data-side-nav')).toBe('names');
    expect(localStorage.getItem(KEY)).toBe('names');
    window.removeEventListener('resize', resized);
  });

  it('is no tap outside, so an open panel stays open', async () => {
    const outside = vi.fn();
    document.addEventListener('click', outside);
    await load();
    $('side-nav-toggle').click();
    expect(outside).not.toHaveBeenCalled();
    document.removeEventListener('click', outside);
  });

  it('unfolds a sidebar the head script left folded', async () => {
    await load({ nav: 'icons' });
    $('side-nav-toggle').click();
    expect(root.getAttribute('data-side-nav')).toBe('names');
  });

  it('has what stands beside it measure again once it has slid', async () => {
    await load();
    const resized = vi.fn();
    window.addEventListener('resize', resized);
    $('side-nav-toggle').dispatchEvent(new Event('transitionend', { bubbles: true }));
    expect(resized).not.toHaveBeenCalled();
    document.querySelector('.site-nav').dispatchEvent(new Event('transitionend'));
    expect(resized).toHaveBeenCalledOnce();
    window.removeEventListener('resize', resized);
  });

  it('still folds where nothing can be stored', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
    await load();
    $('side-nav-toggle').click();
    expect(root.getAttribute('data-side-nav')).toBe('icons');
  });

  it('does nothing on a page with no sidebar', async () => {
    await load({ nav: null });
    $('side-nav-toggle').click();
    expect(root.hasAttribute('data-side-nav')).toBe(false);
  });
});

describe('Help', () => {
  it('presses the map\'s "?" without closing its menu, and mirrors it', async () => {
    const outside = vi.fn();
    document.addEventListener('click', outside);
    $('map-help-toggle').addEventListener('click', (event) => {
      event.stopPropagation();
      $('map-help-toggle').setAttribute('aria-expanded', 'true');
    });
    await load();
    $('side-nav-help').click();
    await Promise.resolve();
    expect($('side-nav-help').getAttribute('aria-expanded')).toBe('true');
    expect(outside).not.toHaveBeenCalled();
    document.removeEventListener('click', outside);
  });
});

it('says where the map starts, for the full map button in the header', async () => {
  await load();
  $('map').getBoundingClientRect = () => ({ top: 43.6 });
  measure();
  expect(root.style.getPropertyValue('--map-top')).toBe('44px');
});
