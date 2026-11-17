/*
 * tests/js/test_map_css_help_menu_cap.js — source-text guard for the "?"
 * menu's height on a desktop (SNOW-1525).
 *
 * #map-help-menu wears the welcome card's .map-tour-offer, which is
 * anchored bottom-left above the bottom-left stack and has no height of its
 * own. On a desktop the menu grew upward with its rows: at 1280×800 its
 * "Help" title rose under the search pill, and on a short window off the
 * top of the map. From 640px the menu's box now runs from the shelf under
 * the search row down to its usual foot, and the card keeps the bottom-left
 * corner and scrolls inside past that.
 *
 * A source-text assertion, as test_map_css_bottom_left_clearance.js is:
 * jsdom does no layout. What is checked is what the fix rests on: the top
 * is the search row's own figures (the Saved rail hangs from the same
 * shelf), the box is a column that stacks the card at its foot, the card
 * scrolls, and the rule cannot outrank `.map-tour-offer[hidden]`.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const MAP_CSS = readFileSync(join(process.cwd(), 'static', 'css', 'map.css'), 'utf8');

/** The `@media (min-width: 640px)` block that holds the cap. */
function capBlock() {
  const at = MAP_CSS.indexOf('#map-help-menu:not([hidden]) {');
  expect(at, 'no #map-help-menu:not([hidden]) rule').toBeGreaterThan(-1);
  const media = MAP_CSS.lastIndexOf('@media', at);
  expect(MAP_CSS.slice(media, MAP_CSS.indexOf('{', media))).toBe('@media (min-width: 640px) ');
  return MAP_CSS.slice(media, MAP_CSS.indexOf('\n}', at));
}

/**
 * The body of a rule inside the cap block.
 *
 * @param {string} selector
 * @returns {string}
 */
function ruleIn(selector) {
  const block = capBlock();
  const at = block.indexOf(`${selector} {`);
  expect(at, `no ${selector} rule`).toBeGreaterThan(-1);
  return block.slice(at, block.indexOf('}', at));
}

describe('the "?" menu on a desktop', () => {
  it('stops under the search row, as the Saved rail does', () => {
    const top = /top:\s*calc\(env\(safe-area-inset-top, 0px\) \+ 12px \+ var\(--map-control-lg\) \+ 8px\);/;
    expect(ruleIn('#map-help-menu:not([hidden])')).toMatch(top);
    const rail = MAP_CSS.slice(MAP_CSS.indexOf('.map-saved-rail {'));
    expect(rail.slice(0, rail.indexOf('}'))).toMatch(top);
  });

  it('keeps the card at the foot of its box, beside the "?"', () => {
    const box = ruleIn('#map-help-menu:not([hidden])');
    expect(box).toMatch(/display:\s*flex;/);
    expect(box).toMatch(/flex-direction:\s*column;/);
    expect(box).toMatch(/justify-content:\s*flex-end;/);
  });

  it('scrolls its rows inside the card when they do not fit', () => {
    const card = ruleIn('#map-help-menu > .map-tour-offer-card');
    expect(card).toMatch(/max-height:\s*100%;/);
    expect(card).toMatch(/min-height:\s*0;/);
    expect(card).toMatch(/overflow-y:\s*auto;/);
  });

  it('leaves the hidden menu hidden', () => {
    // An id selector setting display would beat .map-tour-offer[hidden].
    expect(capBlock()).not.toMatch(/#map-help-menu \{[^}]*display/);
    expect(MAP_CSS).toMatch(/\.map-tour-offer\[hidden\] \{\s*display: none;/);
  });
});
