/*
 * tests/js/test_map_overlay_offline_cache.js — the overlay cache keeps
 * search's summit list for every reader (SNOW-1320).
 *
 * `ski_summits` is public data — SAC's summits and huts, the same for
 * everyone — so, like `weather` and `community_reports`, it is not in
 * PRINCIPAL_SCOPED: a list stored while signed in must read back after a
 * sign-out, and an anonymous one after a sign-in. `favourites` is the
 * contrast that proves the principal check is live in this harness.
 *
 * The real module against an in-memory `window.pwaDb` whose
 * `context().user_id` the test switches. The module defines its global
 * once and non-configurably, so it is imported once for the file.
 */

import { beforeAll, beforeEach, describe, expect, it } from 'vitest';

const SUMMITS = { summits: [{ key: 'rosablanche', name: 'Rosablanche', lon: 7.33, lat: 46.06 }] };
const FAVOURITES = { type: 'FeatureCollection', features: [] };

let userId = '';
const rows = new Map();

beforeAll(async () => {
  window.pwaDb = {
    isResetRequired: () => false,
    context: () => ({ user_id: userId }),
    get: async (_store, key) => rows.get(key),
    put: async (_store, row) => {
      rows.set(row.key, row);
    },
  };
  await import('../../static/js/map_overlay_offline_cache.js');
});

beforeEach(() => {
  rows.clear();
  userId = '';
});

describe('the stored summit list', () => {
  it('is stored with no principal stamp', async () => {
    userId = 'u-1';
    await window.pwaMapOverlayCache.putOverlay('ski_summits', SUMMITS);

    expect(rows.get('ski_summits').principal).toBeUndefined();
  });

  it('reads back for an anonymous reader after a signed-in write', async () => {
    userId = 'u-1';
    await window.pwaMapOverlayCache.putOverlay('ski_summits', SUMMITS);
    userId = '';

    expect(await window.pwaMapOverlayCache.getOverlay('ski_summits')).toEqual(SUMMITS);
  });

  it('reads back for a signed-in reader after an anonymous write', async () => {
    await window.pwaMapOverlayCache.putOverlay('ski_summits', SUMMITS);
    userId = 'u-2';

    expect(await window.pwaMapOverlayCache.getOverlay('ski_summits')).toEqual(SUMMITS);
  });

  it('unlike favourites, which another account never reads', async () => {
    userId = 'u-1';
    await window.pwaMapOverlayCache.putOverlay('favourites', FAVOURITES);
    userId = 'u-2';

    expect(await window.pwaMapOverlayCache.getOverlay('favourites')).toBeNull();
  });
});

describe('readOverlay (SNOW-1418)', () => {
  it('answers an empty reading for nothing cached and for another account', async () => {
    expect(await window.pwaMapOverlayCache.readOverlay('routes')).toEqual({ geojson: null });

    userId = 'u-1';
    await window.pwaMapOverlayCache.putOverlay('routes', FAVOURITES);
    userId = 'u-2';
    expect(await window.pwaMapOverlayCache.readOverlay('routes')).toEqual({ geojson: null });
  });

  it('answers the payload when this reader holds it', async () => {
    await window.pwaMapOverlayCache.putOverlay('community_reports', FAVOURITES);

    expect(await window.pwaMapOverlayCache.readOverlay('community_reports')).toEqual({
      geojson: FAVOURITES,
    });
  });

  it('answers null when the store cannot be read', async () => {
    const get = window.pwaDb.get;
    window.pwaDb.get = async () => {
      throw new Error('closed');
    };
    try {
      expect(await window.pwaMapOverlayCache.readOverlay('routes')).toBeNull();
      expect(await window.pwaMapOverlayCache.getOverlay('routes')).toBeNull();
    } finally {
      window.pwaDb.get = get;
    }
  });
});

describe('the stored trip lines (SNOW-1731)', () => {
  it('are stamped with the reader, and another account never reads them', async () => {
    userId = 'u-1';
    await window.pwaMapOverlayCache.putOverlay('trip_lines', FAVOURITES);

    expect(rows.get('trip_lines').principal).toBeDefined();
    expect(await window.pwaMapOverlayCache.getOverlay('trip_lines')).toEqual(FAVOURITES);
    userId = 'u-2';
    expect(await window.pwaMapOverlayCache.getOverlay('trip_lines')).toBeNull();
  });
});
