/*
 * tests/js/test_explorer_core.js — the GPX Explorer's drawing and glue
 * (SNOW-1540).
 *
 * `explorer_core.js` adds three things to the trip page's modules: the
 * drop zone's states, the route handed to the shared drawing with
 * `sampled: false` and no slope segments (so its legs keep their colours
 * at every zoom), and the leg selection. All three are pure or DOM-only,
 * so they are asserted here rather than in a browser. The
 * leg colours are asserted against `route_drawing_core.js`'s own layers,
 * by evaluating each leg core's opacity expression at z13, z14 and z16.
 *
 * SNOW-1545 and Hugo's mockup (23 Nov 2026): the day's lifts on the map,
 * no stops, and a leg picked from the profile or the map, highlighted on
 * both with its card shown, the camera still.
 *
 * SNOW-1560: the first or last leg trimmed, Undo, the trimmed download
 * and the trim kept through a re-post and dropped for a new file.
 *
 * Hugo, 23 Nov 2026: the day's timeline of legs and stops, a stop's card,
 * and Play, which runs the day through in PLAY_MS with a dot on the map.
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
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_drawing_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_profile.js';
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

describe('the landing\'s backdrop', () => {
  it('is a still view over Verbier', () => {
    const container = document.createElement('div');
    const options = core.backdropOptions(container, 'https://tiles.example/style.json');

    expect(options.container).toBe(container);
    expect(options.style).toBe('https://tiles.example/style.json');
    expect(options.center).toEqual([7.2286, 46.0963]);
    expect(options.zoom).toBe(12.2);
    expect(options.interactive).toBe(false);
    expect(options.keyboard).toBe(false);
  });

  it('hands out a copy of the centre, never the frozen one', () => {
    const options = core.backdropOptions(document.createElement('div'), {});

    options.center[0] = 0;
    expect(core.BACKDROP_VIEW.center[0]).toBe(7.2286);
  });
});

describe('the map\'s credits', () => {
  /** A map whose container holds MapLibre's compact attribution, open. */
  function mapWithCredits(compact) {
    const container = document.createElement('div');
    container.innerHTML = '<details class="maplibregl-ctrl-attrib" open></details>';
    const credits = container.firstElementChild;
    const handlers = {};
    const map = {
      getContainer: () => container,
      on: vi.fn((type, fn) => { handlers[type] = fn; }),
      off: vi.fn((type) => { delete handlers[type]; }),
    };
    const open = () => credits.classList.add('maplibregl-compact', 'maplibregl-compact-show');
    if (compact) open();
    return { map, credits, handlers, open };
  }

  it('folds them as soon as MapLibre opens them, then lets go', () => {
    const { map, credits, handlers, open } = mapWithCredits(false);

    core.collapseAttribution(map);
    expect(Object.keys(handlers).sort()).toEqual(['sourcedata', 'styledata']);

    open(); // the first source's metadata arrives
    handlers.sourcedata();

    expect(credits.classList.contains('maplibregl-compact-show')).toBe(false);
    expect(handlers).toEqual({});
  });

  it('folds credits that are already open', () => {
    const { map, credits, handlers } = mapWithCredits(true);

    core.collapseAttribution(map);

    expect(credits.classList.contains('maplibregl-compact')).toBe(true);
    expect(credits.classList.contains('maplibregl-compact-show')).toBe(false);
    expect(handlers).toEqual({});
  });
});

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

/**
 * A recorded day's Feature (SNOW-1545): four vertices, a ride over the
 * middle two, one stop.
 */
function recordedFeature() {
  return {
    type: 'Feature',
    geometry: {
      type: 'LineString',
      coordinates: [
        [7.0, 46.0, 1500],
        [7.0, 46.01, 1600],
        [7.0, 46.02, 2200],
        [7.0, 46.03, 2000],
      ],
    },
    properties: {
      distance_m: 3300,
      legs: [
        { i: 1, from: 0, to: 87, climbing: true, point_from: 0, point_to: 2 },
        { i: 2, from: 88, to: 131, climbing: false, point_from: 2, point_to: 3 },
      ],
      lift_ranges: [
        { i: 1, from: 44, to: 87, point_from: 1, point_to: 2, kind: null, duration_s: 400 },
      ],
      timing_summary: {
        total_s: 3600,
        moving_s: 2000,
        stops: [{ lon: 7.0, lat: 46.03, along_m: 3300, duration_s: 900 }],
      },
    },
  };
}

/** The day's rows as the payload carries them, over recordedFeature(). */
function recordedRows() {
  return [
    { kind: 'climb', from: 0, to: 43, point_from: 0, point_to: 1 },
    { kind: 'lift', from: 44, to: 87, point_from: 1, point_to: 2 },
    { kind: 'descent', from: 88, to: 131, point_from: 2, point_to: 3 },
    { kind: 'stop', from: 131, to: 131, point_from: 3, point_to: 3, lon: 7.0, lat: 46.03, along_m: 3300 },
  ];
}

