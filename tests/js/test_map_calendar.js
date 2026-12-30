/*
 * tests/js/test_map_calendar.js — the map's date picker (SNOW-792).
 *
 * The grid maths is covered in `test_calendar_core.js`; this is the DOM
 * half — what the popup renders, what it refuses to offer, and the one
 * thing that makes it worth having: that picking a day arrives at the map
 * through the scrubber's own commit point rather than a second one.
 *
 * So both modules are loaded together against a stubbed scope, and several
 * assertions below read the address bar. That is deliberate: `?d=` is where
 * the chosen day actually lives (SNOW-660), and a picker that renders a
 * selection without moving it would look right and do nothing.
 *
 * `map_scrubber.js` and `map_calendar.js` are loaded on their own
 * rather than through the whole bundle — every cross-file binding they read
 * is stubbed below, which makes what these two surfaces actually depend on
 * legible (the idiom is `test_map_scrubber_no_boot_snap.js`'s).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/scrubber_core.js';
import '../../static/js/calendar_core.js';

// A season that starts and ends MID-MONTH, as a real one does — the
// scrubber's bounds are narrowed to the actual data (see `_base_map_context`),
// so both boundary months are half outside the window.
const SEASON_START = '2026-01-05';
const SEASON_END = '2026-03-20';
// Today is TWO MONTHS PAST the season end — the off-season case, which is
// when the map has only weather to show and when a picker fenced to the
// season could not reach the day the visitor is actually looking at.
const TODAY = '2026-05-14';
const TODAY_PCT = 100;

// February has a gap in it: the 12th carries no ratings. It is offered like
// any other day, but only the rated days are filled.
const RATED = ['2026-01-05', '2026-02-10', '2026-02-11', '2026-02-13', '2026-03-20'];
const RATINGS = Object.fromEntries(RATED.map((d) => [d, { 'CH-4115': 2 }]));

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

function buildFixture() {
  document.body.innerHTML = `
    <div id="season-scrubber"
         data-today="${TODAY}"
         data-today-pct="${TODAY_PCT}"
         data-season-start="${SEASON_START}"
         data-season-end="${SEASON_END}"
         data-state="ready">
      <div class="season-scrubber-track">
        <div class="season-scrubber-thumb"></div>
      </div>
      <div class="season-scrubber-loading"></div>
      <button id="map-calendar-toggle" aria-expanded="false"></button>
    </div>
    <div id="map-calendar"
           data-state="closed"
           data-season-start="${SEASON_START}"
           data-today="${TODAY}"
           data-months="${MONTHS.join('|')}"
           hidden>
        <div class="map-calendar-header">
          <button id="map-calendar-prev"></button>
          <span id="map-calendar-month"></span>
          <button id="map-calendar-next"></button>
        </div>
        <div id="map-calendar-grid"></div>
    </div>`;
  const track = document.querySelector('.season-scrubber-track');
  track.getBoundingClientRect = () => ({
    left: 0, top: 0, right: 100, bottom: 10, width: 100, height: 10, x: 0, y: 0,
  });
}

/**
 * Load the scrubber and its calendar against a stubbed scope.
 *
 * @returns {Promise<{registered: Object, commits: Array<Object>}>}
 *   The overlay-registry entry this surface registered, and every
 *   `snowdesk:date-changed` detail the scrubber announced.
 */
