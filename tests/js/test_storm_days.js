/*
 * tests/js/test_storm_days.js — the storm page's day switch
 * (static/js/storm_days.js, SNOW-1661), run in jsdom against the markup
 * templates/weather_site/_storm_map.html renders.
 *
 *   - a day tab or a card's day line shows that day's layers and hides the
 *     rest, moves aria-current, sets the map's viewBox and label, and
 *     pushes the link's URL;
 *   - the earlier and later forecast arrows follow the shown day;
 *   - Back shows the day the history entry names;
 *   - a modified click, or a day the page does not hold, is left to the
 *     browser.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const DAYS = ['2026-12-11', '2026-12-12'];

/** Render two days' tabs, wind lines and map layers, and a card's day line. */
function render() {
  const tabs = DAYS.map(
    (day, n) => `<a href="/?run=2026-12-10&day=${day}" data-day-link="${day}"
         data-testid="day-tab" ${n === 0 ? 'aria-current="date"' : ''}>${day}</a>`,
  ).join('');
  const winds = DAYS.map(
    (day, n) => `<span data-map-day="${day}" data-testid="map-wind" ${n ? 'hidden' : ''}>W</span>`,
  ).join('');
  const layers = DAYS.map(
    (day, n) => `<g data-map-day="${day}" data-view-box="0 0 ${100 + n} 50"
         data-label="Snow on ${day}" ${n ? 'hidden' : ''}><circle r="1"></circle></g>`,
  ).join('');
  document.body.innerHTML = `
    <a href="/?run=2026-12-09&amp;day=2026-12-11" data-run-link data-testid="run-previous">‹</a>
    <a href="/?run=2026-12-11&amp;day=2026-12-11" data-run-link data-testid="run-next">›</a>
    <nav>${tabs}</nav>${winds}
    <svg data-storm-map viewBox="0 0 100 50" aria-label="Snow on ${DAYS[0]}">${layers}</svg>
    <a href="/?run=2026-12-10&day=2026-12-12" data-day-link="2026-12-12"
       data-testid="day-line"><b>Sat 12</b></a>
    <a href="/?run=2026-12-10&day=2026-12-20" data-day-link="2026-12-20"
       data-testid="far-line">Sun 20</a>`;
}

/** @returns {string[]} the days whose layers are visible */
function shown() {
  return Array.from(document.querySelectorAll('[data-map-day]'))
    .filter((each) => !each.hasAttribute('hidden'))
    .map((each) => `${each.tagName.toLowerCase()}:${each.getAttribute('data-map-day')}`);
}

/**
 * Click an element the way a person does.
 *
 * @param {Element} element
 * @param {MouseEventInit} [init]
 * @returns {boolean} whether the browser would follow the link
 */
function click(element, init = {}) {
  return element.dispatchEvent(
    new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init }),
  );
}

/** @param {string} testid @param {string} [day] */
function find(testid, day) {
  const selector = day
    ? `[data-testid="${testid}"][data-day-link="${day}"]`
    : `[data-testid="${testid}"]`;
  return /** @type {HTMLElement} */ (document.querySelector(selector));
}

const svg = () => /** @type {SVGElement} */ (document.querySelector('[data-storm-map]'));

describe('storm_days', () => {
  beforeEach(async () => {
    window.history.replaceState(null, '', '/?run=2026-12-10&day=2026-12-11');
    render();
    vi.resetModules();
    await import('../../static/js/storm_days.js');
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('shows a tapped day with no request and names it in the URL', () => {
    const followed = click(find('day-tab', '2026-12-12'));
    expect(followed).toBe(false);
    expect(shown()).toEqual(['span:2026-12-12', 'g:2026-12-12']);
    expect(find('day-tab', '2026-12-12').getAttribute('aria-current')).toBe('date');
    expect(find('day-tab', '2026-12-11').hasAttribute('aria-current')).toBe(false);
    expect(svg().getAttribute('viewBox')).toBe('0 0 101 50');
    expect(svg().getAttribute('aria-label')).toBe('Snow on 2026-12-12');
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
  });

  it('points the forecast arrows at the shown day', () => {
    click(find('day-tab', '2026-12-12'));
    expect(find('run-previous').getAttribute('href')).toBe('/?run=2026-12-09&day=2026-12-12');
    expect(find('run-next').getAttribute('href')).toBe('/?run=2026-12-11&day=2026-12-12');
    window.dispatchEvent(new PopStateEvent('popstate', { state: { stormDay: '2026-12-11' } }));
    expect(find('run-previous').getAttribute('href')).toBe('/?run=2026-12-09&day=2026-12-11');
  });

  it("switches from a card's day line, tapped on its label", () => {
    click(/** @type {Element} */ (find('day-line').querySelector('b')));
    expect(shown()).toEqual(['span:2026-12-12', 'g:2026-12-12']);
  });

  it('goes back to the day the history entry names', () => {
    click(find('day-tab', '2026-12-12'));
    window.dispatchEvent(new PopStateEvent('popstate', { state: { stormDay: '2026-12-11' } }));
    expect(shown()).toEqual(['span:2026-12-11', 'g:2026-12-11']);
    expect(svg().getAttribute('viewBox')).toBe('0 0 100 50');
  });

  it('leaves a modified click and an unknown day to the browser', () => {
    expect(click(find('day-tab', '2026-12-12'), { metaKey: true })).toBe(true);
    expect(click(find('far-line'))).toBe(true);
    expect(shown()).toEqual(['span:2026-12-11', 'g:2026-12-11']);
  });
});