describe('the day on the map (SNOW-1545)', () => {
  /** A map that records what is added to it. */
  function recordingMap() {
    const added = {};
    const layers = [];
    return {
      added,
      layers,
      getSource: (id) => added[id],
      addSource: (id, source) => { added[id] = source; },
      addLayer: (layer) => layers.push(layer),
      hasImage: () => true,
      addImage: vi.fn(),
      getStyle: () => ({ layers: [] }),
    };
  }

  it('draws each ride as the map page does, a line, two stations and its pylons', () => {
    const data = core.liftSourceData(recordedFeature());
    const roles = data.features.map((f) => f.properties.role);
    expect(roles.slice(0, 3)).toEqual(['line', 'station', 'station']);
    expect(roles.slice(3).every((role) => role === 'pylon')).toBe(true);
    expect(data.features[0].geometry.coordinates).toEqual([[7.0, 46.01, 1600], [7.0, 46.02, 2200]]);
  });

  it('installs the lift and highlight layers with the route, and no stops', () => {
    const map = recordingMap();

    const sources = core.installRoute(map, recordedFeature());

    expect(map.added[sources.lifts].data.features).toEqual(
      core.liftSourceData(recordedFeature()).features,
    );
    expect(map.added[core.HIGHLIGHT_SOURCE].data.features).toEqual([]);
    const ids = map.layers.map((layer) => layer.id);
    expect(ids).toContain(core.ROUTE_PREFIX + '-lift');
    expect(map.layers.some((layer) => layer.type === 'circle' && /stop/.test(layer.id))).toBe(false);
    // The legs alone: no changeover dots or labels, the start and finish kept.
    expect(ids).not.toContain(core.ROUTE_PREFIX + '-transitions');
    expect(ids).not.toContain(core.ROUTE_PREFIX + '-transition-labels');
    expect(ids).toContain(core.ROUTE_PREFIX + '-endpoints');
    // The highlight is drawn over the route on its white edge, and the
    // playhead's mark over both.
    expect(ids.slice(-3)).toEqual([core.HIGHLIGHT_HALO, core.HIGHLIGHT_SOURCE, core.MARK_SOURCE]);
  });

  it('draws the selected leg in its own kind\'s colour, with no ink over it', () => {
    const map = recordingMap();
    core.installRoute(map, recordedFeature());

    const highlight = map.layers.find((layer) => layer.id === core.HIGHLIGHT_SOURCE);
    const colour = highlight.paint['line-color'];
    expect(colour.slice(0, 2)).toEqual(['match', ['get', 'kind']]);
    expect(colour).toContain(core.LEG_COLOURS.lift);
    expect(colour).toContain(core.LEG_COLOURS.climb);
    expect(colour.at(-1)).toBe(core.LEG_COLOURS.descent);
    expect(highlight.paint['line-opacity']).toBeUndefined();
  });

  it('highlights a leg\'s stretch of the line', () => {
    const data = core.highlightData(recordedFeature(), { kind: 'lift', point_from: 1, point_to: 2 });
    expect(data.features[0].geometry.coordinates).toEqual([[7.0, 46.01, 1600], [7.0, 46.02, 2200]]);
  });

  it('highlights nothing for a stop, no row, or a row that does not slice the line', () => {
    expect(core.highlightData(recordedFeature(), recordedRows()[3]).features).toEqual([]);
    expect(core.highlightData(recordedFeature(), null).features).toEqual([]);
    expect(core.highlightData(recordedFeature(), { kind: 'climb', point_from: 3, point_to: 9 }).features).toEqual([]);
    expect(core.highlightData(recordedFeature(), { kind: 'climb' }).features).toEqual([]);
  });
});

describe('finding the leg under a tap', () => {
  it('finds the leg a profile segment falls in, never a stop', () => {
    const rows = recordedRows();
    expect(core.legAtSegment(rows, 0)).toBe(rows[0]);
    expect(core.legAtSegment(rows, 60)).toBe(rows[1]);
    expect(core.legAtSegment(rows, 131)).toBe(rows[2]);
    expect(core.legAtSegment(rows, 500)).toBeNull();
    expect(core.legAtSegment(rows, null)).toBeNull();
  });

  it('finds the leg a stretch of the line falls in, the later one past a shared vertex', () => {
    const rows = recordedRows();
    expect(core.legAtLineSegment(rows, 0)).toBe(rows[0]);
    expect(core.legAtLineSegment(rows, 1)).toBe(rows[1]);
    expect(core.legAtLineSegment(rows, 2)).toBe(rows[2]);
    expect(core.legAtLineSegment(rows, 3)).toBeNull();
    expect(core.legAtLineSegment(rows, null)).toBeNull();
  });

  it('takes the stretch nearest a tap, measured to the line between its ends', () => {
    const points = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 400, y: 0 }];
    // Mid-way along a long straight lift, far from either station.
    expect(core.nearestSegment(points, { x: 200, y: 6 }, 16)).toBe(1);
    expect(core.nearestSegment(points, { x: 4, y: 3 }, 16)).toBe(0);
    expect(core.nearestSegment(points, { x: 200, y: 40 }, 16)).toBeNull();
    expect(core.nearestSegment([{ x: 0, y: 0 }], { x: 0, y: 0 }, 16)).toBeNull();
  });
});

describe('the selected leg', () => {
  it('selects a leg, moves to another, and clears on a second tap', () => {
    const rows = recordedRows();
    const onChange = vi.fn();
    const selection = core.createLegSelection(onChange);

    selection.select(rows[0]);
    selection.select(rows[2]);
    selection.select(rows[2]);

    expect(onChange.mock.calls.map((call) => call[0])).toEqual([rows[0], rows[2], null]);
    expect(selection.current()).toBeNull();
  });

  it('clears from the card\'s ×, and says nothing when nothing is selected', () => {
    const rows = recordedRows();
    const onChange = vi.fn();
    const selection = core.createLegSelection(onChange);

    selection.clear();
    selection.select(rows[1]);
    selection.clear();

    expect(onChange.mock.calls.map((call) => call[0])).toEqual([rows[1], null]);
  });

  it('shows the selected leg\'s card and hides the hint, and the hint again with none', () => {
    const root = document.createElement('div');
    root.innerHTML = `
      <p data-explorer-leg-hint></p>
      <div data-leg-card="0" hidden></div>
      <div data-leg-card="2" hidden></div>`;

    core.showLegCard(root, 2);
    const shown = () => Array.from(root.querySelectorAll('[data-leg-card]')).map((c) => !c.hidden);
    expect(shown()).toEqual([false, true]);
    expect(root.querySelector('[data-explorer-leg-hint]').hidden).toBe(true);

    core.showLegCard(root, null);
    expect(shown()).toEqual([false, false]);
    expect(root.querySelector('[data-explorer-leg-hint]').hidden).toBe(false);
  });

  it('passes a tap on the profile\'s lane on as the segment under it', () => {
    const lane = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const view = { indexAt: (clientX) => (clientX < 50 ? 0 : 1) };
    const onIndex = vi.fn();
    const unbind = core.bindProfilePick(view, lane, onIndex);

    lane.dispatchEvent(new MouseEvent('click', { clientX: 80 }));
    unbind();
    lane.dispatchEvent(new MouseEvent('click', { clientX: 10 }));

    expect(onIndex.mock.calls).toEqual([[1]]);
  });
});

