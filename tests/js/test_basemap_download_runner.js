/*
 * tests/js/test_basemap_download_runner.js — Vitest unit tests for
 * static/js/basemap_download_runner.js (SNOW-611).
 *
 * The point of extracting the run was to make its ORDER testable. Both map
 * download controls used to spell the sequence out themselves, and one of
 * the two drifted — SNOW-607 (D1) had to move the tile-source check back
 * ahead of the eviction, because a run that aborted after evicting left
 * the user with neither the area they had sacrificed nor the download they
 * asked for.
 *
 * Every dependency is a fake, and each one records the order it was called
 * in, so the abort-before-evict property can be asserted directly rather
 * than inferred from a rendered roundel.
 *
 * `basemap_download_runner.js` is a browser IIFE with no exports —
 * importing it for side effects publishes `self.pwaBasemapDownloadRunner`.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/basemap_download_core.js';
import '../../static/js/download_run_log_core.js';
import '../../static/js/basemap_download_runner.js';

// SNOW-1583: the real rule over the counts the runner hands `finish`.
const { areaOutcome } = self.pwaBasemapDownloadCore;

/** Calls recorded across every fake, in the order they happened. */
let calls;

/**
 * Build a dependency bundle whose every member succeeds, recording each
 * call into `calls`. Tests override the one member they are about.
 *
 * @param {Object} [overrides]
 * @returns {Object}
 */
function deps(overrides) {
  const base = {
    clearError: vi.fn(() => calls.push('clearError')),
    revealError: vi.fn((reason) => calls.push(`revealError:${reason}`)),
    fitsQuota: vi.fn(async () => {
      calls.push('fitsQuota');
      return true;
    }),
    core: vi.fn(() => ({
      tileGridPlan: () => ({ urls: ['/tile/1', '/tile/2'], cells: [] }),
      // SNOW-843: the runner scales the caller's per-tile `mb` estimate by
      // the number of vector sources before spending it on a pre-flight.
      // SNOW-868 widened the seam with the blob's tile `count`, which the
      // real implementation prices per basemap; this stub keeps the simple
      // multiple, so the runner's own tests stay about the ORDER of the
      // pre-flights rather than the arithmetic inside them (that is
      // tests/js/test_basemap_download_core.js's job).
      sourceScaledMb: (mb, spec, _count) => mb * Math.max(1, (spec || []).length),
      CUSTOM_AREA_ID: 'custom',
    })),
    tileSources: vi.fn(() => {
      calls.push('tileSources');
      return [['https://tiles/{z}/{x}/{y}.png']];
    }),
    basemapKey: vi.fn(() => {
      calls.push('basemapKey');
      return 'openfreemap_liberty';
    }),
    planBudget: vi.fn(async () => {
      calls.push('planBudget');
      return null;
    }),
    confirmEviction: vi.fn(async () => {
      calls.push('confirmEviction');
      return true;
    }),
    evict: vi.fn(async () => {
      calls.push('evict');
    }),
    feedUrls: vi.fn(() => ['/api/feed']),
    progressGrid: vi.fn(() => ({
      update: vi.fn(),
      finish: vi.fn(async () => {}),
    })),
    warmCache: vi.fn(async () => {
      calls.push('warmCache');
      return { ok: 3, failed: 0, bytes: 1024 };
    }),
    isOnline: vi.fn(() => true),
  };
  return Object.assign(base, overrides || {});
}

/**
 * Build a run's options, recording paint calls and the blob load.
 *
 * @param {Object} [overrides]
 * @returns {Object}
 */
function options(overrides) {
  const base = {
    areaId: 'region:ch-4115',
    mb: 12,
    loadBlob: vi.fn(async () => {
      calls.push('loadBlob');
      return { z: 12, band: 'micro', mb: 12 };
    }),
    paint: vi.fn((state) => calls.push(`paint:${state}`)),
    finish: vi.fn(async () => {
      calls.push('finish');
    }),
  };
  return Object.assign(base, overrides || {});
}

/**
 * A budget plan that asks for one eviction and can be satisfied.
 *
 * @returns {Object}
 */
function evictingPlan() {
  return {
    impossible: false,
    evict: ['region:ch-1000'],
    areasById: new Map([['region:ch-1000', { id: 'region:ch-1000', name: 'Valais' }]]),
  };
}

/**
 * Run one download and let the fire-and-forget warm-cache tail settle.
 *
 * `run` resolves once the run is DISPATCHED; `finish` is called off the
 * warm-cache promise, so a test asserting on it has to yield first.
 *
 * @param {Object} d
 * @param {Object} o
 * @returns {Promise<void>}
 */
async function runAndSettle(d, o) {
  await self.pwaBasemapDownloadRunner.run(d, o);
  await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  calls = [];
});

