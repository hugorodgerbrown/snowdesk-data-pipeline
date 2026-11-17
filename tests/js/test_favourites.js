/*
 * tests/js/test_favourites.js — Vitest unit tests for static/js/favourites.js
 * on a saved pin's tap.
 *
 * Until SNOW-1519 this module built the card for the popup a desktop click
 * anchored to a saved pin (SNOW-658: the name and a muted relative time),
 * filling the empty [data-favourite-detail] container map.js handed it over
 * snowdesk:favourite-selected. A saved pin now opens the place sheet on every
 * width (static/js/map_place_sheet.js, covered by
 * tests/js/test_map_place_sheet.js and tests/js/test_map_marker_tap_exclusivity.js),
 * so the card, the event and the listener are gone. What is left here is the
 * guard that nothing still answers the retired event: a listener left behind
 * would deactivate the place-picker on a contract nobody dispatches.
 *
 * The rest of the module is covered by the test_favourites_*.js suites.
 *
 * The module is an IIFE that returns early unless #favourite-add-btn,
 * #favourite-sheet and #favourite-create-template are all present, and it
 * captures those three elements once at load, so the fixture is built before
 * the dynamic import below and no test replaces it.
 *
 * SNOW-608: favourites.js attaches its sheet through the shared
 * window.MapSheet, so map_sheet.js is imported first — home.html loads it
 * ahead of both surface partials for the same reason. Its own behaviour is
 * covered in tests/js/test_map_sheet.js.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

document.body.innerHTML = `
  <button id="favourite-add-btn" data-saved-choice="places"
          data-favourites-eligible="true"
          data-signin-url="/sign-in/"
          data-favourite-create-url="/favourites/create/"
          data-favourite-rename-url-template="/favourites/__UUID__/rename/"
          data-favourite-delete-url-template="/favourites/__UUID__/delete/"></button>
  <div id="favourite-sheet" hidden></div>
  <template id="favourite-create-template"></template>
`;

await import('../../static/js/favourites.js');

afterEach(() => {
  delete window.PlacePicker;
});

describe('a saved pin tap (SNOW-1519)', () => {
  it('builds no popup card for the retired snowdesk:favourite-selected', () => {
    const deactivate = vi.fn();
    window.PlacePicker = { deactivate };
    const container = document.createElement('div');
    container.setAttribute('data-favourite-detail', '');

    document.dispatchEvent(
      new CustomEvent('snowdesk:favourite-selected', {
        detail: { container, uuid: 'f-1', name: 'Verbier', created_at: '2026-02-01T08:00:00+00:00' },
      }),
    );

    expect(container.childNodes).toHaveLength(0);
    expect(deactivate).not.toHaveBeenCalled();
  });
});

describe('a new pin is an install moment (SNOW-1513)', () => {
  /** @type {import('vitest').Mock} */
  let offer;

  beforeEach(() => {
    offer = vi.fn(() => true);
    window.pwaInstall = { offer };
    window.pwaMutationQueue = { enqueue: vi.fn(() => Promise.resolve()) };
    window.pwaDb = { isResetRequired: () => false };
    window.PlacePicker = { deactivate: vi.fn() };
    if (!document.getElementById('favourite-confirmation-template')) {
      document.body.insertAdjacentHTML(
        'beforeend',
        `<template id="favourite-confirmation-template">
           <div><p>Pin saved!</p><div data-pwa-install-slot="saved"></div></div>
         </template>`,
      );
    }
  });

  afterEach(() => {
    delete window.pwaInstall;
    delete window.pwaMutationQueue;
    delete window.pwaDb;
    delete window.pwaRowRenameCommit;
    document.getElementById('favourite-sheet').innerHTML = '';
  });

  it('offers the saved moment in the new pin’s confirmation', () => {
    const sheet = document.getElementById('favourite-sheet');
    sheet.innerHTML = `
      <form id="favourite-create-form">
        <input type="hidden" name="lat" value="46.1">
        <input type="hidden" name="lon" value="7.2">
        <input type="text" name="name" value="Col des Gentianes">
      </form>`;
    sheet
      .querySelector('#favourite-create-form')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(offer).toHaveBeenCalledTimes(1);
    expect(offer.mock.calls[0][0]).toBe('saved');
    expect(offer.mock.calls[0][1].anchor).toBe(
      sheet.querySelector('[data-pwa-install-slot="saved"]'),
    );
    // After the placing task ends, which would otherwise block it.
    expect(window.PlacePicker.deactivate).toHaveBeenCalled();
  });

  it('a rename never offers it', () => {
    window.pwaRowRenameCommit = {
      handleClick: (_event, opts) => {
        opts.onCommitted();
        return true;
      },
    };
    const sheet = document.getElementById('favourite-sheet');
    sheet.innerHTML = '<button data-favourite-rename="f-1">Rename</button>';
    sheet.querySelector('button').click();
    expect(offer).not.toHaveBeenCalled();
  });

  it('a removal never offers it', async () => {
    globalThis.fetch = vi.fn(async () => ({ ok: true }));
    document.body.insertAdjacentHTML(
      'beforeend',
      '<button id="star" data-resort-star data-favourited="true" data-favourite-uuid="f-1"></button>',
    );
    document.getElementById('star').click();
    await Promise.resolve();
    expect(offer).not.toHaveBeenCalled();
    document.getElementById('star').remove();
  });

  it('a queue drain never offers it', () => {
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    expect(offer).not.toHaveBeenCalled();
  });

  it('a failed replay never offers it', () => {
    document.dispatchEvent(
      new CustomEvent('pwa:mutation-failed-permanent', { detail: { url: '/favourites/create/' } }),
    );
    expect(offer).not.toHaveBeenCalled();
  });
});
