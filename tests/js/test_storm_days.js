/*
 * tests/js/test_storm_days.js — the storm page's day switch
 * (static/js/storm_days.js, SNOW-1661), run in jsdom against the markup
 * templates/weather_site/_weather_map.html renders, with the MapLibre map
 * (static/js/storm_map.js, SNOW-1665) on a stub.
 *
 *   - a day tab or a snowfall table day heading sets the dots layer's filter, shows
 *     that day's wind line and arrows and hides the rest, moves
 *     aria-current, sets the map's label, and pushes the link's URL, and
 *     leaves the camera alone;
 *   - the snowfall table's shade (data-shown) follows the shown day;
 *   - a heading that keeps its space is made invisible and inert, not hidden;
 *   - the earlier and later forecast arrows follow the shown day;
 *   - Back restores all of it;
 *   - a modified click, or a day the page does not hold, is left to the
 *     browser;
 *   - SNOW-1693: `self.pwaStormDays.show` is the timeline's way in, and
 *     with `push` names the day in the URL (`replace` in the current entry); a click or Back then tells the
 *     timeline with `storm-days:shown`, a call from the timeline does not;
 *   - SNOW-1698: a past day's tab, carrying data-past, switches like any
 *     other and tells the timeline; a page opened on a past day with no
 *     marker still records it as the opening history entry.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import { fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const DAYS = ['2026-12-11', '2026-12-12'];

/**
 * Add the snowfall table's cells for both days, 11 Dec shaded, its 12 Dec
 * heading, and a link for a day the page lacks.
 */
function addDayLines() {
  document.body.insertAdjacentHTML(
    'beforeend',
    `<table><tr>
       <th data-day-cell="2026-12-11" data-shown>Fri 11</th>
       <th data-day-cell="2026-12-12">
         <a href="/?run=2026-12-10&day=2026-12-12" data-day-link="2026-12-12"
            data-testid="snowfall-day"><span>Sat 12</span></a>
       </th>
     </tr><tr>
       <td data-day-cell="2026-12-11" data-shown></td>
       <td data-day-cell="2026-12-12"></td>
     </tr></table>
     <a href="/?run=2026-12-10&day=2026-12-20" data-day-link="2026-12-20"
       data-testid="far-line">Sun 20</a>`,
  );
}

/** @returns {string[]} the days of the snowfall table's shaded cells */
function shaded() {
  return Array.from(document.querySelectorAll('[data-day-cell][data-shown]')).map(
    (cell) => /** @type {string} */ (cell.getAttribute('data-day-cell')),
  );
}

/** @returns {string[]} the days whose wind line and arrows are visible */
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

const root = () => /** @type {HTMLElement} */ (document.querySelector('[data-storm-map]'));