async function loadCalendar(ratings) {
  globalThis.COUNTRY_STATE = { ch: true, fr: false, at: false, it: false };
  globalThis.MAP_READY_PROMISE = Promise.resolve();
  globalThis.MAP_STRINGS = { 'season-unavailable': 'Bulletins unavailable' };
  globalThis.getSeasonRatings = () => Promise.resolve(ratings || RATINGS);
  globalThis.readUrlDateParam = () => {
    const d = new URL(location.href).searchParams.get('d');
    return d && /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : null;
  };
  globalThis.repaintRegionsForDate = () => {};
  globalThis.writeUrlDateParam = (dateKey) => {
    history.replaceState(null, '', location.pathname + '?d=' + dateKey + location.hash);
  };

  const registry = {};
  window.pwaMapOverlays = {
    register: (name, controller) => { registry[name] = controller; },
    opening: vi.fn(),
  };

  // Every `snowdesk:date-changed` this test's scrubber announces — plus one
  // per scrubber loaded by an EARLIER test in this file, because
  // `vi.resetModules()` re-imports the module and its
  // `document.addEventListener('snowdesk:scrub-to', …)` outlives the DOM the
  // fixture replaces. That is an artefact of re-importing a parse-time IIFE,
  // not of the surface (a browser loads it once), so the assertions below
  // read the LAST commit and the address bar rather than the array's length.
  const commits = [];
  document.addEventListener('snowdesk:date-changed', (e) => { commits.push(e.detail); });

  vi.resetModules();
  await import('../../static/js/map_scrubber.js');
  await import('../../static/js/map_calendar.js');
  // Both modules resolve the ratings fetch in a microtask.
  await new Promise((r) => setTimeout(r, 20));
  return { registered: registry['map-calendar'], commits };
}

/** Open the popup by pressing its toggle. */
function openPopup() {
  document.getElementById('map-calendar-toggle').click();
}

/** Every day button currently in the grid. */
function dayButtons() {
  return [...document.querySelectorAll('#map-calendar-grid button[data-date]')];
}

/** The day button for one date key, or undefined. */
function dayButton(dateKey) {
  return dayButtons().find((b) => b.dataset.date === dateKey);
}

/** The header's month label. */
function monthLabel() {
  return document.getElementById('map-calendar-month').textContent;
}

beforeEach(() => {
  history.replaceState(null, '', '/');
  buildFixture();
});

afterEach(() => {
  document.body.innerHTML = '';
  history.replaceState(null, '', '/');
  delete window.pwaMapOverlays;
  delete globalThis.COUNTRY_STATE;
  delete globalThis.MAP_READY_PROMISE;
  delete globalThis.MAP_STRINGS;
  delete globalThis.getSeasonRatings;
  delete globalThis.readUrlDateParam;
  delete globalThis.repaintRegionsForDate;
  delete globalThis.writeUrlDateParam;
});

