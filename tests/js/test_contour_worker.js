/*
 * tests/js/test_contour_worker.js — the `dem-contours://` worker's message
 * handler (SNOW-1533, static/js/contour_worker.js).
 *
 * The worker runs on jsdom's `self`, with `importScripts` stubbed (the kit
 * and both cores are imported up front), `fetch` stubbed per elevation
 * tile, and `createImageBitmap` and `OffscreenCanvas` stubbed so that each
 * tile "draws" heights from one rolling surface over the whole world, so
 * neighbours agree.
 *
 * What is pinned: a tile's reply decodes, through the kit, to both layers;
 * a tile wholly inside the swisstopo extent, or outside the Alpine gate, is
 * answered empty without a fetch; a border tile is clipped to outside the
 * extent; a centre tile our copy does not have (204, 404, a network
 * failure) is answered empty, never fetched from anywhere else, and any
 * other non-OK centre status replies with an error; a bitmap is decoded
 * with no premultiplying or colour management; a missing
 * neighbour still yields the centre's lines; a cancelled tile gets no
 * reply; an off-origin import is refused. The cache: a second tile sharing
 * a neighbour does not fetch it again, concurrent tiles share one fetch,
 * and one tile's cancel does not fail another waiting on the same fill.
 * Each test starts from a fresh init, which empties the cache.
 */

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/vector_tile_kit.min.js';
import '../../static/js/osm_clip_core.js';
import '../../static/js/contour_core.js';
import '../../static/js/beyond_switzerland_core.js';

const { Pbf, VectorTile } = window.VectorTileKit;
const clip = window.pwaOsmClipCore;
const GATE = window.pwaBeyondSwitzerlandCore.ALPINE_GATE;
const ORIGIN = 'https://dem.example.test';
const TEMPLATE = `${ORIGIN}/{z}/{x}/{y}.webp`;
const SIZE = 16;
// A stand-in for the swisstopo extent: 9–10°E, 46–47.5°N.
const EXTENT = [[[[9, 46], [10, 46], [10, 47.5], [9, 47.5], [9, 46]]]];

