/*
 * tests/js/test_rest_zones_core.js — the pure half of the wildlife rest
 * zones layer (static/js/rest_zones_core.js, SNOW-1384).
 *
 * The rectangle a view loads, the view clipped to Switzerland, whether a loaded one still holds the view,
 * the endpoint URL, the paint over `binding` and `in_force`, and which
 * zone a tap opens.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/route_drawing_core.js';
import '../../static/js/rest_zones_core.js';

const core = self.pwaRestZonesCore;

describe('the limits', () => {
  it('draws from z10 and loads at most five degrees each way', () => {
    expect(core.MINZOOM).toBe(10);
    expect(core.MAX_SPAN_DEG).toBe(5.0);
  });

  it('answers the whole of Switzerland, padded, in one load', () => {
    const box = core.loadBox(core.clip(core.SWISS_BOX));
    expect(box).not.toBeNull();
    expect(box[0]).toBeLessThanOrEqual(core.SWISS_BOX[0]);
    expect(box[3]).toBeGreaterThanOrEqual(core.SWISS_BOX[3]);
  });
});

describe('loadBox', () => {
  it('pads a view and rounds it outward to the pad', () => {
    expect(core.loadBox([10.02, 46.81, 10.13, 46.88])).toEqual([9.95, 46.75, 10.2, 46.95]);
  });

  it('drops the padding before refusing a view near the limit', () => {
    const box = core.loadBox([6.0, 46.0, 10.98, 46.5]);
    expect(box).not.toBeNull();
    expect(box[2] - box[0]).toBeLessThanOrEqual(core.MAX_SPAN_DEG);
    expect(box[0]).toBeLessThanOrEqual(6.0);
    expect(box[2]).toBeGreaterThanOrEqual(10.98);
  });

  it('loads nothing for a view wider than the limit', () => {
    expect(core.loadBox([4.0, 46.0, 9.5, 46.5])).toBeNull();
    expect(core.loadBox([9.0, 42.0, 9.5, 47.6])).toBeNull();
  });
});

describe('clip', () => {
  it('keeps the part of a view over Switzerland', () => {
    // The whole Alps at z4: only Switzerland's box is asked for.
    expect(core.clip([0.9, 42.0, 19.7, 50.0])).toEqual([...core.SWISS_BOX]);
    expect(core.clip([10.0, 46.0, 12.0, 47.0])).toEqual([10.0, 46.0, core.SWISS_BOX[2], 47.0]);
  });

  it('leaves a view inside Switzerland as it is', () => {
    expect(core.clip([10.02, 46.81, 10.13, 46.88])).toEqual([10.02, 46.81, 10.13, 46.88]);
  });

  it('is null for a view that misses Switzerland', () => {
    expect(core.clip([12.0, 46.0, 13.0, 47.0])).toBeNull();
  });
});

describe('covers', () => {
  it('holds a view inside it, edges included, and nothing else', () => {
    const box = [10.0, 46.0, 10.5, 46.5];
    expect(core.covers(box, [10.0, 46.0, 10.5, 46.5])).toBe(true);
    expect(core.covers(box, [10.1, 46.1, 10.2, 46.2])).toBe(true);
    expect(core.covers(box, [9.99, 46.1, 10.2, 46.2])).toBe(false);
    expect(core.covers(box, [10.1, 46.1, 10.2, 46.51])).toBe(false);
    expect(core.covers(null, [10.1, 46.1, 10.2, 46.2])).toBe(false);
  });
});

describe('dataUrl', () => {
  it('asks for the box and the day', () => {
    expect(core.dataUrl('/api/rest-zones.geojson', [10, 46, 10.5, 46.5], '2027-01-10'))
      .toBe('/api/rest-zones.geojson?bbox=10,46,10.5,46.5&d=2027-01-10');
  });

  it('leaves the day to the server when the map has none', () => {
    expect(core.dataUrl('/api/rest-zones.geojson', [10, 46, 10.5, 46.5], null))
      .toBe('/api/rest-zones.geojson?bbox=10,46,10.5,46.5');
  });

  it('appends to a base that already has a query', () => {
    expect(core.dataUrl('/x?y=1', [1, 2, 3, 4], null)).toBe('/x?y=1&bbox=1,2,3,4');
  });
});

/**
 * Evaluate the small subset of MapLibre expressions the paint uses, for
 * one feature's properties: enough to check what each case paints.
 */