describe('the legs from the keyboard', () => {
  it('steps leg by leg, skipping stops, and starts at either end', () => {
    const rows = recordedRows();
    expect(core.stepLeg(rows, null, 1)).toBe(rows[0]);
    expect(core.stepLeg(rows, null, -1)).toBe(rows[2]);
    expect(core.stepLeg(rows, rows[0], 1)).toBe(rows[1]);
    expect(core.stepLeg(rows, rows[2], 1)).toBe(rows[2]);
    expect(core.stepLeg(rows, rows[1], -1)).toBe(rows[0]);
    expect(core.stepLeg([], null, 1)).toBeNull();
  });

  it('makes the lane focusable, steps on the arrows and clears on Escape', () => {
    const rows = recordedRows();
    const lane = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const seen = [];
    const selection = core.createLegSelection((row) => seen.push(row));
    const unbind = core.bindProfileKeys(lane, rows, selection, 'Elevation profile');
    const press = (key) => lane.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true }));

    expect(lane.getAttribute('tabindex')).toBe('0');
    expect(lane.getAttribute('aria-label')).toBe('Elevation profile');
    press('ArrowRight');
    press('ArrowRight');
    press('ArrowLeft');
    press('Escape');
    unbind();
    press('ArrowRight');

    expect(seen).toEqual([rows[0], rows[1], rows[0], null]);
  });
});

describe('Download GPX', () => {
  it('saves the file the browser holds under its own name', () => {
    const created = vi.fn(() => 'blob:route');
    const revoked = vi.fn();
    URL.createObjectURL = created;
    URL.revokeObjectURL = revoked;
    const clicks = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      clicks.push({ href: this.href, download: this.download });
    });
    const file = new File(['<gpx/>'], 'day.gpx', { type: 'application/gpx+xml' });

    expect(core.saveFile(file, document)).toBe(true);
    expect(core.saveFile(null, document)).toBe(false);

    expect(created).toHaveBeenCalledWith(file);
    expect(clicks).toEqual([{ href: 'blob:route', download: 'day.gpx' }]);
    expect(document.querySelector('a[download]')).toBeNull();
    click.mockRestore();
  });
});

describe('a leg highlighted on the map and the profile (SNOW-1545)', () => {
  const PROFILE_STRINGS = {
    'unit-m': '%(value)s m',
    'unit-km': '%(value)s km',
    'lane-label': 'Elevation profile of %(name)s',
  };

  /** @returns {{view: object, map: object, source: object, profileRoot: HTMLElement}} */
  function setUp() {
    const feature = recordedFeature();
    const profileRoot = document.createElement('div');
    profileRoot.innerHTML = `
      <div class="relative"><svg data-route-rail-lane></svg></div>
      <template data-route-profile-stop-template><span data-route-profile-stop></span></template>
      <div data-route-rail-ticks></div>`;
    document.body.appendChild(profileRoot);
    const view = self.pwaRouteProfile.mount(profileRoot, PROFILE_STRINGS);
    const read = self.pwaRouteProfile.read(feature);
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Day', read.lifts, []);

    const source = { setData: vi.fn() };
    const map = {
      getSource: (id) => (id === core.HIGHLIGHT_SOURCE ? source : null),
      fitBounds: vi.fn(),
      easeTo: vi.fn(),
      flyTo: vi.fn(),
      jumpTo: vi.fn(),
      panTo: vi.fn(),
    };
    return { view, map, source, profileRoot, feature };
  }

  /** Whether anything moved the camera. */
  function cameraMoved(map) {
    return ['fitBounds', 'easeTo', 'flyTo', 'jumpTo', 'panTo'].some((name) => map[name].mock.calls.length);
  }

  it('draws no pause marks on the profile', () => {
    const { profileRoot } = setUp();
    expect(profileRoot.querySelectorAll('[data-route-profile-stop]')).toHaveLength(0);
  });

  it('sets the leg\'s stretch of the line and bands the profile, the camera still', () => {
    const { view, map, source, profileRoot, feature } = setUp();
    const selection = core.createLegSelection((row) => core.highlightRow(map, view, feature, row));

    selection.select(recordedRows()[1]);

    const data = source.setData.mock.calls.at(-1)[0];
    expect(data.features[0].geometry.coordinates).toEqual([[7.0, 46.01, 1600], [7.0, 46.02, 2200]]);
    expect(profileRoot.querySelector('path.route-profile-highlight')).not.toBeNull();
    // The whole route stays on screen: a selection never moves the camera.
    expect(cameraMoved(map)).toBe(false);
  });

  it('a second tap on the leg clears the map and the profile', () => {
    const { view, map, source, profileRoot, feature } = setUp();
    const selection = core.createLegSelection((row) => core.highlightRow(map, view, feature, row));
    const leg = recordedRows()[0];

    selection.select(leg);
    selection.select(leg);

    expect(source.setData.mock.calls.at(-1)[0].features).toEqual([]);
    expect(profileRoot.querySelector('[data-route-profile-highlight]')).toBeNull();
  });

  it('highlights the profile before the map has loaded', () => {
    const { view, profileRoot } = setUp();

    core.highlightRow(null, view, recordedFeature(), { kind: 'climb', from: 0, to: 43 });

    expect(profileRoot.querySelector('path.route-profile-highlight')).not.toBeNull();
  });

  it('draws the leg in its own kind and fades the rest of the profile', () => {
    const { view, profileRoot } = setUp();
    const lane = profileRoot.querySelector('[data-route-rail-lane]');

    core.highlightRow(null, view, recordedFeature(), { kind: 'climb', from: 0, to: 43 });
    expect(profileRoot.querySelector('path.route-profile-highlight').getAttribute('data-kind')).toBe('climb');
    expect(lane.hasAttribute('data-highlighting')).toBe(true);

    core.highlightRow(null, view, recordedFeature(), null);
    expect(lane.hasAttribute('data-highlighting')).toBe(false);
  });
});

