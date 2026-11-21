// @ts-check
/*
 * static/js/contour_core.js — contour lines from the elevation tiles, past
 * swisstopo's own (SNOW-1533).
 *
 * swisstopo's winter style draws contour lines from base.vt, which stops at
 * the Swiss border. Past it the `dem-contours://` vector protocol
 * (static/js/contour_worker.js) traces them from the elevation tiles the 3D
 * view and our relief already read (MAP_3D_DEM_TILE_URL, Terrarium-encoded),
 * as the two source-layers the winter style's contour layers read:
 *
 *   - `contour_line`: LineStrings, `ele` (whole metres) and `class: "land"`.
 *     A z11 tile carries the 100 m lines only; from z12 every 20 m line, the
 *     100 m index lines among them (swisstopo's style draws the 20 m lines
 *     from z13 and needs a z12 tile to carry them as it overzooms).
 *   - `contour_line_pt`: label Points on the 100 m lines, LABEL_SPACING
 *     512-px tile pixels apart, none on a line shorter than LABEL_MIN_LENGTH,
 *     with `ele`, `class: "land"` and `direction`, the line's angle at the
 *     point in degrees (clockwise from east, as the style's text-rotate
 *     reads it), kept within −90…90 so the text stays upright.
 *
 * Nothing below 1 m: the 0 m line would trace the sea's edge.
 *
 * THE GRID. Each elevation tile is averaged down to at most GRID_SIZE cells
 * a side, which smooths the DEM's noise and bounds the work. The tile is
 * traced on its own cells plus one cell from each of its eight neighbours
 * (stitch), so a line crossing a tile edge runs half a cell past it, along
 * exactly the same segment the neighbour traces: adjacent tiles meet.
 * A missing neighbour is an edge: no data beyond, and its lines stop at the
 * last cell centre.
 *
 * THE TRACE is marching squares, oriented so every segment has the higher
 * ground on the same side, which joins segments end to start into
 * polylines without search. A saddle cell is split by its centre's average.
 * Lines are thinned (Douglas–Peucker, SIMPLIFY_TOLERANCE) and rounded to
 * whole tile units after the trace. Where a line crosses a tile edge the
 * exact crossing is put in first and held fixed (pinEdges), and each piece
 * between is thinned on its own, so adjacent tiles' lines still meet: each
 * tile alone would otherwise move the crossing its own way.
 *
 * Pure: no canvas and no fetch, so Vitest pins it and the worker imports it
 * through `importScripts`.
 *
 * Exports (frozen `self.pwaContourCore`):
 *
 *   PROTOCOL / EXTENT / MAX_DEM_ZOOM / GRID_SIZE
 *   INDEX_INTERVAL / MINOR_INTERVAL / LABEL_SPACING / LABEL_MIN_LENGTH
 *   parseUrl(url)
 *   demTile(tile)
 *   interval(z)
 *   neighbours(tile)
 *   intersectsGate(tile, gate)
 *   terrarium(r, g, b)
 *   heights(rgba, size, gridSize?)
 *   stitch(grids, size)
 *   isolines(grid, levels)
 *   levelsFor(grid, step)
 *   labels(line, ele, extent)
 *   layers(grids, size, tile)
 */