describe('opening and closing', () => {
  it('starts shut', async () => {
    await loadCalendar();

    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('opens on the toggle and reports it on the toggle', async () => {
    await loadCalendar();

    openPopup();

    expect(document.getElementById('map-calendar').hidden).toBe(false);
    expect(document.getElementById('map-calendar-toggle').getAttribute('aria-expanded')).toBe('true');
  });

  it('closes on a second press', async () => {
    await loadCalendar();

    openPopup();
    openPopup();

    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('closes on a click away, but not on a click inside it', async () => {
    await loadCalendar();
    openPopup();

    document.getElementById('map-calendar-month').dispatchEvent(
      new MouseEvent('click', { bubbles: true })
    );
    expect(document.getElementById('map-calendar').hidden).toBe(false);

    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('closes on Escape', async () => {
    await loadCalendar();
    openPopup();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('registers with the map-overlay registry', async () => {
    const { registered } = await loadCalendar();

    expect(registered).toBeTruthy();
    expect(registered.isOpen()).toBe(false);
    openPopup();
    expect(registered.isOpen()).toBe(true);
    registered.close();
    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('announces itself to the registry before it is revealed', async () => {
    await loadCalendar();

    openPopup();

    expect(window.pwaMapOverlays.opening).toHaveBeenCalledWith('map-calendar', {
      spareObjectSheets: true,
    });
  });
});

describe('the month it opens on', () => {
  it("opens on today's month when no day has been chosen", async () => {
    // Today is out of season, and it still opens there — the picker's home
    // is the present, not the last month a bulletin was issued in.
    await loadCalendar();

    openPopup();

    expect(monthLabel()).toBe('May 2026');
  });

  it('opens on the month of the day currently showing', async () => {
    history.replaceState(null, '', '/?d=2026-03-20');
    await loadCalendar();

    openPopup();

    expect(monthLabel()).toBe('March 2026');
  });

  it('marks the day currently showing', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();

    openPopup();

    expect(dayButton('2026-02-11').classList.contains('is-selected')).toBe(true);
    expect(dayButton('2026-02-13').classList.contains('is-selected')).toBe(false);
  });
});

describe('which days it offers', () => {
  it('stops at today when the payload reaches no further', async () => {
    // The default RATINGS end on 2026-03-20, two months before TODAY, which
    // is the off-season shape. SNOW-927 made the ceiling follow the data —
    // and this is the case where following it naively would be a disaster:
    // dropping to the archive's last day would put the ceiling BELOW today
    // and take today itself off the grid. `latestKnownDate` returns the
    // later of the two, so the ceiling stays here.
    await loadCalendar();
    openPopup();

    expect(dayButton(TODAY).disabled).toBe(false);
    expect(dayButton('2026-05-15').disabled).toBe(true);
    expect(dayButton('2026-05-31').disabled).toBe(true);
  });

  it('reaches tomorrow once the evening bulletin is in the payload', async () => {
    // SNOW-927, the point of the ticket. Same fixture, same today; the only
    // difference is a rating row dated tomorrow — which is what the ~16:00
    // issue produces, since it forecasts the following day. The day after
    // tomorrow stays shut, so this moved the ceiling rather than removing it.
    await loadCalendar({ ...RATINGS, '2026-05-15': { 'CH-4115': 2 } });
    openPopup();

    expect(dayButton('2026-05-15').disabled).toBe(false);
    expect(dayButton('2026-05-16').disabled).toBe(true);
  });

  it('re-reads the ceiling when another country&apos;s ratings arrive', async () => {
    // The season fetch is `?country=ch` only (map_shared.js); every other
    // country is merged into that same cache object afterwards, adding whole
    // new date keys. Without a re-read this grid would offer tomorrow to a
    // Swiss visitor and withhold it from a French one on identical data —
    // and would disagree with the scrubber, which does re-read.
    const cache = { ...RATINGS };
    await loadCalendar(cache);
    openPopup();
    expect(dayButton('2026-05-15').disabled).toBe(true);

    cache['2026-05-15'] = { 'FR-1234': 2 };
    document.dispatchEvent(new CustomEvent('snowdesk:country-ratings-loaded', {
      detail: { code: 'fr' },
    }));

    expect(dayButton('2026-05-15').disabled).toBe(false);
  });

  it('caps the ceiling rather than following a wildly future row', async () => {
    // A mis-dated row must widen the grid by days, not by years. The cap is
    // MAX_FORWARD_DAYS from today (2026-05-14), so the 17th is the last day
    // the picker will ever offer however far the bad row reaches — and the
    // scrubber's boot path assumes the same number, which is why the cap
    // lives in the shared core rather than in either surface.
    await loadCalendar({ ...RATINGS, '2031-01-01': { 'CH-4115': 2 } });
    openPopup();

    expect(dayButton('2026-05-17').disabled).toBe(false);
    expect(dayButton('2026-05-18').disabled).toBe(true);
    expect(monthLabel()).toBe('May 2026');
  });

  it('offers days outside the season, because the map has weather for them', async () => {
    // April is past the season end and before today. Every day in it is
    // pickable, and none carries a bulletin, so none is filled.
    history.replaceState(null, '', '/?d=2026-03-20');
    await loadCalendar();
    openPopup();
    document.getElementById('map-calendar-next').click();

    expect(monthLabel()).toBe('April 2026');
    const days = dayButtons();
    expect(days.length).toBe(30);
    expect(days.every((b) => !b.disabled)).toBe(true);
    expect(days.every((b) => b.className === 'map-calendar-day')).toBe(true);
  });

  it('fills the days that have a bulletin, and leaves a gap plain but pickable', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();

    expect(monthLabel()).toBe('February 2026');
    expect(dayButton('2026-02-10').classList.contains('has-bulletin')).toBe(true);
    expect(dayButton('2026-02-13').classList.contains('has-bulletin')).toBe(true);
    const gap = dayButton('2026-02-12');
    expect(gap.classList.contains('has-bulletin')).toBe(false);
    expect(gap.disabled).toBe(false);
  });

  it('does not fill a day whose every region is unrated', async () => {
    // The payload can carry placeholder frames — the production defect was a
    // run of empty rows read as season. A frame of zeros is not a bulletin.
    history.replaceState(null, '', '/?d=2026-05-14');
    await loadCalendar({ ...RATINGS, '2026-05-10': { 'CH-4115': 0 } });
    openPopup();

    expect(monthLabel()).toBe('May 2026');
    expect(dayButton('2026-05-10').classList.contains('has-bulletin')).toBe(false);
  });

  it('leaves days past the ceiling plain, even with a rating', async () => {
    // A rating six days ahead is past the forward cap (SNOW-927), so the day
    // is refused — and a refused day is never filled.
    history.replaceState(null, '', '/?d=2026-05-14');
    await loadCalendar({ ...RATINGS, '2026-05-20': { 'CH-4115': 2 } });
    openPopup();

    const future = dayButton('2026-05-20');
    expect(future.disabled).toBe(true);
    expect(future.classList.contains('has-bulletin')).toBe(false);
  });
});

describe('month navigation', () => {
  it('steps back and forward', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();

    document.getElementById('map-calendar-prev').click();
    expect(monthLabel()).toBe('January 2026');

    document.getElementById('map-calendar-next').click();
    expect(monthLabel()).toBe('February 2026');
  });

  it('reaches every month between the season end and today', async () => {
    // The season ends in March and today is in May. April is the month a
    // season-fenced picker could not reach at all.
    history.replaceState(null, '', '/?d=2026-01-05');
    await loadCalendar();
    openPopup();

    const seen = [monthLabel()];
    for (let i = 0; i < 4; i++) {
      document.getElementById('map-calendar-next').click();
      seen.push(monthLabel());
    }
    expect(seen).toEqual([
      'January 2026', 'February 2026', 'March 2026', 'April 2026', 'May 2026',
    ]);
  });

  it('stops at today going forward and at the archive floor going back', async () => {
    await loadCalendar();
    openPopup();

    // Opens on today's month, so forward is already spent.
    expect(document.getElementById('map-calendar-next').disabled).toBe(true);
    document.getElementById('map-calendar-next').click();
    expect(monthLabel()).toBe('May 2026');

    // The floor is the earliest rated day (2026-01-05), not the year dot.
    for (let i = 0; i < 6; i++) document.getElementById('map-calendar-prev').click();
    expect(monthLabel()).toBe('January 2026');
    expect(document.getElementById('map-calendar-prev').disabled).toBe(true);
  });
});

describe('swiping between months on a phone (SNOW-1160)', () => {
  /** Dispatch a touch event carrying one point on `target`. */
  function touch(target, type, x, y) {
    const e = new Event(type, { bubbles: true, cancelable: true });
    const point = { clientX: x, clientY: y };
    e.touches = type === 'touchend' ? [] : [point];
    e.changedTouches = [point];
    target.dispatchEvent(e);
    return e;
  }

  /** A one-finger swipe across the grid from x0 to x1. */
  function swipe(x0, x1, target = document.getElementById('map-calendar-grid')) {
    touch(target, 'touchstart', x0, 100);
    touch(target, 'touchend', x1, 100);
  }

  it('swipe left is the next month and swipe right the previous, like the arrows', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();

    swipe(200, 40);
    expect(monthLabel()).toBe('March 2026');
    swipe(40, 200);
    swipe(40, 200);
    expect(monthLabel()).toBe('January 2026');
  });

  it('stops at the same bounds the arrows do', async () => {
    await loadCalendar();
    openPopup();

    // Opens on today's month: a swipe forward is spent, as the arrow is.
    swipe(200, 40);
    expect(monthLabel()).toBe('May 2026');

    for (let i = 0; i < 6; i++) swipe(40, 200);
    expect(monthLabel()).toBe('January 2026');
  });

  it('leaves the month alone for a tap, a short nudge or a vertical scroll', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();
    const grid = document.getElementById('map-calendar-grid');

    swipe(100, 100);
    swipe(100, 80);
    touch(grid, 'touchstart', 100, 20);
    touch(grid, 'touchend', 50, 220);
    expect(monthLabel()).toBe('February 2026');
  });

  it('ignores a two-finger gesture', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();
    const grid = document.getElementById('map-calendar-grid');

    const start = new Event('touchstart', { bubbles: true });
    start.touches = [{ clientX: 200, clientY: 100 }, { clientX: 220, clientY: 100 }];
    grid.dispatchEvent(start);
    touch(grid, 'touchend', 40, 100);
    expect(monthLabel()).toBe('February 2026');
  });

  it('ignores a second finger that lands outside the card', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();
    const grid = document.getElementById('map-calendar-grid');

    touch(grid, 'touchstart', 200, 100);
    const outside = new Event('touchstart', { bubbles: true });
    outside.touches = [{ clientX: 200, clientY: 100 }, { clientX: 400, clientY: 500 }];
    document.body.dispatchEvent(outside);
    touch(grid, 'touchend', 40, 100);
    expect(monthLabel()).toBe('February 2026');
  });

  it('cancels a swipe\'s touchend, so it cannot also pick the day it lifts on', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();
    const cell = dayButton('2026-02-13');

    touch(cell, 'touchstart', 200, 100);
    // A cancelled touchend is what stops the browser synthesising a click.
    expect(touch(cell, 'touchend', 40, 100).defaultPrevented).toBe(true);
    expect(monthLabel()).toBe('March 2026');
  });

  it('leaves a tap\'s touchend alone, so the tap still picks its day', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();
    const cell = dayButton('2026-02-13');

    touch(cell, 'touchstart', 100, 100);
    expect(touch(cell, 'touchend', 102, 101).defaultPrevented).toBe(false);
    cell.click();
    expect(new URL(location.href).searchParams.get('d')).toBe('2026-02-13');
  });
});

describe('picking a day', () => {
  it('commits it through the scrubber, so the URL and the paint move together', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    const { commits } = await loadCalendar();
    openPopup();

    dayButton('2026-02-13').click();

    expect(commits.at(-1).date).toBe('2026-02-13');
    // `scrubber`, not `calendar`: the popup dispatches `snowdesk:scrub-to`
    // and the scrubber's own `commitDate` is what announces the change, so
    // there is exactly one place a date is applied.
    expect(commits.at(-1).source).toBe('scrubber');
    expect(location.search).toBe('?d=2026-02-13');
  });

  it('moves the scrubber thumb to the day it picked', async () => {
    history.replaceState(null, '', '/?d=2026-01-20');
    await loadCalendar();
    openPopup();

    dayButton('2026-01-05').click();

    // Season start — 0% along the track.
    expect(document.querySelector('.season-scrubber-thumb').style.left).toBe('0%');
  });

  it('closes once a day is picked', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    await loadCalendar();
    openPopup();

    dayButton('2026-02-13').click();

    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('does nothing when the day is in the future', async () => {
    const { commits } = await loadCalendar();
    openPopup();
    // SNOW-793: boot commits today when the URL names no day, so `commits`
    // is not empty by the time the popup opens. What "does nothing" means
    // is that the CLICK adds nothing — a disabled day dispatches no event —
    // so the baseline is taken here rather than assumed to be zero. The
    // stale-instance caveat above still does not apply: nothing is
    // dispatched at all, so there is no second instance to go stale.
    const committedBeforeClick = commits.length;

    dayButton('2026-05-20').click();

    expect(commits.length).toBe(committedBeforeClick);
    // Unchanged by SNOW-793, and worth keeping for its own reason: the boot
    // commit is silent, so a bare URL stays bare. A future day must not
    // write one either.
    expect(location.search).toBe('');
    expect(document.getElementById('map-calendar').hidden).toBe(false);
  });

  it('commits a day outside the season, thumb clamped to the track end', async () => {
    // The scrubber's guard on the season window is gone: an out-of-season
    // date parks the thumb at whichever end it is past, which is the honest
    // reading of "the season ran out" rather than a refusal.
    const { commits } = await loadCalendar();
    openPopup();

    dayButton('2026-05-01').click();

    expect(commits.at(-1).date).toBe('2026-05-01');
    expect(location.search).toBe('?d=2026-05-01');
    expect(document.querySelector('.season-scrubber-thumb').style.left).toBe('100%');
  });
});

describe('the date moving underneath it', () => {
  it('follows a scrub while open, so the marker never lies', async () => {
    history.replaceState(null, '', '/?d=2026-02-10');
    await loadCalendar();
    openPopup();

    history.replaceState(null, '', '/?d=2026-02-11');
    document.dispatchEvent(
      new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-02-11', source: 'scrubber' } })
    );

    expect(dayButton('2026-02-11').classList.contains('is-selected')).toBe(true);
  });
});

describe('"Today" in the footer, behind map_modes', () => {
  /** Add the footer's button, as the partial renders it behind the flag. */
  function addTodayButton() {
    const button = document.createElement('button');
    button.id = 'map-calendar-today';
    button.type = 'button';
    button.disabled = true;
    document.getElementById('map-calendar').append(button);
    return button;
  }

  afterEach(() => {
    delete window.pwaMapMode;
  });

  it('is disabled while the map is on today, bare URL or ?d=', async () => {
    const button = addTodayButton();
    await loadCalendar();
    openPopup();
    expect(button.disabled).toBe(true);

    openPopup();
    history.replaceState(null, '', '/?d=' + TODAY);
    openPopup();
    expect(button.disabled).toBe(true);
  });

  it('is enabled on another day', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    const button = addTodayButton();
    await loadCalendar();
    openPopup();

    expect(button.disabled).toBe(false);
  });

  it('moves the map to Conditions on today and closes', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    const button = addTodayButton();
    window.pwaMapMode = { toConditionsToday: vi.fn() };
    await loadCalendar();
    openPopup();

    button.click();

    expect(window.pwaMapMode.toConditionsToday).toHaveBeenCalledTimes(1);
    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('commits today through the scrubber when the map has no modes', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    const button = addTodayButton();
    const { commits } = await loadCalendar();
    openPopup();

    button.click();

    expect(commits.at(-1).date).toBe(TODAY);
    expect(location.search).toBe('?d=' + TODAY);
    expect(document.getElementById('map-calendar').hidden).toBe(true);
  });

  it('does nothing while disabled', async () => {
    const button = addTodayButton();
    window.pwaMapMode = { toConditionsToday: vi.fn() };
    await loadCalendar();
    openPopup();

    button.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    expect(window.pwaMapMode.toConditionsToday).not.toHaveBeenCalled();
  });

  it('disables itself once the map reaches today under it', async () => {
    history.replaceState(null, '', '/?d=2026-02-11');
    const button = addTodayButton();
    await loadCalendar();
    openPopup();

    history.replaceState(null, '', '/?d=' + TODAY);
    document.dispatchEvent(
      new CustomEvent('snowdesk:date-changed', { detail: { date: TODAY, source: 'scrubber' } })
    );

    expect(button.disabled).toBe(true);
  });
});

