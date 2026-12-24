/*
 * tests/js/test_route_runs.js — Choose runs (static/js/route_runs.js and its
 * wiring in static/js/route_rail.js, SNOW-1732).
 *
 * The menu's Choose runs is offered on a recording alone: an uploaded
 * route, or a trip whose feature carries `urls.runs`. It opens the chooser
 * in the route panel's place and reads the day's runs, ticked as the
 * server marks them kept; a file without heights says it is not ready.
 * Ticks change the count, the totals and the button, which is disabled
 * with none ticked or offline. Keeping posts the ticked runs' windows as
 * `kept` (at least one), announces the edited Feature and toasts with an
 * Undo that posts the previous choice back. Each run is drawn on the map
 * with a numbered tag, dark while ticked, and a tap on a tag ticks it.
 * Cancel and Escape end it. An entry point (a Saved row, an upload card)
 * opens the line's sheet and then the tool, or falls back to the map
 * arrival; route_rail.js's `openTool` opens either tool.
 *
 * The markup is the hooks of templates/includes/_route_rail.html,
 * _route_rail_menu_items.html and _route_runs_panel.html;
 * tests/public/test_route_rail.py holds the partials to them.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_profile.js';
import '../../static/js/route_runs_core.js';

const UUID = '11111111-2222-3333-4444-555555555555';
const NIL = '00000000-0000-0000-0000-000000000000';

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden>
      <div data-row-renameable>
        <span data-row-label data-route-rail-name></span>
        <p data-route-rail-meta></p>
        <ul role="menu">
          <li data-route-rail-owner><button role="menuitem" data-route-rail-edit>Edit route</button></li>
          <li data-route-rail-owner data-route-rail-runs-item>
            <button role="menuitem" data-route-rail-runs>Choose runs</button>
          </li>
          <li data-route-rail-owner data-route-rail-edited>
            <button role="menuitem" data-route-rail-restore>Restore original</button>
          </li>
        </ul>
        <div data-route-rail-claim hidden></div>
      </div>
      <div data-route-rail-body>
        <div class="relative"><svg data-route-rail-lane></svg></div>
        <div data-route-rail-ticks></div>
      </div>
      <div data-route-runs hidden
           data-route-runs-url-template="/routes/${NIL}/runs.json"
           data-route-edit-url-template="/routes/${NIL}/edit/">
        <button type="button" data-route-runs-cancel>×</button>
        <h2 data-route-runs-name></h2>
        <p data-route-runs-status hidden></p>
        <ul data-route-runs-list></ul>
        <span data-route-runs-count></span>
        <span data-route-runs-totals></span>
        <button type="button" data-action="route-runs-cancel">Cancel</button>
        <button type="button" data-action="route-runs-apply">Keep runs</button>
        <template id="route-runs-row-template">
          <li data-route-runs-row>
            <label>
              <input type="checkbox" data-route-runs-tick>
              <span data-route-runs-glyph="climb" hidden>↑</span>
              <span data-route-runs-glyph="descent" hidden>↓</span>
              <span data-route-runs-label></span>
              <span data-route-runs-figures></span>
            </label>
          </li>
        </template>
      </div>
      <form data-route-rail-csrf hidden>
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
      </form>
    </section>
  </div>
`;

window.ResizeObserver = class {
  observe() {}

  disconnect() {}
};

await import('../../static/js/route_rail.js');
await import('../../static/js/route_runs.js');

const rail = document.getElementById('route-rail');
const panel = rail.querySelector('[data-route-runs]');
const runsItem = rail.querySelector('[data-route-rail-runs-item]');
const applyButton = panel.querySelector('[data-action="route-runs-apply"]');

/** A timed day's three runs: two descents and a climb between. */
const RUNS = {
  ready: true,
  timed: true,
  runs: [
    {
      kind: 'descent', number: 1, from_m: 100, to_m: 1100, distance_m: 1000,
      ascent_m: 10, descent_m: 400, vertical_m: 400, start: '09:05', duration_s: 600,
      kept: true, line: [[7.0, 46.0], [7.0, 46.01]],
    },
    {
      kind: 'climb', number: 1, from_m: 1100, to_m: 1800, distance_m: 700,
      ascent_m: 300, descent_m: 5, vertical_m: 300, start: '09:20', duration_s: 1800,
      kept: false, line: [[7.0, 46.01], [7.0, 46.02]],
    },
    {
      kind: 'descent', number: 2, from_m: 2500, to_m: 4000, distance_m: 1500,
      ascent_m: 10, descent_m: 400, vertical_m: 400, start: '10:40', duration_s: 900,
      kept: true, line: [[7.0, 46.03], [7.0, 46.04]],
    },
  ],
};

