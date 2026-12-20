/*
 * tests/js/test_storm_panels.js — the weather map's roundel panels
 * (static/js/storm_panels.js), run in jsdom against the markup
 * templates/weather_site/_weather_map.html renders.
 *
 *   - a roundel opens its panel and marks itself aria-expanded;
 *   - a second tap closes it;
 *   - opening one panel closes the other;
 *   - the × and Escape close it and give focus back to its roundel;
 *   - a slider's readout follows a move, and a value set while the panel
 *     was closed shows when it opens;
 *   - Reset (SNOW-1713) clears the saved Layers choices, under the keys
 *     storm_map.js and storm_wind.js export, and reloads.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/storm_panels.js';


beforeEach(() => {
  document.body.innerHTML = `
    <button type="button" aria-expanded="false" aria-controls="storm-panel-layers"
      data-storm-panel-toggle="layers">Layers</button>
    <button type="button" aria-expanded="false" aria-controls="storm-panel-key"
      data-storm-panel-toggle="key">Key</button>
    <div id="storm-panel-layers" data-overlay hidden>
      <button type="button" data-action="storm-panel-close">×</button>
      <div>
        <input id="storm-map-fade" type="range" min="15" max="100" step="5" value="60">
        <output for="storm-map-fade" data-storm-readout>60 %</output>
      </div>
    </div>
    <div id="storm-panel-key" data-overlay hidden>
      <button type="button" data-action="storm-panel-close">×</button>
    </div>`;
});

/** Return the roundel and panel for one name. */
function pair(name) {
  return {
    toggle: document.querySelector(`[data-storm-panel-toggle="${name}"]`),
    panel: document.getElementById(`storm-panel-${name}`),
  };
}

describe('storm_panels', () => {
  it('opens a panel from its roundel and closes it on a second tap', () => {
    const { toggle, panel } = pair('layers');
    toggle.click();
    expect(panel.hidden).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    toggle.click();
    expect(panel.hidden).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('keeps one panel open at a time', () => {
    const layers = pair('layers');
    const key = pair('key');
    layers.toggle.click();
    key.toggle.click();
    expect(layers.panel.hidden).toBe(true);
    expect(layers.toggle.getAttribute('aria-expanded')).toBe('false');
    expect(key.panel.hidden).toBe(false);
    expect(key.toggle.getAttribute('aria-expanded')).toBe('true');
  });

  it('closes on the × and gives focus back to the roundel', () => {
    const { toggle, panel } = pair('key');
    toggle.click();
    panel.querySelector('[data-action="storm-panel-close"]').click();
    expect(panel.hidden).toBe(true);
    expect(document.activeElement).toBe(toggle);
  });

  it('closes on Escape', () => {
    const { toggle, panel } = pair('layers');
    toggle.click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(panel.hidden).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it("shows a moved slider's value at its row end", () => {
    const slider = document.getElementById('storm-map-fade');
    const readout = document.querySelector('[data-storm-readout]');
    slider.value = '45';
    slider.dispatchEvent(new Event('input', { bubbles: true }));
    expect(readout.textContent).toBe('45 %');
  });

  it('shows a saved value set while the panel was closed when it opens', () => {
    // storm_map.js applies a kept value to the hidden slider on load.
    document.getElementById('storm-map-fade').value = '80';
    pair('layers').toggle.click();
    expect(document.querySelector('[data-storm-readout]').textContent).toBe('80 %');
  });

  describe('Reset', () => {
    const MAP = { LAYERS_KEY: 'map-layers', FADE_KEY: 'map-fade', REGIONS_KEY: 'map-regions' };
    const WIND = { STRENGTH_KEY: 'wind-strength' };

    beforeEach(() => {
      ['map-layers', 'map-fade', 'map-regions', 'wind-strength', 'other'].forEach((key) => {
        localStorage.setItem(key, '1');
      });
    });

    afterEach(() => {
      delete self.pwaStormMapCore;
      delete self.pwaStormWind;
      localStorage.clear();
    });

    it("clears the map's and the wind's saved choices, then reloads", () => {
      self.pwaStormMapCore = MAP;
      self.pwaStormWind = WIND;
      const reload = vi.fn();
      self.pwaStormPanels.reset(reload);
      ['map-layers', 'map-fade', 'map-regions', 'wind-strength'].forEach((key) => {
        expect(localStorage.getItem(key)).toBeNull();
      });
      expect(localStorage.getItem('other')).toBe('1');
      expect(reload).toHaveBeenCalledOnce();
    });

    it('clears only what the loaded modules keep', () => {
      self.pwaStormMapCore = MAP;
      const reload = vi.fn();
      self.pwaStormPanels.reset(reload);
      expect(localStorage.getItem('map-fade')).toBeNull();
      expect(localStorage.getItem('wind-strength')).toBe('1');
      expect(reload).toHaveBeenCalledOnce();
    });
  });
});
