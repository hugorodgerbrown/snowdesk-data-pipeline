/**
 * static/js/map_tour_offer.js — "What's the plan?", the card the "?" menu's
 * "Where to start" opens (SNOW-1573; before it SNOW-1117, SNOW-1230 and the
 * 18 Nov 2026 help-mode landing).
 *
 * #map-tour-offer asks what the visitor came to do
 * and hands each answer to a guide that already exists:
 *   "Check the danger" turns help mode on, then opens the first popular
 *                      resort's region ('snowdesk:region-open'), so help
 *                      mode's sheet guide numbers its bulletin;
 *   "Find my resort"   starts the "Find a resort" walkthrough
 *                      ('snowdesk:resort-guide-requested',
 *                      map_resort_guide.js);
 *   "See an example route" a link to routes:example, the example route and its
 *                      walkthrough (map_example_guide.js); rendered only
 *                      while an example is set;
 *   "Just show me the map" closes it, leaving the plain map. Help mode and
 *                      the tour stay under "?".
 * It opens only when asked: the "?" menu's "Where to start"
 * ('snowdesk:map-welcome-requested', map_help_menu.js). Until 30 Nov 2026 a
 * first visit also landed on it once the map settled; Hugo dropped that, as
 * the Help menu now holds it. Hugo's call and its history:
 * docs/decisions/a-first-visit-asks-whats-the-plan.md.
 *
 * Out of season "Check the danger" first moves the map to the resort
 * walkthrough's day (#map-resort-guide's data-guide-date: the example's day,
 * with a full bulletin) and back when help mode ends; the resort walkthrough
 * moves the day itself. The sample resort is #map-resort-guide-popular's
 * first row (apps/map/resort_guide.py, Verbier where it has a pin); with
 * none, the danger row is not rendered.
 *
 * The card:
 *   - Every choice emits 'map.welcome.chosen' with the choice (region,
 *     resort, example, close). Escape closes it.
 *   - It is a map overlay, so it registers with window.pwaMapOverlays
 *     (static/js/map_overlay_exclusivity.js): opening any other overlay
 *     closes it.
 *   - prefers-reduced-motion: the card appears without its slide-in.
 */

(function mapTourOfferInit() {
  'use strict';

  const offer = document.getElementById('map-tour-offer');
  if (!offer) return;

  const regionBtn = document.getElementById('map-tour-offer-region');
  const resortBtn = document.getElementById('map-tour-offer-resort');
  const exampleLink = document.getElementById('map-tour-offer-example');
  const closeBtn = document.getElementById('map-tour-offer-close');

  // This surface's name in the shared map-overlay registry — the element's
  // own id, the convention map_help.js set.
  const OVERLAY_NAME = 'map-tour-offer';

  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    offer.classList.add('map-tour-offer--no-motion');
  }

  /**
   * The sample resort the demo opens: the guide's first popular resort.
   *
   * @returns {{slug: string, region_id: string}|null}
   */
  const sample = () => {
    const el = document.getElementById('map-resort-guide-popular');
    if (!el) return null;
    try {
      const rows = JSON.parse(el.textContent || '[]');
      return Array.isArray(rows) && rows.length ? rows[0] : null;
    } catch (_) {
      return null;
    }
  };

  const isOpen = () => !offer.hasAttribute('hidden');

  const show = () => {
    window.pwaMapOverlays?.opening(OVERLAY_NAME);
    offer.removeAttribute('hidden');
  };

  const hide = () => {
    offer.setAttribute('hidden', '');
  };

  /**
   * Close the card, saying what was chosen.
   *
   * @param {string} choice What was chosen, for 'map.welcome.chosen'.
   */
  const answer = (choice) => {
    window.pwaTelemetry?.emit('map.welcome.chosen', { choice: choice });
    hide();
  };

  // The day the map shows, kept as the calendar commits it, so a demo that
  // moved the map can put it back.
  const scrubber = document.getElementById('season-scrubber');
  let shownDay = (scrubber && scrubber.dataset.date)
    || (scrubber && scrubber.dataset.today) || '';
  document.addEventListener('snowdesk:date-changed', (event) => {
    const detail = /** @type {CustomEvent} */ (event).detail;
    if (detail && detail.date) shownDay = detail.date;
  });

  /**
   * Commit a day, as the calendar would.
   *
   * @param {string} date
   */
  const scrubTo = (date) => {
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', {
      detail: { date: date, source: 'panels-demo' },
    }));
  };

  /**
   * Turn help mode on, then open a panel under it so its guide numbers it.
   *
   * OUT OF SEASON the panel would say "No bulletin available" under a guide
   * that numbers the problems, so the map first moves to the resort
   * walkthrough's day (#map-resort-guide's data-guide-date: the example's
   * day, with a full bulletin; empty in season) and goes back to the day it
   * was on when help mode ends.
   *
   * @param {string} name The event that opens the panel.
   * @param {object} detail Its detail.
   */
  const demo = (name, detail) => {
    const guide = document.getElementById('map-resort-guide');
    const guideDay = (guide && guide.dataset.guideDate) || '';
    if (guideDay && guideDay !== shownDay) {
      const back = shownDay;
      scrubTo(guideDay);
      if (back) {
        document.addEventListener(
          'snowdesk:map-help-mode-ended',
          () => scrubTo(back),
          { once: true },
        );
      }
    }
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-requested'));
    document.dispatchEvent(new CustomEvent(name, { detail: detail }));
  };

  if (regionBtn) {
    regionBtn.addEventListener('click', () => {
      answer('region');
      const row = sample();
      if (row) demo('snowdesk:region-open', { region_id: row.region_id });
    });
  }
  if (resortBtn) {
    resortBtn.addEventListener('click', () => {
      answer('resort');
      document.dispatchEvent(new CustomEvent('snowdesk:resort-guide-requested'));
    });
  }
  // A link: the choice is recorded and the navigation goes ahead.
  if (exampleLink) {
    exampleLink.addEventListener('click', () => answer('example'));
  }

  /** "Just show me the map", Escape, or another overlay: the plain map. */
  const close = () => answer('close');
  if (closeBtn) closeBtn.addEventListener('click', close);

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !isOpen()) return;
    close();
  });

  // The "?" menu's "Where to start".
  document.addEventListener('snowdesk:map-welcome-requested', show);

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: hide,
  });
})();