/**
 * An uploaded route's Feature.
 *
 * @param {object} [overrides] Feature properties.
 * @returns {object}
 */
function feature(overrides = {}) {
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: [[7.0, 46.0, 1500], [7.0, 46.04, 1100]] },
    properties: {
      uuid: UUID,
      name: 'Verbier',
      source: 'GPX',
      distance_m: 4000,
      ascent_m: 300,
      descent_m: 800,
      edited: false,
      ...overrides,
    },
  };
}

/**
 * Answer fetches in turn: the runs, then each write.
 *
 * @param {...object} bodies
 * @returns {import('vitest').Mock}
 */
function answers(...bodies) {
  const queue = bodies.slice();
  const fetchMock = vi.fn(() => {
    const body = queue.length > 1 ? queue.shift() : queue[0];
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Let the promise chains run. */
async function settle() {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
}

/**
 * Open the route and its chooser, the runs read.
 *
 * @param {object} [overrides]
 */
async function openRuns(overrides = {}) {
  window.pwaRouteRail.open(feature(overrides));
  rail.querySelector('[data-route-rail-runs]').click();
  await settle();
}

/** @returns {Array<HTMLInputElement>} The rows' checkboxes. */
function ticks() {
  return Array.from(panel.querySelectorAll('input[data-route-runs-tick]'));
}

let toasts;

beforeEach(() => {
  toasts = [];
  window.MapSheet = {
    toast: (message, options) => toasts.push({ message, options }),
  };
  window.pwaConnectivity = { isOnline: () => true };
});

afterEach(() => {
  window.pwaRouteRail.close();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete window.snowdeskMapState;
  delete window.maplibregl;
  delete window.pwaRouteOpener;
  delete window.pwaTripOpener;
});

describe('the menu item', () => {
  it('is offered on an uploaded route', () => {
    window.pwaRouteRail.open(feature());
    expect(runsItem.hidden).toBe(false);
  });

  it('is not offered on a drawn route', () => {
    window.pwaRouteRail.open(feature({ source: 'DRAWN' }));
    expect(runsItem.hidden).toBe(true);
  });

  it('is offered on a trip by its runs URL, and not without one', () => {
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      trip_kind: 'tour',
      urls: { edit: '/trips/t/edit-route/', runs: '/trips/t/runs.json' },
    }));
    expect(runsItem.hidden).toBe(false);

    window.pwaRouteRail.open(feature({ uuid: undefined, trip_kind: 'tour', urls: { plan: '/p' } }));
    expect(runsItem.hidden).toBe(true);
  });

  it('is disabled offline', () => {
    window.pwaConnectivity = { isOnline: () => false };
    window.pwaRouteRail.open(feature());
    expect(rail.querySelector('[data-route-rail-runs]').disabled).toBe(true);
  });
});