describe('the timeline and Play (Hugo, 23 Nov 2026)', () => {
  const blocks = [
    { kind: 'lift', start_s: 0, duration_s: 600, leg: 0, from: 0, to: 9, point_from: 0, point_to: 10 },
    { kind: 'stop', start_s: 600, duration_s: 300, leg: null, from: 10, to: 10, point_from: 10, point_to: 10 },
    { kind: 'descent', start_s: 900, duration_s: 900, leg: 1, from: 10, to: 19, point_from: 10, point_to: 20 },
  ];

  it('finds the block under a second of the day', () => {
    expect(core.blockAt(blocks, 0)).toBe(0);
    expect(core.blockAt(blocks, 599)).toBe(0);
    expect(core.blockAt(blocks, 600)).toBe(1);
    expect(core.blockAt(blocks, 1350)).toBe(2);
    expect(core.blockAt(blocks, 99999)).toBe(2);
    expect(core.blockAt([], 10)).toBe(-1);
  });

  it('moves evenly through a leg and holds still at a stop', () => {
    expect(core.positionAt(blocks[0], 300)).toEqual({ segment: 4.5, vertex: 5 });
    expect(core.positionAt(blocks[1], 700)).toEqual({ segment: 10, vertex: 10 });
    expect(core.positionAt(blocks[2], 1800)).toEqual({ segment: 19, vertex: 20 });
  });

  it('puts a fractional vertex between its two points', () => {
    const line = [[7, 46], [7.2, 46.2], [7.4, 46]];
    expect(core.pointOnLine(line, 0.5)).toEqual([7.1, 46.1]);
    expect(core.pointOnLine(line, 9)).toEqual([7.4, 46]);
    expect(core.pointOnLine(line, -1)).toBeNull();
    expect(core.pointOnLine([], 0)).toBeNull();
  });

  it('bands a leg from its stretch of the profile to its blocks on the timeline', () => {
    const band = core.leaderBand({ from: 10, to: 19 }, 1, blocks, 20, 1800);
    expect(band).toEqual({ top: [0.5, 1], bottom: [0.5, 1] });
    expect(core.leaderBand({ from: 0, to: 9 }, 0, blocks, 20, 1800)).toEqual({
      top: [0, 0.5],
      bottom: [0, 600 / 1800],
    });
  });

  it('spans every block of a leg that a folded stop split', () => {
    const split = [
      { kind: 'descent', start_s: 0, duration_s: 100, leg: 0 },
      { kind: 'descent', start_s: 200, duration_s: 100, leg: 0 },
    ];
    expect(core.leaderBand({ from: 0, to: 9 }, 0, split, 10, 400).bottom).toEqual([0, 0.75]);
  });

  it('draws no band with no leg, no blocks of it, or no scale', () => {
    expect(core.leaderBand(null, 0, blocks, 20, 1800)).toBeNull();
    expect(core.leaderBand({ from: 0, to: 9 }, 7, blocks, 20, 1800)).toBeNull();
    expect(core.leaderBand({ from: 0, to: 9 }, 0, blocks, 0, 1800)).toBeNull();
    expect(core.leaderBand({ from: 0, to: 9 }, 0, blocks, 20, 0)).toBeNull();
  });

  it('curves the leader band\'s edges from the profile down to the timeline', () => {
    const paths = core.leaderPaths(['100.0', '200.0', '400.0', '600.0'], 44);

    expect(paths.edges).toEqual([
      'M100.0 0 C100.0 22 400.0 22 400.0 44',
      'M200.0 0 C200.0 22 600.0 22 600.0 44',
    ]);
    expect(paths.band).toBe(
      'M100.0 0 L200.0 0 C200.0 22 600.0 22 600.0 44 L400.0 44 C400.0 22 100.0 22 100.0 0 Z',
    );
  });

  it('makes one map mark, or none', () => {
    expect(core.markData([7, 46]).features).toHaveLength(1);
    expect(core.markData(null).features).toHaveLength(0);
  });

  it('reads elapsed time as 00h00m beside Play, and clock time on the ticks', () => {
    expect(core.elapsedLabel(0)).toBe('00h00m');
    expect(core.elapsedLabel(8340.6)).toBe('02h19m');
    expect(core.elapsedLabel(16427)).toBe('04h33m');
    expect(core.elapsedLabel(-3)).toBe('00h00m');
    // One width all day, so the fixed-width readout never jumps.
    expect(new Set([0, 59, 3599, 36000, 86399].map((t) => core.elapsedLabel(t).length)).size).toBe(1);
    expect(core.clockLabel(37117, 0)).toBe('10:19');
    expect(core.clockLabel(37117, 27726)).toBe('18:01');
  });

  it('ticks the start, each whole hour clear of the ends, and the end', () => {
    const ticks = core.timelineTicks(37117, 27726, 1);
    expect(ticks.map((t) => t.label)).toEqual([
      '10:19', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00', '18:01',
    ]);
    expect(ticks[0].at).toBe(0);
    expect(ticks.at(-1).at).toBe(1);
    const narrow = core.timelineTicks(37117, 27726, 2).map((t) => t.label);
    expect(narrow).toEqual(['10:19', '12:00', '14:00', '16:00', '18:01']);
    expect(core.timelineTicks(0, 0, 1)).toEqual([]);
  });

  it('draws a rect per block, a stop lower and hatched by kind', () => {
    document.body.innerHTML = '<svg viewBox="0 0 1000 30"><pattern><rect/></pattern></svg>';
    const svg = document.querySelector('svg');
    const rects = core.drawTimeline(svg, blocks, 1800);
    expect(rects).toHaveLength(3);
    expect(rects.map((r) => r.getAttribute('data-kind'))).toEqual(['lift', 'stop', 'descent']);
    expect(rects[1].getAttribute('x')).toBe('333.33');
    expect(rects[1].getAttribute('height')).toBe('22');
    // Drawn again, it replaces its blocks and leaves the pattern alone.
    core.drawTimeline(svg, blocks, 1800);
    expect(svg.querySelectorAll('[data-timeline-block]')).toHaveLength(3);
    expect(svg.querySelectorAll('pattern rect')).toHaveLength(1);
  });

  it('shows a stop card or a leg card, never both, and the hint with neither', () => {
    document.body.innerHTML = `<div id="root">
      <div data-leg-card="0" hidden></div><div data-stop-card="1" hidden></div>
      <p data-explorer-leg-hint></p></div>`;
    const root = document.getElementById('root');
    const leg = root.querySelector('[data-leg-card]');
    const stop = root.querySelector('[data-stop-card]');
    const hint = root.querySelector('[data-explorer-leg-hint]');
    core.showCard(root, { stop: 1 });
    expect([leg.hidden, stop.hidden, hint.hidden]).toEqual([true, false, true]);
    core.showCard(root, { leg: 0 });
    expect([leg.hidden, stop.hidden, hint.hidden]).toEqual([false, true, true]);
    core.showCard(root, null);
    expect([leg.hidden, stop.hidden, hint.hidden]).toEqual([true, true, false]);
  });

  it('plays the day through, pauses at the end and starts again from it', () => {
    const frames = [];
    const states = [];
    let queued = null;
    const playback = core.createPlayback({
      totalS: 1800,
      playMs: 1000,
      onFrame: (t) => frames.push(t),
      onState: (on) => states.push(on),
      raf: (cb) => {
        queued = cb;
        return 1;
      },
      cancel: () => {
        queued = null;
      },
    });
    const tick = (now) => {
      const cb = queued;
      queued = null;
      cb(now);
    };

    playback.play();
    tick(0);
    tick(500);
    expect(frames).toEqual([0, 900]);
    playback.toggle();
    expect(playback.playing()).toBe(false);
    playback.toggle();
    tick(2000);
    tick(3000);
    expect(frames.at(-1)).toBe(1800);
    expect(playback.playing()).toBe(false);
    expect(states).toEqual([true, false, true, false]);
    playback.play();
    tick(0);
    expect(frames.at(-1)).toBe(0);
    playback.reset();
    expect(playback.playing()).toBe(false);
  });
});

