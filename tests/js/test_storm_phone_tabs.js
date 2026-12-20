/*
 * tests/js/test_storm_phone_tabs.js — the weather page's Map / Forecast tabs
 * on a phone (static/js/storm_phone_tabs.js), run in jsdom against the
 * markup templates/weather_site/weather_page.html renders.
 *
 *   - a day picked in the Forecast tab opens the Map tab and resizes the map;
 *   - a day picked elsewhere (the timeline's dots) leaves the tabs alone;
 *   - choosing the Map tab resizes the map; choosing Forecast does not;
 *   - a page with no tabs is left alone.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/storm_phone_tabs.js';

const api = self.pwaStormPhoneTabs;

/** Render the tabs, with Forecast checked, and both panels. */
function render() {
  document.body.innerHTML = `
    <fieldset data-storm-phone-tabs>
      <label><input type="radio" name="weather-tab" value="map"></label>
      <label><input type="radio" name="weather-tab" value="forecast" checked></label>
    </fieldset>
    <div data-testid="phone-tab-map">
      <a href="?day=2026-12-22" data-day-link="2026-12-22" id="dot">•</a>
    </div>
    <div data-testid="phone-tab-forecast">
      <a href="?day=2026-12-22" data-day-link="2026-12-22" id="day">Tue 22</a>
    </div>`;
}

const radio = (value) => document.querySelector(`input[value="${value}"]`);

describe('storm_phone_tabs', () => {
  let resizes;
  const count = () => (resizes += 1);

  beforeEach(() => {
    resizes = 0;
    window.addEventListener('resize', count);
  });

  afterEach(() => {
    window.removeEventListener('resize', count);
    vi.restoreAllMocks();
  });

  it('opens the Map tab when a day is picked in the Forecast tab', () => {
    render();
    expect(api.init(document)).toBe(true);
    document.getElementById('day').addEventListener('click', (e) => e.preventDefault());
    document.getElementById('day').click();
    expect(radio('map').checked).toBe(true);
    expect(radio('forecast').checked).toBe(false);
    expect(resizes).toBe(1);
  });

  it('leaves the tabs alone for a day picked on the map', () => {
    render();
    api.init(document);
    radio('map').checked = true;
    document.getElementById('dot').addEventListener('click', (e) => e.preventDefault());
    document.getElementById('dot').click();
    expect(radio('map').checked).toBe(true);
    expect(resizes).toBe(0);
  });

  it('resizes the map when the Map tab is chosen, not Forecast', () => {
    render();
    api.init(document);
    radio('map').click();
    expect(resizes).toBe(1);
    radio('forecast').click();
    expect(resizes).toBe(1);
  });

  it('does nothing on a page with no tabs', () => {
    document.body.innerHTML = '<a data-day-link="2026-12-22">Tue 22</a>';
    expect(api.init(document)).toBe(false);
    api.showMap(document);
    expect(resizes).toBe(0);
  });
});
