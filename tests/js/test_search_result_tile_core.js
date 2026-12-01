/*
 * tests/js/test_search_result_tile_core.js — Vitest unit tests for
 * static/js/search_result_tile_core.js (SNOW-1521).
 *
 * A search row's leading tile names the kind of thing it is. SNOW-1521 gave
 * every kind of content one icon: a dropped pin's row shows the Places
 * placemark, not the star, and a region's row keeps its neutral square with
 * the map glyph and no danger reading (Hugo, 16 Nov 2026).
 *
 * The glyph templates here stand in for the ones
 * public/partials/_map_embed.html renders from the icon partials; each
 * carries a marker attribute so a test can tell which one was cloned.
 *
 * ``search_result_tile_core.js`` is a browser IIFE with no exports —
 * importing it for side effects publishes ``self.pwaSearchResultTileCore``.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/search_result_tile_core.js';

const core = self.pwaSearchResultTileCore;

/**
 * A <template> holding one marked <svg>, as the embed renders.
 *
 * @param {string} glyph The marker the clone will carry.
 * @returns {HTMLTemplateElement}
 */
function glyphTemplate(glyph) {
  const template = document.createElement('template');
  template.innerHTML = `<svg data-glyph="${glyph}"></svg>`;
  return template;
}

describe('resultTile', () => {
  /** @type {{resort: HTMLTemplateElement, region: HTMLTemplateElement, pin: HTMLTemplateElement, place: HTMLTemplateElement}} */
  let templates;

  beforeEach(() => {
    templates = {
      resort: glyphTemplate('resort'),
      region: glyphTemplate('map'),
      pin: glyphTemplate('places-pin'),
      place: glyphTemplate('village'),
    };
  });

  it('gives a listed place the round tile with the village house (SNOW-1608)', () => {
    const tile = core.resultTile({ type: 'place' }, templates);
    expect(tile.className).toBe('search-result-tile search-result-tile--place');
    expect(tile.querySelector('svg').dataset.glyph).toBe('village');
  });

  it('gives a place row the round tile with the Places pin', () => {
    const tile = core.resultTile({ type: 'pin' }, templates);
    expect(tile.className).toBe('search-result-tile search-result-tile--pin');
    expect(tile.getAttribute('aria-hidden')).toBe('true');
    const glyphs = tile.querySelectorAll('svg');
    expect(glyphs).toHaveLength(1);
    expect(glyphs[0].dataset.glyph).toBe('places-pin');
  });

  it('gives a region row the neutral square with the map glyph and no level', () => {
    const tile = core.resultTile({ type: 'region' }, templates);
    expect(tile.className).toBe('search-result-tile search-result-tile--region');
    expect(tile.classList.contains('danger-tile')).toBe(false);
    expect(tile.textContent).toBe('');
    expect(tile.querySelector('svg').dataset.glyph).toBe('map');
  });

  it('gives a resort row the round tile with the cabin', () => {
    const tile = core.resultTile({ type: 'resort' }, templates);
    expect(tile.className).toBe('search-result-tile search-result-tile--resort');
    expect(tile.querySelector('svg').dataset.glyph).toBe('resort');
  });

  it('marks a summit with a dot and a hut with a ring', () => {
    const peak = core.resultTile({ type: 'summit' }, templates);
    const hut = core.resultTile({ type: 'summit', hut: true }, templates);
    expect(peak.className).toBe('search-result-tile search-result-tile--summit');
    expect(peak.firstElementChild.className).toBe('search-result-summit');
    expect(hut.firstElementChild.className).toBe('search-result-summit search-result-summit--hut');
    expect(peak.querySelector('svg')).toBeNull();
  });

  it('clones, so two rows never share one glyph node', () => {
    const first = core.resultTile({ type: 'pin' }, templates);
    const second = core.resultTile({ type: 'pin' }, templates);
    expect(first.firstElementChild).not.toBe(second.firstElementChild);
    expect(templates.pin.content.firstElementChild).not.toBeNull();
  });

  it('leaves the tile bare, still the right shape, without a template', () => {
    const tile = core.resultTile({ type: 'pin' });
    expect(tile.className).toBe('search-result-tile search-result-tile--pin');
    expect(tile.childElementCount).toBe(0);
  });
});