describe('Skip stops (Hugo, 24 Nov 2026)', () => {
  // 600 s of lift, a 300 s stop, 900 s of descent: 1500 s moving in 1800.
  const blocks = [
    { kind: 'lift', start_s: 0, duration_s: 600, leg: 0 },
    { kind: 'stop', start_s: 600, duration_s: 300, leg: null },
    { kind: 'descent', start_s: 900, duration_s: 900, leg: 1 },
  ];

  it('lays the bar out by the clock with no stop width', () => {
    const clock = core.timelineLayout(blocks, 1800, null);
    [[0, 1000 / 3], [1000 / 3, 1000 / 6], [500, 500]].forEach(([x, w], i) => {
      expect(clock[i].x).toBeCloseTo(x);
      expect(clock[i].w).toBeCloseTo(w);
    });
  });

  it('squeezes each stop to its width and shares the rest among the legs', () => {
    const layout = core.timelineLayout(blocks, 1800, 10);
    expect(layout[1].w).toBe(10);
    expect(layout[0].w).toBeCloseTo((990 * 600) / 1500);
    expect(layout[2].w).toBeCloseTo((990 * 900) / 1500);
    expect(layout[2].x + layout[2].w).toBeCloseTo(1000);
    expect(layout[1].x).toBeCloseTo(layout[0].w);
  });

  it('stays by the clock when the stops leave the legs no room, or there are no legs', () => {
    expect(core.timelineLayout(blocks, 1800, 1000)).toEqual(core.timelineLayout(blocks, 1800, null));
    const stopsOnly = [{ kind: 'stop', start_s: 0, duration_s: 60, leg: null }];
    expect(core.timelineLayout(stopsOnly, 60, 4)[0].w).toBeCloseTo(1000);
  });

  it('works out a squeezed stop as about two pixels, gap included', () => {
    expect(core.SQUEEZED_STOP_PX).toBe(2);
    expect(core.squeezedStopWidth(500)).toBeCloseTo(4 + 1.5);
    expect(core.squeezedStopWidth(0)).toBeCloseTo(2 + 1.5);
  });

  it('mixes two layouts for the animation', () => {
    const a = [{ x: 0, w: 100 }];
    const b = [{ x: 50, w: 10 }];
    expect(core.mixLayout(a, b, 0)).toEqual(a);
    expect(core.mixLayout(a, b, 1)).toEqual(b);
    expect(core.mixLayout(a, b, 0.5)).toEqual([{ x: 25, w: 55 }]);
  });

  it('moves the drawn blocks to a layout, leaving the gap', () => {
    document.body.innerHTML = '<svg viewBox="0 0 1000 30"></svg>';
    const svg = document.querySelector('svg');
    const rects = core.drawTimeline(svg, blocks, 1800);
    core.placeTimeline(rects, core.timelineLayout(blocks, 1800, 10));
    expect(rects[1].getAttribute('width')).toBe('8.50');
    expect(Number(rects[2].getAttribute('x'))).toBeCloseTo(396 + 10, 1);
  });

  it('puts a second of the day on the bar in its block', () => {
    const clock = core.timelineLayout(blocks, 1800, null);
    expect(core.timelineX(clock, blocks, 900)).toBeCloseTo(500);
    const squeezed = core.timelineLayout(blocks, 1800, 10);
    // Halfway through the stop is halfway across its sliver.
    expect(core.timelineX(squeezed, blocks, 750)).toBeCloseTo(396 + 5);
    expect(core.timelineX(squeezed, blocks, 1800)).toBeCloseTo(1000);
    expect(core.timelineX(squeezed, [], 10)).toBe(0);
  });

  it('moves a second in a stop on to the next leg, and leaves a leg alone', () => {
    expect(core.skipStop(blocks, 300)).toBe(300);
    expect(core.skipStop(blocks, 600)).toBe(900);
    expect(core.skipStop(blocks, 899)).toBe(900);
    expect(core.skipStop(blocks, 900)).toBe(900);
    const twoStops = [
      { kind: 'lift', start_s: 0, duration_s: 10 },
      { kind: 'stop', start_s: 10, duration_s: 10 },
      { kind: 'stop', start_s: 20, duration_s: 10 },
      { kind: 'climb', start_s: 30, duration_s: 10 },
    ];
    expect(core.skipStop(twoStops, 12)).toBe(30);
  });

  it('maps a moving time back to the clock, past the stops', () => {
    expect(core.clockAtMoving(blocks, 0)).toBe(0);
    // 500 s in, 150 more: across the stop, and the remainder is kept.
    expect(core.clockAtMoving(blocks, core.movingSeconds(blocks, 500) + 150)).toBe(950);
    // At the stop's start it is the next leg's start.
    expect(core.clockAtMoving(blocks, 600)).toBe(900);
    expect(core.clockAtMoving(blocks, 1500)).toBeNull();
  });

  it('finds the last leg\'s end, ahead of a stop the day ends in', () => {
    expect(core.lastLegEnd(blocks)).toBe(1800);
    const endsStopped = blocks.concat([{ kind: 'stop', start_s: 1800, duration_s: 600 }]);
    expect(core.lastLegEnd(endsStopped)).toBe(1800);
    expect(core.lastLegEnd([])).toBe(0);
  });

  it('counts the legs\' seconds only', () => {
    expect(core.movingSeconds(blocks, 0)).toBe(0);
    expect(core.movingSeconds(blocks, 750)).toBe(600);
    expect(core.movingSeconds(blocks, 1800)).toBe(1500);
  });

  it('ticks the hours where the squeezed bar puts them, dropping crowded ones', () => {
    const at = (offset) => offset / 27726;
    expect(core.timelineTicks(37117, 27726, 1, at)).toEqual(core.timelineTicks(37117, 27726, 1));
    // Every hour squeezed into the first twentieth: only the ends are left.
    const crowded = core.timelineTicks(37117, 27726, 1, (offset) => offset / (27726 * 20));
    expect(crowded.map((t) => t.label)).toEqual(['10:19', '18:01']);
  });

  it('draws the leader band\'s foot where the bar puts the leg', () => {
    const band = core.leaderBand({ from: 10, to: 19 }, 1, blocks, 20, 1800, (t) => t / 3600);
    expect(band.bottom).toEqual([0.25, 0.5]);
  });

  it('plays with a step of its own, and seeks', () => {
    let queued = null;
    const frames = [];
    const playback = core.createPlayback({
      totalS: 1800,
      onFrame: (t) => frames.push(t),
      step: (t, ms) => core.skipStop(blocks, t + ms),
      raf: (cb) => {
        queued = cb;
        return 1;
      },
      cancel: () => {
        queued = null;
      },
    });
    const tick = (now) => {
      const cb = queued;
      queued = null;
      cb(now);
    };
    playback.seek(500);
    playback.play();
    tick(0);
    tick(150);
    expect(frames).toEqual([500, 900]);
    expect(playback.time()).toBe(900);
    playback.seek(5000);
    expect(playback.time()).toBe(1800);
    playback.pause();
  });
});