(function () {
  'use strict';

  /** The MapLibre protocol the contour tiles come through. */
  const PROTOCOL = 'dem-contours';

  /** The vector tiles' extent, as OpenMapTiles' and swisstopo's. */
  const EXTENT = 4096;

  /** The deepest elevation tiles read; a deeper tile is cut from one. */
  const MAX_DEM_ZOOM = 14;

  /** The most cells a side an elevation tile is traced on. */
  const GRID_SIZE = 256;

  /** The index lines' interval, and every line's from z12, in metres. */
  const INDEX_INTERVAL = 100;
  const MINOR_INTERVAL = 20;

  /** Label spacing and the shortest labelled line, in 512-px tile pixels. */
  const LABEL_SPACING = 256;
  const LABEL_MIN_LENGTH = 96;

  /** How far a thinned line may stray, in tile units. */
  const SIMPLIFY_TOLERANCE = 4;

  /** The class every traced line carries (the winter style's filters read it). */
  const LAND = 'land';

  /**
   * @typedef {{z: number, x: number, y: number}} Tile
   * @typedef {[number, number]} Pair
   * @typedef {{values: Float32Array, width: number, height: number}} Grid
   * @typedef {{type: number, geometry: any, tags: Record<string, unknown>}} Feature
   * @typedef {{extent: number, features: Feature[]}} Layer
   */

  /**
   * Read `dem-contours://{z}/{x}/{y}`.
   *
   * @param {string} url
   * @returns {?Tile}
   */
  function parseUrl(url) {
    const match = /^dem-contours:\/\/(\d+)\/(\d+)\/(\d+)(?:[?#].*)?$/.exec(url || '');
    if (!match) return null;
    return { z: Number(match[1]), x: Number(match[2]), y: Number(match[3]) };
  }

  /**
   * The elevation tile a contour tile is traced from: the same tile up to
   * MAX_DEM_ZOOM, its ancestor there beyond, with where the contour tile
   * sits in it (`scale` contour tiles a side, `dx`/`dy` across and down).
   *
   * @param {Tile} tile
   * @returns {{tile: Tile, scale: number, dx: number, dy: number}}
   */
  function demTile(tile) {
    const z = Math.min(tile.z, MAX_DEM_ZOOM);
    const scale = 2 ** (tile.z - z);
    const x = Math.floor(tile.x / scale);
    const y = Math.floor(tile.y / scale);
    return { tile: { z, x, y }, scale, dx: tile.x - x * scale, dy: tile.y - y * scale };
  }

  /**
   * The interval a tile's lines are traced at.
   *
   * @param {number} z
   * @returns {number} Metres.
   */
  function interval(z) {
    return z <= 11 ? INDEX_INTERVAL : MINOR_INTERVAL;
  }

  /**
   * A tile's 3×3 block, row by row from the north-west, the tile itself in
   * the middle; null where there is no tile (past the poles). Wraps east
   * and west.
   *
   * @param {Tile} tile
   * @returns {Array<?Tile>}
   */
  function neighbours(tile) {
    const n = 2 ** tile.z;
    /** @type {Array<?Tile>} */
    const out = [];
    for (let dy = -1; dy <= 1; dy += 1) {
      for (let dx = -1; dx <= 1; dx += 1) {
        const y = tile.y + dy;
        out.push(y < 0 || y >= n ? null : { z: tile.z, x: (((tile.x + dx) % n) + n) % n, y });
      }
    }
    return out;
  }

  /**
   * A tile's west, south, east and north edges in degrees.
   *
   * @param {Tile} tile
   * @returns {[number, number, number, number]}
   */
  function tileBounds(tile) {
    const n = 2 ** tile.z;
    const lng = (/** @type {number} */ x) => (x / n) * 360 - 180;
    const lat = (/** @type {number} */ y) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / n))) * 180) / Math.PI;
    return [lng(tile.x), lat(tile.y + 1), lng(tile.x + 1), lat(tile.y)];
  }

  /**
   * Whether a tile touches a gate's box (beyond_switzerland_core's
   * ALPINE_GATE, a rectangle ring of [lng, lat]).
   *
   * @param {Tile} tile
   * @param {ReadonlyArray<ReadonlyArray<number>>} gate
   * @returns {boolean}
   */
  function intersectsGate(tile, gate) {
    if (!gate || !gate.length) return false;
    const lngs = gate.map((p) => p[0]);
    const lats = gate.map((p) => p[1]);
    const [west, south, east, north] = tileBounds(tile);
    return east > Math.min(...lngs) && west < Math.max(...lngs)
      && north > Math.min(...lats) && south < Math.max(...lats);
  }

  /**
   * A Terrarium pixel's height in metres.
   *
   * @param {number} r
   * @param {number} g
   * @param {number} b
   * @returns {number}
   */
  function terrarium(r, g, b) {
    return r * 256 + g + b / 256 - 32768;
  }

  /**
   * An elevation tile's heights, averaged down to at most `gridSize` cells a
   * side. A transparent pixel has no height (NaN), and a cell with none is
   * NaN.
   *
   * @param {ArrayLike<number>} rgba The tile's pixels, RGBA, row by row.
   * @param {number} size Pixels a side.
   * @param {number} [gridSize]
   * @returns {Grid}
   */
  function heights(rgba, size, gridSize = GRID_SIZE) {
    const factor = size > gridSize ? Math.ceil(size / gridSize) : 1;
    const cells = Math.ceil(size / factor);
    const values = new Float32Array(cells * cells);
    for (let row = 0; row < cells; row += 1) {
      for (let col = 0; col < cells; col += 1) {
        let sum = 0;
        let count = 0;
        for (let r = row * factor; r < Math.min(size, (row + 1) * factor); r += 1) {
          for (let c = col * factor; c < Math.min(size, (col + 1) * factor); c += 1) {
            const i = (r * size + c) * 4;
            if (rgba[i + 3] === 0) continue;
            sum += terrarium(rgba[i], rgba[i + 1], rgba[i + 2]);
            count += 1;
          }
        }
        values[row * cells + col] = count ? sum / count : NaN;
      }
    }
    return { values, width: cells, height: cells };
  }

  /**
   * The centre tile's grid with one cell from each neighbour around it:
   * (size + 2) a side, NaN where a neighbour is missing.
   *
   * @param {Array<?Grid>} grids The 3×3 block's grids, as `neighbours`
   *   orders them; each `size` a side.
   * @param {number} size
   * @returns {Grid}
   */
  function stitch(grids, size) {
    const width = size + 2;
    const values = new Float32Array(width * width).fill(NaN);
    for (let row = 0; row < width; row += 1) {
      // Which tile row of the block, and which row inside it.
      const by = row === 0 ? 0 : row === width - 1 ? 2 : 1;
      const r = row === 0 ? size - 1 : row === width - 1 ? 0 : row - 1;
      for (let col = 0; col < width; col += 1) {
        const bx = col === 0 ? 0 : col === width - 1 ? 2 : 1;
        const c = col === 0 ? size - 1 : col === width - 1 ? 0 : col - 1;
        const grid = grids[by * 3 + bx];
        if (grid && grid.width === size) values[row * width + col] = grid.values[r * size + c];
      }
    }
    return { values, width, height: width };
  }

  /**
   * Every level a grid crosses, `step` apart, above 0 m.
   *
   * @param {Grid} grid
   * @param {number} step
   * @returns {number[]}
   */
  function levelsFor(grid, step) {
    let lo = Infinity;
    let hi = -Infinity;
    for (const v of grid.values) {
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    /** @type {number[]} */
    const out = [];
    if (!(hi >= lo)) return out;
    for (let level = Math.max(step, Math.ceil(lo / step) * step); level <= hi; level += step) out.push(level);
    return out;
  }

  /**
   * Marching squares: each level's lines through a grid, in grid
   * coordinates (column, row of the grid's points). Open lines first, then
   * closed rings (first point repeated last).
   *
   * @param {Grid} grid
   * @param {ReadonlyArray<number>} levels
   * @returns {Map<number, Pair[][]>} level → lines.
   */
  function isolines(grid, levels) {
    const { values, width, height } = grid;
    const wanted = [...levels].sort((a, b) => a - b);
    /** @type {Map<number, number[]>} level → [from, to, from, to, …] edge ids. */
    const segments = new Map(wanted.map((level) => [level, []]));
    // Edge ids: the horizontal edge east of point (c, r) is 2(rW + c), the
    // vertical one south of it 2(rW + c) + 1. A cell's edges, clockwise
    // from the top: top, right, bottom, left.
    const corner = [0, 0, 0, 0];
    const above = [false, false, false, false];
    const edges = [0, 0, 0, 0];
    for (let row = 0; row < height - 1; row += 1) {
      for (let col = 0; col < width - 1; col += 1) {
        const p = row * width + col;
        corner[0] = values[p];
        corner[1] = values[p + 1];
        corner[2] = values[p + width + 1];
        corner[3] = values[p + width];
        if (Number.isNaN(corner[0]) || Number.isNaN(corner[1]) || Number.isNaN(corner[2]) || Number.isNaN(corner[3])) continue;
        const lo = Math.min(corner[0], corner[1], corner[2], corner[3]);
        const hi = Math.max(corner[0], corner[1], corner[2], corner[3]);
        edges[0] = 2 * p;
        edges[1] = 2 * (p + 1) + 1;
        edges[2] = 2 * (p + width);
        edges[3] = 2 * p + 1;
        // The first level above the cell's lowest corner, by halving.
        let first = 0;
        let last = wanted.length;
        while (first < last) {
          const mid = (first + last) >> 1;
          if (wanted[mid] <= lo) first = mid + 1;
          else last = mid;
        }
        for (let w = first; w < wanted.length; w += 1) {
          const level = wanted[w];
          if (level > hi) break;
          let count = 0;
          for (let k = 0; k < 4; k += 1) {
            above[k] = corner[k] >= level;
            if (above[k]) count += 1;
          }
          const out = /** @type {number[]} */ (segments.get(level));
          const saddle = count === 2 && above[0] === above[2];
          const centreAbove = saddle && (corner[0] + corner[1] + corner[2] + corner[3]) / 4 >= level;
          // Each run of like corners cut off by a segment, clockwise: the
          // segment enters on the edge before the run and leaves on the
          // edge after it, for a run above; the other way for one below.
          // So the higher ground is always on the same side.
          for (let k = 0; k < 4; k += 1) {
            const prev = (k + 3) % 4;
            const useBelow = centreAbove;
            const starts = useBelow ? (!above[k] && above[prev]) : (above[k] && !above[prev]);
            if (!starts) continue;
            let j = k;
            while (above[(j + 1) % 4] === above[k] && (j + 1) % 4 !== k) j = (j + 1) % 4;
            if (useBelow) out.push(edges[j], edges[prev]);
            else out.push(edges[prev], edges[j]);
          }
        }
      }
    }
    /** @type {Map<number, Pair[][]>} */
    const result = new Map();
    for (const level of wanted) {
      const segs = /** @type {number[]} */ (segments.get(level));
      if (segs.length) result.set(level, join(segs, level, grid));
    }
    return result;
  }

  /**
   * Where a level crosses an edge, in grid coordinates.
   *
   * @param {number} edge
   * @param {number} level
   * @param {Grid} grid
   * @returns {Pair}
   */
  function edgePoint(edge, level, grid) {
    const p = edge >> 1;
    const col = p % grid.width;
    const row = (p - col) / grid.width;
    const a = grid.values[p];
    if (edge & 1) {
      const b = grid.values[p + grid.width];
      return [col, row + (level - a) / (b - a)];
    }
    const b = grid.values[p + 1];
    return [col + (level - a) / (b - a), row];
  }

  /**
   * Oriented segments joined end to start into lines.
   *
   * @param {number[]} segs [from, to, …] edge ids.
   * @param {number} level
   * @param {Grid} grid
   * @returns {Pair[][]}
   */
  function join(segs, level, grid) {
    /** @type {Map<number, number>} from edge → segment index */
    const byFrom = new Map();
    const ends = new Set();
    for (let i = 0; i < segs.length; i += 2) {
      byFrom.set(segs[i], i);
      ends.add(segs[i + 1]);
    }
    const used = new Uint8Array(segs.length / 2);
    /** @type {Pair[][]} */
    const lines = [];
    /** @param {number} start */
    const walk = (start) => {
      /** @type {Pair[]} */
      const line = [edgePoint(segs[start], level, grid)];
      let i = start;
      while (i !== undefined && !used[i / 2]) {
        used[i / 2] = 1;
        line.push(edgePoint(segs[i + 1], level, grid));
        i = /** @type {number} */ (byFrom.get(segs[i + 1]));
      }
      lines.push(line);
    };
    for (let i = 0; i < segs.length; i += 2) {
      if (!ends.has(segs[i])) walk(i);
    }
    for (let i = 0; i < segs.length; i += 2) {
      if (!used[i / 2]) walk(i);
    }
    return lines;
  }

  /**
   * Douglas–Peucker, iteratively: a line's points that matter at a tolerance.
   *
   * @param {Pair[]} line
   * @param {number} tolerance
   * @returns {Pair[]}
   */
  function simplify(line, tolerance) {
    if (line.length < 3) return line;
    const keep = new Uint8Array(line.length);
    keep[0] = 1;
    keep[line.length - 1] = 1;
    const stack = [[0, line.length - 1]];
    while (stack.length) {
      const [first, last] = /** @type {number[]} */ (stack.pop());
      const [ax, ay] = line[first];
      const [bx, by] = line[last];
      const dx = bx - ax;
      const dy = by - ay;
      const length = Math.sqrt(dx * dx + dy * dy);
      let worst = -1;
      let at = -1;
      for (let i = first + 1; i < last; i += 1) {
        const [px, py] = line[i];
        const d = length
          ? Math.abs(dy * px - dx * py + bx * ay - by * ax) / length
          : Math.sqrt((px - ax) ** 2 + (py - ay) ** 2);
        if (d > worst) {
          worst = d;
          at = i;
        }
      }
      if (worst > tolerance) {
        keep[at] = 1;
        stack.push([first, at], [at, last]);
      }
    }
    return line.filter((_p, i) => keep[i]);
  }

  /**
   * A line with the exact point put in wherever it crosses a tile edge
   * (x or y at 0 or `extent`), and the indices of those points.
   *
   * @param {Pair[]} line Tile units.
   * @param {number} extent
   * @returns {{line: Pair[], fixed: number[]}}
   */
  function pinEdges(line, extent) {
    /** @type {Pair[]} */
    const out = [];
    /** @type {number[]} */
    const fixed = [];
    for (let i = 0; i < line.length; i += 1) {
      if (i > 0) {
        const [ax, ay] = line[i - 1];
        const [bx, by] = line[i];
        /** @type {number[]} */
        const cuts = [];
        for (const edge of [0, extent]) {
          if ((ax - edge) * (bx - edge) < 0) cuts.push((edge - ax) / (bx - ax));
          if ((ay - edge) * (by - edge) < 0) cuts.push((edge - ay) / (by - ay));
        }
        cuts.sort((p, q) => p - q);
        for (const t of cuts) {
          fixed.push(out.length);
          out.push([ax + (bx - ax) * t, ay + (by - ay) * t]);
        }
      }
      // A vertex lying on an edge is a crossing too.
      const [x, y] = line[i];
      if (i > 0 && i < line.length - 1 && (x === 0 || x === extent || y === 0 || y === extent)) fixed.push(out.length);
      out.push(line[i]);
    }
    return { line: out, fixed };
  }

  /**
   * Douglas–Peucker on each piece between a line's tile-edge crossings, so
   * the crossings stay where they are.
   *
   * @param {Pair[]} line Tile units.
   * @param {number} tolerance
   * @param {number} extent
   * @returns {Pair[]}
   */
  function simplifyPinned(line, tolerance, extent) {
    const pinned = pinEdges(line, extent);
    /** @type {Pair[]} */
    const out = [];
    let start = 0;
    for (const end of [...pinned.fixed, pinned.line.length - 1]) {
      if (end <= start) continue;
      const piece = simplify(pinned.line.slice(start, end + 1), tolerance);
      out.push(...(out.length ? piece.slice(1) : piece));
      start = end;
    }
    return out.length ? out : pinned.line;
  }

  /**
   * Round to whole tile units and drop repeated points.
   *
   * @param {Pair[]} line
   * @returns {Pair[]}
   */
  function round(line) {
    /** @type {Pair[]} */
    const out = [];
    for (const [px, py] of line) {
      const x = Math.round(px);
      const y = Math.round(py);
      const last = out[out.length - 1];
      if (!last || last[0] !== x || last[1] !== y) out.push([x, y]);
    }
    return out;
  }

  /**
   * A line's label points, in tile units: LABEL_SPACING apart along it,
   * centred, none on a line shorter than LABEL_MIN_LENGTH (both in 512-px
   * tile pixels), and only those inside the tile.
   *
   * @param {ReadonlyArray<Pair>} line Tile units.
   * @param {number} ele
   * @param {number} [extent]
   * @returns {Feature[]} Point features (geometry as the encoder takes it).
   */
  function labels(line, ele, extent = EXTENT) {
    const unit = extent / 512;
    const lengths = [0];
    for (let i = 1; i < line.length; i += 1) {
      const dx = line[i][0] - line[i - 1][0];
      const dy = line[i][1] - line[i - 1][1];
      lengths.push(lengths[i - 1] + Math.sqrt(dx * dx + dy * dy) / unit);
    }
    const total = lengths[lengths.length - 1];
    if (total < LABEL_MIN_LENGTH) return [];
    const count = Math.max(1, Math.floor(total / LABEL_SPACING));
    const first = (total - (count - 1) * LABEL_SPACING) / 2;
    /** @type {Feature[]} */
    const out = [];
    let seg = 1;
    for (let n = 0; n < count; n += 1) {
      const at = first + n * LABEL_SPACING;
      while (seg < line.length - 1 && lengths[seg] < at) seg += 1;
      const [ax, ay] = line[seg - 1];
      const [bx, by] = line[seg];
      const span = lengths[seg] - lengths[seg - 1];
      const t = span ? (at - lengths[seg - 1]) / span : 0;
      const x = Math.round(ax + (bx - ax) * t);
      const y = Math.round(ay + (by - ay) * t);
      if (x < 0 || y < 0 || x >= extent || y >= extent) continue;
      let direction = Math.round((Math.atan2(by - ay, bx - ax) * 180) / Math.PI);
      if (direction > 90) direction -= 180;
      if (direction < -90) direction += 180;
      out.push({ type: 1, geometry: [[x, y]], tags: { ele, class: LAND, direction } });
    }
    return out;
  }

  /**
   * One contour tile's two layers, in tile units (EXTENT, y down), in the
   * shape the encoder takes (vt-pbf's fromGeojsonVt: a line's geometry a
   * list of lines, a point's a list of points). Empty layers are left out.
   *
   * @param {Array<?Grid>} grids The elevation tile's 3×3 block of grids
   *   (`heights`, as `neighbours` orders them); the centre must be there.
   * @param {number} size Cells a side of the centre's grid.
   * @param {Tile} tile The contour tile.
   * @returns {Record<string, Layer>}
   */
  function layers(grids, size, tile) {
    const { scale, dx, dy } = demTile(tile);
    const grid = stitch(grids, size);
    const step = interval(tile.z);
    const traced = isolines(grid, levelsFor(grid, step));
    // Grid point (c, r) sits at cell centre c − 0.5, r − 0.5 of the tile,
    // then into the contour tile's own units.
    const unit = (EXTENT / size) * scale;
    const offsetX = dx * EXTENT;
    const offsetY = dy * EXTENT;
    /** @type {Feature[]} */
    const lines = [];
    /** @type {Feature[]} */
    const points = [];
    for (const [level, paths] of traced) {
      const ele = Math.round(level);
      for (const path of paths) {
        /** @type {Pair[]} */
        const units = path.map(([c, r]) => [(c - 0.5) * unit - offsetX, (r - 0.5) * unit - offsetY]);
        const line = round(simplifyPinned(units, SIMPLIFY_TOLERANCE, EXTENT));
        if (line.length < 2) continue;
        lines.push({ type: 2, geometry: [line], tags: { ele, class: LAND } });
        if (ele % INDEX_INTERVAL === 0) points.push(...labels(line, ele));
      }
    }
    /** @type {Record<string, Layer>} */
    const out = {};
    if (lines.length) out.contour_line = { extent: EXTENT, features: lines };
    if (points.length) out.contour_line_pt = { extent: EXTENT, features: points };
    return out;
  }

  self.pwaContourCore = Object.freeze({
    PROTOCOL,
    EXTENT,
    MAX_DEM_ZOOM,
    GRID_SIZE,
    INDEX_INTERVAL,
    MINOR_INTERVAL,
    LABEL_SPACING,
    LABEL_MIN_LENGTH,
    parseUrl,
    demTile,
    interval,
    neighbours,
    intersectsGate,
    terrarium,
    heights,
    stitch,
    isolines,
    levelsFor,
    labels,
    layers,
  });
})();
