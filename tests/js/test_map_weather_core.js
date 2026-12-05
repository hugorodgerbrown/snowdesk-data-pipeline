/*
 * tests/js/test_map_weather_core.js — Vitest unit tests for
 * static/js/map_weather_core.js (SNOW-761).
 *
 * `installWeatherLayer` in map.js needs a real MapLibre `map`, so it is not
 * unit-tested here — these cover the three pure transforms the overlay
 * rests on:
 *
 *   - the projection's `icon`, which is the day's served filename
 *     (SNOW-1343 — the code → icon table is the server's alone now), with
 *     a neutral fallback for a day served without one;
 *   - `formatTemp`, the day's max temperature as the symbol's caption;
 *   - the elevation trio — `formatElevation`, `formatElevationBreak` and
 *     `elevationMarkFor` — which have to agree on emptiness, because the
 *     layer renders all three as fixed `format` sections;
 *   - `collapseToLowest`, the cluster-to-the-valley-station transform that
 *     MapLibre's own `clusterProperties` cannot express, having min/max but
 *     no argmin.
 *
 * `map_weather_core.js` is a plain browser IIFE that assigns a frozen
 * `window.pwaWeatherCore` — importing it for side effects is enough.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_weather_core.js';

const core = window.pwaWeatherCore;

function makeFeature(
  days,
  { lon = 7.4, lat = 46.1, elevation = 1500, id = 1, resort = null } = {},
) {
  return {
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [lon, lat] },
    properties: {
      short_id: id,
      name: 'Station',
      elevation_m: elevation,
      // The feed names the resort a point is the pin of, "" for any other.
      resort_id: resort ? resort.toLowerCase() : '',
      resort_name: resort || '',
      days,
    },
  };
}

describe('formatTemp', () => {
  it('rounds to a whole degree', () => {
    expect(core.formatTemp(4.4)).toBe('4°');
    expect(core.formatTemp(-3.2)).toBe('-3°');
  });

  it('renders zero degrees as 0°, not as nothing', () => {
    // `0` is falsy, so a truthiness check here would silently drop the
    // reading on exactly the day a skier cares most about.
    expect(core.formatTemp(0)).toBe('0°');
  });

  it('returns an empty caption when there is no finite reading', () => {
    // The symbol still draws; only the caption goes. A stray character
    // under an icon would read as a rendering fault.
    expect(core.formatTemp(null)).toBe('');
    expect(core.formatTemp(undefined)).toBe('');
    expect(core.formatTemp(NaN)).toBe('');
  });

  it('does not carry the station elevation', () => {
    // The label used to be "4°\n3328 m". Every marker carrying its own
    // height made the map unreadable at any density, so elevation went —
    // it earns its place on a resort page showing three points at three
    // heights, not here. It still drives the cluster collapse.
    expect(core.formatTemp(4)).not.toContain('m');
    expect(core.formatLabel).toBeUndefined();
  });
});

describe('the elevation trio', () => {
  it('formats a rounded metre value', () => {
    expect(core.formatElevation(3328)).toBe('3328 m');
    expect(core.formatElevation(1500.6)).toBe('1501 m');
  });

  it('carries the row break and the mark alongside a real elevation', () => {
    expect(core.formatElevationBreak(3328)).toBe('\n');
    expect(core.elevationMarkFor(3328)).toBe(core.ELEVATION_MARK_ID);
  });

  it('goes empty together when the elevation is unresolved', () => {
    // THE POINT OF THE TRIO. A `format` expression is fixed at style time,
    // so all three sections render for every symbol and the only lever is
    // what each one contains. If the break survived an absent elevation
    // the chip would render a blank second row and sit off its own point;
    // if the mark survived it, a stray glyph would land on row one.
    for (const missing of [null, undefined, NaN]) {
      expect(core.formatElevation(missing)).toBe('');
      expect(core.formatElevationBreak(missing)).toBe('');
      expect(core.elevationMarkFor(missing)).toBe('');
    }
  });

  it('treats sea level as a real elevation, not as absent', () => {
    // `0` is falsy. A truthiness check here would drop the row for a
    // coastal station and keep it for every other one.
    expect(core.formatElevation(0)).toBe('0 m');
    expect(core.formatElevationBreak(0)).toBe('\n');
    expect(core.elevationMarkFor(0)).toBe(core.ELEVATION_MARK_ID);
  });
});

describe('projectFeatureForDate', () => {
  it('projects the day entry onto flat icon and label properties', () => {
    const feature = makeFeature({ '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 4 } }, { elevation: 3328 });

    const projected = core.projectFeatureForDate(feature, '2026-08-30');

    expect(projected.properties.icon).toBe('light_snow.svg');
    expect(projected.properties.label_temp).toBe('4°');
    expect(projected.properties.label_break).toBe('\n');
    expect(projected.properties.elev_mark).toBe(core.ELEVATION_MARK_ID);
    expect(projected.properties.label_elev).toBe('3328 m');
  });

  it('takes the icon the feed serves, not one derived from the code', () => {
    // SNOW-1343: the server names the file. A code that would once have
    // resolved to light snow draws whatever icon the day carries.
    const feature = makeFeature({ '2026-08-30': { code: 71, icon: 'heavy_snow.svg', tmax: 4 } });

    expect(core.projectFeatureForDate(feature, '2026-08-30').properties.icon)
      .toBe('heavy_snow.svg');
    expect(core.iconForCode).toBeUndefined();
  });

  it('falls back to cloudy for a day served without an icon', () => {
    for (const day of [{ code: 71, tmax: 4 }, { code: 71, icon: '', tmax: 4 }, { tmax: 4 }]) {
      const feature = makeFeature({ '2026-08-30': day });
      expect(core.projectFeatureForDate(feature, '2026-08-30').properties.icon)
        .toBe('cloudy.svg');
    }
  });

  it('projects an empty elevation row when the station has no height', () => {
    const feature = makeFeature(
      { '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 4 } }, { elevation: null },
    );

    const projected = core.projectFeatureForDate(feature, '2026-08-30');

    expect(projected.properties.label_temp).toBe('4°');
    expect(projected.properties.label_break).toBe('');
    expect(projected.properties.elev_mark).toBe('');
    expect(projected.properties.label_elev).toBe('');
  });

  it('projects an empty icon when the feature has no entry for the date', () => {
    // The layer filters on icon !== '', so this feature draws nothing at
    // all rather than an empty symbol reserving a collision box.
    const feature = makeFeature({ '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 4 } });

    const projected = core.projectFeatureForDate(feature, '2026-09-30');

    expect(projected.properties.icon).toBe('');
    expect(projected.properties.label_temp).toBe('');
    // The whole label goes with the day, elevation row included — the
    // station's height is not news on a date it has no reading for.
    expect(projected.properties.label_break).toBe('');
    expect(projected.properties.elev_mark).toBe('');
    expect(projected.properties.label_elev).toBe('');
  });

  it('does not mutate the input feature', () => {
    const feature = makeFeature({ '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 4 } });

    core.projectFeatureForDate(feature, '2026-08-30');

    expect(feature.properties.icon).toBeUndefined();
  });

  it('keeps the other properties and the geometry', () => {
    const feature = makeFeature({ '2026-08-30': { code: 0, icon: 'clear-day.svg', tmax: 1 } }, { id: 42 });

    const projected = core.projectFeatureForDate(feature, '2026-08-30');

    expect(projected.properties.short_id).toBe(42);
    expect(projected.geometry).toEqual(feature.geometry);
  });
});

describe('projectFeatureCollectionForDate', () => {
  it('projects every feature and returns a FeatureCollection', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({ '2026-08-30': { code: 0, icon: 'clear-day.svg', tmax: 6 } }, { id: 1 }),
        makeFeature({ '2026-08-30': { code: 73, icon: 'moderate_snow.svg', tmax: -2 } }, { id: 2 }),
      ],
    };

    const projected = core.projectFeatureCollectionForDate(fc, '2026-08-30');

    expect(projected.type).toBe('FeatureCollection');
    expect(projected.features.map((f) => f.properties.icon)).toEqual([
      'clear-day.svg',
      'moderate_snow.svg',
    ]);
  });

  it('returns an empty collection for a null payload', () => {
    expect(core.projectFeatureCollectionForDate(null, '2026-08-30')).toEqual({
      type: 'FeatureCollection',
      features: [],
    });
  });
});

describe('forecastWindowDates / isDateInForecastWindow', () => {
  const fc = {
    type: 'FeatureCollection',
    features: [
      makeFeature({ '2026-08-31': { code: 0, icon: 'clear-day.svg', tmax: 1 }, '2026-08-30': { code: 0, icon: 'clear-day.svg', tmax: 1 } }),
      makeFeature({ '2026-09-01': { code: 0, icon: 'clear-day.svg', tmax: 1 }, '2026-08-30': { code: 0, icon: 'clear-day.svg', tmax: 1 } }),
    ],
  };

  it('returns the sorted, deduplicated union across every feature', () => {
    expect(core.forecastWindowDates(fc)).toEqual([
      '2026-08-30',
      '2026-08-31',
      '2026-09-01',
    ]);
  });

  it('returns an empty window for a null payload', () => {
    expect(core.forecastWindowDates(null)).toEqual([]);
  });

  it('answers membership against that window', () => {
    expect(core.isDateInForecastWindow('2026-08-31', fc)).toBe(true);
    expect(core.isDateInForecastWindow('2026-02-14', fc)).toBe(false);
  });
});

describe('iconFilenamesForPayload', () => {
  it('returns the sorted set of icons the payload actually needs', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({ '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 1 }, '2026-08-31': { code: 0, icon: 'clear-day.svg', tmax: 2 } }),
        makeFeature({ '2026-08-30': { code: 71, icon: 'light_snow.svg', tmax: 1 } }),
      ],
    };

    expect(core.iconFilenamesForPayload(fc)).toEqual([
      'clear-day.svg',
      'light_snow.svg',
    ]);
  });

  it('counts the fallback for a day served without an icon', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [makeFeature({ '2026-08-30': { code: 71, tmax: 1 } })],
    };

    expect(core.iconFilenamesForPayload(fc)).toEqual(['cloudy.svg']);
  });

  it('returns an empty set for a null payload', () => {
    expect(core.iconFilenamesForPayload(null)).toEqual([]);
  });
});

describe('collapseToLowest', () => {
  it('keeps the lowest station of an overlapping pair', () => {
    // The valley station is the one a reader recognises, and its freezing
    // level is the one that decides whether it is raining where they parked.
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.4, lat: 46.1, elevation: 3328, id: 'peak' }),
        makeFeature({}, { lon: 7.41, lat: 46.1, elevation: 1500, id: 'village' }),
      ],
    };

    const collapsed = core.collapseToLowest(fc, 0.1);

    expect(collapsed.features).toHaveLength(1);
    expect(collapsed.features[0].properties.short_id).toBe('village');
  });

  it('keeps the lowest whichever order the members arrive in', () => {
    const low = makeFeature({}, { lon: 7.4, lat: 46.1, elevation: 800, id: 'low' });
    const high = makeFeature({}, { lon: 7.41, lat: 46.1, elevation: 2600, id: 'high' });

    for (const features of [[low, high], [high, low]]) {
      const collapsed = core.collapseToLowest(
        { type: 'FeatureCollection', features },
        0.1,
      );
      expect(collapsed.features[0].properties.short_id).toBe('low');
    }
  });

  it("keeps a resort's point over a lower point that is not a resort's", () => {
    // Zoomed out, Zermatt's own weather must not vanish behind an unnamed
    // region centroid lower down the valley.
    const centroid = makeFeature({}, { lon: 7.8, lat: 46.2, elevation: 1100, id: 'centroid' });
    const zermatt = makeFeature({}, {
      lon: 7.75, lat: 46.02, elevation: 1620, id: 'zermatt', resort: 'Zermatt',
    });

    for (const features of [[centroid, zermatt], [zermatt, centroid]]) {
      const collapsed = core.collapseToLowest(
        { type: 'FeatureCollection', features },
        0.3,
      );
      expect(collapsed.features.map((f) => f.properties.short_id)).toEqual(['zermatt']);
    }
  });

  it('keeps a point with a reading for the day over a resort without one', () => {
    // The layer drops a point with no reading, so a winner without one
    // would blank the whole cluster.
    const DATE = '2026-12-05';
    const centroid = makeFeature(
      { [DATE]: { code: 3, icon: 'cloudy.svg', tmax: 2 } },
      { lon: 7.8, lat: 46.2, elevation: 1100, id: 'centroid' },
    );
    const zermatt = makeFeature({}, {
      lon: 7.75, lat: 46.02, elevation: 1620, id: 'zermatt', resort: 'Zermatt',
    });

    for (const features of [[centroid, zermatt], [zermatt, centroid]]) {
      const collapsed = core.collapseToLowest(
        { type: 'FeatureCollection', features },
        0.3,
        DATE,
      );
      expect(collapsed.features.map((f) => f.properties.short_id)).toEqual(['centroid']);
    }
  });

  it("keeps the lowest of two resorts' points", () => {
    const high = makeFeature({}, { lon: 7.4, lat: 46.1, elevation: 2000, id: 'high', resort: 'High' });
    const low = makeFeature({}, { lon: 7.41, lat: 46.1, elevation: 1200, id: 'low', resort: 'Low' });

    const collapsed = core.collapseToLowest(
      { type: 'FeatureCollection', features: [high, low] },
      0.1,
    );

    expect(collapsed.features[0].properties.short_id).toBe('low');
  });

  it('keeps stations further apart than the radius separate', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.4, lat: 46.1, elevation: 3328, id: 'a' }),
        makeFeature({}, { lon: 9.9, lat: 46.1, elevation: 1500, id: 'b' }),
      ],
    };

    const collapsed = core.collapseToLowest(fc, 0.1);

    expect(collapsed.features.map((f) => f.properties.short_id)).toEqual(['a', 'b']);
  });

  it('sorts a station with no resolved elevation as infinitely high', () => {
    // Missing data must not beat a height we actually know — otherwise the
    // cluster collapses onto the one pin that cannot label itself.
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.4, lat: 46.1, elevation: null, id: 'unknown' }),
        makeFeature({}, { lon: 7.41, lat: 46.1, elevation: 3328, id: 'known' }),
      ],
    };

    const collapsed = core.collapseToLowest(fc, 0.1);

    expect(collapsed.features[0].properties.short_id).toBe('known');
  });

  it('returns every feature when the radius is zero or negative', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.4, lat: 46.1, id: 'a' }),
        makeFeature({}, { lon: 7.4001, lat: 46.1, id: 'b' }),
      ],
    };

    expect(core.collapseToLowest(fc, 0).features).toHaveLength(2);
    expect(core.collapseToLowest(fc, -1).features).toHaveLength(2);
  });

  it('does not mutate the input collection', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.4, lat: 46.1, elevation: 3328, id: 'a' }),
        makeFeature({}, { lon: 7.41, lat: 46.1, elevation: 1500, id: 'b' }),
      ],
    };

    core.collapseToLowest(fc, 0.1);

    expect(fc.features).toHaveLength(2);
  });

  it('returns an empty collection for a null payload', () => {
    expect(core.collapseToLowest(null, 0.1)).toEqual({
      type: 'FeatureCollection',
      features: [],
    });
  });
});

describe('markResortPins', () => {
  const pin = (lon, lat) => ({
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [lon, lat] },
    properties: { id: 'arolla', name: 'Arolla' },
  });

  it('flags a station standing on a resort pin and no other', () => {
    // The village station and the resort pin are one Location, so they
    // share a coordinate exactly; the station up the valley does not.
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.48194, lat: 46.02404, id: 'village' }),
        makeFeature({}, { lon: 7.4801, lat: 46.0410, id: 'valley' }),
      ],
    };

    const marked = core.markResortPins(fc, {
      type: 'FeatureCollection',
      features: [pin(7.48194, 46.02404)],
    });

    expect(marked.features.map((f) => f.properties.at_resort)).toEqual([true, false]);
    expect(marked.features[0].properties.resort_id).toBe('arolla');
    expect(marked.features[0].properties.resort_name).toBe('Arolla');
    expect(marked.features[1].properties.resort_id).toBe('');
  });

  it("leads the second row with the resort's name and drops the mountain mark", () => {
    const DATE = '2026-10-21';
    const day = { [DATE]: { code: 71, icon: 'light_snow.svg', tmax: 5 } };
    const fc = core.projectFeatureCollectionForDate({
      type: 'FeatureCollection',
      features: [
        makeFeature(day, { lon: 7.48194, lat: 46.02404, elevation: 1984, id: 'village' }),
        makeFeature(day, { lon: 7.4801, lat: 46.0410, elevation: 2030, id: 'valley' }),
      ],
    }, DATE);

    const marked = core.markResortPins(fc, {
      type: 'FeatureCollection',
      features: [pin(7.48194, 46.02404)],
    });

    const [village, valley] = marked.features.map((f) => f.properties);
    expect([village.label_break, village.label_name, village.elev_mark, village.label_elev])
      .toEqual(['\n', 'Arolla ·', '', '1984 m']);
    expect(valley.label_name).toBe('');
    expect(valley.elev_mark).not.toBe('');
    expect(valley.label_elev).toBe('2030 m');
  });

  it('gives a resort with no elevation a row of its name alone', () => {
    const DATE = '2026-10-21';
    const fc = core.projectFeatureCollectionForDate({
      type: 'FeatureCollection',
      features: [makeFeature({ [DATE]: { code: 71, icon: 'light_snow.svg', tmax: 5 } }, {
        lon: 7.48194, lat: 46.02404, elevation: null,
      })],
    }, DATE);

    const [village] = core.markResortPins(fc, {
      type: 'FeatureCollection',
      features: [pin(7.48194, 46.02404)],
    }).features.map((f) => f.properties);

    expect([village.label_break, village.label_name, village.elev_mark, village.label_elev])
      .toEqual(['\n', 'Arolla', '', '']);
  });

  it('absorbs float formatting but not a near neighbour', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        makeFeature({}, { lon: 7.481940000001, lat: 46.024039999999, id: 'same' }),
        makeFeature({}, { lon: 7.4820, lat: 46.0241, id: 'next-door' }),
      ],
    };

    const marked = core.markResortPins(fc, {
      type: 'FeatureCollection',
      features: [pin(7.48194, 46.02404)],
    });

    expect(marked.features.map((f) => f.properties.at_resort)).toEqual([true, false]);
  });

  it("names a resort's station whose pin is not drawn, centred on its point", () => {
    // Since SNOW-1504 only saved resorts are drawn, so Zermatt's own
    // weather would otherwise read as an anonymous "4° / 1620 m".
    const DATE = '2026-12-05';
    const fc = core.projectFeatureCollectionForDate({
      type: 'FeatureCollection',
      features: [makeFeature({ [DATE]: { code: 3, icon: 'cloudy.svg', tmax: 4 } }, {
        lon: 7.747, lat: 46.022, elevation: 1620, resort: 'Zermatt',
      })],
    }, DATE);

    const [zermatt] = core.markResortPins(fc, null).features.map((f) => f.properties);

    expect(zermatt.at_resort).toBe(false);
    expect(zermatt.resort_id).toBe('zermatt');
    expect(zermatt.resort_name).toBe('Zermatt');
    expect([zermatt.label_break, zermatt.label_name, zermatt.elev_mark, zermatt.label_elev])
      .toEqual(['\n', 'Zermatt ·', '', '1620 m']);
  });

  it("names a drawn pin's station by the drawn resort", () => {
    const fc = {
      type: 'FeatureCollection',
      features: [makeFeature({}, { lon: 7.48194, lat: 46.02404, resort: 'Arolla' })],
    };

    const marked = core.markResortPins(fc, {
      type: 'FeatureCollection',
      features: [pin(7.48194, 46.02404)],
    });

    expect(marked.features[0].properties.at_resort).toBe(true);
    expect(marked.features[0].properties.resort_id).toBe('arolla');
  });

  it('flags nothing when no resort pins are drawn', () => {
    const fc = { type: 'FeatureCollection', features: [makeFeature({})] };

    const marked = core.markResortPins(fc, null);

    expect(marked.features[0].properties.at_resort).toBe(false);
  });

  it('never mutates its input', () => {
    const feature = makeFeature({});
    const fc = { type: 'FeatureCollection', features: [feature] };

    core.markResortPins(fc, { type: 'FeatureCollection', features: [pin(7.4, 46.1)] });

    expect(feature.properties).not.toHaveProperty('at_resort');
  });
});

describe('readWeatherDeepLink (SNOW-1603)', () => {
  /** Build the json_script element the map view renders. */
  const element = (text) => {
    const el = document.createElement('script');
    el.type = 'application/json';
    el.textContent = text;
    return el;
  };

  it('reads the short id and the point', () => {
    const el = element('{"short_id": "vtPEc23P-_0", "lng": 7.31855, "lat": 46.08009}');
    expect(core.readWeatherDeepLink(el)).toEqual({
      shortId: 'vtPEc23P-_0',
      lngLat: [7.31855, 46.08009],
    });
  });

  it('answers null with no element', () => {
    expect(core.readWeatherDeepLink(null)).toBeNull();
  });

  it('answers null for JSON that does not parse', () => {
    expect(core.readWeatherDeepLink(element('{short_id'))).toBeNull();
  });

  it('answers null for coordinates that are not numbers', () => {
    expect(core.readWeatherDeepLink(element('{"short_id": "x", "lng": "7.3", "lat": 46}'))).toBeNull();
  });

  it('answers null with no short id', () => {
    expect(core.readWeatherDeepLink(element('{"lng": 7.3, "lat": 46}'))).toBeNull();
  });
});