describe('the staff smallest-leg control (Hugo, 23 Nov 2026)', () => {
  it('steps by the button, clamped to 0 and the server maximum', () => {
    expect(core.nextMinLeg(25, 5)).toBe(30);
    expect(core.nextMinLeg(25, -5)).toBe(20);
    expect(core.nextMinLeg(0, -5)).toBe(0);
    expect(core.nextMinLeg(core.MIN_LEG_MAX_M, 5)).toBe(core.MIN_LEG_MAX_M);
    expect(core.nextMinLeg(Number.NaN, 5)).toBe(5);
  });
});

describe('trimming the first or last leg (SNOW-1560)', () => {
  const START = '2026-03-13T09:00:00+00:00';
  // Three legs, a stop between the first two: 0–600 s, stop to 900 s,
  // 900–1500 s (in two blocks round a stop), 1500–2100 s.
  const rows = [{ kind: 'lift' }, { kind: 'descent' }, { kind: 'lift' }];
  const blocks = [
    { start_s: 0, duration_s: 600, leg: 0 },
    { start_s: 600, duration_s: 300, leg: null },
    { start_s: 900, duration_s: 200, leg: 1 },
    { start_s: 1100, duration_s: 100, leg: null },
    { start_s: 1200, duration_s: 300, leg: 1 },
    { start_s: 1500, duration_s: 600, leg: 2 },
  ];
  const iso = (s) => new Date(Date.parse(START) + s * 1000).toISOString();

  it('removes the first leg from the second leg\'s first block', () => {
    expect(core.trimWindow(rows, blocks, START, null, 'start')).toEqual({
      from: iso(900),
      to: iso(2100),
    });
  });

  it('removes the last leg to the second-to-last leg\'s last block', () => {
    expect(core.trimWindow(rows, blocks, START, null, 'end')).toEqual({
      from: iso(0),
      to: iso(1500),
    });
  });

  it('keeps the side it is not cutting from the window in force', () => {
    const current = { from: '2026-03-13T08:00:00.000Z', to: '2026-03-13T18:00:00.000Z' };

    expect(core.trimWindow(rows, blocks, START, current, 'start')).toEqual({
      from: iso(900),
      to: current.to,
    });
    expect(core.trimWindow(rows, blocks, START, current, 'end')).toEqual({
      from: current.from,
      to: iso(1500),
    });
  });

  it('refuses with one leg left, no timeline or no start', () => {
    expect(core.trimWindow([rows[0]], [blocks[0]], START, null, 'start')).toBeNull();
    expect(core.trimWindow(rows, [], START, null, 'end')).toBeNull();
    expect(core.trimWindow(rows, blocks, null, null, 'start')).toBeNull();
    expect(core.trimWindow(rows, blocks, 'not a date', null, 'start')).toBeNull();
    expect(core.trimWindow(rows, blocks, START, null, 'middle')).toBeNull();
    expect(core.trimWindow(rows, [blocks[1]], START, null, 'start')).toBeNull();
  });

  it('keeps the run of legs each menu edit names, and only from the ends', () => {
    expect(core.trimKeep('self', 0, 5)).toEqual({ from: 1, to: 4 });
    expect(core.trimKeep('self', 4, 5)).toEqual({ from: 0, to: 3 });
    expect(core.trimKeep('others', 0, 5)).toEqual({ from: 0, to: 0 });
    expect(core.trimKeep('others', 4, 5)).toEqual({ from: 4, to: 4 });
    expect(core.trimKeep('others', 2, 5)).toEqual({ from: 2, to: 2 });
    expect(core.trimKeep('before', 2, 5)).toEqual({ from: 2, to: 4 });
    expect(core.trimKeep('after', 2, 5)).toEqual({ from: 0, to: 2 });
  });

  it('refuses an edit that cuts the middle, keeps everything or nothing', () => {
    expect(core.trimKeep('self', 2, 5)).toBeNull();
    expect(core.trimKeep('before', 0, 5)).toBeNull();
    expect(core.trimKeep('after', 4, 5)).toBeNull();
    expect(core.trimKeep('others', 0, 1)).toBeNull();
    expect(core.trimKeep('before', 5, 5)).toBeNull();
    expect(core.trimKeep('before', 1.5, 5)).toBeNull();
    expect(core.trimKeep('middle', 2, 5)).toBeNull();
  });

  it('spans the kept legs, holding an end it does not cut', () => {
    // Keep the middle leg alone: from its first block to its last.
    expect(core.keepWindow(rows, blocks, START, null, 1, 1)).toEqual({
      from: iso(900),
      to: iso(1500),
    });
    const current = { from: '2026-03-13T08:00:00.000Z', to: '2026-03-13T18:00:00.000Z' };
    expect(core.keepWindow(rows, blocks, START, current, 1, 2)).toEqual({
      from: iso(900),
      to: current.to,
    });
    expect(core.keepWindow(rows, blocks, START, current, 0, 1)).toEqual({
      from: current.from,
      to: iso(1500),
    });
    expect(core.keepWindow(rows, blocks, START, null, 0, 2)).toBeNull();
    expect(core.keepWindow(rows, blocks, START, null, 2, 1)).toBeNull();
    expect(core.keepWindow(rows, blocks, START, null, 0, 3)).toBeNull();
    expect(core.keepWindow(rows, [], START, null, 1, 1)).toBeNull();
  });

  /** The drop zone's form, with its file input and hidden fields. */
  function form() {
    document.body.innerHTML = `
      <form id="explorer-form">
        <input type="file" name="gpx" data-explorer-input>
        <input type="hidden" name="min_leg_m" value="">
        <input type="hidden" name="trim_from" value="" data-explorer-trim-input="from">
        <input type="hidden" name="trim_to" value="" data-explorer-trim-input="to">
        <input type="hidden" name="trim_start_legs" value="" data-explorer-trim-input="startLegs">
        <input type="hidden" name="trim_end_legs" value="" data-explorer-trim-input="endLegs">
      </form>`;
    const el = document.getElementById('explorer-form');
    const field = (key) => el.querySelector(`[data-explorer-trim-input="${key}"]`);
    const trim = core.createTrim({
      from: field('from'),
      to: field('to'),
      startLegs: field('startLegs'),
      endLegs: field('endLegs'),
    });
    const posted = () => Object.fromEntries(
      [...new FormData(el).entries()].filter(([name]) => name.startsWith('trim_')),
    );
    return { el, trim, posted, input: el.querySelector('[data-explorer-input]') };
  }

  const EMPTY = { trim_from: '', trim_to: '', trim_start_legs: '', trim_end_legs: '' };

  it('writes each removal to the fields the form posts, and Undo steps back', () => {
    const { trim, posted } = form();
    expect(trim.isTrimmed()).toBe(false);
    expect(posted()).toEqual(EMPTY);

    const first = core.trimWindow(rows, blocks, START, trim.state(), 'start');
    expect(trim.remove(first, 'start')).toBe(true);
    expect(trim.isTrimmed()).toBe(true);
    expect(posted()).toEqual({
      trim_from: iso(900),
      trim_to: iso(2100),
      trim_start_legs: '1',
      trim_end_legs: '0',
    });

    // The redrawn day: its blocks count from its own, later start.
    const later = iso(900);
    const second = core.trimWindow(rows.slice(1), [
      { start_s: 0, duration_s: 200, leg: 0 },
      { start_s: 200, duration_s: 100, leg: null },
      { start_s: 300, duration_s: 300, leg: 0 },
      { start_s: 600, duration_s: 600, leg: 1 },
    ], later, trim.state(), 'end');
    expect(trim.remove(second, 'end')).toBe(true);
    expect(posted()).toEqual({
      trim_from: iso(900),
      trim_to: iso(1500),
      trim_start_legs: '1',
      trim_end_legs: '1',
    });

    expect(trim.undo()).toBe(true);
    expect(posted().trim_end_legs).toBe('0');
    expect(posted().trim_to).toBe(iso(2100));
    expect(trim.undo()).toBe(true);
    expect(posted()).toEqual(EMPTY);
    expect(trim.isTrimmed()).toBe(false);
    expect(trim.undo()).toBe(false);
  });

  it('cuts several legs in one step, and one Undo puts them all back', () => {
    const { trim, posted } = form();
    const keep = core.trimKeep('others', 1, rows.length);

    expect(trim.cut(core.keepWindow(rows, blocks, START, trim.state(), keep.from, keep.to), 1, 1))
      .toBe(true);
    expect(posted()).toEqual({
      trim_from: iso(900),
      trim_to: iso(1500),
      trim_start_legs: '1',
      trim_end_legs: '1',
    });
    expect(trim.undo()).toBe(true);
    expect(posted()).toEqual(EMPTY);
    expect(trim.cut({ from: iso(0), to: iso(1) }, 0, 0)).toBe(false);
    expect(trim.cut({ from: iso(0), to: iso(1) }, -1, 2)).toBe(false);
    expect(trim.cut(null, 1, 0)).toBe(false);
  });

  it('changes nothing when there is no window to cut to', () => {
    const { trim, posted } = form();

    expect(trim.remove(null, 'start')).toBe(false);
    expect(trim.remove({ from: iso(0), to: iso(1) }, 'middle')).toBe(false);
    expect(posted()).toEqual(EMPTY);
    expect(trim.undo()).toBe(false);
  });

  it('the trimmed download submits the form with the window', () => {
    // Download trimmed GPX is a submit button on this form (form="explorer-form",
    // formaction /download/), so what the form holds is what is posted.
    const { el, trim } = form();
    trim.remove(core.trimWindow(rows, blocks, START, null, 'end'), 'end');
    const button = document.createElement('button');
    button.type = 'submit';
    button.setAttribute('form', 'explorer-form');
    button.setAttribute('formaction', '/download/');
    document.body.appendChild(button);
    let sent = null;
    el.addEventListener('submit', (event) => {
      event.preventDefault();
      sent = Object.fromEntries(new FormData(el).entries());
    });

    button.click();

    expect(sent).toMatchObject({ trim_to: iso(1500), trim_end_legs: '1' });
  });

  it('Start again forgets the trim and its Undo', () => {
    const { trim, posted } = form();
    trim.remove(core.trimWindow(rows, blocks, START, null, 'start'), 'start');

    trim.clear();

    expect(posted()).toEqual(EMPTY);
    expect(trim.undo()).toBe(false);
  });

  it('a re-post keeps the trim, and a file chosen afresh clears it', () => {
    const { el, trim, posted, input } = form();
    const fresh = core.bindFreshFile(input, () => trim.clear());
    const posts = [];
    el.addEventListener('change', () => posts.push(posted()));
    trim.remove(core.trimWindow(rows, blocks, START, null, 'start'), 'start');

    // The staff "Smallest leg" step, Remove and Undo all re-post this way.
    el.querySelector('[name="min_leg_m"]').value = '40';
    fresh.repost();
    expect(posts).toHaveLength(1);
    expect(posts[0].trim_start_legs).toBe('1');
    expect(trim.isTrimmed()).toBe(true);

    input.dispatchEvent(new Event('change', { bubbles: true }));
    expect(posts[1]).toEqual(EMPTY);
    expect(trim.isTrimmed()).toBe(false);

    fresh.unbind();
    trim.remove(core.trimWindow(rows, blocks, START, null, 'start'), 'start');
    input.dispatchEvent(new Event('change', { bubbles: true }));
    expect(trim.isTrimmed()).toBe(true);
  });
});

