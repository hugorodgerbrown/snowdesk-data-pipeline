/*
 * static/js/contour_worker.js — answers `dem-contours://` tiles off the main
 * thread (SNOW-1533).
 *
 * A dedicated worker, started by static/js/map_beyond_switzerland.js on the
 * first contour tile the map asks for. Its first message is `init`,
 * carrying the kit's, the clip core's and the contour core's URLs
 * (static/js/vector_tile_kit.min.js, osm_clip_core.js, contour_core.js), the
 * elevation tiles' XYZ template (MAP_3D_DEM_TILE_URL, Terrarium-encoded),
 * the swisstopo extent's polygons (static/js/swisstopo_extent.js) and the
 * Alpine gate (beyond_switzerland_core.ALPINE_GATE). After that:
 *
 *   {id, url}        url is `dem-contours://{z}/{x}/{y}`. A tile outside the
 *                    gate, or wholly inside the swisstopo extent (swisstopo
 *                    draws its own contours there), is answered empty
 *                    without a fetch. Otherwise the worker reads the
 *                    elevation tile and its eight neighbours (fetched,
 *                    drawn on an OffscreenCanvas and decoded to heights, or
 *                    from its cache), traces the contour lines
 *                    and their labels (contour_core.layers), clips them to
 *                    outside the extent (osm_clip_core.clipLayers), encodes
 *                    them (vt-pbf) and replies {id, data} with the bytes,
 *                    transferred.
 *   {type: 'cancel', id}
 *                    MapLibre aborted the tile: it stops waiting and no
 *                    reply is sent for it. Its elevation fetches run on into
 *                    the cache, since other tiles may share them.
 *
 * The elevation tiles come from MAP_3D_DEM_TILE_URL only, never a third
 * party: where our copy has no centre tile (204 outside its supported area,
 * 404, or a network failure) the contour tile is answered empty. Any other
 * non-OK status on the centre (a 500, say) replies {id, error}, as does any
 * other failure, so the page's handler rejects and MapLibre retries later.
 * A neighbour that is missing or fails for any reason is an edge the lines
 * stop at.
 *
 * THE CACHE. Neighbouring contour tiles share most of their 3×3 blocks, so
 * the decoded heights of the last CACHE_SIZE elevation tiles are kept, by
 * z/x/y, least recently used dropped first. A tile being filled is in the
 * cache too, so concurrent contour tiles share one fetch and one decode; a
 * missing tile (204, 404) is kept as null; a failed fill is dropped. The
 * page runs two of these workers (map_beyond_switzerland.js), each with its
 * own cache.
 *
 * The fetches are made from the worker, which the page's service worker
 * controls, so the elevation tiles reach the same cache the 3D view's and
 * the relief's do.
 */
