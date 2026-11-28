/*
 * tests/js/test_route_upload_core.js — the map's `?route_upload=1` arrival and
 * a pending upload's Save URLs (SNOW-1542).
 *
 * `route_upload_core.js` is the pure half of carrying a route over from the
 * GPX Explorer: the arrival read and stripped from the query string, and the
 * choice between the share Save and the upload Save. Both are functions of a
 * string and a few URLs, so they are asserted here with no map and no
 * browser (docs/client-side-tests.md). SNOW-1562 adds the tour answer and
 * the tour Save's string keys.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/route_upload_core.js';

const core = self.pwaRouteUploadCore;

/** The URLs #map carries (apps/map/views.py `_routes_context`). */
const URLS = {
  claimTemplate: '/routes/partials/share/__TOKEN__/claim/',
  uploadClaimUrl: '/routes/partials/upload/claim/',
  signinUrl: '/account/sign-in/',
  uploadSigninUrl: '/account/sign-in/?next=%2Fmap%2F%3Froute_upload%3D1',
};

describe('consume', () => {
  it('reads the arrival and strips it', () => {
    expect(core.consume('?route_upload=1')).toEqual({ present: true, search: '' });
  });

  it('keeps every other parameter, in order', () => {
    expect(core.consume('?d=2026-02-16&route_upload=1&panel=routes')).toEqual({
      present: true,
      search: '?d=2026-02-16&panel=routes',
    });
  });

  it('reports no arrival, and leaves the query alone, without the parameter', () => {
    expect(core.consume('?d=2026-02-16')).toEqual({
      present: false,
      search: '?d=2026-02-16',
    });
    expect(core.consume('')).toEqual({ present: false, search: '' });
    expect(core.consume(null)).toEqual({ present: false, search: '' });
  });

  it('treats an empty value as no arrival, but still strips it', () => {
    expect(core.consume('?route_upload=&d=2026-02-16')).toEqual({
      present: false,
      search: '?d=2026-02-16',
    });
  });

  it('names the fixed token the upload feature carries', () => {
    expect(core.PARAM).toBe('route_upload');
    expect(core.UPLOAD_TOKEN).toBe('upload');
  });
});

describe('saveUrlsFor', () => {
  it('sends an upload to its own claim and its own sign-in', () => {
    expect(core.saveUrlsFor({ token: 'upload', pending: true, upload: true }, URLS)).toEqual({
      claim: '/routes/partials/upload/claim/',
      signin: '/account/sign-in/?next=%2Fmap%2F%3Froute_upload%3D1',
    });
  });

  it('sends a share to the token-templated claim and the bare sign-in', () => {
    expect(core.saveUrlsFor({ token: 'tok123abc', pending: true }, URLS)).toEqual({
      claim: '/routes/partials/share/tok123abc/claim/',
      signin: '/account/sign-in/',
    });
  });

  it('never posts an upload to the share claim, even keyed on its token', () => {
    // The upload's fixed token would build /routes/partials/share/upload/claim/,
    // a share that does not exist.
    const urls = core.saveUrlsFor({ token: 'upload', upload: true }, URLS);
    expect(urls.claim).not.toContain('/share/');
  });

  it('falls back to the bare sign-in when the page carries no upload one', () => {
    const urls = core.saveUrlsFor({ upload: true }, { ...URLS, uploadSigninUrl: null });
    expect(urls.signin).toBe('/account/sign-in/');
  });

  it('offers nothing the page does not carry', () => {
    const none = {
      claimTemplate: null,
      uploadClaimUrl: null,
      signinUrl: null,
      uploadSigninUrl: null,
    };
    expect(core.saveUrlsFor({ upload: true }, none)).toEqual({ claim: null, signin: null });
    expect(core.saveUrlsFor({ token: 'tok' }, none)).toEqual({ claim: null, signin: null });
    expect(core.saveUrlsFor({}, URLS).claim).toBeNull();
    expect(core.saveUrlsFor(null, URLS).claim).toBeNull();
  });
});

describe('a carried-over track with times (SNOW-1562)', () => {
  it('reads the tour answer off the Save\'s body', () => {
    expect(core.answeredTour('<ul data-upload-tour="abc"><li></li></ul>')).toBe(true);
    expect(core.answeredTour('<li id="route-abc"></li>')).toBe(false);
    expect(core.answeredTour(undefined)).toBe(false);
  });

  it('reads a trip card with its actions as a trip, a limit card never (SNOW-1568)', () => {
    expect(core.answeredTour(
      '<ul data-upload-tour="abc"><li></li></ul>' +
        '<div data-tour-actions><a href="/map/?trip=abc">Open trip</a></div>',
    )).toBe(true);
    expect(core.answeredTour(
      '<div id="trip-form" data-testid="trip-limit">limit</div>' +
        '<div data-tour-actions><div data-tour-action="add-to"></div></div>',
    )).toBe(false);
  });

  it('names the tour Save and its limit for a feature that saves as a tour', () => {
    expect(core.saveStringKeys({ upload: true, saves_as_tour: true }))
      .toEqual({ save: 'tour-save', limit: 'tour-save-limit' });
    expect(core.saveStringKeys({ upload: true, saves_as_tour: 'true' }).save).toBe('tour-save');
  });

  it('keeps the route Save otherwise', () => {
    expect(core.saveStringKeys({ upload: true }))
      .toEqual({ save: 'route-save', limit: 'route-save-limit' });
    expect(core.saveStringKeys(null).save).toBe('route-save');
  });
});