describe('opening the chooser', () => {
  it('swaps it in and lists every run, ticked as kept now', async () => {
    const fetchMock = answers(RUNS);

    await openRuns();

    expect(fetchMock.mock.calls[0][0]).toBe(`/routes/${UUID}/runs.json`);
    expect(panel.hidden).toBe(false);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(true);
    expect(window.pwaRouteRuns.active()).toBe(true);
    expect(panel.querySelector('[data-route-runs-name]').textContent).toBe('Verbier');
    const labels = Array.from(panel.querySelectorAll('[data-route-runs-label]'))
      .map((el) => el.textContent);
    expect(labels).toEqual(['Descent 1', 'Climb 1', 'Descent 2']);
    expect(panel.querySelector('[data-route-runs-figures]').textContent)
      .toBe('400m · 1.0km · 09:05');
    expect(ticks().map((box) => box.checked)).toEqual([true, false, true]);
    const glyph = panel.querySelector('[data-route-runs-row="1"] [data-route-runs-glyph="climb"]');
    expect(glyph.hidden).toBe(false);
  });

  it('says the foot and the button for the ticked runs', async () => {
    answers(RUNS);
    await openRuns();

    expect(panel.querySelector('[data-route-runs-count]').textContent).toBe('2 of 3');
    expect(panel.querySelector('[data-route-runs-totals]').textContent)
      .toBe('2.5km · 20m ↑ · 800m ↓ · 25min');
    expect(applyButton.textContent).toBe('Keep 2 runs');
    expect(applyButton.disabled).toBe(false);
  });

  it('says not ready for a file whose heights are not in yet', async () => {
    answers({ ready: false, timed: false, runs: [] });
    await openRuns();

    const status = panel.querySelector('[data-route-runs-status]');
    expect(status.hidden).toBe(false);
    expect(status.textContent).toBe('Heights not ready yet. Try again soon.');
    expect(applyButton.disabled).toBe(true);
  });

  it('reads a trip\'s runs from its own URL', async () => {
    const fetchMock = answers(RUNS);
    await openRuns({
      uuid: undefined,
      trip_kind: 'tour',
      urls: { edit: '/trips/t/edit-route/', runs: '/trips/t/runs.json' },
    });

    expect(fetchMock.mock.calls[0][0]).toBe('/trips/t/runs.json');
  });
});

describe('ticking', () => {
  it('changes the count, the totals and the button', async () => {
    answers(RUNS);
    await openRuns();

    const box = ticks()[1];
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));

    expect(panel.querySelector('[data-route-runs-count]').textContent).toBe('3 of 3');
    expect(applyButton.textContent).toBe('Keep 3 runs');
  });

  it('disables Keep with none ticked', async () => {
    answers(RUNS);
    await openRuns();

    for (const box of ticks()) {
      box.checked = false;
      box.dispatchEvent(new Event('change', { bubbles: true }));
    }

    expect(applyButton.disabled).toBe(true);
    expect(panel.querySelector('[data-route-runs-totals]').textContent).toBe('');
  });

  it('disables Keep offline', async () => {
    answers(RUNS);
    await openRuns();
    window.pwaConnectivity = { isOnline: () => false };
    document.dispatchEvent(new CustomEvent('snowdesk:connectivity-changed'));

    expect(applyButton.disabled).toBe(true);
  });
});

describe('the map', () => {
  it('draws every run, and tags each with its number, dark while ticked', async () => {
    const sources = {};
    const map = {
      getSource: (id) => sources[id] || null,
      addSource: vi.fn((id) => { sources[id] = { setData: vi.fn() }; }),
      addLayer: vi.fn(),
    };
    window.snowdeskMapState = { map };
    const placed = [];
    window.maplibregl = {
      Marker: class {
        constructor({ element }) { this.element = element; }

        setLngLat() { return this; }

        addTo() { placed.push(this.element); return this; }

        remove() {}
      },
    };
    answers(RUNS);
    await openRuns();

    expect(map.addLayer).toHaveBeenCalled();
    const last = placed.slice(-3);
    expect(last.map((el) => el.textContent)).toEqual(['↓1', '↑1', '↓2']);
    expect(last.map((el) => el.hasAttribute('data-kept'))).toEqual([true, false, true]);

    last[1].click();
    expect(ticks()[1].checked).toBe(true);
  });
});

