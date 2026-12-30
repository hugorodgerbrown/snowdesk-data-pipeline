// @ts-check
/*
 * static/js/scan_map.js — the live map card on the sticker's scan page.
 *
 * The card (public/partials/_scan_body.html) is a fixed-shape box that holds
 * the place's centre, the winter style's address and one weather label per
 * point. Once the page has loaded — never before, so the text above and
 * below arrives first — this loads MapLibre and its stylesheet, draws the
 * plain map in the card (no gestures: the card is a link to the full map),
 * and moves each label onto its point. A label whose point falls off the
 * card stays hidden. Until the map has drawn, the card shows its placeholder
 * colour at its final size, so nothing below it moves (Hugo, 30 Dec 2026).
 *
 * "Show me local conditions" swaps the page body through htmx; the swapped
 * body's card is drawn the same way (htmx:afterSwap).
 *
 * A browser that cannot draw the map (no WebGL, the script blocked) keeps
 * the placeholder; "Open the map" under the card still works.
 *
 * Past the Swiss border the winter style draws nothing of its own, so the
 * card also loads map_beyond_switzerland.js and attaches it, as the resort
 * page's map does; the card carries its data-* URLs.
 *
 * Markup contract:
 *   [data-scan-map]              the card: data-latitude, data-longitude,
 *                                data-zoom, data-style-url, data-maplibre-js,
 *                                data-maplibre-css,
 *                                data-beyond-scripts and the beyond-
 *                                Switzerland URLs
 *   [data-scan-map-canvas]       the box MapLibre draws into
 *   .map-weather-label[data-latitude][data-longitude]
 *                                a label, hidden (.invisible) until placed
 */
(function scanMap() {
  'use strict';

  // How close to the card's edge a point may sit, as a share of the card,
  // before its label is left out rather than drawn half off it. The label is
  // centred on its point, so it needs more room at the top for its symbol.
  const EDGE = 0.06;
  const TOP_EDGE = 0.22;

  /** @type {Promise<void> | null} */
  let library = null;

  /**
   * Add one script and settle when it has run.
   *
   * @param {string} src
   * @returns {Promise<void>}
   */
  function addScript(src) {
    return new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = src;
      script.async = false;
      script.addEventListener('load', () => resolve());
      script.addEventListener('error', () => reject(new Error(src)));
      document.head.appendChild(script);
    });
  }

  /**
   * Load the winter style's coverage past the Swiss border
   * (map_beyond_switzerland.js and the four files it reads), in order. A
   * failure leaves the Swiss map alone.
   *
   * @param {HTMLElement} card
   * @returns {Promise<void>}
   */
  function loadBeyond(card) {
    const sources = (card.dataset.beyondScripts || '').split(' ').filter(Boolean);
    return sources
      .reduce((chain, src) => chain.then(() => addScript(src)), Promise.resolve())
      .catch(() => {});
  }

  /**
   * Load MapLibre and its stylesheet once.
   *
   * @param {HTMLElement} card
   * @returns {Promise<void>}
   */
  function loadLibrary(card) {
    if (library) return library;
    library = new Promise((resolve, reject) => {
      if (typeof maplibregl !== 'undefined') {
        resolve();
        return;
      }
      const sheet = document.createElement('link');
      sheet.rel = 'stylesheet';
      sheet.href = card.dataset.maplibreCss || '';
      document.head.appendChild(sheet);
      addScript(card.dataset.maplibreJs || '')
        .then(() => loadBeyond(card))
        .then(resolve, reject);
    });
    return library;
  }

  /**
   * Move each label onto its point, hiding any that falls off the card.
   *
   * @param {HTMLElement} card
   * @param {{ project: (lngLat: [number, number]) => { x: number, y: number } }} map
   */
  function placeLabels(card, map) {
    const width = card.clientWidth;
    const height = card.clientHeight;
    card.querySelectorAll('.map-weather-label[data-latitude]').forEach((node) => {
      if (!(node instanceof HTMLElement)) return;
      const point = map.project([
        Number(node.dataset.longitude),
        Number(node.dataset.latitude),
      ]);
      const across = point.x / width;
      const down = point.y / height;
      const onCard =
        across >= EDGE && across <= 1 - EDGE && down >= TOP_EDGE && down <= 1 - EDGE;
      node.style.left = `${point.x}px`;
      node.style.top = `${point.y}px`;
      node.classList.toggle('invisible', !onCard);
    });
  }

  /**
   * Draw one card's map, once.
   *
   * @param {HTMLElement} card
   */
  function draw(card) {
    if (card.dataset.scanMapDrawn) return;
    card.dataset.scanMapDrawn = 'pending';
    const canvas = card.querySelector('[data-scan-map-canvas]');
    if (!(canvas instanceof HTMLElement)) return;
    loadLibrary(card)
      .then(() => {
        if (!card.isConnected) return;
        const map = new maplibregl.Map({
          container: canvas,
          style: card.dataset.styleUrl,
          center: [Number(card.dataset.longitude), Number(card.dataset.latitude)],
          zoom: Number(card.dataset.zoom),
          interactive: false,
          attributionControl: false,
          fadeDuration: 0,
        });
        // Past the Swiss border the winter style needs OpenStreetMap's
        // ground spliced in, as on /map/ and the resort page's map.
        if (typeof self.pwaBeyondSwitzerlandAttach === 'function') {
          self.pwaBeyondSwitzerlandAttach(map, card);
        }
        map.once('load', () => {
          placeLabels(card, map);
          card.dataset.scanMapDrawn = 'drawn';
        });
        // A turned phone or a wider window resizes the map; the labels follow.
        map.on('resize', () => placeLabels(card, map));
      })
      .catch(() => {
        // The placeholder stays; "Open the map" is under the card.
      });
  }

  /** Draw every card on the page that has not been drawn. */
  function drawAll() {
    document.querySelectorAll('[data-scan-map]').forEach((card) => {
      if (card instanceof HTMLElement) draw(card);
    });
  }

  if (document.readyState === 'complete') {
    drawAll();
  } else {
    self.addEventListener('load', drawAll, { once: true });
  }
  document.addEventListener('htmx:afterSwap', drawAll);
})();