(function () {
  'use strict';

  /** @type {any} */
  let kit = null;
  /** @type {any} */
  let clip = null;
  /** @type {any} */
  let core = null;
  let demTemplate = '';
  /** @type {any} */
  let extent = null;
  /** @type {any} */
  let gate = null;
  /** Requests in flight, by id. */
  const pending = new Map();

  /**
   * @param {number} id
   * @param {{data?: ArrayBuffer, error?: string}} body
   */
  function reply(id, body) {
    if (!pending.has(id)) return;
    pending.delete(id);
    if (body.data) self.postMessage({ id, data: body.data }, [body.data]);
    else self.postMessage({ id, error: body.error });
  }

  /** How many decoded elevation grids a worker keeps (~256 KB each). */
  const CACHE_SIZE = 48;

  /**
   * Decoded elevation grids by `z/x/y`, least recently used first: each a
   * promise of the grid, or of null where our copy has no tile (204, 404).
   * A tile in flight is in here too, so concurrent contour tiles share one
   * fetch and decode. A fill that fails is dropped, so the next asks again.
   *
   * @type {Map<string, Promise<any>>}
   */
  const grids = new Map();

  /** A fetch that never reached our copy: no tile, but not to be cached. */
  class Unreachable extends Error {}

  /**
   * One elevation tile from our copy, decoded, or null where it has none:
   * 204 outside its supported area, or 404. A network failure rejects with
   * Unreachable; any other non-OK status with `dem <status>`.
   *
   * A fill is never aborted: other contour tiles may be waiting on it, and
   * a cancelled tile only stops waiting (`until`).
   *
   * @param {{z: number, x: number, y: number}} tile
   * @returns {Promise<any>}
   */
  async function fill(tile) {
    if (!demTemplate) return null;
    let response;
    try {
      response = await fetch(clip.tileUrl(demTemplate, tile), {
        credentials: /** @type {RequestCredentials} */ ('omit'),
      });
    } catch (err) {
      throw new Unreachable(String((err && /** @type {any} */ (err).message) || err));
    }
    if (response.status === 204 || response.status === 404) return null;
    if (!response.ok) throw new Error(`dem ${response.status}`);
    return decode(await response.blob());
  }

  /**
   * An elevation tile's grid, from the cache or filled into it.
   *
   * @param {{z: number, x: number, y: number}} tile
   * @returns {Promise<any>}
   */
  function heightGrid(tile) {
    const key = `${tile.z}/${tile.x}/${tile.y}`;
    let promise = grids.get(key);
    if (promise) {
      // Most recently used goes last.
      grids.delete(key);
      grids.set(key, promise);
      return promise;
    }
    promise = fill(tile);
    grids.set(key, promise);
    const filled = promise;
    filled.catch(() => {
      if (grids.get(key) === filled) grids.delete(key);
    });
    while (grids.size > CACHE_SIZE) grids.delete(/** @type {string} */ (grids.keys().next().value));
    return promise;
  }

  /**
   * A promise, or an AbortError as soon as the signal fires: a cancelled
   * tile stops waiting on a fill others may still need.
   *
   * @template T
   * @param {Promise<T>} promise
   * @param {AbortSignal} signal
   * @returns {Promise<T>}
   */
  function until(promise, signal) {
    if (signal.aborted) return Promise.reject(signal.reason);
    return new Promise((resolve, reject) => {
      const onAbort = () => reject(signal.reason);
      signal.addEventListener('abort', onAbort, { once: true });
      promise.then(
        (value) => { signal.removeEventListener('abort', onAbort); resolve(value); },
        (err) => { signal.removeEventListener('abort', onAbort); reject(err); },
      );
    });
  }

  /**
   * An elevation tile's grid (contour_core.heights), at the tile's own size.
   *
   * @param {Blob} blob
   * @returns {Promise<any>}
   */
  async function decode(blob) {
    // The bytes are heights, not colours: a browser that premultiplied or
    // colour-managed them would move every height (map.js's terrain-class
    // decode does the same).
    const bitmap = await createImageBitmap(blob, {
      premultiplyAlpha: 'none',
      colorSpaceConversion: 'none',
    });
    try {
      const side = bitmap.width;
      const canvas = new OffscreenCanvas(side, side);
      const ctx = /** @type {OffscreenCanvasRenderingContext2D} */ (canvas.getContext('2d'));
      // Terrarium heights are spread across the three channels: no blending.
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(bitmap, 0, 0, side, side);
      return core.heights(ctx.getImageData(0, 0, side, side).data, side);
    } finally {
      if (typeof bitmap.close === 'function') bitmap.close();
    }
  }

  /**
   * The layers in the shape clipLayers reads (a point feature's geometry a
   * list of one-point rings, as the decoder gives it), or back again.
   *
   * @param {Record<string, any>} layers
   * @param {boolean} nested
   * @returns {Record<string, any>}
   */
  function pointShape(layers, nested) {
    /** @type {Record<string, any>} */
    const out = {};
    for (const [name, layer] of Object.entries(layers)) {
      out[name] = {
        extent: layer.extent,
        features: layer.features.map((/** @type {any} */ f) => (f.type !== 1 ? f : {
          ...f,
          geometry: nested
            ? f.geometry.map((/** @type {number[]} */ p) => [p])
            : f.geometry.flat(),
        })),
      };
    }
    return out;
  }

  /**
   * Encode layers as a vector tile; no bytes for no layers.
   *
   * @param {Record<string, any>} layers
   * @returns {ArrayBuffer}
   */
  function encode(layers) {
    if (!Object.keys(layers).length) return new ArrayBuffer(0);
    const encoded = kit.vtpbf.fromGeojsonVt(layers, { version: 2, extent: core.EXTENT });
    return encoded.buffer.slice(encoded.byteOffset, encoded.byteOffset + encoded.byteLength);
  }

  /**
   * One contour tile's bytes.
   *
   * @param {{z: number, x: number, y: number}} tile
   * @param {AbortSignal} signal
   * @returns {Promise<ArrayBuffer>}
   */
  async function contourTile(tile, signal) {
    if (!core.intersectsGate(tile, gate)) return new ArrayBuffer(0);
    // Classified before the fetch: over Switzerland every tile is wholly
    // inside, and swisstopo's own contours draw there.
    const status = clip.classifyTile(extent, tile, core.EXTENT, kit.polygonClipping);
    if (status === clip.INSIDE) return new ArrayBuffer(0);
    const block = core.neighbours(core.demTile(tile).tile);
    const centre = until(heightGrid(/** @type {any} */ (block[4])).catch((err) => {
      // Our copy unreachable: no tile, as for a 204 or 404.
      if (err instanceof Unreachable) return null;
      throw err;
    }), signal);
    // A neighbour that is missing, fails or does not decode is an edge.
    const around = block.map((t, i) => (i === 4 || !t
      ? Promise.resolve(null)
      : until(heightGrid(t).catch(() => null), signal)));
    const block3 = await Promise.all([...around.slice(0, 4), centre, ...around.slice(5)]);
    signal.throwIfAborted();
    const grid = block3[4];
    if (!grid) return new ArrayBuffer(0);
    // Stitched at the centre's size; a neighbour of another size is an edge.
    const traced = core.layers(block3, grid.width, tile);
    if (!Object.keys(traced).length || status === clip.OUTSIDE) return encode(traced);
    const clipped = clip.clipLayers(pointShape(traced, true), extent, tile, kit.polygonClipping);
    if (clipped.status === clip.OUTSIDE) return encode(traced);
    return encode(clipped.layers);
  }

  /**
   * @param {number} id
   * @param {string} url
   */
  async function handleTile(id, url) {
    const controller = new AbortController();
    pending.set(id, controller);
    try {
      const tile = core.parseUrl(url);
      if (!tile) throw new Error(`contour: not a tile url: ${url}`);
      reply(id, { data: await contourTile(tile, controller.signal) });
    } catch (err) {
      reply(id, { error: String((err && /** @type {any} */ (err).message) || err) });
    }
  }

  /**
   * The URL, if it is on this worker's own origin. The page hands the
   * worker its script URLs; only same-origin scripts are imported, so a
   * message can never load code from elsewhere.
   *
   * @param {unknown} url
   * @returns {string}
   */
  function ownScript(url) {
    const resolved = new URL(String(url), self.location.href);
    if (resolved.origin !== self.location.origin) {
      throw new Error(`refusing a script from another origin: ${resolved.origin}`);
    }
    return resolved.href;
  }

  self.addEventListener('message', (event) => {
    const message = /** @type {any} */ (event).data || {};
    if (message.type === 'init') {
      try {
        self.importScripts(ownScript(message.kitUrl), ownScript(message.clipCoreUrl), ownScript(message.coreUrl));
      } catch (err) {
        // A refused or failed import leaves the worker without its cores,
        // so every tile it is asked for is answered with an error.
        console.error('[map] SNOW-1533: worker init failed', err);
        return;
      }
      kit = self.VectorTileKit;
      clip = self.pwaOsmClipCore;
      core = self.pwaContourCore;
      demTemplate = message.demTileUrl || '';
      extent = message.extent;
      gate = message.gate;
      // A new template may answer differently: start the cache afresh.
      grids.clear();
      return;
    }
    if (message.type === 'cancel') {
      const controller = pending.get(message.id);
      pending.delete(message.id);
      if (controller) controller.abort();
      return;
    }
    if (typeof message.id === 'number' && typeof message.url === 'string') {
      handleTile(message.id, message.url);
    }
  });
})();