describe('keeping', () => {
  it('posts the ticked windows, announces the line, and toasts with Undo', async () => {
    const edited = { type: 'Feature', properties: { uuid: UUID, edited: true }, previous_kept: [0, 4100] };
    const fetchMock = answers(RUNS, edited);
    const heard = [];
    const listener = (event) => heard.push(event.detail.feature);
    document.addEventListener('snowdesk:route-edited', listener);
    await openRuns();

    applyButton.click();
    await settle();

    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/routes/${UUID}/edit/`);
    expect(JSON.parse(init.body)).toEqual({ kept: [[100, 1100], [2500, 4000]] });
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(heard[0].properties.edited).toBe(true);
    expect(window.pwaRouteRuns.active()).toBe(false);
    expect(toasts[0].message).toBe('2 runs kept');
    expect(toasts[0].options.action.label).toBe('Undo');

    toasts[0].options.action.onPress();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toEqual({ kept: [0, 4100] });
    document.removeEventListener('snowdesk:route-edited', listener);
  });

  it('keeps one short run', async () => {
    const fetchMock = answers(RUNS, { type: 'Feature', properties: {}, previous_kept: [0, 1] });
    await openRuns();
    const boxes = ticks();
    boxes[0].checked = false;
    boxes[0].dispatchEvent(new Event('change', { bubbles: true }));

    applyButton.click();
    await settle();

    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ kept: [[2500, 4000]] });
    expect(toasts[0].message).toBe('1 run kept');
  });

  it('says so when the choice cannot be saved', async () => {
    answers(RUNS);
    await openRuns();
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 400 })));

    applyButton.click();
    await settle();

    expect(window.pwaRouteRuns.active()).toBe(true);
    expect(toasts[0].message).toBe("That choice couldn't be saved. Try again.");
  });
});

describe('closing', () => {
  it('Cancel gives the rail back', async () => {
    answers(RUNS);
    await openRuns();

    panel.querySelector('[data-action="route-runs-cancel"]').click();

    expect(panel.hidden).toBe(true);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(false);
  });

  it('Escape cancels it and keeps the route', async () => {
    answers(RUNS);
    await openRuns();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(window.pwaRouteRuns.active()).toBe(false);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
  });
});

describe('entry points', () => {
  /**
   * A row's link, as _route_row_menu_items.html renders it.
   *
   * @param {object} attrs
   * @returns {HTMLAnchorElement}
   */
  function link(attrs) {
    const a = document.createElement('a');
    a.href = '/map/?x=1';
    Object.entries(attrs).forEach(([key, value]) => a.setAttribute(key, value));
    document.body.appendChild(a);
    return a;
  }

  it('opens a route\'s sheet, then Choose runs', async () => {
    answers(RUNS);
    window.pwaRouteOpener = {
      open: vi.fn(() => window.pwaRouteRail.open(feature())),
    };
    const close = vi.fn();
    const a = link({ 'data-open-tool': 'runs', 'data-open-route': UUID });
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'target', { value: a });

    expect(window.pwaRouteRuns.handleToolClick(event, close)).toBe(true);
    await settle();

    expect(event.defaultPrevented).toBe(true);
    expect(close).toHaveBeenCalled();
    expect(window.pwaRouteOpener.open).toHaveBeenCalledWith(UUID, { frame: true });
    expect(window.pwaRouteRuns.active()).toBe(true);
    a.remove();
  });

  it('opens a trip, then Choose runs through the rail', async () => {
    answers(RUNS);
    window.pwaTripOpener = {
      open: vi.fn(() => {
        window.pwaRouteRail.open(feature({
          uuid: undefined,
          trip_kind: 'tour',
          urls: { edit: '/trips/t/edit-route/', runs: '/trips/t/runs.json' },
        }));
        return Promise.resolve(true);
      }),
    };

    const opened = await window.pwaRouteRuns.openTool({ tool: 'runs', trip: 'trip-uuid' });

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('trip-uuid');
    expect(opened).toBe(true);
    expect(window.pwaRouteRuns.active()).toBe(true);
  });

  it('answers false for a route this map does not hold', async () => {
    window.pwaRouteOpener = { open: vi.fn(() => false) };
    expect(await window.pwaRouteRuns.openTool({ tool: 'runs', route: UUID })).toBe(false);
  });

  it('leaves a press elsewhere alone', () => {
    const event = new MouseEvent('click', { bubbles: true });
    Object.defineProperty(event, 'target', { value: document.body });
    expect(window.pwaRouteRuns.handleToolClick(event)).toBe(false);
  });

  it('openTool opens either tool on the open line, and nothing on a closed rail', async () => {
    answers(RUNS);
    expect(window.pwaRouteRail.openTool('runs')).toBe(false);
    window.pwaRouteRail.open(feature());
    expect(window.pwaRouteRail.openTool('runs')).toBe(true);
    expect(window.pwaRouteRail.openTool('nonsense')).toBe(false);
  });
});
