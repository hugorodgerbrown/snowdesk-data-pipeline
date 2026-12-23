/*
 * tests/js/test_intro_carousel.js — Vitest unit tests for
 * static/js/intro_carousel.js, the intro's cards and dots, and
 * static/js/home_intro.js, the phone homepage's intro (SNOW-1730).
 *
 * The carousel moved out of map_intro.js so the homepage could share it.
 * The cases pin:
 *   - snappedIndex, the card a scroll offset is on (moved from
 *     test_map_intro_core.js);
 *   - the dots, and aria-current, following the card as the list moves,
 *     on the last card once scrolled to the end; a dot scrolling the list
 *     to its card, smoothly or, under reduced motion, at once;
 *   - onSettle hearing the card the list rests on: on 'scrollend', or
 *     after SETTLE_MS still where the browser has none; cancel() dropping
 *     a rest not yet heard; reset() going back to the first card;
 *   - the homepage's analytics: 'map.intro.shown' {trigger: 'home'} once
 *     below 768px and never from 768px up; 'map.intro.chosen' with the
 *     right choice for Get started and each Show me, and the card it was
 *     pressed on.
 *
 * Each case imports fresh modules (`vi.resetModules()`) over a fresh
 * fixture: both read the page as they load.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

function buildFixture() {
  document.body.innerHTML = `
    <div id="home-intro">
      <ul data-intro-cards>
        <li data-intro-card="bulletins">
          <a href="/map/#CH-4115" data-intro-show-me="region">Show me</a>
        </li>
        <li data-intro-card="forecasts">
          <a href="/map/?weather=x" data-intro-show-me="resort">Show me</a>
        </li>
        <li data-intro-card="weather-map"></li>
        <li data-intro-card="routes">
          <a href="/routes/example/" data-intro-show-me="example">Show me</a>
        </li>
      </ul>
      <button type="button" data-intro-dot class="map-intro-dot map-intro-dot--on" aria-current="true"></button>
      <button type="button" data-intro-dot class="map-intro-dot"></button>
      <button type="button" data-intro-dot class="map-intro-dot"></button>
      <button type="button" data-intro-dot class="map-intro-dot"></button>
      <a href="/map/" id="home-intro-start">Get started</a>
    </div>
  `;
}

/** The screen, as matchMedia reports it. */
let view = { wide: false, reduced: false };

function installScreen() {
  window.matchMedia = (query) => ({
    matches: (query === '(min-width: 768px)' && view.wide)
      || (query === '(prefers-reduced-motion: reduce)' && view.reduced),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
  });
}

async function loadCarousel() {
  vi.resetModules();
  delete window.pwaIntroCarousel;
  await import('../../static/js/intro_carousel.js');
  return window.pwaIntroCarousel;
}

async function loadHomepage() {
  installScreen();
  await loadCarousel();
  await import('../../static/js/home_intro.js');
}

const root = () => document.getElementById('home-intro');
const list = () => document.querySelector('[data-intro-cards]');
const onDots = () => Array.from(document.querySelectorAll('[data-intro-dot]'))
  .map((dot) => dot.classList.contains('map-intro-dot--on'));
const currentDots = () => Array.from(document.querySelectorAll('[data-intro-dot]'))
  .map((dot) => dot.getAttribute('aria-current') === 'true');
const emitted = (name) => window.pwaTelemetry.emit.mock.calls
  .filter(([event]) => event === name)
  .map(([, props]) => props);

/** Lay the cards out 300px apart in a 340px list. */
function layOut() {
  document.querySelectorAll('[data-intro-card]').forEach((card, i) => {
    Object.defineProperty(card, 'offsetLeft', { value: 24 + i * 300, configurable: true });
  });
  Object.defineProperty(list(), 'clientWidth', { value: 340, configurable: true });
  Object.defineProperty(list(), 'scrollWidth', { value: 1260, configurable: true });
}

/** Scroll the laid-out list to `left`. */
function scrollTo(left) {
  layOut();
  list().scrollLeft = left;
  list().dispatchEvent(new Event('scroll'));
}

beforeEach(() => {
  view = { wide: false, reduced: false };
  window.pwaTelemetry = { emit: vi.fn() };
  buildFixture();
});

afterEach(() => {
  delete window.pwaTelemetry;
  vi.useRealTimers();
});

describe('snappedIndex', () => {
  it.each([
    [0, 300, 8, undefined, 0],
    [140, 300, 8, undefined, 0],
    [160, 300, 8, undefined, 1],
    [900, 300, 8, undefined, 3],
    [9000, 300, 8, undefined, 7],
    [-50, 300, 8, undefined, 0],
    // The last card can never reach the start: the end of the list is it.
    [1890, 300, 8, 1890, 7],
    [1500, 300, 8, 1890, 5],
    [100, 0, 8, undefined, 0],
    [100, 300, 0, undefined, 0],
  ])('scrollLeft %i, stride %i, %i cards, max %s → %i', async (left, stride, count, max, expected) => {
    const carousel = await loadCarousel();
    expect(carousel.snappedIndex(left, stride, count, max)).toBe(expected);
  });

  it('is frozen', async () => {
    expect(Object.isFrozen(await loadCarousel())).toBe(true);
  });
});

