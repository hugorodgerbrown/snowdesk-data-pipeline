/*
 * tests/js/test_main_css_intro_short_screen.js — source-text guard for the
 * first-launch intro on a short screen (SNOW-1729). The intro's rules moved
 * from static/css/map.css to src/css/main.css with SNOW-1730, when the
 * phone homepage became the intro too.
 *
 * #map-intro is one fixed screen whose cards clip what overflows them. On
 * a phone on its side (844×390) the headline and the pictures took the
 * height, and a card's line and Show me were cut off with nothing to
 * scroll. Under `@media (max-height: 500px)` the intro's column scrolls up
 * and down and the headline and pictures shrink.
 *
 * A source-text assertion, as test_map_css_help_menu_cap.js is: jsdom
 * does no layout. What is checked is what the fix rests on: the column
 * scrolls, the pictures are shorter and the headline smaller.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const MAIN_CSS = readFileSync(join(process.cwd(), 'src', 'css', 'main.css'), 'utf8');

/** The `@media (max-height: 500px)` block that holds the intro's rules. */
function shortBlock() {
  const at = MAIN_CSS.indexOf('@media (max-height: 500px) {\n  .map-intro-inner {');
  expect(at, 'no short-screen block for the intro').toBeGreaterThan(-1);
  return MAIN_CSS.slice(at, MAIN_CSS.indexOf('\n}', at));
}

/**
 * The body of a rule inside the short-screen block.
 *
 * @param {string} selector
 * @returns {string}
 */
function ruleIn(selector) {
  const block = shortBlock();
  const at = block.indexOf(`${selector} {`);
  expect(at, `no ${selector} rule`).toBeGreaterThan(-1);
  return block.slice(at, block.indexOf('}', at));
}

describe('the intro on a short screen', () => {
  it('is no longer in map.css, which the homepage does not load', () => {
    const mapCss = readFileSync(join(process.cwd(), 'static', 'css', 'map.css'), 'utf8');
    expect(mapCss).not.toMatch(/\.map-intro[\s.{:-]/);
  });

  it('scrolls its column up and down', () => {
    expect(ruleIn('.map-intro-inner')).toMatch(/overflow-y:\s*auto;/);
  });

  it('draws the pictures shorter than on a phone held upright', () => {
    expect(ruleIn('.map-intro-card-art')).toMatch(/aspect-ratio:\s*4 \/ 1;/);
  });

  it('draws a smaller headline, with no auto margin pushing it down', () => {
    const rule = ruleIn('.map-intro-headline');
    expect(rule).toMatch(/font-size:\s*1\.5rem;/);
    expect(rule).not.toMatch(/margin:[^;]*auto/);
  });
});