describe('confirmStartAgain', () => {
  const core = self.pwaExplorerCore;

  it("asks with the browser's dialog and follows the answer", () => {
    const ask = vi.spyOn(self, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);

    expect(core.confirmStartAgain('Start again?')).toBe(false);
    expect(core.confirmStartAgain('Start again?')).toBe(true);
    expect(ask).toHaveBeenCalledWith('Start again?');

    ask.mockRestore();
  });

  it('goes ahead where the browser has no dialog', () => {
    const saved = self.confirm;
    self.confirm = undefined;
    try {
      expect(core.confirmStartAgain('Start again?')).toBe(true);
    } finally {
      self.confirm = saved;
    }
  });
});

describe('movesFocus', () => {
  const core = self.pwaExplorerCore;
  const key = (init) => new KeyboardEvent('keydown', init);

  it('shows the ring for Tab and the arrows', () => {
    expect(core.movesFocus(key({ key: 'Tab' }))).toBe(true);
    expect(core.movesFocus(key({ key: 'Tab', shiftKey: true }))).toBe(true);
    expect(core.movesFocus(key({ key: 'ArrowRight' }))).toBe(true);
  });

  it('leaves it off for a shortcut or any other key', () => {
    expect(core.movesFocus(key({ key: '4', metaKey: true, shiftKey: true }))).toBe(false);
    expect(core.movesFocus(key({ key: 'Shift', shiftKey: true }))).toBe(false);
    expect(core.movesFocus(key({ key: 'Meta', metaKey: true }))).toBe(false);
    expect(core.movesFocus(key({ key: 'c', ctrlKey: true }))).toBe(false);
    expect(core.movesFocus(key({ key: 'a' }))).toBe(false);
  });
});