describe('the dots', () => {
  it('follow the card the list is on, with aria-current', async () => {
    const carousel = (await loadCarousel()).attach(root());
    scrollTo(310);
    expect(onDots()).toEqual([false, true, false, false]);
    expect(currentDots()).toEqual([false, true, false, false]);
    expect(carousel.current()).toBe(1);
  });

  it('are on the last card once scrolled to the end', async () => {
    (await loadCarousel()).attach(root());
    scrollTo(920);
    expect(onDots()).toEqual([false, false, false, true]);
  });

  it('a dot scrolls the list to its card', async () => {
    (await loadCarousel()).attach(root());
    layOut();
    list().scrollTo = vi.fn();
    document.querySelectorAll('[data-intro-dot]')[2].click();
    expect(list().scrollTo).toHaveBeenCalledWith({ left: 600, behavior: 'smooth' });
  });

  it('a dot jumps straight to its card under reduced motion', async () => {
    (await loadCarousel()).attach(root(), { reducedMotion: true });
    layOut();
    list().scrollTo = vi.fn();
    document.querySelectorAll('[data-intro-dot]')[0].click();
    expect(list().scrollTo).toHaveBeenCalledWith({ left: 0, behavior: 'auto' });
  });

  it('reset() goes back to the first card', async () => {
    const carousel = (await loadCarousel()).attach(root());
    scrollTo(600);
    carousel.reset();
    expect(list().scrollLeft).toBe(0);
    expect(onDots()).toEqual([true, false, false, false]);
    expect(carousel.current()).toBe(0);
  });
});

describe('coming to rest', () => {
  it('onSettle hears the card a fling ends on, on scrollend', async () => {
    const onSettle = vi.fn();
    (await loadCarousel()).attach(root(), { onSettle });
    scrollTo(300);
    scrollTo(600);
    scrollTo(920);
    expect(onSettle).not.toHaveBeenCalled();
    list().dispatchEvent(new Event('scrollend'));
    expect(onSettle.mock.calls).toEqual([[3]]);
  });

  it('with no scrollend, onSettle hears it once the list has been still a moment', async () => {
    const scrollEnd = Object.getOwnPropertyDescriptor(window, 'onscrollend');
    delete window.onscrollend;
    vi.useFakeTimers();
    const onSettle = vi.fn();
    try {
      (await loadCarousel()).attach(root(), { onSettle });
    } finally {
      if (scrollEnd) Object.defineProperty(window, 'onscrollend', scrollEnd);
    }
    scrollTo(300);
    vi.advanceTimersByTime(50);
    scrollTo(600);
    vi.advanceTimersByTime(100);
    expect(onSettle).not.toHaveBeenCalled();
    vi.advanceTimersByTime(100);
    expect(onSettle.mock.calls).toEqual([[2]]);
  });

  it('cancel() drops a rest not yet heard', async () => {
    const scrollEnd = Object.getOwnPropertyDescriptor(window, 'onscrollend');
    delete window.onscrollend;
    vi.useFakeTimers();
    const onSettle = vi.fn();
    let carousel;
    try {
      carousel = (await loadCarousel()).attach(root(), { onSettle });
    } finally {
      if (scrollEnd) Object.defineProperty(window, 'onscrollend', scrollEnd);
    }
    scrollTo(300);
    carousel.cancel();
    vi.advanceTimersByTime(500);
    expect(onSettle).not.toHaveBeenCalled();
  });
});

describe('the phone homepage', () => {
  it('says the intro was shown, once, below 768px', async () => {
    await loadHomepage();
    expect(emitted('map.intro.shown')).toEqual([{ trigger: 'home' }]);
  });

  it('says nothing from 768px up, where the long page shows', async () => {
    view.wide = true;
    await loadHomepage();
    expect(emitted('map.intro.shown')).toEqual([]);
  });

  it('binds the dots', async () => {
    await loadHomepage();
    scrollTo(310);
    expect(onDots()).toEqual([false, true, false, false]);
  });

  it('Get started is "start", on the card it was pressed on', async () => {
    await loadHomepage();
    scrollTo(600);
    const start = document.getElementById('home-intro-start');
    start.addEventListener('click', (event) => event.preventDefault());
    start.click();
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'start', index: 3 }]);
  });

  it.each([
    ['bulletins', 'region'],
    ['forecasts', 'resort'],
    ['routes', 'example'],
  ])('the %s Show me is "%s"', async (key, choice) => {
    await loadHomepage();
    const link = document.querySelector(`[data-intro-card="${key}"] [data-intro-show-me]`);
    link.addEventListener('click', (event) => event.preventDefault());
    link.click();
    expect(emitted('map.intro.chosen')).toEqual([{ choice: choice, index: 1 }]);
  });

  it('a press elsewhere says nothing', async () => {
    await loadHomepage();
    document.querySelector('[data-intro-dot]').click();
    root().click();
    expect(emitted('map.intro.chosen')).toEqual([]);
  });

  it('does nothing without its intro', async () => {
    document.body.innerHTML = '';
    await loadHomepage();
    expect(window.pwaTelemetry.emit).not.toHaveBeenCalled();
  });
});
