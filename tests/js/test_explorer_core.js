/*
 * tests/js/test_explorer_core.js — the GPX Explorer's drawing and glue
 * (SNOW-1540).
 *
 * `explorer_core.js` adds three things to the trip page's modules: the
 * drop zone's states, the route handed to the shared drawing with
 * `sampled: false` and no slope segments (so its legs keep their colours
 * at every zoom), and the profile-to-map cursor glue. All three are pure
 * or DOM-only, so they are asserted here rather than in a browser. The
 * leg colours are asserted against `route_drawing_core.js`'s own layers,
 * by evaluating each leg core's opacity expression at z13, z14 and z16.
 *
 * The modules load in the page's order (templates/explorer/landing.html),
 * because each reads the ones before it off `self`.
 */

import { describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_markers_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_legs_core.js';
import '../../static/js/route_drawing_core.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/route_cursor_map_core.js';
import '../../static/js/explorer_core.js';

const core = self.pwaExplorerCore;
const drawing = self.pwaRouteDrawingCore;

/**
 * A route Feature as apps.explorer.services.analyse sends it, sampled: a
 * slope record of two segments and two legs over a three-point line.
 */
function sampledFeature() {
  return {
    type: 'Feature',
    geometry: {
      type: 'LineString',
      coordinates: [
        [7.0, 46.0, 1000],
        [7.0, 46.01, 1300],
        [7.0, 46.02, 1100],
      ],
    },
    properties: {
      distance_m: 2200,
      ascent_m: 300,
      descent_m: 200,
      slope: {
        points: [
          [7.0, 46.0],
          [7.0, 46.01],
          [7.0, 46.02],
        ],
        angles: [32, 36],
      },
      legs: [
        { i: 1, from: 0, to: 0, climbing: true, point_from: 0, point_to: 1 },
        { i: 2, from: 1, to: 1, climbing: false, point_from: 1, point_to: 2 },
      ],
    },
  };
}

/**
 * Evaluate the subset of MapLibre's expression language the leg cores'
 * opacity uses: `step` on `zoom`, `case`, `==` and `get`.
 *
 * @param {*} expression
 * @param {number} zoom
 * @param {Object} properties The feature's properties.
 * @returns {*}
 */
function evaluate(expression, zoom, properties) {
  if (!Array.isArray(expression)) return expression;
  const [op, ...args] = expression;
  if (op === 'zoom') return zoom;
  if (op === 'get') return properties[args[0]];
  if (op === '==') return evaluate(args[0], zoom, properties) === evaluate(args[1], zoom, properties);
  if (op === 'case') {
    for (let i = 0; i < args.length - 1; i += 2) {
      if (evaluate(args[i], zoom, properties)) return evaluate(args[i + 1], zoom, properties);
    }
    return evaluate(args[args.length - 1], zoom, properties);
  }
  if (op === 'step') {
    const input = evaluate(args[0], zoom, properties);
    let output = args[1];
    for (let i = 2; i < args.length; i += 2) {
      if (input >= args[i]) output = args[i + 1];
    }
    return evaluate(output, zoom, properties);
  }
  throw new Error('unsupported expression ' + op);
}

/** The drawing's two leg-core layers, as the explorer installs them. */
function legCoreLayers() {
  const layers = drawing.lineLayers({
    prefix: core.ROUTE_PREFIX,
    sources: drawing.sourceIds(core.ROUTE_PREFIX),
  });
  return layers.filter((layer) => /-leg-(climb|descent)$/.test(layer.id));
}

describe('the drop zone', () => {
  it('lights while a file is over it and goes back when it leaves', () => {
    expect(core.nextDropState('idle', 'dragenter')).toBe('over');
    expect(core.nextDropState('over', 'dragleave')).toBe('idle');
  });

  it('is busy from the drop until htmx settles', () => {
    expect(core.nextDropState('over', 'drop')).toBe('busy');
    expect(core.nextDropState('idle', 'request')).toBe('busy');
    expect(core.nextDropState('busy', 'dragenter')).toBe('busy');
    expect(core.nextDropState('busy', 'dragleave')).toBe('busy');
    expect(core.nextDropState('busy', 'settle')).toBe('idle');
  });

  it('labels each state from the strings, idle as the fallback', () => {
    const strings = { 'drop-idle': 'Idle', 'drop-over': 'Over', 'drop-busy': 'Busy' };
    expect(core.dropLabel('idle', strings)).toBe('Idle');
    expect(core.dropLabel('over', strings)).toBe('Over');
    expect(core.dropLabel('busy', strings)).toBe('Busy');
    expect(core.dropLabel('busy', { 'drop-idle': 'Idle' })).toBe('Idle');
  });

  it('lets the upload\'s error statuses swap', () => {
    expect(core.SWAPPED_ERROR_STATUSES).toEqual([400, 413, 429]);
  });

  it('keeps the file after a drawn result, for the CTA to post (SNOW-1542)', () => {
    expect(core.keepsFile(200)).toBe(true);
    for (const status of [400, 413, 429, 500, 0, null, undefined]) {
      expect(core.keepsFile(status)).toBe(false);
    }
  });
});

describe('the route, as the drawing reads it', () => {
  it('marks every feature sampled: false and sends no slope segments', () => {
    const data = core.drawingSourceData(sampledFeature());

    expect(data.slopes.features).toEqual([]);
    expect(data.legs.features.length).toBe(2);
    for (const key of ['route', 'legs', 'transitions', 'endpoints']) {
      for (const feature of data[key].features) {
        expect(feature.properties.sampled).toBe(false);
      }
    }
  });

  it('leaves the slope off the drawn route but not off the payload', () => {
    const feature = sampledFeature();
    const collection = core.drawingCollection(feature);

    expect(collection.features[0].properties.slope).toBeUndefined();
    expect(feature.properties.slope).toBeDefined();
  });

  it('would be sampled through the drawing\'s own source data', () => {
    // The control: the same feature handed straight to the drawing cuts
    // slope segments and marks its legs sampled, which is what turns their
    // cores transparent from z14.
    const data = drawing.sourceData({ type: 'FeatureCollection', features: [sampledFeature()] });

    expect(data.slopes.features.length).toBe(2);
    expect(data.legs.features.every((leg) => leg.properties.sampled === true)).toBe(true);
  });

  it('keeps every leg core at its base opacity at z13, z14 and z16', () => {
    const legs = core.drawingSourceData(sampledFeature()).legs.features;
    const layers = legCoreLayers();
    expect(layers.length).toBe(2);

    for (const layer of layers) {
      const base = evaluate(layer.paint['line-opacity'], 0, {});
      expect(base).toBe(1);
      for (const leg of legs) {
        for (const zoom of [13, 14, 16]) {
          expect(evaluate(layer.paint['line-opacity'], zoom, leg.properties)).toBe(base);
        }
      }
    }
  });

  it('draws nothing for a feature with no line', () => {
    expect(core.drawingCollection(null).features).toEqual([]);
    expect(core.drawingSourceData({ geometry: { coordinates: [[7, 46]] } }).legs.features).toEqual([]);
  });

  it('installs the sources it built and the drawing\'s layers', () => {
    const added = {};
    const layers = [];
    const map = {
      getSource: (id) => added[id],
      addSource: (id, source) => { added[id] = source; },
      addLayer: (layer) => layers.push(layer.id),
      hasImage: () => true,
      addImage: vi.fn(),
      getStyle: () => ({ layers: [] }),
    };

    const sources = core.installRoute(map, sampledFeature());

    expect(added[sources.slopes].data.features).toEqual([]);
    expect(added[sources.legs].data.features.length).toBe(2);
    expect(layers).toContain(core.ROUTE_PREFIX + '-leg-climb');
    // Idempotent: a second style load adds nothing.
    const count = layers.length;
    core.installRoute(map, sampledFeature());
    expect(layers.length).toBe(count);
  });
});

describe('the map\'s bounds', () => {
  it('reshapes a flat bbox', () => {
    expect(core.fitBoundsFor([7, 46, 8, 47])).toEqual([[7, 46], [8, 47]]);
    expect(core.fitBoundsFor([7, 46])).toBeNull();
  });

  it('holds the map to the supported area', () => {
    const area = [0.9482, 41.9952, 19.6674, 49.9983];
    expect(core.maxBoundsFor(area, [7, 46, 7.1, 46.1])).toEqual([[0.9482, 41.9952], [19.6674, 49.9983]]);
  });

  it('grows the area to take in a track outside it', () => {
    const area = [0.9482, 41.9952, 19.6674, 49.9983];
    expect(core.maxBoundsFor(area, [20.1, 69.6, 20.2, 69.7])).toEqual([[0.9482, 41.9952], [20.2, 69.7]]);
  });
});

describe('the profile-to-map cursor', () => {
  /** A lane, a fake profile view and a real cursor over two segments. */
  function setUp() {
    document.body.innerHTML = '<svg data-route-rail-lane></svg>';
    const lane = document.querySelector('[data-route-rail-lane]');
    const view = {
      cursor: vi.fn(),
      indexAt: (clientX) => (clientX < 50 ? 0 : 1),
    };
    const cursor = self.pwaRouteCursorCore.createRouteCursor(2);
    const seen = [];
    const listener = (event) => seen.push(event.detail.index);
    document.addEventListener(core.CURSOR_EVENT, listener);
    const unbind = core.bindScrub(view, lane, cursor, document);
    return { lane, view, seen, unbind, listener };
  }

  /** Dispatch a pointer event, as jsdom lacks PointerEvent. */
  function pointer(target, type, clientX) {
    const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, button: 0 });
    Object.defineProperty(event, 'pointerId', { value: 3 });
    Object.defineProperty(event, 'isPrimary', { value: true });
    target.dispatchEvent(event);
  }

  it('places the point on a press, draws it and announces it', () => {
    const { lane, view, seen, unbind, listener } = setUp();

    pointer(lane, 'pointerdown', 10);

    expect(view.cursor).toHaveBeenCalledWith(0);
    expect(seen).toEqual([0]);
    unbind();
    document.removeEventListener(core.CURSOR_EVENT, listener);
  });

  it('follows a drag until the pointer lifts', () => {
    const { lane, seen, unbind, listener } = setUp();

    pointer(lane, 'pointerdown', 10);
    pointer(lane, 'pointermove', 80);
    pointer(lane, 'pointerup', 80);
    pointer(lane, 'pointermove', 10);

    expect(seen).toEqual([0, 1]);
    unbind();
    document.removeEventListener(core.CURSOR_EVENT, listener);
  });

  it('turns the announced index into a point on the line', () => {
    const point = core.cursorFeature(sampledFeature(), 1);

    expect(point.geometry.type).toBe('Point');
    expect(point.geometry.coordinates[1]).toBeGreaterThan(46.01);
    expect(core.cursorFeature(sampledFeature(), null)).toBeNull();
  });

  it('places an unsampled track\'s point by share of the line', () => {
    const feature = sampledFeature();
    delete feature.properties.slope;

    const point = core.cursorFeature(feature, 0);

    expect(point.properties.index).toBe(0);
    expect(core.cursorSourceData(point).features).toEqual([point]);
    expect(core.cursorSourceData(null).features).toEqual([]);
  });
});

describe('readPayload', () => {
  it('reads a json_script block, and null for a missing or broken one', () => {
    document.body.innerHTML =
      '<script id="ok" type="application/json">{"route": 1}</script>' +
      '<script id="bad" type="application/json">{</script>';

    expect(core.readPayload(document, 'ok')).toEqual({ route: 1 });
    expect(core.readPayload(document, 'bad')).toBeNull();
    expect(core.readPayload(document, 'missing')).toBeNull();
  });
});
