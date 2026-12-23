/*
 * tests/js/test_map_routes_overlay_stored_off.js — a stored OFF routes
 * switch is respected (SNOW-1731).
 *
 * Scenario: none — a boot-time read of localStorage, asserted on the
 * bridge's own answers and the fetch count. No browser is needed.
 *
 * SNOW-1731 turned the routes overlay ON by default, so every line is on
 * the map at first boot (test_map_routes_overlay_bridge.js). A user who
 * switched it off must still find it off: the default applies only while
 * nothing is stored. `boot({})` in the slope harness stores the switch
 * OFF, as that user's browser would.
 */

import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';
import { boot, routesFetchCount, teardown } from './_route_slope_harness.js';

beforeAll(async () => {
  await boot({});
});

afterAll(teardown);

describe('a routes switch the user turned off', () => {
  it('stays off at the next boot', () => {
    expect(window.pwaRoutesOverlay.isEnabled()).toBe(false);
    expect(window.pwaRoutesOverlay.isVisible()).toBe(false);
  });

  it('fetches no lines', () => {
    expect(routesFetchCount()).toBe(0);
  });
});
