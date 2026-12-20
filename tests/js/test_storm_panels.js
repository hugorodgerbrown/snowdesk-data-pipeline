/*
 * tests/js/test_storm_panels.js — the weather map's roundel panels
 * (static/js/storm_panels.js), run in jsdom against the markup
 * templates/weather_site/_weather_map.html renders.
 *
 *   - a roundel opens its panel and marks itself aria-expanded;
 *   - a second tap closes it;
 *   - opening one panel closes the other;
 *   - the × and Escape close it and give focus back to its roundel.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/storm_panels.js';


beforeEach(() => {
  document.body.innerHTML = `
    <button type="button" aria-expanded="false" aria-controls="storm-panel-layers"
      data-storm-panel-toggle="layers">Layers</button>
    <button type="button" aria-expanded="false" aria-controls="storm-panel-key"
      data-storm-panel-toggle="key">Key</button>
    <section id="storm-panel-layers" data-storm-panel="layers" hidden>
      <button type="button" data-action="storm-panel-close">×</button>
    </section>
    <section id="storm-panel-key" data-storm-panel="key" hidden>
      <button type="button" data-action="storm-panel-close">×</button>
    </section>`;
});

/** Return the roundel and panel for one name. */
function pair(name) {
  return {
    toggle: document.querySelector(`[data-storm-panel-toggle="${name}"]`),
    panel: document.querySelector(`[data-storm-panel="${name}"]`),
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
});