/** The tile at zoom z holding a point. */
function tileAt(lng, lat, z) {
  const n = 2 ** z;
  const sin = Math.sin((lat * Math.PI) / 180);
  return {
    z,
    x: Math.floor(((lng + 180) / 360) * n),
    y: Math.floor((0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * n),
  };
}

const url = (t) => `dem-contours://${t.z}/${t.x}/${t.y}`;
const INSIDE = tileAt(9.5, 46.7, 12);
const OUTSIDE = tileAt(12, 47, 12);
const BORDER = tileAt(10, 46.7, 12);
const PYRENEES = tileAt(0.5, 42.7, 12);

/** Terrarium RGBA of one tile, from a rolling surface over world pixels. */
function demPixels(z, x, y) {
  const out = new Uint8ClampedArray(SIZE * SIZE * 4);
  for (let r = 0; r < SIZE; r += 1) {
    for (let c = 0; c < SIZE; c += 1) {
      const X = x * SIZE + c;
      const Y = y * SIZE + r;
      const v = 32768 + 1500 + 300 * Math.sin(X / 5) + 200 * Math.cos(Y / 4);
      const R = Math.floor(v / 256);
      const G = Math.floor(v - R * 256);
      out.set([R, G, Math.round((v - Math.floor(v)) * 256), 255], (r * SIZE + c) * 4);
    }
  }
  return out;
}

/** A canvas whose pixels are the last tile drawn on it. */
class FakeCanvas {
  constructor(width, height) {
    this.width = width;
    this.height = height;
    this.pixels = new Uint8ClampedArray(width * height * 4);
  }

  getContext() {
    return {
      drawImage: (bitmap) => { this.pixels = demPixels(...bitmap.key.split('/').map(Number)); },
      getImageData: () => ({ data: this.pixels }),
    };
  }
}

/** Decode bytes to {layer: [{type, tags, geometry}]}. */
function decode(bytes) {
  const tile = new VectorTile(new Pbf(new Uint8Array(bytes)));
  const out = {};
  for (const name of Object.keys(tile.layers)) {
    const layer = tile.layers[name];
    out[name] = [];
    for (let i = 0; i < layer.length; i += 1) {
      const f = layer.feature(i);
      out[name].push({ type: f.type, tags: f.properties, geometry: f.loadGeometry().map((r) => r.map((p) => [p.x, p.y])) });
    }
  }
  return out;
}

const replies = [];
/** The elevation tile's response, by its z/x/y key. */
let demResponse = () => null;
const fetchMock = vi.fn((target, init) => {
  const key = target.slice(ORIGIN.length + 1).replace('.webp', '');
  const custom = demResponse(key, init);
  if (custom) return custom;
  return Promise.resolve(new Response(key));
});

/** A bitmap carrying its tile's key, recording how it was asked for. */
const bitmapMock = vi.fn(async (blob) => ({ width: SIZE, key: await blob.text(), close: () => {} }));

const INIT = {
  type: 'init',
  kitUrl: '/static/js/vector_tile_kit.min.js',
  clipCoreUrl: '/static/js/osm_clip_core.js',
  coreUrl: '/static/js/contour_core.js',
  demTileUrl: TEMPLATE,
  extent: EXTENT,
  gate: GATE,
};

const send = (data) => window.dispatchEvent(new MessageEvent('message', { data }));
const settle = () => new Promise((resolve) => setTimeout(resolve, 30));
const fetchedUrls = () => fetchMock.mock.calls.map(([target]) => target);

beforeAll(async () => {
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('createImageBitmap', bitmapMock);
  vi.stubGlobal('OffscreenCanvas', FakeCanvas);
  self.importScripts = vi.fn();
  self.postMessage = (message) => replies.push(message);
  await import('../../static/js/contour_worker.js');
  send(INIT);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

beforeEach(() => {
  // A fresh init empties the elevation cache.
  send(INIT);
  replies.length = 0;
  fetchMock.mockClear();
  demResponse = () => null;
});

describe('the dem-contours worker', () => {
  it('loads the kit and both cores on init', () => {
    expect(self.importScripts).toHaveBeenCalledWith(
      new URL('/static/js/vector_tile_kit.min.js', self.location.href).href,
      new URL('/static/js/osm_clip_core.js', self.location.href).href,
      new URL('/static/js/contour_core.js', self.location.href).href,
    );
  });

  it('refuses to import a script from another origin', () => {
    self.importScripts.mockClear();
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    send({ type: 'init', kitUrl: '/static/js/vector_tile_kit.min.js', clipCoreUrl: '/static/js/osm_clip_core.js', coreUrl: 'https://evil.example/core.js' });
    expect(self.importScripts).not.toHaveBeenCalled();
    error.mockRestore();
  });

  it('answers a tile past the extent with both layers, read from the 3×3 block of our DEM', async () => {
    send({ id: 1, url: url(OUTSIDE) });
    await settle();
    expect(replies).toHaveLength(1);
    const [{ id, data, error }] = replies;
    expect(id).toBe(1);
    expect(error).toBeUndefined();
    const got = decode(data);
    expect(Object.keys(got).sort()).toEqual(['contour_line', 'contour_line_pt']);
    expect(got.contour_line.every((f) => f.type === 2 && f.tags.class === 'land' && f.tags.ele % 20 === 0)).toBe(true);
    expect(got.contour_line_pt.every((f) => f.type === 1 && f.tags.ele % 100 === 0)).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(9);
    expect(fetchMock).toHaveBeenCalledWith(
      `${ORIGIN}/12/${OUTSIDE.x}/${OUTSIDE.y}.webp`,
      expect.objectContaining({ credentials: 'omit' }),
    );
    expect(fetchedUrls().every((u) => u.startsWith(`${ORIGIN}/`))).toBe(true);
  });

  it('answers a tile inside the swisstopo extent, or outside the Alpine gate, empty without a fetch', async () => {
    send({ id: 2, url: url(INSIDE) });
    send({ id: 3, url: url(PYRENEES) });
    await settle();
    const byId = Object.fromEntries(replies.map((r) => [r.id, r]));
    expect(byId[2].data.byteLength).toBe(0);
    expect(byId[3].data.byteLength).toBe(0);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('clips a border tile to outside the extent', async () => {
    send({ id: 4, url: url(BORDER) });
    await settle();
    const got = decode(replies[0].data);
    expect(got.contour_line.length).toBeGreaterThan(0);
    // The extent's east edge, 10°E, in the tile's units: nothing west of it.
    const [edge] = clip.project(10, 46.7, BORDER, 4096);
    const xs = got.contour_line.flatMap((f) => f.geometry.flat().map(([x]) => x));
    expect(Math.min(...xs)).toBeGreaterThanOrEqual(Math.floor(edge) - 1);
    for (const p of got.contour_line_pt || []) expect(p.geometry[0][0][0]).toBeGreaterThanOrEqual(Math.floor(edge) - 1);
  });

  it.each([
    ['204 outside our copy\'s area', () => Promise.resolve(new Response(null, { status: 204 }))],
    ['404 for a missing tile', () => Promise.resolve(new Response('', { status: 404 }))],
    ['a network failure', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('answers empty on %s for the centre, asking no other origin', async (_label, failure) => {
    const centre = `12/${OUTSIDE.x}/${OUTSIDE.y}`;
    demResponse = (key) => (key === centre ? failure() : null);
    send({ id: 5, url: url(OUTSIDE) });
    await settle();
    expect(replies).toHaveLength(1);
    expect(replies[0].error).toBeUndefined();
    expect(replies[0].data.byteLength).toBe(0);
    expect(fetchedUrls().every((u) => u.startsWith(`${ORIGIN}/`))).toBe(true);
  });

  it('replies with an error on any other non-OK status for the centre, so MapLibre retries', async () => {
    const centre = `12/${OUTSIDE.x}/${OUTSIDE.y}`;
    demResponse = (key) => (key === centre ? Promise.resolve(new Response('', { status: 500 })) : null);
    send({ id: 8, url: url(OUTSIDE) });
    await settle();
    expect(replies).toEqual([{ id: 8, error: 'dem 500' }]);
  });

  it('keeps a neighbour that answers 500 as an edge', async () => {
    const east = `12/${OUTSIDE.x + 1}/${OUTSIDE.y}`;
    demResponse = (key) => (key === east ? Promise.resolve(new Response('', { status: 500 })) : null);
    send({ id: 9, url: url(OUTSIDE) });
    await settle();
    expect(replies[0].error).toBeUndefined();
    expect(decode(replies[0].data).contour_line.length).toBeGreaterThan(0);
  });

  it('decodes the heights with no premultiplying or colour management', async () => {
    bitmapMock.mockClear();
    send({ id: 10, url: url(OUTSIDE) });
    await settle();
    expect(bitmapMock).toHaveBeenCalled();
    for (const [, options] of bitmapMock.mock.calls) {
      expect(options).toEqual({ premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
    }
  });

  it('still traces the centre with a neighbour missing', async () => {
    const east = `12/${OUTSIDE.x + 1}/${OUTSIDE.y}`;
    demResponse = (key) => (key === east ? Promise.resolve(new Response('', { status: 404 })) : null);
    send({ id: 6, url: url(OUTSIDE) });
    await settle();
    const got = decode(replies[0].data);
    expect(got.contour_line.length).toBeGreaterThan(0);
    // The lines stop at the last cell centre before the missing east tile.
    const xs = got.contour_line.flatMap((f) => f.geometry.flat().map(([x]) => x));
    expect(Math.max(...xs)).toBe(4096 - 4096 / SIZE / 2);
  });

  it('drops a cancelled id, aborts the fetches nobody else waits for, and caches none of them', async () => {
    /** Responses held until released. */
    const held = [];
    demResponse = (key) => new Promise((resolve) => held.push(() => resolve(new Response(key))));
    send({ id: 7, url: url(OUTSIDE) });
    await settle();
    const signals = fetchMock.mock.calls.map(([, init]) => init.signal);
    expect(signals).toHaveLength(9);
    expect(signals.some((s) => s.aborted)).toBe(false);
    send({ type: 'cancel', id: 7 });
    await settle();
    expect(replies).toEqual([]);
    // A hung fetch would hold the service worker answering it, and a new
    // service worker cannot activate over it.
    expect(signals.every((s) => s.aborted)).toBe(true);
    for (const release of held) release();
    await settle();
    expect(replies).toEqual([]);
    // Nothing was cached: the same tile asks again.
    fetchMock.mockClear();
    demResponse = () => null;
    send({ id: 11, url: url(OUTSIDE) });
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(9);
    expect(decode(replies[0].data).contour_line.length).toBeGreaterThan(0);
  });

  it('gives every elevation fetch a deadline', async () => {
    const timeout = vi.spyOn(AbortSignal, 'timeout');
    send({ id: 8, url: url(OUTSIDE) });
    await settle();
    expect(timeout).toHaveBeenCalledWith(20000);
    expect(timeout).toHaveBeenCalledTimes(9);
    timeout.mockRestore();
  });

  it('fetches a shared neighbour once for a second tile', async () => {
    send({ id: 12, url: url(OUTSIDE) });
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(9);
    const east = { ...OUTSIDE, x: OUTSIDE.x + 1 };
    send({ id: 13, url: url(east) });
    await settle();
    // The east tile's block shares six tiles with the first: three are new.
    expect(fetchMock).toHaveBeenCalledTimes(12);
    expect(new Set(fetchedUrls()).size).toBe(12);
    expect(replies.map((r) => r.id).sort()).toEqual([12, 13]);
  });

  it('shares one fetch between concurrent tiles', async () => {
    const east = { ...OUTSIDE, x: OUTSIDE.x + 1 };
    send({ id: 14, url: url(OUTSIDE) });
    send({ id: 15, url: url(east) });
    await settle();
    expect(new Set(fetchedUrls()).size).toBe(fetchMock.mock.calls.length);
    expect(fetchMock).toHaveBeenCalledTimes(12);
    expect(replies.map((r) => r.id).sort()).toEqual([14, 15]);
    expect(replies.every((r) => r.data.byteLength > 0)).toBe(true);
  });

  it('answers a tile whose shared fills another tile cancelled', async () => {
    const held = [];
    demResponse = (key) => new Promise((resolve) => held.push(() => resolve(new Response(key))));
    const east = { ...OUTSIDE, x: OUTSIDE.x + 1 };
    send({ id: 16, url: url(OUTSIDE) });
    send({ id: 17, url: url(east) });
    await settle();
    send({ type: 'cancel', id: 16 });
    await settle();
    for (const release of held) release();
    await settle();
    expect(replies.map((r) => r.id)).toEqual([17]);
    expect(replies[0].error).toBeUndefined();
    expect(decode(replies[0].data).contour_line.length).toBeGreaterThan(0);
  });
});