describe('the focused region\'s danger, per day (SNOW-794)', () => {
  // The scrubber ribbon painted danger-by-day into its track. Below 640px
  // there is no scrubber any more, so the grid carries that fact instead —
  // it is the reason the scrubber can be dropped there at all.
  const ratingClass = (key) => {
    const cls = dayButton(key).className;
    const m = cls.match(/map-calendar-day--(\w+)/);
    return m ? m[1] : null;
  };

  // The popup opens on TODAY's month (May, off-season); the rated days are
  // in February, three steps back.
  const pageToFebruary = () => {
    for (let i = 0; i < 3; i++) document.getElementById('map-calendar-prev').click();
  };

  const focusRegion = (regionId) =>
    document.dispatchEvent(
      new CustomEvent('snowdesk:region-selected', { detail: { region_id: regionId } }),
    );

  it('leaves the grid uncoloured until a region is chosen', async () => {
    await loadCalendar();
    openPopup();
    pageToFebruary();
    // Seeded from nothing, exactly as map_season_ribbon.js seeds its own
    // focus (SNOW-656): colouring for an arbitrary default would present a
    // region as though the visitor had picked it.
    expect(ratingClass('2026-02-10')).toBe(null);
  });

  it('colours the rated days once a region is selected', async () => {
    await loadCalendar();
    focusRegion('CH-4115');
    openPopup();
    pageToFebruary();

    // RATINGS puts CH-4115 at 2 (`moderate`) on every rated day.
    expect(ratingClass('2026-02-10')).toBe('moderate');
    expect(ratingClass('2026-02-11')).toBe('moderate');
  });

  it('leaves a day inside the season with no bulletin uncoloured', async () => {
    await loadCalendar();
    focusRegion('CH-4115');
    openPopup();
    pageToFebruary();

    // The 12th is the gap in RATED: no danger colour and no bulletin fill,
    // so a gap inside the season still reads as a gap.
    expect(ratingClass('2026-02-12')).toBe(null);
    expect(dayButton('2026-02-12').classList.contains('has-bulletin')).toBe(false);
  });

  it('recolours in place when the focus moves to another region', async () => {
    await loadCalendar();
    focusRegion('CH-4115');
    openPopup();
    pageToFebruary();
    expect(ratingClass('2026-02-10')).toBe('moderate');

    // A region the payload carries nothing for: the grid empties rather
    // than keeping the previous region's colours.
    focusRegion('CH-9999');
    expect(ratingClass('2026-02-10')).toBe(null);
  });
});

