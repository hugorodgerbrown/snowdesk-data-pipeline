/*
 * tests/js/_route_rail_stub.js — a recording stand-in for
 * `window.pwaRouteRail` (static/js/route_rail.js, SNOW-1018), for the
 * suites that boot map.js.
 *
 * Since SNOW-1018 a tap on a saved route opens rail one and nothing else
 * (SNOW-1095 removed the route detail sheet the rail's menu used to open).
 * These suites test map.js's half of that contract — what it hands over —
 * so they need the rail's surface and not its DOM, which
 * tests/js/test_route_rail.js covers against the real module.
 *
 * Installed BEFORE the bundle boots, the way the page loads route_rail.js
 * ahead of map.js's first tap.
 */

/**
 * Install the stub and return its handle.
 *
 * `state.cursor` is what `cursor()` answers — null unless a suite sets
 * one, which the leg-dimming tests do (SNOW-1017).
 *
 * @returns {{
 *   state: {open: boolean, cursor: ?object,
 *     calls: Array<{feature: object, options: object}>},
 *   element: HTMLElement,
 *   last: function(): ?{feature: object, options: object},
 *   reset: function(): void,
 * }}
 */
export function installRouteRailStub() {
  const state = { open: false, cursor: null, calls: [] };
  const element = document.createElement('section');
  element.id = 'route-rail-stub';
  window.pwaRouteRail = {
    open(feature, options) {
      state.open = true;
      state.calls.push({ feature, options: options || {} });
      return true;
    },
    // Announced as the real rail announces it (route_rail.js
    // `announceRailChanged`), so what map.js does on a close — putting
    // every route back at full strength (2026-11-26) — runs here too.
    close() {
      state.open = false;
      document.dispatchEvent(new CustomEvent('snowdesk:route-rail-changed', { detail: null }));
    },
    isOpen: () => state.open,
    cursor: () => state.cursor,
    element,
  };
  return {
    state,
    element,
    last: () => state.calls.at(-1) || null,
    reset: () => {
      state.open = false;
      state.cursor = null;
      state.calls.length = 0;
    },
  };
}