describe('storm_days', () => {
  let map;

  beforeEach(async () => {
    window.history.replaceState(null, '', '/?run=2026-12-10&day=2026-12-11');
    renderStormMap(document, { days: DAYS, shown: DAYS[0] });
    addDayLines();
    self.maplibregl = fakeMaplibre().ns;
    map = self.pwaStormMapCore.init(document);
    map.fire('style.load');
    vi.resetModules();
    await import('../../static/js/storm_days.js');
  });

  afterEach(() => {
    delete self.maplibregl;
    document.body.innerHTML = '';
  });

  it('shows a tapped day with no request and names it in the URL', () => {
    const followed = click(find('day-tab', '2026-12-12'));
    expect(followed).toBe(false);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
    expect(shown()).toEqual(['span:2026-12-12', 'g:2026-12-12']);
    expect(find('day-tab', '2026-12-12').getAttribute('aria-current')).toBe('date');
    expect(find('day-tab', '2026-12-11').hasAttribute('aria-current')).toBe(false);
    expect(root().getAttribute('aria-label')).toBe('Snow on 2026-12-12');
    expect(root().getAttribute('data-shown-day')).toBe('2026-12-12');
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(map.camera).toEqual([]);
  });

  it('keeps an off day that keeps its space in the layout, invisible and inert', () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      DAYS.map(
        (day, index) =>
          `<div data-map-day="${day}" data-testid="day-title" data-keep-space` +
          (index ? ' data-off inert aria-hidden="true"' : '') +
          '></div>',
      ).join(''),
    );
    click(find('day-tab', '2026-12-12'));
    const titles = Array.from(document.querySelectorAll('[data-testid="day-title"]'));
    expect(titles.map((each) => each.hasAttribute('hidden'))).toEqual([false, false]);
    expect(titles.map((each) => each.hasAttribute('data-off'))).toEqual([true, false]);
    expect(titles.map((each) => each.hasAttribute('inert'))).toEqual([true, false]);
    expect(titles.map((each) => each.getAttribute('aria-hidden'))).toEqual(['true', null]);
  });

  it('points the forecast arrows at the shown day', () => {
    click(find('day-tab', '2026-12-12'));
    expect(find('run-previous').getAttribute('href')).toBe('/?run=2026-12-09&day=2026-12-12');
    expect(find('run-next').getAttribute('href')).toBe('/?run=2026-12-11&day=2026-12-12');
  });

  it("switches from the snowfall table's day heading, tapped on its label", () => {
    click(/** @type {Element} */ (find('snowfall-day').querySelector('span')));
    expect(shown()).toEqual(['span:2026-12-12', 'g:2026-12-12']);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
  });

  it("moves the snowfall table's shade to the shown day", () => {
    expect(shaded()).toEqual(['2026-12-11', '2026-12-11']);
    click(find('day-tab', '2026-12-12'));
    expect(shaded()).toEqual(['2026-12-12', '2026-12-12']);
  });

  it('goes back to the day the history entry names, all of it', () => {
    click(find('day-tab', '2026-12-12'));
    window.dispatchEvent(new PopStateEvent('popstate', { state: { stormDay: '2026-12-11' } }));
    expect(shown()).toEqual(['span:2026-12-11', 'g:2026-12-11']);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-11']);
    expect(find('day-tab', '2026-12-11').getAttribute('aria-current')).toBe('date');
    expect(find('run-previous').getAttribute('href')).toBe('/?run=2026-12-09&day=2026-12-11');
    expect(root().getAttribute('aria-label')).toBe('Snow on 2026-12-11');
    expect(shaded()).toEqual(['2026-12-11', '2026-12-11']);
    expect(map.camera).toEqual([]);
  });

  it('leaves a modified click and an unknown day to the browser', () => {
    expect(click(find('day-tab', '2026-12-12'), { metaKey: true })).toBe(true);
    expect(click(find('far-line'))).toBe(true);
    expect(shown()).toEqual(['span:2026-12-11', 'g:2026-12-11']);
    expect(shaded()).toEqual(['2026-12-11', '2026-12-11']);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-11']);
  });

  it('exports show for the timeline, pushing the day when asked', () => {
    const days = self.pwaStormDays;
    const heard = vi.fn();
    document.addEventListener(days.SHOWN_EVENT, heard);
    expect(days.show('2026-12-12')).toBe(true);
    expect(shown()).toEqual(['span:2026-12-12', 'g:2026-12-12']);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-11');
    expect(days.show('2026-12-11', { push: true })).toBe(true);
    expect(days.show('2026-12-12', { push: true })).toBe(true);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(window.history.state).toEqual({ stormDay: '2026-12-12' });
    expect(days.show('2026-12-20', { push: true })).toBe(false);
    expect(heard).not.toHaveBeenCalled();
    document.removeEventListener(days.SHOWN_EVENT, heard);
  });

  it('names the day in the current entry, adding none, when asked to replace', () => {
    const days = self.pwaStormDays;
    const before = window.history.length;
    expect(days.show('2026-12-12', { replace: true })).toBe(true);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(window.history.state).toEqual({ stormDay: '2026-12-12' });
    expect(window.history.length).toBe(before);
  });

  it('tells the timeline after a click and after Back', () => {
    const heard = vi.fn();
    document.addEventListener('storm-days:shown', heard);
    click(find('day-tab', '2026-12-12'));
    window.dispatchEvent(new PopStateEvent('popstate', { state: { stormDay: '2026-12-11' } }));
    const days = heard.mock.calls.map(([event]) => event.detail.day);
    // Every import in this file adds its listeners, so count the distinct days.
    expect([...new Set(days)]).toEqual(['2026-12-12', '2026-12-11']);
    document.removeEventListener('storm-days:shown', heard);
  });

  it('switches to a data-past tab like any other', () => {
    document.body.innerHTML = '';
    const past = '2026-12-10';
    renderStormMap(document, { days: [past, ...DAYS], shown: DAYS[0], past: [past] });
    map = self.pwaStormMapCore.init(document);
    map.fire('style.load');
    const heard = vi.fn();
    document.addEventListener('storm-days:shown', heard);
    const tab = find('day-tab', past);
    expect(tab.hasAttribute('data-past')).toBe(true);
    expect(click(tab)).toBe(false);
    expect(tab.getAttribute('aria-current')).toBe('date');
    expect(shown()).toEqual([`span:${past}`, `g:${past}`]);
    expect(root().getAttribute('data-shown-day')).toBe(past);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], past]);
    expect(window.location.search).toBe(`?run=2026-12-10&day=${past}`);
    expect(heard.mock.calls.map(([event]) => event.detail.day)).toContain(past);
    document.removeEventListener('storm-days:shown', heard);
  });

  it('opens on a day with no marker and Back returns to it', async () => {
    // A past day has no marker for now (Hugo, 20 Dec 2026): the opening
    // history entry comes from the map's data-shown-day, not a marker.
    document.body.innerHTML = '';
    const past = '2026-12-10';
    window.history.replaceState(null, '', `/?run=2026-12-10&day=${past}`);
    renderStormMap(document, { days: [past, ...DAYS], shown: past, past: [past] });
    find('day-tab', past).remove();
    map = self.pwaStormMapCore.init(document);
    map.fire('style.load');
    vi.resetModules();
    await import('../../static/js/storm_days.js');
    expect(window.history.state).toEqual({ stormDay: past });
    click(find('day-tab', '2026-12-12'));
    window.dispatchEvent(new PopStateEvent('popstate', { state: null }));
    expect(root().getAttribute('data-shown-day')).toBe(past);
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], past]);
  });
});