function evaluate(expr, props) {
  if (!Array.isArray(expr)) return expr;
  const [op, ...args] = expr;
  switch (op) {
    case 'get':
      return props[args[0]];
    case '==':
      return evaluate(args[0], props) === evaluate(args[1], props);
    case '!=':
      return evaluate(args[0], props) !== evaluate(args[1], props);
    case 'case': {
      for (let i = 0; i + 1 < args.length; i += 2) {
        if (evaluate(args[i], props)) return evaluate(args[i + 1], props);
      }
      return evaluate(args[args.length - 1], props);
    }
    default:
      throw new Error('unexpected operator ' + op);
  }
}

describe('the paint', () => {
  const binding = { binding: true, in_force: true };
  const recommended = { binding: false, in_force: true };
  const outOfSeason = { binding: true, in_force: false };

  it('colours a binding zone red and a recommended one amber', () => {
    const fill = core.fillPaint()['fill-color'];
    const line = core.linePaint()['line-color'];
    expect(evaluate(fill, binding)).toBe(core.BINDING_COLOUR);
    expect(evaluate(fill, recommended)).toBe(core.RECOMMENDED_COLOUR);
    expect(evaluate(line, binding)).toBe(core.BINDING_COLOUR);
    expect(evaluate(line, recommended)).toBe(core.RECOMMENDED_COLOUR);
  });

  it('fills a binding zone strongest, a recommended one fainter, one out of season faintest', () => {
    const opacity = core.fillPaint()['fill-opacity'];
    const a = evaluate(opacity, binding);
    const b = evaluate(opacity, recommended);
    const c = evaluate(opacity, outOfSeason);
    expect(a).toBeGreaterThan(b);
    expect(b).toBeGreaterThan(c);
    // Never zero: a tap inside a zone is answered only from what is painted.
    expect(c).toBeGreaterThan(0);
  });

  it('fades the outline of a zone out of its period', () => {
    const opacity = core.linePaint()['line-opacity'];
    expect(evaluate(opacity, binding)).toBeGreaterThan(evaluate(opacity, outOfSeason));
  });
});

describe('one zone open (2026-12-04)', () => {
  const drawing = self.pwaRouteDrawingCore;
  const layers = core.selectionLayers('rest-zones-fill', 'rest-zones-line');
  const open = { uuid: 'open', binding: true, in_force: true };
  const other = { uuid: 'other', binding: true, in_force: true };
  const openOutOfSeason = { uuid: 'open', binding: true, in_force: false };

  /** What the selection paints on one property, for one zone. */
  const opacity = (paint, property, props) => {
    const entry = paint.find(([, prop]) => prop === property);
    return evaluateWithMaths(entry[2], props);
  };

  /** `evaluate`, plus the `*` the fade wraps an expression in. */
  function evaluateWithMaths(expression, props) {
    if (Array.isArray(expression) && expression[0] === '*') {
      return expression.slice(1).reduce((n, e) => n * evaluateWithMaths(e, props), 1);
    }
    if (Array.isArray(expression) && expression[0] === 'case') {
      const args = expression.slice(1);
      for (let i = 0; i + 1 < args.length; i += 2) {
        if (evaluateWithMaths(args[i], props)) return evaluateWithMaths(args[i + 1], props);
      }
      return evaluateWithMaths(args[args.length - 1], props);
    }
    return evaluate(expression, props);
  }

  it('names the fill and outline layers by the ids given', () => {
    expect(layers.map((layer) => [layer.id, layer.type])).toEqual([
      ['rest-zones-fill', 'fill'], ['rest-zones-line', 'line'],
    ]);
  });

  it('keeps the open zone at full strength and fades every other one', () => {
    const paint = drawing.selectionPaint(layers, { uuid: 'open' });
    const ownFill = evaluate(core.fillPaint()['fill-opacity'], other);
    const ownLine = evaluate(core.linePaint()['line-opacity'], other);
    expect(opacity(paint, 'fill-opacity', open)).toBe(ownFill);
    expect(opacity(paint, 'line-opacity', open)).toBe(ownLine);
    expect(opacity(paint, 'fill-opacity', other)).toBeCloseTo(ownFill * drawing.SELECTION_FADE);
    expect(opacity(paint, 'line-opacity', other)).toBeCloseTo(ownLine * drawing.SELECTION_FADE);
  });

  it('lights an open zone out of season as one in force', () => {
    const paint = drawing.selectionPaint(layers, { uuid: 'open' });
    expect(opacity(paint, 'fill-opacity', openOutOfSeason))
      .toBe(evaluate(core.fillPaint()['fill-opacity'], open));
    expect(opacity(paint, 'line-opacity', openOutOfSeason))
      .toBe(evaluate(core.linePaint()['line-opacity'], open));
  });

  it('keeps a faded zone out of season tappable: its fill is never zero', () => {
    const paint = drawing.selectionPaint(layers, { uuid: 'open' });
    expect(opacity(paint, 'fill-opacity', { uuid: 'other', binding: true, in_force: false }))
      .toBeGreaterThan(0);
  });

  it('puts the zones\' own paint back with none open', () => {
    const paint = drawing.selectionPaint(layers, null);
    expect(paint).toEqual([
      ['rest-zones-fill', 'fill-opacity', core.fillPaint()['fill-opacity']],
      ['rest-zones-line', 'line-opacity', core.linePaint()['line-opacity']],
    ]);
  });
});