describe('fading the route under a selection (Hugo, 24 Nov 2026)', () => {
  /** A map holding a few of the route's layers, and the selection's own. */
  function styledMap() {
    const paint = {
      'explorer-route-leg-casing': { 'line-opacity': 0.55 },
      'explorer-route-leg-descent': { 'line-opacity': ['step', ['zoom'], 1, 13, ['case', ['==', ['get', 'sampled'], true], 0, 1]] },
      'explorer-route-lift-stations': { 'circle-opacity': undefined, 'circle-stroke-opacity': 0.8 },
      'explorer-route-endpoints': {},
      [core.HIGHLIGHT_HALO]: { 'line-opacity': 1 },
      [core.HIGHLIGHT_SOURCE]: { 'line-opacity': 1 },
      [core.MARK_SOURCE]: { 'circle-opacity': 1 },
      'basemap-roads': { 'line-opacity': 1 },
    };
    const types = { 'explorer-route-lift-stations': 'circle', 'explorer-route-endpoints': 'symbol', [core.MARK_SOURCE]: 'circle' };
    return {
      paint,
      getStyle: () => ({ layers: Object.keys(paint).map((id) => ({ id, type: types[id] || 'line' })) }),
      getLayer: (id) => (id in paint ? { id } : undefined),
      getPaintProperty: (id, property) => paint[id][property],
      setPaintProperty: vi.fn((id, property, value) => { paint[id][property] = value; }),
    };
  }

  it('scales a number, an unset default and the outputs of a zoom step', () => {
    expect(core.scaledOpacity(0.5, 0.3)).toBeCloseTo(0.15);
    expect(core.scaledOpacity(undefined, 0.3)).toBe(0.3);
    expect(core.scaledOpacity(['step', ['zoom'], 1, 13, ['case', ['get', 'sampled'], 0, 1]], 0.5))
      .toEqual(['step', ['zoom'], 0.5, 13, ['case', ['get', 'sampled'], 0, 0.5]]);
    expect(core.scaledOpacity(['interpolate', ['linear'], ['zoom'], 6, 1, 12, 0.5], 0.5))
      .toEqual(['interpolate', ['linear'], ['zoom'], 6, 0.5, 12, 0.25]);
  });

  it('fades the route\'s lines and stations, never the selection or the basemap', () => {
    const map = styledMap();

    core.fadeRoute(map, true);

    expect(map.paint['explorer-route-leg-casing']['line-opacity']).toBeCloseTo(0.55 * core.FADE_OPACITY);
    expect(map.paint['explorer-route-leg-descent']['line-opacity'][2]).toBe(core.FADE_OPACITY);
    expect(map.paint['explorer-route-lift-stations']['circle-opacity']).toBe(core.FADE_OPACITY);
    expect(map.paint[core.HIGHLIGHT_SOURCE]['line-opacity']).toBe(1);
    expect(map.paint[core.HIGHLIGHT_HALO]['line-opacity']).toBe(1);
    expect(map.paint[core.MARK_SOURCE]['circle-opacity']).toBe(1);
    expect(map.paint['basemap-roads']['line-opacity']).toBe(1);
  });

  it('fades once however often a leg is picked, and puts every opacity back on clear', () => {
    const map = styledMap();
    const before = JSON.parse(JSON.stringify(map.paint));

    core.fadeRoute(map, true);
    core.fadeRoute(map, true);
    core.fadeRoute(map, false);

    expect(map.paint['explorer-route-leg-casing']['line-opacity']).toBe(0.55);
    expect(map.paint['explorer-route-leg-descent']).toEqual(before['explorer-route-leg-descent']);
    expect(map.paint['explorer-route-lift-stations']['circle-opacity']).toBeUndefined();
    core.fadeRoute(map, false);
    expect(map.setPaintProperty).toHaveBeenCalledTimes(8);
  });

  it('fades the route when a leg is highlighted and restores it when cleared', () => {
    const map = styledMap();
    const source = { setData: vi.fn() };
    map.getSource = (id) => (id === core.HIGHLIGHT_SOURCE ? source : null);

    core.highlightRow(map, null, recordedFeature(), recordedRows()[1]);
    expect(map.paint['explorer-route-leg-casing']['line-opacity']).toBeCloseTo(0.55 * core.FADE_OPACITY);

    core.highlightRow(map, null, recordedFeature(), null);
    expect(map.paint['explorer-route-leg-casing']['line-opacity']).toBe(0.55);
  });
});
