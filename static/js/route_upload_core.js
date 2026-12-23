/*
 * static/js/route_upload_core.js — the map's `?route_upload=1` arrival and the
 * pending upload's Save URLs (SNOW-1542).
 *
 * The GPX Explorer's "Open this route in Snowdesk" stashes the parsed track
 * in the session the two hosts share and redirects to `/map/?route_upload=1`.
 * The routes layer then holds a pending feature for it — `token: "upload"`,
 * `pending: true`, `upload: true`, no `uuid` (apps/routes/views.py
 * `_upload_feature`) — which map.js frames and opens exactly as it does a
 * followed share link (`openRouteShareDeepLink`).
 *
 * This module owns the two pure halves of that, so they are tested in
 * tests/js/test_route_upload_core.js with no map:
 *
 *   - CONSUME AND STRIP. The parameter leaves the address bar the moment it
 *     is read, for `?route_share=`'s reasons: the routes collection is
 *     refetched on every `snowdesk:routes-changed`, and a parameter left
 *     behind would fly the map back to the route each time. The route stays
 *     in the session, so nothing is lost by stripping it.
 *
 *   - WHICH SAVE. A pending share's Save posts to the token-templated
 *     routes:share_claim; a pending upload's posts to routes:upload_claim,
 *     which reads the session and names nothing. Signed out, a share sends
 *     the visitor to sign in and back to where they tapped; an upload sends
 *     them to a sign-in URL whose `next` is already `/map/?route_upload=1`,
 *     so the route is framed again once they are in.
 *
 * ## Exports (frozen `self.pwaRouteUploadCore`)
 *
 *   PARAM, UPLOAD_TOKEN
 *   consume(search)           → {present, search}: the arrival, and the query
 *                               string with the parameter removed
 *   saveUrlsFor(props, urls)  → {claim, signin} for a pending feature
 *   answeredTour(html)        → whether a Save's answer is a trip (SNOW-1562;
 *                               "tour" is the old name, SNOW-1568)
 *   saveStringKeys(props)     → {save, limit}: the Save's MAP_STRINGS keys
 */

// @ts-check

(function () {
  'use strict';

  /** The query parameter the explorer's hand-off lands on. */
  const PARAM = 'route_upload';

  /** The fixed token a pending upload's feature carries. */
  const UPLOAD_TOKEN = 'upload';

  /**
   * Read `?route_upload=` and return the query string without it.
   *
   * Any non-empty value counts: the explorer writes `1`, and a hand-edited
   * value is still a visitor asking for their carried-over route, which the
   * session alone decides they have.
   *
   * @param {string|null|undefined} search `location.search`.
   * @returns {{present: boolean, search: string}} Whether the arrival was
   *   there, and the query string (`''` or `?…`) with it removed.
   */
  function consume(search) {
    const params = new URLSearchParams(search || '');
    const present = !!params.get(PARAM);
    params.delete(PARAM);
    const query = params.toString();
    return { present: present, search: query ? `?${query}` : '' };
  }

  /**
   * @typedef {Object} SaveUrls
   * @property {?string} claimTemplate routes:share_claim, on `__TOKEN__`.
   * @property {?string} uploadClaimUrl routes:upload_claim.
   * @property {?string} signinUrl The bare sign-in URL.
   * @property {?string} uploadSigninUrl Sign-in, `next` back to the upload.
   */

  /**
   * Where a pending route's Save posts, and where its signed-out link goes.
   *
   * @param {{upload?: boolean, token?: ?string}|null|undefined} props The
   *   pending feature's properties.
   * @param {SaveUrls} urls What #map carries.
   * @returns {{claim: ?string, signin: ?string}} Null where the page carries
   *   nothing to offer.
   */
  function saveUrlsFor(props, urls) {
    const p = props || {};
    if (p.upload === true) {
      return {
        claim: urls.uploadClaimUrl || null,
        signin: urls.uploadSigninUrl || urls.signinUrl || null,
      };
    }
    const token = p.token ? String(p.token) : '';
    return {
      claim: urls.claimTemplate && token
        ? urls.claimTemplate.replace('__TOKEN__', token)
        : null,
      signin: urls.signinUrl || null,
    };
  }

  /**
   * Whether a Save's answer is a trip (SNOW-1562): routes:upload_claim
   * answers trips/partials/_tour_uploaded.html, marked `data-upload-tour`,
   * for a track with times. Since SNOW-1568 that answer also carries the
   * trip's `[data-tour-actions]`; an answer without the mark, whatever it
   * carries, is not a trip.
   *
   * @param {unknown} html The answer's body.
   * @returns {boolean}
   */
  function answeredTour(html) {
    return typeof html === 'string' && html.indexOf('data-upload-tour') !== -1;
  }

  /**
   * The pending feature's one property a Save's copy reads (SNOW-1562).
   * `saves_as_tour` arrives as `'true'` when MapLibre hands the feature back
   * with its properties stringified.
   *
   * @typedef {Object} PendingSaveProps
   * @property {boolean|string} [saves_as_tour] The track has times, so its
   *   Save makes a tour (apps/routes/views.py `_upload_feature`).
   */

  /**
   * The MAP_STRINGS keys a pending feature's Save reads (SNOW-1562): a
   * carried-over track with times (`saves_as_tour`) is saved as a trip, and
   * its button says so. Trips have no cap (SNOW-1737), so a trip's Save has
   * no at-cap line: its `limit` is the generic failure.
   *
   * @param {PendingSaveProps|null|undefined} props The pending feature's
   *   properties.
   * @returns {{save: string, limit: string}}
   */
  function saveStringKeys(props) {
    const p = props || {};
    const tour = p.saves_as_tour === true || p.saves_as_tour === 'true';
    return tour
      ? { save: 'tour-save', limit: 'route-save-failed' }
      : { save: 'route-save', limit: 'route-save-limit' };
  }

  self.pwaRouteUploadCore = Object.freeze({
    answeredTour: answeredTour,
    saveStringKeys: saveStringKeys,
    PARAM: PARAM,
    UPLOAD_TOKEN: UPLOAD_TOKEN,
    consume: consume,
    saveUrlsFor: saveUrlsFor,
  });
}());