describe('leaderPoints (2026-12-04)', () => {
  const square = {
    type: 'Polygon',
    coordinates: [[[7, 46], [7.1, 46], [7.1, 46.1], [7, 46.1], [7, 46]]],
  };

  it('offers the tap first, then the outline nearest it', () => {
    const points = core.leaderPoints([7.09, 46.05], square, 2);
    expect(points[0]).toEqual([7.09, 46.05]);
    expect(points.slice(1)).toEqual([[7.1, 46], [7.1, 46.1]]);
  });

  it('offers the whole outline, so a far corner is left when the sheet covers the tap\'s side', () => {
    // 61 vertices along the lower edge, then the two upper corners.
    const lower = Array.from({ length: 61 }, (_, i) => [7 + i / 600, 46]);
    const strip = {
      type: 'Polygon',
      coordinates: [lower.concat([[7.1, 46.1], [7, 46.1], [7, 46]])],
    };
    const points = core.leaderPoints([7.05, 46.001], strip);
    expect(points).toHaveLength(1 + 64);
    expect(points.slice(-2)).toEqual(expect.arrayContaining([[7.1, 46.1], [7, 46.1]]));
  });

  it('reads every polygon of a MultiPolygon, holes included', () => {
    const multi = {
      type: 'MultiPolygon',
      coordinates: [square.coordinates, [[[8, 46], [8.1, 46], [8, 46.1], [8, 46]]]],
    };
    expect(core.leaderPoints(null, multi, 100)).toHaveLength(9);
  });

  it('offers only the tap for a zone with no geometry, and nothing for nothing', () => {
    expect(core.leaderPoints([7, 46], null)).toEqual([[7, 46]]);
    expect(core.leaderPoints(null, null)).toEqual([]);
  });
});

describe('pickZone', () => {
  // As MapLibre answers: no top-level id (a string id is dropped), the uuid
  // in the properties the source promotes.
  it('takes the topmost zone', () => {
    const top = { properties: { uuid: 'a', name: 'Top' } };
    const under = { properties: { uuid: 'b', name: 'Under' } };
    expect(core.pickZone([top, under])).toBe(top);
  });

  it('skips a hit with no properties or no uuid', () => {
    const zone = { properties: { uuid: 'b', name: 'Zone' } };
    expect(core.pickZone([{ properties: {} }, { id: 'x' }, zone])).toBe(zone);
  });

  it('answers null for nothing', () => {
    expect(core.pickZone([])).toBeNull();
    expect(core.pickZone(null)).toBeNull();
  });
});