describe('pre-flight ordering — the SNOW-607 regression', () => {
  it('never evicts when the tile sources are missing', async () => {
    const d = deps({
      tileSources: () => {
        calls.push('tileSources');
        return null;
      },
      planBudget: vi.fn(async () => {
        calls.push('planBudget');
        return evictingPlan();
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    // This is the whole point of the extraction: a run that cannot succeed
    // must not have destroyed another area's bucket on the way to finding
    // out.
    expect(d.evict).not.toHaveBeenCalled();
    expect(d.confirmEviction).not.toHaveBeenCalled();
    expect(d.warmCache).not.toHaveBeenCalled();
    expect(o.paint).toHaveBeenLastCalledWith('error');
    expect(d.revealError).toHaveBeenCalledWith(null);
  });

  it('never evicts when the quota pre-flight fails', async () => {
    const d = deps({
      fitsQuota: async () => {
        calls.push('fitsQuota');
        return false;
      },
      planBudget: vi.fn(async () => evictingPlan()),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(d.evict).not.toHaveBeenCalled();
    // The quota check comes before the blob is fetched — the run costs a
    // click, not a whole download.
    expect(o.loadBlob).not.toHaveBeenCalled();
    expect(d.revealError).toHaveBeenCalledWith('quota');
  });

  it('never evicts when the blob fetch fails', async () => {
    const d = deps({ planBudget: vi.fn(async () => evictingPlan()) });
    const o = options({
      loadBlob: async () => {
        calls.push('loadBlob');
        throw new Error('region-basemap-tiles 502');
      },
    });

    await runAndSettle(d, o);

    expect(d.evict).not.toHaveBeenCalled();
    expect(d.confirmEviction).not.toHaveBeenCalled();
    expect(d.revealError).toHaveBeenCalledWith(null);
  });

  it('puts eviction last, after every abortable step has passed', async () => {
    const d = deps({
      planBudget: vi.fn(async () => {
        calls.push('planBudget');
        return evictingPlan();
      }),
    });

    await runAndSettle(d, options());

    // SNOW-843: `tileSources` is READ before the quota check — the estimate
    // that check spends is scaled by how many vector sources the style
    // fetches — while the refusal it drives still comes after, in its
    // original place. Nothing destructive has happened by either point.
    expect(calls).toEqual([
      'clearError',
      'paint:busy',
      'tileSources',
      'fitsQuota',
      'basemapKey',
      'planBudget',
      'loadBlob',
      'confirmEviction',
      'evict',
      'warmCache',
      'finish',
    ]);
  });

  it('claims busy before the first await, so a second click cannot start a run', async () => {
    const d = deps();
    const o = options();

    const pending = self.pwaBasemapDownloadRunner.run(d, o);

    // Synchronous — nothing has been awaited yet, and the caller's
    // re-entrancy guard reads exactly this state.
    expect(o.paint).toHaveBeenCalledWith('busy', 0);
    await pending;
  });
});

describe('budget ceiling', () => {
  it('refuses a run no eviction could make fit, before fetching the blob', async () => {
    const d = deps({
      planBudget: vi.fn(async () => {
        calls.push('planBudget');
        return { impossible: true, evict: [], areasById: new Map() };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.loadBlob).not.toHaveBeenCalled();
    expect(d.evict).not.toHaveBeenCalled();
    expect(d.revealError).toHaveBeenCalledWith('budget');
    expect(o.paint).toHaveBeenLastCalledWith('error');
  });

  it('abandons the run when the user declines the eviction', async () => {
    const d = deps({
      planBudget: vi.fn(async () => evictingPlan()),
      confirmEviction: vi.fn(async () => {
        calls.push('confirmEviction');
        return false;
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(d.evict).not.toHaveBeenCalled();
    expect(d.warmCache).not.toHaveBeenCalled();
    // Declining is not a failure — the roundel goes back to actionable.
    expect(o.paint).toHaveBeenLastCalledWith('idle');
    expect(d.revealError).not.toHaveBeenCalled();
  });

  it('paints offline rather than idle when the decline happens offline', async () => {
    const d = deps({
      planBudget: vi.fn(async () => evictingPlan()),
      confirmEviction: vi.fn(async () => false),
      isOnline: () => false,
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.paint).toHaveBeenLastCalledWith('offline');
  });

  it('runs with no plan at all — no core means no budget arithmetic', async () => {
    const d = deps({ planBudget: vi.fn(async () => null) });

    await runAndSettle(d, options());

    expect(d.confirmEviction).not.toHaveBeenCalled();
    expect(d.evict).not.toHaveBeenCalled();
    expect(d.warmCache).toHaveBeenCalled();
  });
});

describe('the warm run', () => {
  it('prefixes the feed URLs and offsets the progress grid by their count', async () => {
    const d = deps();

    await runAndSettle(d, options());

    expect(d.warmCache).toHaveBeenCalledWith(
      ['/api/feed', '/tile/1', '/tile/2'],
      expect.objectContaining({ pinned: true, areaId: 'region:ch-4115' }),
    );
    // The grid maps reported URL indices back onto cells, so it has to know
    // how many non-tile URLs sit in front of the tiles.
    expect(d.progressGrid).toHaveBeenCalledWith(expect.anything(), 1);
  });

  it('runs beforeWarm after eviction and before the warm run', async () => {
    const d = deps({ planBudget: vi.fn(async () => evictingPlan()) });
    const o = options({
      beforeWarm: async () => {
        calls.push('beforeWarm');
      },
    });

    await runAndSettle(d, o);

    expect(calls.indexOf('beforeWarm')).toBeGreaterThan(calls.indexOf('evict'));
    expect(calls.indexOf('beforeWarm')).toBeLessThan(calls.indexOf('warmCache'));
  });

  it('hands beforeWarm the blob, the area id and the resolved sources (SNOW-632)', async () => {
    const d = deps();
    const o = options({
      beforeWarm: vi.fn(async () => {}),
    });

    await runAndSettle(d, o);

    expect(o.beforeWarm).toHaveBeenCalledWith(
      { z: 12, band: 'micro', mb: 12 },
      'region:ch-4115',
      [['https://tiles/{z}/{x}/{y}.png']],
    );
  });

  it('hands finish the worker result, the blob and the core', async () => {
    const d = deps();
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    const [result, blob, extras] = o.finish.mock.calls[0];
    expect(result).toEqual({ ok: 3, failed: 0, bytes: 1024 });
    expect(blob).toEqual({ z: 12, band: 'micro', mb: 12 });
    expect(extras.core).toBeTruthy();
    expect(extras.progressFill).toBeTruthy();
    // SNOW-632: the same sources beforeWarm saw, so a caller recording
    // what was downloaded can never disagree with what was fetched.
    expect(extras.tileSources).toEqual([['https://tiles/{z}/{x}/{y}.png']]);
  });

  it('finishes with null when there is no active worker', async () => {
    const d = deps({ warmCache: vi.fn(() => null) });
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(o.finish.mock.calls[0][0]).toBeNull();
  });

  it('finishes with null when the warm run rejects', async () => {
    const d = deps({
      warmCache: vi.fn(async () => {
        throw new Error('worker went away');
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(o.finish.mock.calls[0][0]).toBeNull();
  });

  it('paints busy percentages from the worker progress reports', async () => {
    const update = vi.fn();
    let onProgress;
    const d = deps({
      progressGrid: vi.fn(() => ({ update, finish: vi.fn(async () => {}) })),
      warmCache: vi.fn(async (_urls, opts) => {
        onProgress = opts.onProgress;
        // No fourth (bytes) argument — an older worker still serving a
        // cached shell wouldn't send one; `undefined` is the expected
        // pass-through to `paint`'s own third argument in that case.
        onProgress(1, 4, [0]);
        onProgress(2, 4, [1]);
        return { ok: 4, failed: 0, bytes: 1 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.paint).toHaveBeenCalledWith('busy', 25, undefined);
    expect(o.paint).toHaveBeenCalledWith('busy', 50, undefined);
    expect(update).toHaveBeenCalledWith(1, 4, [0]);
  });

  it('reports 0% rather than dividing by zero on an empty run', async () => {
    const d = deps({
      warmCache: vi.fn(async (_urls, opts) => {
        opts.onProgress(0, 0, []);
        return { ok: 0, failed: 0, bytes: 0 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.paint).toHaveBeenCalledWith('busy', 0);
  });

  it('forwards the running bytes total to paint as a third argument (SNOW-632)', async () => {
    let onProgress;
    const d = deps({
      warmCache: vi.fn(async (_urls, opts) => {
        onProgress = opts.onProgress;
        onProgress(1, 4, [0], 1024);
        onProgress(2, 4, [1], 2048);
        return { ok: 4, failed: 0, bytes: 2048 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.paint).toHaveBeenCalledWith('busy', 25, 1024);
    expect(o.paint).toHaveBeenCalledWith('busy', 50, 2048);
  });

  it('hands finish a cancelled result intact (SNOW-632)', async () => {
    const d = deps({
      warmCache: vi.fn(async () => ({ ok: 2, failed: 0, bytes: 512, cancelled: true })),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    const [result] = o.finish.mock.calls[0];
    expect(result).toEqual({ ok: 2, failed: 0, bytes: 512, cancelled: true });
  });

  it("hands finish the run's own render dependencies (SNOW-844)", async () => {
    // Resolved at run start, alongside `tileSources`, so a basemap
    // switched mid-download cannot leave the record naming documents this
    // run never fetched.
    const d = deps({ renderDeps: vi.fn(() => ['/style.json', '/tiles.json']) });
    const o = options();

    await runAndSettle(d, o);

    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.renderDeps).toEqual(['/style.json', '/tiles.json']);
  });

  it('yields an empty dependency list for a deps bundle without one', async () => {
    // An older cached shell mid-rollout. Empty means UNKNOWN to every
    // reader, never "nothing needed".
    const d = deps();
    delete d.renderDeps;
    const o = options();

    await runAndSettle(d, o);

    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.renderDeps).toEqual([]);
  });
});

/*
 * SNOW-844: `repair` — the short path for an area that has its tiles and
 * not the documents needed to draw them.
 *
 * Its defining property is a NEGATIVE one, which is why it is asserted
 * first below: it must never reach the eviction sequence. Repairing four
 * small documents through a path that can ask the user to delete a whole
 * downloaded region to make room is a worse outcome than the fault.
 */
describe('repair', () => {
  /**
   * Options for a repair, mirroring `options()` above.
   *
   * @param {Object} [overrides]
   * @returns {Object}
   */
  function repairOptions(overrides) {
    const base = {
      areaId: 'region:ch-4115',
      urls: ['https://tiles/tiles.json'],
      paint: vi.fn((state) => calls.push(`paint:${state}`)),
      finish: vi.fn(async () => {
        calls.push('finish');
      }),
    };
    return Object.assign(base, overrides || {});
  }

  /** Dispatch a repair and let its warm-cache tail settle. */
  async function repairAndSettle(d, o) {
    await self.pwaBasemapDownloadRunner.repair(d, o);
    await new Promise((resolve) => setTimeout(resolve, 0));
  }

  it('never plans a budget, asks for an eviction, or evicts', async () => {
    const d = deps({ planBudget: vi.fn(async () => evictingPlan()) });
    const o = repairOptions();

    await repairAndSettle(d, o);

    expect(d.planBudget).not.toHaveBeenCalled();
    expect(d.confirmEviction).not.toHaveBeenCalled();
    expect(d.evict).not.toHaveBeenCalled();
    // Nor the quota pre-flight or the blob fetch — there is no blob.
    expect(d.fitsQuota).not.toHaveBeenCalled();
  });

  it("warms exactly the URLs given, into the area's own pinned bucket", async () => {
    const d = deps();
    const o = repairOptions({ urls: ['/a.json', '/b.png'] });

    await repairAndSettle(d, o);

    expect(d.warmCache).toHaveBeenCalledTimes(1);
    const [urls, opts] = d.warmCache.mock.calls[0];
    expect(urls).toEqual(['/a.json', '/b.png']);
    expect(opts.pinned).toBe(true);
    expect(opts.areaId).toBe('region:ch-4115');
    // No glyph promotion — glyphs are outside the dependency set this
    // ticket checks and repairs (SNOW-847).
    expect(opts.glyphPrefix).toBeUndefined();
  });

  it('claims busy synchronously, before any await', () => {
    const d = deps();
    const o = repairOptions();

    self.pwaBasemapDownloadRunner.repair(d, o);

    // Not awaited: the re-entrancy guard both callers read is this paint,
    // so an await ahead of it would leave a window for a second tap.
    expect(o.paint).toHaveBeenCalledWith('busy', 0);
  });

  it('settles finish even with nothing to fetch', async () => {
    // A caller that asked for a repair it could not describe. Painting
    // 'done' would claim the area renders when nothing was done about it,
    // and never settling would hang a caller awaiting the outcome.
    const d = deps();
    const o = repairOptions({ urls: [] });

    await repairAndSettle(d, o);

    expect(d.warmCache).not.toHaveBeenCalled();
    expect(o.paint).toHaveBeenCalledWith('error');
    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(o.finish.mock.calls[0][0]).toBeNull();
  });

  it('settles finish with null when there is no worker at all', async () => {
    const d = deps({ warmCache: vi.fn(() => null) });
    const o = repairOptions();

    await repairAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(o.finish.mock.calls[0][0]).toBeNull();
  });

  it("records a missing worker as a failed warm stage, never ending the run it joined", async () => {
    // A repair inside a Sync writes into the Sync's run: an exit would end
    // that run before the Sync's later stages.
    const runLog = {
      open: vi.fn(),
      stage: vi.fn(async () => {}),
      exit: vi.fn(async () => {}),
      end: vi.fn(async () => {}),
    };
    const d = deps({ runLog, warmCache: vi.fn(() => null) });

    await repairAndSettle(d, repairOptions());

    expect(runLog.exit).not.toHaveBeenCalled();
    expect(runLog.stage).toHaveBeenCalledWith('region:ch-4115', 'warm', {
      planned: 1,
      ok: 0,
      failed: 1,
      reason: 'no-worker',
    });
  });

  it('counts a failure of a url two parts share against both parts', async () => {
    const d = deps({
      warmCache: vi.fn(async () => ({
        ok: 0,
        failed: 2,
        failures: [
          { url: '/sprite.json', status: 503 },
          { url: '/sprite.json', status: 503 },
        ],
      })),
    });
    const o = repairOptions({
      urls: [
        { url: '/sprite.json', part: 'swiss' },
        { url: '/sprite.json', part: 'map' },
      ],
    });

    await repairAndSettle(d, o);

    const { parts } = o.finish.mock.calls[0][1];
    expect(parts.swiss).toEqual({ ok: 0, failed: 1 });
    expect(parts.map).toEqual({ ok: 0, failed: 1 });
  });

  it('hands finish the warm-cache result intact', async () => {
    const d = deps({
      warmCache: vi.fn(async () => ({ ok: 1, failed: 0, bytes: 900 })),
    });
    const o = repairOptions();

    await repairAndSettle(d, o);

    expect(o.finish.mock.calls[0][0]).toEqual({ ok: 1, failed: 0, bytes: 900 });
  });

  it('paints the counts beside the percentage (SNOW-1487)', async () => {
    const d = deps({
      warmCache: vi.fn(async (_urls, opts) => {
        opts.onProgress(212, 528, [0], 4096);
        return { ok: 528, failed: 0, bytes: 4096 };
      }),
    });
    const o = repairOptions();

    await repairAndSettle(d, o);

    expect(o.paint).toHaveBeenCalledWith('busy', 40, 4096, { done: 212, total: 528 });
  });
});

/*
 * SNOW-856: the shared base layer's top-up, which rides on the tail of a
 * download run rather than being a run of its own.
 *
 * SNOW-1583 moved it ahead of `finish` and counts it in the area's `map`:
 * the map is zoom 4 to 18, and below z10 it is this layer, so an area
 * whose base layer half-landed does not draw offline at every zoom. A
 * top-up that throws still never fails the run — there is no reading to
 * count.
 */
describe('base layer top-up', () => {
  /**
   * A deps bundle that offers a base layer with `urls` still missing.
   *
   * @param {string[]} urls
   * @param {Object} [overrides]
   * @returns {Object}
   */
  function withBaseLayer(urls, overrides) {
    return deps(
      Object.assign(
        {
          baseLayer: vi.fn(async () => {
            calls.push('baseLayer');
            return { areaId: 'base-openfreemap_liberty', basemapKey: 'openfreemap_liberty', bbox: [0, 40, 10, 50], urls };
          }),
          finishBaseLayer: vi.fn(async () => {
            calls.push('finishBaseLayer');
          }),
          warmCache: vi.fn(async (list, opts) => {
            calls.push(`warmCache:${opts.areaId}`);
            return { ok: list.length, failed: 0, bytes: 1024 };
          }),
        },
        overrides || {},
      ),
    );
  }

  it('warms the base layer into its OWN bucket, after the area and before finish', () => {
    // The base layer goes to `base-…`, never into the area's bucket —
    // sharing one would tie it to that area's lifetime. It runs after the
    // area's own warm, so the region the user clicked arrives first, and
    // (SNOW-1583) before `finish`, which is handed what it fetched.
    const d = withBaseLayer(['/base/1', '/base/2']);
    const o = options();

    return runAndSettle(d, o).then(() => {
      expect(calls.indexOf('warmCache:region:ch-4115')).toBeLessThan(
        calls.indexOf('warmCache:base-openfreemap_liberty'),
      );
      expect(calls.indexOf('warmCache:base-openfreemap_liberty')).toBeLessThan(calls.indexOf('finish'));
      // Counted apart (SNOW-1583 review): the area's three urls in the
      // map, the layer's two in the base layer, which is the map too.
      expect(o.finish.mock.calls[0][2].parts.map).toEqual({ ok: 3, failed: 0 });
      expect(o.finish.mock.calls[0][2].parts.base).toEqual({ ok: 2, failed: 0 });
      expect(d.warmCache).toHaveBeenCalledWith(['/base/1', '/base/2'], {
        pinned: true,
        areaId: 'base-openfreemap_liberty',
        // SNOW-929: and the glyph prefix. This fake bundle offers no
        // `glyphPrefix` member — an older shell mid-rollout — so it
        // resolves to '', which the worker reads as "promote nothing".
        glyphPrefix: '',
      });
    });
  });

  it('promotes glyphs under the same prefix the area run used (SNOW-929)', async () => {
    // Two paths warm a base-layer bucket: this one, on the tail of an area
    // download, and `warmBaseLayerWideBand` when a basemap is first shown
    // (asserted in tests/js/test_basemap_base_layer_plan.js). They must
    // leave the same contents behind, and until SNOW-929 only the area
    // run passed the prefix — so whether the bucket kept its labels
    // depended on which path had filled it.
    //
    // Asserted against the AREA run's own option in the same test, not
    // just against a literal: the requirement is that the two agree, and
    // a third path added later has to satisfy the same shape.
    const prefix = 'https://tiles.example.invalid/fonts/';
    const d = withBaseLayer(['/base/1'], { glyphPrefix: vi.fn(() => prefix) });

    await runAndSettle(d, options());

    const byArea = new Map(d.warmCache.mock.calls.map(([, opts]) => [opts.areaId, opts]));
    expect(byArea.get('region:ch-4115').glyphPrefix).toBe(prefix);
    expect(byArea.get('base-openfreemap_liberty').glyphPrefix).toBe(prefix);
  });

  it('records what the top-up fetched', async () => {
    const d = withBaseLayer(['/base/1']);

    await runAndSettle(d, options());

    expect(d.finishBaseLayer).toHaveBeenCalledTimes(1);
    expect(d.finishBaseLayer.mock.calls[0][0]).toEqual({ ok: 1, failed: 0, bytes: 1024 });
    expect(d.finishBaseLayer.mock.calls[0][1].areaId).toBe('base-openfreemap_liberty');
  });

  it('does nothing when the base layer is already complete', async () => {
    // The plan resolves only the MISSING urls, so this is the ordinary
    // case from the second download onwards — and it is what makes the
    // base layer a one-off cost rather than a tax on every run.
    const d = withBaseLayer([]);

    await runAndSettle(d, options());

    expect(calls).not.toContain('warmCache:base-openfreemap_liberty');
    // SNOW-1473: no fetch, only the record told it is whole (no result).
    expect(d.finishBaseLayer).toHaveBeenCalledTimes(1);
    expect(d.finishBaseLayer.mock.calls[0][0]).toBeNull();
    expect(d.finishBaseLayer.mock.calls[0][1].urls).toEqual([]);
  });

  it('does nothing when the style has no base layer to fetch', async () => {
    const d = deps({
      baseLayer: vi.fn(async () => null),
      finishBaseLayer: vi.fn(async () => {}),
    });

    await runAndSettle(d, options());

    expect(d.finishBaseLayer).not.toHaveBeenCalled();
  });

  it('skips the top-up when the area run itself failed', async () => {
    // Offline, cancelled or out of quota — none of them improved by
    // asking for several more megabytes.
    const d = withBaseLayer(['/base/1'], {
      warmCache: vi.fn(async (list, opts) => {
        calls.push(`warmCache:${opts.areaId}`);
        return { ok: 0, failed: list.length, bytes: 0 };
      }),
    });

    const o = options();
    await runAndSettle(d, o);

    expect(d.baseLayer).not.toHaveBeenCalled();
    expect(calls).not.toContain('warmCache:base-openfreemap_liberty');
    // SNOW-1583 review: unchecked, not whole — a later sync that cannot
    // plan the base layer must not read it as fetched.
    expect(o.finish.mock.calls[0][2].parts.base).toEqual({ ok: 0, failed: 1 });
  });

  it('skips the top-up when the area run was cancelled', async () => {
    const d = withBaseLayer(['/base/1'], {
      warmCache: vi.fn(async (list, opts) => {
        calls.push(`warmCache:${opts.areaId}`);
        return { ok: 1, failed: 0, bytes: 10, cancelled: true };
      }),
    });

    await runAndSettle(d, options());

    expect(d.baseLayer).not.toHaveBeenCalled();
  });

  it('never lets a base-layer failure reach the area run', async () => {
    // The area IS downloaded. A supplementary fetch that throws must not
    // turn that into a failed download the user is told to retry — the
    // next run tops up whatever this one left missing.
    const d = withBaseLayer(['/base/1'], {
      baseLayer: vi.fn(async () => {
        throw new Error('cache storage unavailable');
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(o.finish.mock.calls[0][0]).toEqual({ ok: 3, failed: 0, bytes: 1024 });
    expect(calls).not.toContain('paint:error');
  });

  it("writes the base-layer stage through a hold taken before the run settles (SNOW-1582)", async () => {
    // SNOW-1583: the top-up now lands before `finish` ends the run, and
    // the hold is still its one writer, released before `finish`.
    const order = [];
    const held = {
      open: vi.fn((stage) => order.push(`held.open:${stage}`)),
      stage: vi.fn(async (stage) => order.push(`held.stage:${stage}`)),
      release: vi.fn(() => order.push('held.release')),
    };
    const runLog = {
      open: () => {},
      stage: async (_areaId, stage) => order.push(`log.stage:${stage}`),
      exit: async () => {},
      end: async () => {},
      hold: vi.fn((areaId) => {
        order.push(`hold:${areaId}`);
        return held;
      }),
    };
    const d = withBaseLayer(['/base/1'], { runLog });
    const o = options();
    const finish = o.finish;
    o.finish = vi.fn(async (...args) => {
      order.push('finish');
      return finish(...args);
    });

    await runAndSettle(d, o);
    await vi.waitFor(() => expect(held.release).toHaveBeenCalledTimes(1));

    expect(order.indexOf('hold:' + o.areaId)).toBeLessThan(order.indexOf('finish'));
    expect(held.stage).toHaveBeenCalledWith('base-layer', expect.objectContaining({ planned: 1, ok: 1 }));
    expect(order).not.toContain('log.stage:base-layer');
    expect(order.indexOf('held.stage:base-layer')).toBeLessThan(order.indexOf('held.release'));
    expect(order.indexOf('held.release')).toBeLessThan(order.indexOf('finish'));
  });

  it('counts a base layer that half-landed in its own part, as the map (SNOW-1583)', async () => {
    const d = withBaseLayer(['/base/1', '/base/2'], {
      warmCache: vi.fn(async (list, opts) => {
        calls.push(`warmCache:${opts.areaId}`);
        if (opts.areaId.startsWith('base-')) {
          return { ok: 1, failed: 1, bytes: 10, failures: [{ url: '/base/2', status: 503 }] };
        }
        return { ok: list.length, failed: 0, bytes: 1024 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    const extras = o.finish.mock.calls[0][2];
    expect(extras.parts.map).toEqual({ ok: 3, failed: 0 });
    expect(extras.parts.base).toEqual({ ok: 1, failed: 1 });
    expect(areaOutcome(extras.parts)).toBe('unusable');
    expect(extras.retryable).toBe(true);
  });

  it('reads a cancelled top-up as unchecked, never as a failed map', async () => {
    // The run's Cancel at "100%" stops the base layer's warm: every tile
    // the area asked for is on the device, so it must not read unusable.
    const d = withBaseLayer(['/base/1', '/base/2'], {
      warmCache: vi.fn(async (list, opts) => {
        calls.push(`warmCache:${opts.areaId}`);
        if (opts.areaId.startsWith('base-')) return { ok: 0, failed: 0, cancelled: true };
        return { ok: list.length, failed: 0, bytes: 1024 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    const extras = o.finish.mock.calls[0][2];
    expect(extras.parts.base).toBeUndefined();
    expect(areaOutcome(extras.parts)).not.toBe('unusable');
  });

  it('settles the run again when finish throws, so its control is never left busy', async () => {
    const o = options({
      finish: vi
        .fn()
        .mockImplementationOnce(async () => {
          throw new Error('record write failed');
        })
        .mockImplementation(async () => {}),
    });

    await runAndSettle(withBaseLayer([]), o);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(o.finish).toHaveBeenCalledTimes(2);
    expect(o.finish.mock.calls[1][0]).toBeNull();
  });

  it('releases the hold when the top-up does nothing (SNOW-1582)', async () => {
    const held = { open: vi.fn(), stage: vi.fn(async () => {}), release: vi.fn() };
    const runLog = {
      open: () => {},
      stage: async () => {},
      exit: async () => {},
      end: async () => {},
      hold: () => held,
    };
    await runAndSettle(withBaseLayer([], { runLog }), options());
    await vi.waitFor(() => expect(held.release).toHaveBeenCalledTimes(1));
    expect(held.stage).not.toHaveBeenCalled();
  });

  it('runs unchanged against a deps bundle with no base-layer members', async () => {
    // An older shell mid-rollout, and every existing caller of `run`.
    const d = deps();
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish).toHaveBeenCalledTimes(1);
    expect(d.warmCache).toHaveBeenCalledTimes(1);
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-924: the content phase — the bulletins and weather inside the
 * area's boundary, fetched alongside its tiles.
 *
 * The boundary rules this block exists to hold:
 *
 *   - content goes FIRST in the posted list, ahead of the feeds, because
 *     it is the cheap half and a run on a bad connection may not reach the
 *     end;
 *   - the progress grid's offset accounts for it, so no tile is shifted
 *     off its cell — the trap SNOW-692 dodged by appending its slope urls
 *     at the end instead, which was only ever necessary because the offset
 *     was assumed rather than passed;
 *   - it never reaches the eviction machinery, which exists to guard a
 *     several-hundred-tile download;
 *   - and a deps bundle without the member behaves exactly as before, the
 *     same guard `renderDeps` and the base-layer members carry.
 * -------------------------------------------------------------------- */

/**
 * A deps bundle whose content phase yields `urls`.
 *
 * @param {string[]} urls
 * @param {Object} [overrides]
 * @returns {Object}
 */
function withContent(urls, overrides) {
  return deps(
    Object.assign(
      {
        contentUrls: vi.fn(async () => {
          calls.push('contentUrls');
          return urls;
        }),
      },
      overrides || {},
    ),
  );
}

describe('the content phase', () => {
  it('posts content first, then the feeds, then the tiles', async () => {
    const d = withContent(['/ch-4115/verbier/2026-01-06/']);

    await runAndSettle(d, options());

    expect(d.warmCache.mock.calls[0][0]).toEqual([
      '/ch-4115/verbier/2026-01-06/',
      '/api/feed',
      '/tile/1',
      '/tile/2',
    ]);
  });

  it('resolves it after the blob, which is what it reads the ground from', async () => {
    const d = withContent(['/ch-4115/verbier/2026-01-06/']);

    await runAndSettle(d, options());

    expect(calls.indexOf('contentUrls')).toBeGreaterThan(calls.indexOf('loadBlob'));
    expect(calls.indexOf('contentUrls')).toBeLessThan(calls.indexOf('warmCache'));
  });

  it("hands it the run's terrain opt-in, which decides the problem-terrain feed (SNOW-1379)", async () => {
    const without = withContent([]);
    await runAndSettle(without, options());
    expect(without.contentUrls.mock.calls[0][1]).toEqual({ terrain: false });

    const opted = withContent([]);
    await runAndSettle(opted, options({ terrain: true }));
    expect(opted.contentUrls.mock.calls[0][1]).toEqual({ terrain: true });
  });

  it('widens the progress-grid offset to cover it', async () => {
    // Two content urls and one feed url, so the tiles start at index 3. An
    // offset left at `feedUrls.length` would put every tile two cells out.
    const d = withContent(['/a/', '/b/']);

    await runAndSettle(d, options());

    expect(d.progressGrid).toHaveBeenCalledTimes(1);
    expect(d.progressGrid.mock.calls[0][1]).toBe(3);
  });

  it('hands finish the content tally, which no other reading can give', async () => {
    // `warm-cache-done` reports one ok/failed pair for the whole list, so
    // without this split a caller cannot tell a missing bulletin from a
    // missing tile — and both `contentAt` and the roundel's partial state
    // turn on exactly that.
    const d = withContent(['/a/', '/b/'], {
      warmCache: vi.fn(async (urls, opts) => {
        calls.push('warmCache');
        // One of the two content urls landed; both tiles did.
        opts.onProgress(3, 4, [0, 2, 3], 900);
        return { ok: 3, failed: 1, bytes: 900 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    const [, , extras] = o.finish.mock.calls[0];
    // SNOW-932: `short: false` rides along — a bare array from the
    // resolver says nothing about the plan's own wholeness, so it
    // normalises to "not short", which is the pre-ticket reading.
    expect(extras.content).toEqual({ ok: 1, total: 2, short: false, items: null });
  });

  it('reports total 0 when the area contains nothing, not a failure', async () => {
    const d = withContent([]);
    const o = options();

    await runAndSettle(d, o);

    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.content).toEqual({ ok: 0, total: 0, short: false, items: null });
  });

  it('never reaches the eviction machinery', async () => {
    // A bulk of small documents must not be able to destroy another area.
    // The pre-flight prices the TILES; content rides along behind it.
    const d = withContent(['/a/', '/b/', '/c/']);

    await runAndSettle(d, options());

    expect(d.planBudget).toHaveBeenCalledTimes(1);
    // The estimate the budget was asked about is the tile one, untouched
    // by the three documents that were added to the run.
    expect(d.planBudget.mock.calls[0][1]).toBe(12);
    expect(d.confirmEviction).not.toHaveBeenCalled();
    expect(d.evict).not.toHaveBeenCalled();
  });

  it('runs unchanged against a deps bundle with no content member', async () => {
    const d = deps();
    delete d.contentUrls;
    const o = options();

    await runAndSettle(d, o);

    expect(d.warmCache.mock.calls[0][0]).toEqual(['/api/feed', '/tile/1', '/tile/2']);
    expect(d.progressGrid.mock.calls[0][1]).toBe(1);
    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.content).toEqual({ ok: 0, total: 0, short: false, items: null });
  });

  it('treats a content resolver that yields nothing usable as empty', async () => {
    // Best-effort by contract: the tiles are what the user asked for.
    const d = deps({ contentUrls: vi.fn(async () => null) });

    await runAndSettle(d, options());

    expect(d.warmCache.mock.calls[0][0]).toEqual(['/api/feed', '/tile/1', '/tile/2']);
  });

  it('carries a short plan through from a resolver that answers with a pair', async () => {
    // SNOW-932: the fact no tally can hold. Every url the resolver named
    // lands, so `ok === total` — and the plan was still missing bulletins,
    // because a country's regions never arrived to be named. The runner
    // does not judge it; it carries it to `finish`, where
    // `core.contentOutcome` weighs the two together.
    const d = deps({
      contentUrls: vi.fn(async () => ({ urls: ['/a/'], short: true })),
      warmCache: vi.fn(async (urls, opts) => {
        calls.push('warmCache');
        opts.onProgress(urls.length, urls.length, [0, 1, 2, 3], 1024);
        return { ok: urls.length, failed: 0, bytes: 1024 };
      }),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(d.warmCache.mock.calls[0][0]).toEqual([
      '/a/',
      '/api/feed',
      '/tile/1',
      '/tile/2',
    ]);
    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.content).toEqual({ ok: 1, total: 1, short: true, items: null });
  });

  it("carries the plan's expected items through for the record (SNOW-1308)", async () => {
    // An area fresh from its first download names the reader's own things
    // on `/offline/`, as one synced later does — so the expectation the
    // plan composed travels to `finish` beside the tally.
    const expectation = { trips: [{ uuid: 't', name: 'Tour', urls: ['/trips/t/'] }], pins: [] };
    const d = deps({
      contentUrls: vi.fn(async () => ({ urls: ['/a/'], short: false, items: expectation })),
    });
    const o = options();

    await runAndSettle(d, o);

    const [, , extras] = o.finish.mock.calls[0];
    expect(extras.content.items).toBe(expectation);
  });
});

describe('terrain data (SNOW-1072)', () => {
  const CLASS = ['https://tiles/terrain-class/v2/12/1/1.png'];

  it('appends the class tiles after the grid plan when the run opts in', async () => {
    // SNOW-1073: a deps bundle from before the swisstopo slope raster was
    // removed may still carry `slopeUrls`; the runner no longer asks it.
    const d = deps({
      slopeUrls: vi.fn(() => ['/slope/1']),
      terrainClassUrls: vi.fn(() => CLASS),
    });

    await runAndSettle(d, options({ terrain: true }));

    expect(d.terrainClassUrls).toHaveBeenCalledWith({ z: 12, band: 'micro', mb: 12 });
    expect(d.slopeUrls).not.toHaveBeenCalled();
    expect(d.warmCache.mock.calls[0][0]).toEqual([
      '/api/feed',
      '/tile/1',
      '/tile/2',
      ...CLASS,
    ]);
    // Out of the grid plan: the grid's offset still counts only the feeds.
    expect(d.progressGrid).toHaveBeenCalledWith(expect.anything(), 1);
  });

  it('pins none without the opt-in, and never asks for them', async () => {
    const d = deps({ terrainClassUrls: vi.fn(() => CLASS) });

    await runAndSettle(d, options());

    expect(d.terrainClassUrls).not.toHaveBeenCalled();
    expect(d.warmCache.mock.calls[0][0]).not.toContain(CLASS[0]);
  });

  it('hands finish the flag, never the URLs', async () => {
    const d = deps({ terrainClassUrls: vi.fn(() => CLASS) });
    const o = options({ terrain: true });

    await runAndSettle(d, o);

    const extras = o.finish.mock.calls[0][2];
    expect(extras.terrain).toBe(true);
    expect(JSON.stringify(extras.renderDeps || [])).not.toContain('terrain-class');
  });

  it('reports terrain: false to finish for a run without the opt-in', async () => {
    const o = options();

    await runAndSettle(deps(), o);

    expect(o.finish.mock.calls[0][2].terrain).toBe(false);
  });

  it('adds terrainMb to the quota and budget pre-flights only when opted in', async () => {
    const withTerrain = deps();
    await runAndSettle(withTerrain, options({ terrain: true, terrainMb: 11 }));
    // 12 MB of basemap (one source) plus 11 of terrain.
    expect(withTerrain.fitsQuota).toHaveBeenCalledWith(23);
    expect(withTerrain.planBudget).toHaveBeenCalledWith('region:ch-4115', 23);

    calls = [];
    const without = deps();
    await runAndSettle(without, options({ terrain: false, terrainMb: 11 }));
    expect(without.fitsQuota).toHaveBeenCalledWith(12);
  });

  it('tolerates a deps bundle with no terrainClassUrls member', async () => {
    // An older shell mid-rollout: the run goes ahead without class tiles.
    const d = deps();

    await runAndSettle(d, options({ terrain: true }));

    expect(d.warmCache.mock.calls[0][0]).toEqual(['/api/feed', '/tile/1', '/tile/2']);
  });
});

describe('elevation tiles (SNOW-1453)', () => {
  const CLASS = ['https://tiles/terrain-class/v2/12/1/1.png'];
  const DEM = 'https://tiles/dem/2026-11/{z}/{x}/{y}.webp';
  const ELEVATION = ['https://tiles/dem/2026-11/7/66/45.webp', 'https://tiles/dem/2026-11/10/532/360.webp'];

  it('appends the elevation tiles after the class tiles, on the terrain opt-in', async () => {
    const d = deps({
      terrainClassUrls: vi.fn(() => CLASS),
      elevationUrls: vi.fn(() => ELEVATION),
      elevationTemplate: vi.fn(() => DEM),
    });

    await runAndSettle(d, options({ terrain: true }));

    // On the run's own basemap, which decides whether any are pinned.
    expect(d.elevationUrls).toHaveBeenCalledWith({ z: 12, band: 'micro', mb: 12 }, 'openfreemap_liberty');
    expect(d.warmCache.mock.calls[0][0]).toEqual([
      '/api/feed',
      '/tile/1',
      '/tile/2',
      ...CLASS,
      ...ELEVATION,
    ]);
    // The grid's offset still counts only what precedes the tiles.
    expect(d.progressGrid).toHaveBeenCalledWith(expect.anything(), 1);
  });

  it('hands finish the template as the stamp, never the URLs', async () => {
    const d = deps({ elevationUrls: vi.fn(() => ELEVATION), elevationTemplate: vi.fn(() => DEM) });
    const o = options({ terrain: true });

    await runAndSettle(d, o);

    const extras = o.finish.mock.calls[0][2];
    expect(extras.elevation).toBe(DEM);
    expect(JSON.stringify(extras.renderDeps || [])).not.toContain('/dem/');
  });

  it('pins and stamps nothing without the opt-in, or where the page has no elevation tiles', async () => {
    const off = deps({ elevationUrls: vi.fn(() => ELEVATION), elevationTemplate: vi.fn(() => DEM) });
    const o = options();
    await runAndSettle(off, o);
    expect(off.elevationUrls).not.toHaveBeenCalled();
    expect(off.warmCache.mock.calls[0][0]).not.toContain(ELEVATION[0]);
    expect(o.finish.mock.calls[0][2].elevation).toBe('');

    calls = [];
    const none = deps({ elevationUrls: vi.fn(() => []), elevationTemplate: vi.fn(() => DEM) });
    const p = options({ terrain: true });
    await runAndSettle(none, p);
    expect(p.finish.mock.calls[0][2].elevation).toBe('');
  });

  it('tolerates a deps bundle with no elevation members', async () => {
    const d = deps();
    const o = options({ terrain: true });

    await runAndSettle(d, o);

    expect(d.warmCache.mock.calls[0][0]).toEqual(['/api/feed', '/tile/1', '/tile/2']);
    expect(o.finish.mock.calls[0][2].elevation).toBe('');
  });
});

describe('more than one map (SNOW-1478)', () => {
  const EXTRA = {
    key: 'openfreemap_liberty',
    tileSources: [['https://ofm/{z}/{x}/{y}.pbf']],
    renderDeps: ['https://ofm/style.json'],
  };

  /** The fake core, with the one helper the extra maps need. */
  function coreWithRanges() {
    const base = deps().core();
    return {
      ...base,
      rangesToTileURLs: (spec) => (spec[0][0].includes('ofm') ? ['/ofm/1'] : []),
    };
  }

  it("adds each extra map's documents and tiles after the grid's own tiles", async () => {
    const d = deps({
      core: vi.fn(() => coreWithRanges()),
      basemapKey: vi.fn(() => 'swisstopo_winter'),
      extraBasemaps: vi.fn(() => [EXTRA]),
    });

    await runAndSettle(d, options());

    expect(d.warmCache.mock.calls[0][0]).toEqual([
      '/api/feed',
      '/tile/1',
      '/tile/2',
      'https://ofm/style.json',
      '/ofm/1',
    ]);
    // The grid's offset is untouched.
    expect(d.progressGrid).toHaveBeenCalledWith(expect.anything(), 1);
  });

  it('prices every map in the pre-flights', async () => {
    const d = deps({ core: vi.fn(() => coreWithRanges()), extraBasemaps: vi.fn(() => [EXTRA]) });

    await runAndSettle(d, options({ mb: 12 }));

    // One source each at the stub's simple multiple: 12 + 12.
    expect(d.planBudget).toHaveBeenCalledWith('region:ch-4115', 24);
  });

  it('hands finish every map, primary first', async () => {
    const d = deps({
      core: vi.fn(() => coreWithRanges()),
      basemapKey: vi.fn(() => 'swisstopo_winter'),
      renderDeps: vi.fn(() => ['https://swiss/style.json']),
      extraBasemaps: vi.fn(() => [EXTRA]),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish.mock.calls[0][2].basemaps).toEqual([
      {
        key: 'swisstopo_winter',
        template: [['https://tiles/{z}/{x}/{y}.png']],
        deps: ['https://swiss/style.json'],
      },
      { key: 'openfreemap_liberty', template: EXTRA.tileSources, deps: EXTRA.renderDeps },
    ]);
  });

  it('saves one map, as before, with no extra maps', async () => {
    const d = deps();
    const o = options();

    await runAndSettle(d, o);

    expect(o.finish.mock.calls[0][2].basemaps).toEqual([
      { key: 'openfreemap_liberty', template: [['https://tiles/{z}/{x}/{y}.png']], deps: [] },
    ]);
    expect(d.planBudget).toHaveBeenCalledWith('region:ch-4115', 12);
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-1583: a run counted part by part.
 *
 * Each posted url carries its part, and `finish` is handed the counts
 * (`extras.parts`) and whether a retry can mend what failed
 * (`extras.retryable`). `areaOutcome` reads them: the map decides whether
 * the area works offline, and everything else is "the rest".
 * -------------------------------------------------------------------- */
describe('parts (SNOW-1583)', () => {
  const SPRITE = 'https://tiles.example/sprite.json';
  const BOUNDARIES = '/api/regions.geojson?country=CH';
  const TOUR = '/routes/ski-tours/abc/feature.json';

  /**
   * A deps bundle whose feeds and content name their parts, and whose
   * worker fails `failing` with `status`.
   *
   * @param {string[]} failing
   * @param {number|null} status
   * @param {Object} [overrides]
   * @returns {Object}
   */
  function counted(failing, status, overrides) {
    return deps(
      Object.assign(
        {
          feedUrls: vi.fn(() => [
            { url: BOUNDARIES, part: 'boundaries' },
            { url: SPRITE, part: 'map' },
          ]),
          contentUrls: vi.fn(async () => ({
            entries: [
              { url: '/bulletin/1', part: 'bulletin' },
              { url: TOUR, part: 'tours' },
            ],
            short: false,
          })),
          warmCache: vi.fn(async (list) => {
            const failures = list
              .filter((url) => failing.includes(url))
              .map((url) => ({ url, status, why: status ? 'other' : 'network', detail: 'status' }));
            return { ok: list.length - failures.length, failed: failures.length, bytes: 1, failures };
          }),
        },
        overrides || {},
      ),
    );
  }

  /**
   * Run, and return what `finish` was handed.
   *
   * @param {Object} d
   * @returns {Promise<Object>}
   */
  async function extrasOf(d) {
    const o = options();
    await runAndSettle(d, o);
    await vi.waitFor(() => expect(o.finish).toHaveBeenCalledTimes(1));
    return o.finish.mock.calls[0][2];
  }

  it('reads a run where everything landed as complete', async () => {
    const extras = await extrasOf(counted([], null));

    expect(extras.parts).toEqual({
      bulletin: { ok: 1, failed: 0 },
      tours: { ok: 1, failed: 0 },
      boundaries: { ok: 1, failed: 0 },
      map: { ok: 3, failed: 0 },
    });
    expect(areaOutcome(extras.parts)).toBe('complete');
    expect(extras.retryable).toBe(false);
  });

  it('counts one failed tour to the tours: usable', async () => {
    const extras = await extrasOf(counted([TOUR], 503));

    expect(extras.parts.tours).toEqual({ ok: 0, failed: 1 });
    expect(areaOutcome(extras.parts)).toBe('usable');
    expect(extras.retryable).toBe(true);
  });

  it('counts one failed area tile to the map: unusable', async () => {
    const extras = await extrasOf(counted(['/tile/2'], 503));

    expect(extras.parts.map).toEqual({ ok: 2, failed: 1 });
    expect(areaOutcome(extras.parts)).toBe('unusable');
  });

  it('counts a failed sprite to the map: unusable', async () => {
    const extras = await extrasOf(counted([SPRITE], 503));

    expect(areaOutcome(extras.parts)).toBe('unusable');
  });

  it('counts a failed boundaries feed to the boundaries: usable', async () => {
    const extras = await extrasOf(counted([BOUNDARIES], 503));

    expect(extras.parts.boundaries).toEqual({ ok: 0, failed: 1 });
    expect(areaOutcome(extras.parts)).toBe('usable');
  });

  it('never marks a 404 as one a retry can mend', async () => {
    const extras = await extrasOf(counted([TOUR], 404));

    expect(areaOutcome(extras.parts)).toBe('usable');
    expect(extras.retryable).toBe(false);
  });

  it('names what failed for good, and only that (SNOW-1583 review)', async () => {
    // A 404 tour is `gone`, which a background sync then leaves alone; a
    // 503 one is not: a retry may mend it.
    expect((await extrasOf(counted([TOUR], 404))).gone).toEqual([TOUR]);
    expect((await extrasOf(counted([TOUR], 503))).gone).toEqual([]);
  });

  it("adds the plan's own counts: an overlay feed and a failed planning request", async () => {
    const d = counted([], null, {
      contentUrls: vi.fn(async () => ({
        entries: [{ url: '/bulletin/1', part: 'bulletin' }],
        short: true,
        counts: { reports: { ok: 0, failed: 1 }, trips: { ok: 0, failed: 1 } },
        kinds: ['server'],
      })),
    });

    const extras = await extrasOf(d);

    expect(extras.parts.reports).toEqual({ ok: 0, failed: 1 });
    expect(extras.parts.trips).toEqual({ ok: 0, failed: 1 });
    expect(areaOutcome(extras.parts)).toBe('usable');
    expect(extras.retryable).toBe(true);
  });

  it('counts what a stopped run never reached as stopped, which a retry mends', async () => {
    const d = counted([], null, {
      warmCache: vi.fn(async (_list, opts) => {
        // Only the content and the boundaries feed landed before the stop.
        opts.onProgress(3, 7, [0, 1, 2], 1);
        return { ok: 3, failed: 0, bytes: 1, cancelled: true };
      }),
    });

    const extras = await extrasOf(d);

    expect(extras.parts.bulletin).toEqual({ ok: 1, failed: 0 });
    expect(extras.parts.map).toEqual({ ok: 0, failed: 3 });
    expect(areaOutcome(extras.parts)).toBe('unusable');
    expect(extras.retryable).toBe(true);
  });

  it('reads a run with no worker as unusable, and retryable', async () => {
    const extras = await extrasOf(counted([], null, { warmCache: vi.fn(() => null) }));

    expect(areaOutcome(extras.parts)).toBe('unusable');
    expect(extras.retryable).toBe(true);
  });

  it('counts a repair to the part it is given', async () => {
    const d = deps({
      warmCache: vi.fn(async () => ({
        ok: 1,
        failed: 1,
        bytes: 1,
        failures: [{ url: '/b', status: 503, why: 'other', detail: 'status' }],
      })),
    });
    const o = {
      areaId: 'region-CH-1',
      urls: ['/a', '/b'],
      part: 'bulletin',
      paint: vi.fn(),
      finish: vi.fn(async () => {}),
    };

    await self.pwaBasemapDownloadRunner.repair(d, o);
    await vi.waitFor(() => expect(o.finish).toHaveBeenCalledTimes(1));

    expect(o.finish.mock.calls[0][1].parts).toEqual({ bulletin: { ok: 1, failed: 1 } });
    expect(o.finish.mock.calls[0][1].retryable).toBe(true);
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-1473: the Winter map's part past the Swiss border.
 *
 * A run with `deps.beyond` posts the OSM documents and tiles, the relief
 * tiles and the contour tiles after the grid, each once, with each relief
 * tile's second source and the contour tiles' empty answers kept, and
 * stores the part on the primary map with the cells that fell back.
 * -------------------------------------------------------------------- */
describe('the part past the border (SNOW-1473)', () => {
  const PART = {
    osm: { template: 'https://ofm/b1/{z}/{x}/{y}.pbf', deps: ['https://ofm/style', 'https://ofm/planet'] },
    relief: { primary: 'https://dem/{z}/{x}/{y}.png', fallback: 'https://aws/{z}/{x}/{y}.png' },
    contours: true,
    overview: { osmBand: [0, 7], reliefBand: [6, 7] },
  };
  const PLANNED = {
    osm: ['https://ofm/b1/12/1/1.pbf', 'https://ofm/b1/12/2/1.pbf'],
    relief: [
      { url: 'https://dem/12/1/1.png', fallback: 'https://aws/12/1/1.png', cell: '12/1/1' },
      { url: 'https://dem/12/2/1.png', fallback: 'https://aws/12/2/1.png', cell: '12/2/1' },
    ],
    // The first is a relief tile too: posted once.
    contours: ['https://dem/12/1/1.png', 'https://dem/12/0/1.png'],
    deps: ['https://ofm/style', 'https://ofm/planet'],
  };

  /** The fake core with the beyond helpers the runner reads. */
  function beyondCore(overrides) {
    return {
      ...deps().core(),
      BEYOND_GATE: [[5, 43.7]],
      DOWNLOAD_DOCUMENTS_MB: 2,
      WORST_CASE_BYTES_PER_TILE: 50 * 1024,
      beyondAreaUrls: vi.fn(() => PLANNED),
      beyondDownloadPerCell: (place) => (place === 'outside' ? 1024 * 1024 : 2 * 1024 * 1024),
      beyondScaledMb: (count) => Math.ceil(count),
      ...(overrides || {}),
    };
  }

  /** A deps bundle on the Winter map with the part. */
  function withBeyond(overrides) {
    const core = beyondCore();
    return deps(
      Object.assign(
        {
          core: vi.fn(() => core),
          basemapKey: vi.fn(() => 'swisstopo_winter'),
          beyond: vi.fn(() => PART),
          beyondExtent: vi.fn(() => [['extent']]),
          beyondPlace: vi.fn(() => 'outside'),
          warmCache: vi.fn(async (list) => ({ ok: list.length, failed: 0, bytes: 1024, fellBack: [] })),
        },
        overrides || {},
      ),
    );
  }

  it('posts each url once, after the grid, with second sources and empty answers kept', async () => {
    const d = withBeyond();

    await runAndSettle(d, options());

    const [urls, opts] = d.warmCache.mock.calls[0];
    expect(urls).toEqual([
      '/api/feed',
      '/tile/1',
      '/tile/2',
      'https://ofm/style',
      'https://ofm/planet',
      'https://ofm/b1/12/1/1.pbf',
      'https://ofm/b1/12/2/1.pbf',
      'https://dem/12/1/1.png',
      'https://dem/12/2/1.png',
      'https://dem/12/0/1.png',
    ]);
    expect(opts.fallbacks).toEqual({
      'https://dem/12/1/1.png': 'https://aws/12/1/1.png',
      'https://dem/12/2/1.png': 'https://aws/12/2/1.png',
    });
    expect(opts.storeEmpty).toEqual(PLANNED.contours);
    expect(d.progressGrid).toHaveBeenCalledWith(expect.anything(), 1);
    expect(d.core().beyondAreaUrls).toHaveBeenCalledWith(PART, expect.anything(), [['extent']], [[5, 43.7]]);
  });

  it('stores the part on the primary map, with the cells that fell back', async () => {
    const d = withBeyond({
      warmCache: vi.fn(async (list) => ({ ok: list.length, failed: 0, fellBack: ['https://dem/12/2/1.png'] })),
    });
    const o = options();

    await runAndSettle(d, o);

    const [primary] = o.finish.mock.calls[0][2].basemaps;
    expect(primary.key).toBe('swisstopo_winter');
    expect(primary.beyond).toEqual({
      osm: PART.osm,
      relief: { primary: PART.relief.primary, fallback: PART.relief.fallback, fallbackCells: ['12/2/1'] },
      contours: true,
      overview: PART.overview,
    });
  });

  it('counts a failed url past the border to the map, which is then unusable', async () => {
    const d = withBeyond({
      warmCache: vi.fn(async (list) => ({
        ok: list.length - 1,
        failed: 1,
        failures: [{ url: 'https://dem/12/0/1.png', status: 503, why: 'other', detail: 'status' }],
      })),
    });
    const o = options();

    await runAndSettle(d, o);

    const { parts } = o.finish.mock.calls[0][2];
    expect(parts.map.failed).toBe(1);
    expect(areaOutcome(parts)).toBe('unusable');
  });

  it('prices the part with the map, the Swiss tiles cheap past the border', async () => {
    const d = withBeyond();

    await runAndSettle(d, options({ mb: 12, count: 10 }));

    // 10 cells at the stub's 1 MB a cell outside, plus the documents.
    expect(d.planBudget).toHaveBeenCalledWith('region:ch-4115', 12);
  });

  it('adds the overview past the border to the pre-flights while it is not held', async () => {
    const d = withBeyond({ beyondOverviewMb: vi.fn(() => 19) });

    await runAndSettle(d, options({ mb: 12, count: 10 }));

    expect(d.fitsQuota).toHaveBeenCalledWith(31);
    expect(d.planBudget).toHaveBeenCalledWith('region:ch-4115', 31);
  });

  it("stamps the primary map with what the run knew of the part past the border", async () => {
    const stamp = { flag: true, active: 'openfreemap_liberty' };
    const d = withBeyond({ beyond: vi.fn(() => null), beyondStamp: vi.fn(() => stamp) });
    const o = options();

    await runAndSettle(d, o);

    const [primary] = o.finish.mock.calls[0][2].basemaps;
    expect(primary.beyondChecked).toEqual(stamp);
    expect(primary.beyond).toBeUndefined();
  });

  it('logs both overviews as one base-layer stage, their counts summed', async () => {
    const swiss = { areaId: 'base-swisstopo_winter', basemapKey: 'swisstopo_winter', bbox: [0, 0, 1, 1], urls: ['/base/1'] };
    const past = {
      areaId: 'base-swisstopo_winter-beyond',
      basemapKey: 'swisstopo_winter-beyond',
      bbox: [5, 43.7, 16.6, 48.3],
      urls: ['https://ofm/b1/7/66/45.pbf', 'https://dem/7/66/45.png'],
      fallbacks: {},
    };
    const held = { open: vi.fn(), stage: vi.fn(async () => {}), release: vi.fn() };
    const runLog = {
      open: () => {},
      stage: async () => {},
      exit: async () => {},
      end: async () => {},
      hold: vi.fn(() => held),
    };
    const d = withBeyond({
      runLog,
      baseLayer: vi.fn(async () => swiss),
      beyondBaseLayer: vi.fn(async () => past),
      finishBaseLayer: vi.fn(async () => {}),
    });
    const o = options();

    await runAndSettle(d, o);
    await vi.waitFor(() => expect(held.release).toHaveBeenCalledTimes(1));

    expect(held.open.mock.calls.filter(([name]) => name === 'base-layer')).toHaveLength(1);
    const staged = held.stage.mock.calls.filter(([name]) => name === 'base-layer');
    expect(staged).toHaveLength(1);
    expect(staged[0][1]).toEqual(expect.objectContaining({ planned: 3, ok: 3, failed: 0 }));
  });

  it("tops up the overview past the border into its own bucket, counted with the base layer", async () => {
    const plan = {
      areaId: 'base-swisstopo_winter-beyond',
      basemapKey: 'swisstopo_winter-beyond',
      bbox: [5, 43.7, 16.6, 48.3],
      urls: ['https://ofm/b1/7/66/45.pbf', 'https://dem/7/66/45.png'],
      fallbacks: { 'https://dem/7/66/45.png': 'https://aws/7/66/45.png' },
    };
    const d = withBeyond({
      baseLayer: vi.fn(async () => null),
      beyondBaseLayer: vi.fn(async () => plan),
      finishBaseLayer: vi.fn(async () => {}),
      warmCache: vi.fn(async (list, opts) =>
        opts.areaId === plan.areaId
          ? { ok: 1, failed: 1, failures: [{ url: 'https://dem/7/66/45.png', status: 503, why: 'other', detail: 'status' }] }
          : { ok: list.length, failed: 0, fellBack: [] },
      ),
    });
    const o = options();

    await runAndSettle(d, o);

    expect(d.beyondBaseLayer).toHaveBeenCalledWith(expect.objectContaining({ osm: PART.osm }));
    const overview = d.warmCache.mock.calls.find(([, opts]) => opts.areaId === plan.areaId);
    expect(overview[0]).toEqual(plan.urls);
    expect(overview[1].fallbacks).toEqual(plan.fallbacks);
    expect(d.finishBaseLayer).toHaveBeenCalledWith(expect.anything(), plan);
    const { parts } = o.finish.mock.calls[0][2];
    expect(parts.base).toEqual({ ok: 1, failed: 1 });
    expect(areaOutcome(parts)).toBe('unusable');
  });

  it('changes nothing for a run without the part', async () => {
    const d = deps({ beyond: vi.fn(() => null) });
    const o = options();

    await runAndSettle(d, o);

    const [urls, opts] = d.warmCache.mock.calls[0];
    expect(urls).toEqual(['/api/feed', '/tile/1', '/tile/2']);
    expect('fallbacks' in opts).toBe(false);
    expect('storeEmpty' in opts).toBe(false);
    expect('beyond' in o.finish.mock.calls[0][2].basemaps[0]).toBe(false);
  });

  it('passes second sources through a repair, and hands back what fell back', async () => {
    const d = deps({
      warmCache: vi.fn(async () => ({ ok: 1, failed: 0, fellBack: ['https://dem/12/1/1.png'] })),
    });
    const finish = vi.fn(async () => {});
    await self.pwaBasemapDownloadRunner.repair(d, {
      areaId: 'region-FR-7401',
      urls: ['https://dem/12/1/1.png'],
      fallbacks: { 'https://dem/12/1/1.png': 'https://aws/12/1/1.png' },
      storeEmpty: ['https://dem/12/1/1.png'],
      paint: vi.fn(),
      finish,
    });
    await new Promise((resolve) => setTimeout(resolve, 0));

    const opts = d.warmCache.mock.calls[0][1];
    expect(opts.fallbacks).toEqual({ 'https://dem/12/1/1.png': 'https://aws/12/1/1.png' });
    expect(opts.storeEmpty).toEqual(['https://dem/12/1/1.png']);
    expect(finish.mock.calls[0][1].fellBack).toEqual(['https://dem/12/1/1.png']);
  });
});
