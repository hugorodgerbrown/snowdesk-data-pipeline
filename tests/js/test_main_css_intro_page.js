/*
 * tests/js/test_main_css_intro_page.js — source-text guard for the intro
 * as the phone homepage (SNOW-1730), in dark mode and under Lighthouse's
 * accessibility audit.
 *
 * #home-intro carries .map-surface-light itself, so in dark mode
 * `.dark .map-surface-light { color: var(--color-text-1) }` — the same
 * specificity as `.map-intro.map-intro--page`, and earlier in the file —
 * would turn the mark's "Snowdesk", which sets no colour of its own,
 * near-black on the near-black ground. The page-mode rule restates the
 * white ink after it.
 *
 * The dots are buttons; Lighthouse's target-size audit (WCAG 2.5.8)
 * wants each at least 24×24. Each dot's hit area is that size, with the
 * visible pill drawn small by ::before.
 *
 * A source-text assertion, as test_main_css_intro_short_screen.js is:
 * jsdom does no cascade or layout.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const MAIN_CSS = readFileSync(join(process.cwd(), 'src', 'css', 'main.css'), 'utf8');

/**
 * The body of the first top-level rule with this exact selector.
 *
 * @param {string} selector
 * @returns {{at: number, body: string}}
 */
function rule(selector) {
  const at = MAIN_CSS.indexOf(`\n${selector} {`);
  expect(at, `no ${selector} rule`).toBeGreaterThan(-1);
  return { at, body: MAIN_CSS.slice(at, MAIN_CSS.indexOf('\n}', at)) };
}

describe('the intro as the phone homepage, in dark mode', () => {
  it('restates the white ink after .dark .map-surface-light', () => {
    const surface = rule('.dark .map-surface-light');
    expect(surface.body).toMatch(/\n {2}color:\s*var\(--color-text-1\);/);
    const page = rule('.map-intro.map-intro--page');
    expect(page.body).toMatch(/\n {2}color:\s*var\(--color-card\);/);
    expect(page.at).toBeGreaterThan(surface.at);
  });
});

describe('the intro dots', () => {
  it('give each dot a hit area at least 24px square', () => {
    const { body } = rule('.map-intro-dot');
    expect(body).toMatch(/min-width:\s*24px;/);
    expect(body).toMatch(/min-height:\s*24px;/);
    expect(body).toMatch(/justify-content:\s*center;/);
  });

  it('keep the visible pill small', () => {
    const { body } = rule('.map-intro-dot::before');
    expect(body).toMatch(/width:\s*6px;/);
    expect(body).toMatch(/height:\s*6px;/);
  });
});

describe('the installed phone app on the intro homepage', () => {
  const GATE = '@media (max-width: 639.98px) {\n  :root:where([data-app-bar])';

  it('hides the tab bar and its room only inside the app gate', () => {
    const gate = MAIN_CSS.indexOf(GATE);
    expect(gate).toBeGreaterThan(-1);
    const block = MAIN_CSS.slice(gate, MAIN_CSS.indexOf('\n}', gate));
    expect(block).toMatch(/body\.home-intro-page \.app-tabbar \{\s*display:\s*none;/);
    expect(block).toMatch(/body\.home-intro-page \{\s*padding-bottom:\s*0;/);
    // SNOW-1754: the footer, which the bar by subject keeps on other pages.
    expect(block).toMatch(
      /body\.home-intro-page > footer\[data-testid="site-footer"\] \{\s*display:\s*none;/,
    );
    expect(MAIN_CSS.split('body.home-intro-page').length - 1).toBe(3);
  });
});
