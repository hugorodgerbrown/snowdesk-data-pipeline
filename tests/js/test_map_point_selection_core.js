/*
 * tests/js/test_map_point_selection_core.js — which pins and weather
 * symbols are lit and which dimmed while one's sheet is open
 * (static/js/map_point_selection_core.js, design rule 8, 4 Dec 2026).
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_point_selection_core.js';

const core = self.pwaMapPointSelectionCore;
const layer = (id) => core.LAYERS.find((entry) => entry.id === id);

describe('selectionFor', () => {
  it('lights an open resort on the resort layers and dims every saved pin', () => {
    const place = { kind: 'resort', id: 'zermatt' };
    expect(core.selectionFor(layer('resorts-pin'), place, null)).toEqual({ key: 'id', value: 'zermatt' });
    expect(core.selectionFor(layer('resorts-label'), place, null)).toEqual({ key: 'id', value: 'zermatt' });
    expect(core.selectionFor(layer('favourites-pin'), place, null)).toEqual({});
    expect(core.selectionFor(layer('favourites-label'), place, null)).toEqual({});
  });

  it('lights a saved pin by uuid and a saved place by short id, dimming the resorts', () => {
    expect(core.selectionFor(layer('favourites-pin'), { kind: 'favourite', id: 'u-1' }, null))
      .toEqual({ key: 'uuid', value: 'u-1' });
    expect(core.selectionFor(layer('favourites-pin'), { kind: 'place', id: 'p-1' }, null))
      .toEqual({ key: 'short_id', value: 'p-1' });
    expect(core.selectionFor(layer('resorts-pin'), { kind: 'place', id: 'p-1' }, null)).toEqual({});
  });

  it('leaves the weather symbols alone while a pin is open, and the pins while a symbol is', () => {
    expect(core.selectionFor(layer('weather-point'), { kind: 'resort', id: 'zermatt' }, null)).toBeNull();
    expect(core.selectionFor(layer('resorts-pin'), null, { shortId: 'w-1' })).toBeNull();
    expect(core.selectionFor(layer('weather-point'), null, { shortId: 'w-1' }))
      .toEqual({ key: 'short_id', value: 'w-1' });
  });

  it('dims nothing for the reader\'s own position, or with nothing open', () => {
    for (const entry of core.LAYERS) {
      expect(core.selectionFor(entry, { kind: 'location', id: 'here' }, null)).toBeNull();
      expect(core.selectionFor(entry, null, null)).toBeNull();
    }
  });
});
