/*
 * tests/js/test_suunto_older_route.js — "Import old trips"' chevrons on the
 * page (SNOW-1717): the real htmx, the real core and the row's own markup,
 * with the network and MapLibre faked.
 *
 *   - a tap sends one GET, naming that workout and nothing else from the
 *     form, and leaves the tick box as it was; a second tap sends none and
 *     removes the map;
 *   - the answer is drawn once, though htmx announces it per element;
 *   - closing during the request aborts it and mounts nothing;
 *   - a 500 and a lost network show the error line from the template, and
 *     the tap after next asks again;
 *   - a row "Show older" adds later works.
 */

import { readFileSync } from 'node:fs';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_markers_core.js';
import '../../static/js/route_legs_core.js';
import '../../static/js/route_drawing_core.js';
import '../../static/js/basemap_style_core.js';
import '../../static/js/trip_map.js';
import '../../static/js/suunto_older_route_core.js';

// htmx leaves out XPath's result type, which browsers default to 0 (any)
// and jsdom demands.
const { evaluate } = XPathExpression.prototype;
XPathExpression.prototype.evaluate = function (node, type = 0, result = null) {
  return evaluate.call(this, node, type, result);
};

// A classic script whose `var htmx` is a global on the page.
const htmx = new Function(
  `${readFileSync('static/js/htmx.min.js', 'utf8')}\nreturn htmx;`,
)();

const FRAGMENT = `
  <script type="application/json">{"route": null, "bounds": [7.4, 46.1, 7.42, 46.12]}</script>
  <div data-suunto-older-map></div>
  <div role="status" hidden><button type="button" data-blank-switch></button></div>`;

/** Every request sent, in order. */
let requests = [];

/** As much of XMLHttpRequest as htmx 2 touches. */
class FakeRequest extends EventTarget {
  constructor() {
    super();
    this.upload = new EventTarget();
    this.aborted = false;
  }
  open(verb, url) { Object.assign(this, { verb, url }); }
  overrideMimeType() {}
  setRequestHeader() {}
  getAllResponseHeaders() { return ''; }
  getResponseHeader() { return null; }
  send(body) { this.body = body; requests.push(this); }
  abort() { this.aborted = true; this.onabort(); }
  answer(status, response) {
    Object.assign(this, { status, response, responseText: response });
    this.onload();
  }
}

/** Every fake map's `remove`, in order of construction. */
let removals = [];

/** One row, as suunto/partials/_older_row.html renders it. */
function row(key) {
  return `
    <div>
      <label><input type="checkbox" name="workout" value="${key}:sig"></label>
      <button type="button" id="chevron-${key}" aria-expanded="false"
        aria-controls="suunto-older-route-${key}"
        hx-get="/suunto/partials/older/route/?workout=${key}%3Asig"
        hx-target="#suunto-older-route-${key}" hx-swap="innerHTML"
        hx-trigger="older-route:open" data-suunto-older-chevron><svg></svg></button>
      <div id="suunto-older-route-${key}" data-suunto-older-route></div>
    </div>`;
}

const chevron = (key) => document.getElementById(`chevron-${key}`);
const slot = (key) => document.getElementById(`suunto-older-route-${key}`);
/** Tap a chevron on its glyph, as a finger does. */
const tap = (key) => chevron(key).querySelector('svg')
  .dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));

beforeEach(async () => {
  requests = [];
  removals = [];
  vi.stubGlobal('XMLHttpRequest', FakeRequest);
  vi.stubGlobal('maplibregl', {
    NavigationControl: class {},
    Map: class {
      constructor() {
        this.remove = vi.fn();
        removals.push(this.remove);
      }
      on() {}
      once() {}
      addControl() {}
    },
  });
  document.body.innerHTML = `
    <form method="post" data-testid="suunto-older-form" data-default-basemap-key="standard">
      <input type="hidden" name="csrfmiddlewaretoken" value="secret">
      <div id="months">${row('a')}${row('b')}</div>
    </form>
    <template id="suunto-older-route-strings-template">
      <span data-string="routeLoading">Route wird geladen…</span>
      <span data-string="routeFailed">Suunto hat nicht geantwortet.</span>
    </template>`;
  htmx.process(document.body);
  vi.resetModules();
  await import('../../static/js/suunto_older_route.js');
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('a chevron', () => {
  it('sends one request, for its own workout alone, and ticks nothing', () => {
    const box = document.querySelector('input[value="b:sig"]');
    box.checked = true;

    tap('a');

    expect(requests).toHaveLength(1);
    expect(requests[0].verb).toBe('GET');
    expect(requests[0].url).toBe('/suunto/partials/older/route/?workout=a%3Asig');
    expect(requests[0].body).toBeNull();
    expect(slot('a').textContent).toBe('Route wird geladen…');
    expect(chevron('a').getAttribute('aria-expanded')).toBe('true');
    expect(document.querySelector('input[value="a:sig"]').checked).toBe(false);
    expect(box.checked).toBe(true);
  });

  it('draws the answer once, and closes with no second request', async () => {
    tap('a');
    requests[0].answer(200, FRAGMENT);
    await vi.waitFor(() => expect(removals).toHaveLength(1));

    tap('a');

    expect(requests).toHaveLength(1);
    expect(removals).toHaveLength(1);
    expect(removals[0]).toHaveBeenCalledOnce();
    expect(slot('a').childNodes).toHaveLength(0);
    expect(chevron('a').getAttribute('aria-expanded')).toBe('false');
  });

  it('closes the open row when another is tapped', async () => {
    tap('a');
    requests[0].answer(200, FRAGMENT);
    await vi.waitFor(() => expect(removals).toHaveLength(1));

    tap('b');

    expect(removals[0]).toHaveBeenCalledOnce();
    expect(slot('a').childNodes).toHaveLength(0);
    expect(requests[1].url).toContain('workout=b%3Asig');
  });

  it('aborts when closed while loading, and drops an answer that still lands', async () => {
    tap('a');
    tap('a');
    expect(requests[0].aborted).toBe(true);

    requests[0].answer(200, FRAGMENT);
    await Promise.resolve();

    expect(slot('a').childNodes).toHaveLength(0);
    expect(removals).toHaveLength(0);
  });

  it('asks again when reopened straight after an abort', () => {
    tap('a');
    tap('a');
    tap('a');

    expect(requests).toHaveLength(2);
    expect(slot('a').textContent).toBe('Route wird geladen…');
  });

  it.each([
    ['a 500', (request) => request.answer(500, 'Server error')],
    ['a 400', (request) => request.answer(400, 'Not a listed workout.')],
    ['a lost network', (request) => request.onerror()],
  ])('shows the error line on %s, closes it, then asks again', (_name, fail) => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    tap('a');
    fail(requests[0]);
    expect(slot('a').textContent).toBe('Suunto hat nicht geantwortet.');

    tap('a');
    expect(slot('a').childNodes).toHaveLength(0);
    expect(requests).toHaveLength(1);

    tap('a');
    expect(requests).toHaveLength(2);
  });

  it('works on a row "Show older" added', () => {
    const months = document.getElementById('months');
    months.insertAdjacentHTML('beforeend', row('old'));
    htmx.process(months);

    tap('old');

    expect(requests).toHaveLength(1);
    expect(requests[0].url).toContain('workout=old%3Asig');
  });
});
