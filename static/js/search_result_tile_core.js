/*
 * static/js/search_result_tile_core.js — the leading tile of a map search
 * row (SNOW-1173; moved out of map.js by SNOW-1521).
 *
 * A row's tile says what the result IS before its name does. A place is
 * round, like its marker on the map; a region is square, a bulletin's
 * area:
 *
 *   resort  a round tile with the gondola cabin (SNOW-1177);
 *   pin     a dropped pin: round, with the Places glyph, the placemark
 *           (includes/_icon_pin.html; the favourites star until SNOW-1521,
 *           when every kind of content took one icon everywhere);
 *   place   a listed village (SNOW-1608): round, with the house glyph
 *           (includes/_icon_village.html);
 *   summit  an SAC summit or hut: round, with the dot of ink or the ring
 *           the Summits layer draws (SNOW-1294);
 *   region  anything else: the neutral square with the map glyph
 *           (SNOW-1366). No danger reading: search says what a place is,
 *           and today's readings are the Today panel's (Hugo, 2 Nov 2026;
 *           kept by SNOW-1521, Hugo, 16 Nov 2026).
 *
 * The glyphs are not drawn here. public/partials/_map_embed.html renders
 * each from its partial into a <template> and the caller passes those in,
 * so a row draws the same source as the sheet it opens. A missing template
 * leaves the tile bare, still the right shape.
 *
 * Extracted from map.js's search box, which cannot be imported under jsdom,
 * so tests/js/test_search_result_tile_core.js can reach it. map.js calls it
 * once per row. It builds DOM, so it is not in search_core.js, whose
 * exports are pure.
 *
 * Exports (frozen ``self.pwaSearchResultTileCore``):
 *
 *   resultTile(row, templates)
 *     The tile for one row, decorative (aria-hidden). ``row`` carries
 *     ``type`` and, for a summit, ``hut``; ``templates`` holds the
 *     ``resort``, ``region``, ``pin`` and ``place`` <template> elements,
 *     each optional.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * @typedef {{ type: string, hut?: boolean }} TileRow
   * @typedef {{
   *   resort?: HTMLTemplateElement|null,
   *   region?: HTMLTemplateElement|null,
   *   pin?: HTMLTemplateElement|null,
   *   place?: HTMLTemplateElement|null,
   * }} TileTemplates
   */

  /**
   * A fresh decorative tile with the given modifier.
   *
   * @param {string} modifier The ``search-result-tile--*`` suffix.
   * @returns {HTMLSpanElement}
   */
  function bareTile(modifier) {
    var tile = document.createElement('span');
    tile.className = 'search-result-tile search-result-tile--' + modifier;
    tile.setAttribute('aria-hidden', 'true');
    return tile;
  }

  /**
   * Append a clone of a template's first element to the tile, if any.
   *
   * @param {HTMLSpanElement} tile
   * @param {HTMLTemplateElement|null|undefined} template
   * @returns {HTMLSpanElement} The tile.
   */
  function withGlyph(tile, template) {
    var glyph = template && template.content.firstElementChild;
    if (glyph) tile.append(glyph.cloneNode(true));
    return tile;
  }

  /**
   * The leading tile of a search result row.
   *
   * @param {TileRow} row The row.
   * @param {TileTemplates} [templates] The glyph templates.
   * @returns {HTMLSpanElement} The tile, decorative (aria-hidden).
   */
  function resultTile(row, templates) {
    var t = templates || {};
    if (row.type === 'summit') {
      var tile = bareTile('summit');
      var mark = document.createElement('span');
      mark.className = row.hut ? 'search-result-summit search-result-summit--hut' : 'search-result-summit';
      tile.append(mark);
      return tile;
    }
    if (row.type === 'pin') return withGlyph(bareTile('pin'), t.pin);
    if (row.type === 'place') return withGlyph(bareTile('place'), t.place);
    if (row.type === 'resort') return withGlyph(bareTile('resort'), t.resort);
    return withGlyph(bareTile('region'), t.region);
  }

  self.pwaSearchResultTileCore = Object.freeze({
    resultTile: resultTile,
  });
})();
