/*
 * tests/js/test_ski_tours_core.js — choosing a SAC ski tour from the map
 * (static/js/ski_tours_core.js, SNOW-1278).
 *
 * Which tour a tap opens, the rectangle a view loads, and the URL the tour
 * panel is fetched from.
 */

import { describe, expect, it } from 'vitest';

// nearestTour measures with map_lines_core.js's segmentDistance2
// (SNOW-1735), loaded first as the page loads it.
import '../../static/js/map_lines_core.js';
import '../../static/js/ski_tours_core.js';

const core = self.pwaSkiToursCore;

// A tour line in screen px already: the tests project with the identity.
const tour = (uuid, coords) => ({
  geometry: { type: 'LineString', coordinates: coords },
  properties: { kind: 'tour', uuid },
});
const project = (c) => ({ x: c[0], y: c[1] });

describe('loadMode', () => {
  it('loads nothing out past z9, every tour thinned to z12, the detail from it', () => {
    expect(core.MINZOOM).toBe(9);
    expect(core.loadMode(8.99)).toBe('none');
    expect(core.loadMode(9)).toBe('overview');
    expect(core.loadMode(11.99)).toBe('overview');
    expect(core.loadMode(core.DETAIL_MINZOOM)).toBe('detail');
    expect(core.DETAIL_MINZOOM).toBe(12);
    expect(core.LABEL_MINZOOM).toBe(10);
  });

  it('starts from a tuned zoom: the overview out to it, nothing past it', () => {
    expect(core.loadMode(4, 4)).toBe('overview');
    expect(core.loadMode(3.99, 4)).toBe('none');
    expect(core.loadMode(9, 10)).toBe('none');
    expect(core.loadMode(core.DETAIL_MINZOOM, 4)).toBe('detail');
  });
});

describe('nearestTour', () => {
  it('answers nothing for nothing', () => {
    expect(core.nearestTour([], { x: 0, y: 0 }, project)).toBeNull();
    expect(core.nearestTour([{ properties: { kind: 'summit' } }], { x: 0, y: 0 }, project)).toBeNull();
  });

  it('opens the line nearest the tap, not the first hit', () => {
    const far = tour('far', [[0, 10], [100, 10]]);
    const near = tour('near', [[0, 3], [100, 3]]);
    expect(core.nearestTour([far, near], { x: 50, y: 0 }, project)).toBe('near');
  });

  it('measures to the segment, not only to its points', () => {
    // 'span' passes 1 px from the tap between two far points; 'dot' has a
    // point 4 px away.
    const span = tour('span', [[-100, 1], [100, 1]]);
    const dot = tour('dot', [[4, 0], [40, 40]]);
    expect(core.nearestTour([dot, span], { x: 0, y: 0 }, project)).toBe('span');
  });

  it('reads a tour clipped into parts across tiles', () => {
    const parts = {
      geometry: { type: 'MultiLineString', coordinates: [[[0, 50], [10, 50]], [[20, 2], [30, 2]]] },
      properties: { kind: 'tour', uuid: 'm' },
    };
    const other = tour('o', [[0, 10], [40, 10]]);
    expect(core.nearestTour([other, parts], { x: 25, y: 0 }, project)).toBe('m');
  });

  it('opens a one-point part', () => {
    expect(core.nearestTour([tour('p', [[1, 1]])], { x: 0, y: 0 }, project)).toBe('p');
  });
});

describe('loadBox and covers', () => {
  const view = [10.07, 46.83, 10.13, 46.87];

  it('pads the view and rounds it outward to the pad', () => {
    const box = core.loadBox(view);
    expect(box).toEqual([10, 46.75, 10.2, 46.95]);
    expect(core.covers(box, view)).toBe(true);
  });

  it('asks the same rectangle after a small pan', () => {
    expect(core.loadBox([10.071, 46.831, 10.131, 46.871])).toEqual(core.loadBox(view));
  });

  it('loads nothing for a view wider than the endpoint answers', () => {
    expect(core.loadBox([9, 46, 10, 47])).toBeNull();
  });

  it('drops the padding before it drops a wide screen at z12', () => {
    // 2560 px at z12 spans about 0.44°: too wide once padded, not on its own.
    const wide = /** @type {[number, number, number, number]} */ ([9.8, 46.7, 10.24, 46.9]);
    const box = core.loadBox(wide);
    expect(box).not.toBeNull();
    expect(core.covers(box, wide)).toBe(true);
    expect(box[2] - box[0]).toBeLessThanOrEqual(0.5);
    // A view just under the limit still loads, to the metre.
    const edge = /** @type {[number, number, number, number]} */ ([9.8012, 46.7, 10.2995, 46.9]);
    expect(core.covers(core.loadBox(edge), edge)).toBe(true);
  });

  it('does not cover a view past its edge, or with nothing loaded', () => {
    expect(core.covers([10, 46.75, 10.2, 46.95], [10.15, 46.8, 10.25, 46.9])).toBe(false);
    expect(core.covers(null, view)).toBe(false);
  });
});

describe('URLs', () => {
  it('builds the feature URL, sampling only when asked', () => {
    const template = '/routes/ski-tours/__UUID__/feature.json';
    expect(core.featureUrl(template, 'a', false)).toBe('/routes/ski-tours/a/feature.json');
    expect(core.featureUrl(template, 'a', true)).toBe('/routes/ski-tours/a/feature.json?sample=1');
  });
});

describe('reading saved tours offline (SNOW-1417)', () => {
  const URL_A = '/api/ski-tours.geojson?bbox=7,46,7.25,46.2';
  const URL_B = '/api/ski-tours.geojson?bbox=7.25,46,7.5,46.2';

  it('reads the rectangle a saved url asked for, and nothing else', () => {
    expect(core.boxFromUrl(URL_A)).toEqual([7, 46, 7.25, 46.2]);
    expect(core.boxFromUrl('/api/ski-tours.geojson?overview=1')).toBeNull();
    expect(core.boxFromUrl('/api/ski-tours.geojson?bbox=7,46,x,47')).toBeNull();
    expect(core.boxFromUrl(null)).toBeNull();
  });

  it('picks the saved boxes a view overlaps, once each, with their union', () => {
    const picked = core.savedBoxesFor([7.2, 46.05, 7.3, 46.1], [URL_A, URL_B, URL_A]);

    expect(picked).toEqual({ urls: [URL_A, URL_B], box: [7, 46, 7.5, 46.2] });
  });

  it('picks nothing for a view outside every saved box', () => {
    expect(core.savedBoxesFor([8, 47, 8.1, 47.1], [URL_A, URL_B])).toEqual({ urls: [], box: null });
  });

  it('merges answers, keeping each tour\'s legs and each summit from the first answer', () => {
    const leg = (uuid, n) => ({ properties: { kind: 'tour', uuid, leg: n } });
    const summit = (key) => ({ id: key, properties: { kind: 'summit', key } });
    const merged = core.mergeAnswers([
      { features: [leg('u1', 1), leg('u1', 2), summit('s1')] },
      null,
      { features: [leg('u1', 1), leg('u2', 1), summit('s1'), summit('s2')] },
    ]);

    expect(merged.type).toBe('FeatureCollection');
    expect(merged.features).toEqual([
      leg('u1', 1),
      leg('u1', 2),
      summit('s1'),
      leg('u2', 1),
      summit('s2'),
    ]);
  });
});
