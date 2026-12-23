/*
 * tests/js/test_map_sprite_notice.js — a map symbol sheet that won't load
 * keeps the map and says so (SNOW-1531).
 *
 * Drives the error handler map_sprite_notice.js registers against a fake
 * map that records its `on` handlers, so the decision map.js delegates —
 * benign, sprite, or fallback — is checked without booting MapLibre. The
 * real MapLibre load over a service-worker cache has no automated test.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sprite_notice.js';

const notice = () => window.pwaMapSpriteNotice;

const SPRITE = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/v1.19.0/sprite/sprite';
const NEW_SPRITE = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/v1.26.0/sprite/sprite';

/** A fake MapLibre map: records handlers, holds a stylesheet. */
function fakeMap(sprite) {
  const handlers = {};
  return {
    style: { stylesheet: { sprite } },
    loaded: false,
    on(type, fn) {
      (handlers[type] ||= []).push(fn);
    },
    isStyleLoaded() {
      return this.loaded;
    },
    fire(type, event) {
      for (const fn of handlers[type] || []) fn(event);
    },
  };
}

/** An ErrorEvent shape for a failed fetch of `url`. */
const fetchError = (url) => ({ error: { url, status: 404 } });

const toast = () => document.getElementById('map-sprite-toast');
const reloadButton = () => toast().querySelector('[data-action="reload"]');

beforeAll(() => {
  // Recorded so the Reload test can tell it fired without reloading jsdom.
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { ...window.location, href: window.location.href, reload: vi.fn() },
  });
});

beforeEach(() => {
  document.body.innerHTML = `
    <div id="map-sprite-toast" class="hidden" data-kind="warning">
      <span data-toast-body></span>
      <button type="button" data-action="reload">Reload</button>
      <button type="button" data-action="dismiss">×</button>
    </div>
    <template id="map-sprite-strings-template">
      <span data-string="online">ONLINE</span>
      <span data-string="offline">OFFLINE</span>
    </template>`;
  window.location.reload.mockClear();
});

describe('isSpriteLoadError', () => {
  it.each(['.json', '.png', '@2x.json', '@2x.png'])('matches the sprite%s under a string sprite', (suffix) => {
    expect(notice().isSpriteLoadError({ url: SPRITE + suffix }, SPRITE)).toBe(true);
  });

  it('matches under an array sprite, ignoring a query', () => {
    const sprite = [{ id: 'default', url: SPRITE }, { id: 'extra', url: 'https://example.test/x/sprite' }];
    expect(notice().isSpriteLoadError({ url: 'https://example.test/x/sprite@2x.png?v=1' }, sprite)).toBe(true);
  });

  it.each([
    ['the style document', 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json'],
    ['a tile', 'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/6/33/22.pbf'],
    ['another version of the sprite', NEW_SPRITE + '@2x.json'],
  ])('does not match %s', (_label, url) => {
    expect(notice().isSpriteLoadError({ url }, SPRITE)).toBe(false);
  });

  it('does not match an error with no url, or a style with no sprite', () => {
    expect(notice().isSpriteLoadError(new Error('boom'), SPRITE)).toBe(false);
    expect(notice().isSpriteLoadError(null, SPRITE)).toBe(false);
    expect(notice().isSpriteLoadError({ url: SPRITE + '.json' }, undefined)).toBe(false);
  });
});

describe('the error handler', () => {
  /** Attach to a fresh fake map, returning it and the fallback spy. */
  function setup({ online = true } = {}) {
    const map = fakeMap(SPRITE);
    const installFallback = vi.fn();
    notice().attach(map, { installFallback, isOnline: () => online });
    return { map, installFallback };
  }

  it.each(['@2x.json', '@2x.png'])('keeps the map when sprite%s fails, and shows the toast', (suffix) => {
    const { map, installFallback } = setup();
    map.fire('error', fetchError(SPRITE + suffix));
    expect(installFallback).not.toHaveBeenCalled();
    expect(toast().classList.contains('hidden')).toBe(false);
  });

  it('installs the fallback when the style document fails', () => {
    const { map, installFallback } = setup();
    map.fire('error', fetchError('https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json'));
    expect(installFallback).toHaveBeenCalledTimes(1);
    expect(toast().classList.contains('hidden')).toBe(true);
  });

  it('ignores a source or tile error, and any error on a loaded style', () => {
    const { map, installFallback } = setup();
    map.fire('error', { sourceId: 'base_v1.0.0', error: { url: 'https://x.test/1.pbf' } });
    map.fire('error', { tile: {}, error: { url: 'https://x.test/2.pbf' } });
    map.loaded = true;
    map.fire('error', { error: new Error('benign') });
    expect(installFallback).not.toHaveBeenCalled();
    expect(toast().classList.contains('hidden')).toBe(true);
  });

  it('shows once per style load, and again after the next setStyle', () => {
    const { map } = setup();
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    toast().classList.add('hidden'); // the reader dismissed it
    map.fire('error', fetchError(SPRITE + '@2x.png'));
    expect(toast().classList.contains('hidden')).toBe(true);
    map.fire('styledataloading', {}); // the basemap picker's setStyle
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    expect(toast().classList.contains('hidden')).toBe(false);
  });

  it('shows again for a new sprite swapped in by a diffed setStyle', () => {
    const { map } = setup();
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    toast().classList.add('hidden'); // the reader dismissed it
    // A diffed setStyle calls Style.setSprite and fires no styledataloading.
    map.style.stylesheet = { sprite: NEW_SPRITE };
    map.fire('error', fetchError(NEW_SPRITE + '@2x.json'));
    expect(toast().classList.contains('hidden')).toBe(false);
  });

  it('keeps the map for a sprite failure with no URL while the sprite is pending', () => {
    const { map, installFallback } = setup();
    // The document is parsed; _loadSprite has the image manager waiting.
    map.style._loaded = true;
    map.style.imageManager = { isLoaded: () => false };
    map.fire('error', { error: new TypeError('Failed to fetch') });
    expect(installFallback).not.toHaveBeenCalled();
    expect(toast().classList.contains('hidden')).toBe(false);
  });

  it('installs the fallback for a URL-less error before the document is parsed', () => {
    const { map, installFallback } = setup();
    map.style._loaded = false;
    map.style.imageManager = { isLoaded: () => false };
    map.fire('error', { error: new TypeError('Failed to fetch') });
    expect(installFallback).toHaveBeenCalledTimes(1);
    expect(toast().classList.contains('hidden')).toBe(true);
  });

  it('reads the sprite at error time, not from attach', () => {
    const { map, installFallback } = setup();
    map.style.stylesheet = { sprite: NEW_SPRITE };
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    expect(installFallback).toHaveBeenCalledTimes(1);
    map.fire('styledataloading', {});
    map.fire('error', fetchError(NEW_SPRITE + '@2x.json'));
    expect(installFallback).toHaveBeenCalledTimes(1);
    expect(toast().classList.contains('hidden')).toBe(false);
  });

  it('online, offers Reload, which reloads the page', () => {
    const { map } = setup({ online: true });
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    expect(toast().querySelector('[data-toast-body]').textContent).toBe('ONLINE');
    expect(reloadButton().hidden).toBe(false);
    reloadButton().click();
    expect(window.location.reload).toHaveBeenCalledTimes(1);
  });

  it('offline, says the symbols come back online, with no button', () => {
    const { map } = setup({ online: false });
    map.fire('error', fetchError(SPRITE + '@2x.json'));
    expect(toast().querySelector('[data-toast-body]').textContent).toBe('OFFLINE');
    expect(reloadButton().hidden).toBe(true);
  });
});