describe('on a phone the date lives in the top row', () => {
  /**
   * Stub matchMedia with a query whose answer the test can flip.
   *
   * @param {boolean} matches
   * @returns {{ set: function(boolean): void }}
   */
  function stubPhone(matches) {
    const listeners = [];
    const query = {
      matches,
      addEventListener: (_name, fn) => listeners.push(fn),
    };
    window.matchMedia = () => query;
    return {
      set(next) {
        query.matches = next;
        listeners.forEach((fn) => fn());
      },
    };
  }

  afterEach(() => {
    delete window.matchMedia;
  });

  it('moves the date control and its card into the search row, and back', async () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="map-utility-cluster"><div id="search-pill"></div></div>',
    );
    const toggle = document.getElementById('map-calendar-toggle');
    const card = document.getElementById('map-calendar');
    const scrubber = document.getElementById('season-scrubber');
    const width = stubPhone(true);
    await loadCalendar();

    const cluster = document.getElementById('map-utility-cluster');
    expect(cluster.firstElementChild).toBe(toggle);
    expect(toggle.nextElementSibling).toBe(card);
    expect(cluster.lastElementChild.id).toBe('search-pill');

    // The same element moved: its own listeners still open the card.
    openPopup();
    expect(card.hidden).toBe(false);

    // Wider than a phone: an open card shuts, and both go home.
    width.set(false);
    expect(card.hidden).toBe(true);
    expect(toggle.parentNode).toBe(scrubber);
    expect(card.parentNode).toBe(document.body);
  });

  it('takes the "Today" half with it, and puts both back in order (SNOW-1165)', async () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="map-utility-cluster"><div id="search-pill"></div></div>',
    );
    const toggle = document.getElementById('map-calendar-toggle');
    toggle.insertAdjacentHTML('afterend', '<button id="map-today-control" type="button"></button>');
    const today = document.getElementById('map-today-control');
    const after = today.nextSibling;
    const card = document.getElementById('map-calendar');
    const width = stubPhone(true);
    await loadCalendar();

    const cluster = document.getElementById('map-utility-cluster');
    expect(cluster.firstElementChild).toBe(toggle);
    expect(toggle.nextElementSibling).toBe(today);
    expect(today.nextElementSibling).toBe(card);

    width.set(false);
    expect(toggle.parentNode.id).toBe('season-scrubber');
    expect(toggle.nextSibling).toBe(today);
    expect(today.nextSibling).toBe(after);
  });

  it('stands there at every width beside the sidebar (SNOW-1774)', async () => {
    document.documentElement.setAttribute('data-side-nav', 'names');
    document.body.insertAdjacentHTML('beforeend', '<div id="map-utility-cluster"></div>');
    const width = stubPhone(false);
    await loadCalendar();
    const parent = () => document.getElementById('map-calendar-toggle').parentNode.id;
    expect(parent()).toBe('map-utility-cluster');
    width.set(true);
    width.set(false);
    expect(parent()).toBe('map-utility-cluster');
    document.documentElement.removeAttribute('data-side-nav');
  });

  it('stays where it is on a desktop', async () => {
    document.body.insertAdjacentHTML('beforeend', '<div id="map-utility-cluster"></div>');
    stubPhone(false);
    await loadCalendar();
    expect(document.getElementById('map-calendar-toggle').parentNode.id).toBe('season-scrubber');
  });
});
