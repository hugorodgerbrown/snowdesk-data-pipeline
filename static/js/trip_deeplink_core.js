/*
 * static/js/trip_deeplink_core.js — the map's `?trip=` / `?trip_share=`
 * arithmetic (SNOW-828).
 *
 * A trip page's "View on the map" control is a plain link to `/?trip=<uuid>`
 * (for somebody on the trip) or `/?trip_share=<token>` (for somebody holding
 * the link). This module owns everything about that arrival that is a pure
 * function of the query string and the two URL templates the page carries:
 * which parameter is present, where its geometry is fetched from, and what
 * the address bar should say once it has been read. `map.js` owns the
 * fetching, the source, the layers and the camera.
 *
 * ## Two parameters, not one
 *
 * A uuid and an 11-character token are not confusable, so ONE parameter
 * discriminated by the shape of its value would work. It is two because the
 * rule it encodes — a link-holder is never handed a uuid, and the two
 * endpoints scope themselves differently — belongs in the URL space where
 * the rest of the trips app keeps it, not inside a regex here. See
 * `apps/trips/views.py::_map_deep_link`.
 *
 * ## Consumed, never merely read
 *
 * `strip` exists because a parameter left in the address bar is a standing
 * instruction, not a record of how you got here: the map refetches its
 * overlays on several signals, and a `?trip=` still sitting there would fly
 * the camera back to the trip every time. `route_share` is stripped for the
 * same reason (`map.js::consumeRouteShareDeepLink`) — the difference is that
 * a route share ALSO lives in the session, so stripping it loses nothing,
 * whereas a trip is transient by choice and stripping it is the whole of its
 * lifetime. That is deliberate: a trip has a durable page of its own to go
 * back to, which the arrival banner links to.
 *
 * ## `?route=` (SNOW-1568)
 *
 * A trip's "The route" links to `/map/?route=<uuid>`, the route its
 * recorded line was saved as, which only that route's owner is shown. The
 * map opens the owner's route panel on it, as a tap on its line would.
 * Consumed the same way: `readRoute` names it, `stripRoute` removes it. It
 * is not one of `PARAMS`, because it is answered from the routes layer the
 * map already holds, not from a trip endpoint.
 *
 * ## `&observe=1` (SNOW-1570)
 *
 * The trip page's Add observation links to `/map/?trip=<uuid>&observe=1`.
 * `read` reports it as `observe: true` on a `trip` link (a link-holder's
 * `trip_share` arrival never observes: Add observation is for people on
 * the trip), and `strip` removes it with the trip parameters, since it is
 * an instruction about that arrival and nothing else. map.js opens the
 * trip's panel and starts its Add observation.
 *
 * ## `&tool=edit` (SNOW-1732, SNOW-1741)
 *
 * Edit route and Edit recording on the trip page, a Saved row or an upload
 * card link to `/map/?trip=<uuid>&tool=edit` (or `?route=<uuid>&tool=edit`).
 * `read` reports it as `tool` on a `trip` link, `readTool` names it for a
 * `?route=` arrival, and `strip` / `stripRoute` remove it with the line's
 * parameter. map.js opens the line's panel and then its edit: Edit
 * recording on a recording, Edit route on any other line. The `runs`
 * tool went with Choose runs (SNOW-1741), and is no tool now.
 *
 * ## `?line=<token>` (SNOW-1733)
 *
 * A line's own link, `/l/<token>/`, sends everyone but its owner (or, for
 * a trip, its organiser) to `/map/?line=<token>`. It is a third of `PARAMS`
 * (kind `'line'`), answered from `lines:geojson` through the same path a
 * `trip_share` arrival takes, and stripped with the others. It never
 * observes and opens no tool: the reader is not on the line.
 *
 * ## Exports (frozen `self.pwaTripDeepLinkCore`)
 *
 *   PARAMS                        — the three parameter names, in read order
 *   ROUTE_PARAM                   — `'route'` (SNOW-1568)
 *   OBSERVE_PARAM                 — `'observe'` (SNOW-1570)
 *   TOOL_PARAM                    — `'tool'` (SNOW-1732)
 *   read(search)                  → {param, kind, value, observe, tool} or null
 *   endpointFor(link, templates)  → the geojson URL, or null
 *   strip(search)                 → the query string with both, and
 *                                   `observe`, removed
 *   readRoute(search)             → the `?route=` uuid, or null
 *   stripRoute(search)            → the query string without it
 *   readTool(search)              → `'edit'` or null
 *
 * Every function here is pure, so it is unit-tested directly
 * (tests/js/test_trip_deeplink_core.js) with no browser and no map.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The two parameters, in the order they are read.
   *
   * `trip` first: a viewer who is both on the trip AND holding the link
   * should get the participant-scoped endpoint, which answers for a trip
   * whose share has since been revoked. A URL carrying both is not a shape
   * anything in this project emits, so the order is a tiebreak rather than
   * a contract — but an arbitrary one would be a silent coin-toss.
   *
   * `kind` is what `endpointFor` keys its template choice off, so the
   * parameter name and the identifier space it carries are named together
   * rather than re-derived.
   */
  var PARAMS = Object.freeze([
    Object.freeze({ param: 'trip', kind: 'uuid' }),
    Object.freeze({ param: 'trip_share', kind: 'token' }),
    // SNOW-1733: a line's one permanent link, followed by anyone it does
    // not belong to. Last: its owner is sent `?route=` or `?trip=` instead.
    Object.freeze({ param: 'line', kind: 'line' }),
  ]);

  /**
   * The placeholder each identifier space is spelled with, matching
   * `apps.public.map_shared.trip_url_templates`.
   *
   * @type {Object<string, string>}
   */
  var PLACEHOLDER = Object.freeze({
    uuid: '__UUID__',
    token: '__TOKEN__',
    line: '__TOKEN__',
  });

  /**
   * One trip deep link, as `read()` resolves it from a query string.
   *
   * @typedef {Object} TripDeepLink
   * @property {string} param The query parameter it was read from.
   * @property {string} kind The identifier space — `'uuid'`, `'token'` or
   *   `'line'` (SNOW-1733).
   * @property {string} value The identifier itself, still attacker-controlled.
   * @property {boolean} observe Whether the arrival should start Add
   *   observation (SNOW-1570): `observe=1` on a `trip` link only.
   * @property {?string} tool The tool to open (SNOW-1732): `'edit'` on a
   *   `trip` link only, else null.
   */

  /** Add observation on arrival (SNOW-1570). */
  var OBSERVE_PARAM = 'observe';

  /** Edit route or Edit recording on arrival (SNOW-1732, SNOW-1741). */
  var TOOL_PARAM = 'tool';

  /** The tools an arrival may open; anything else is no tool. */
  var TOOLS = Object.freeze(['edit']);

  /**
   * Read `&tool=`.
   *
   * @param {string} search A `location.search`, with or without its `?`.
   * @returns {?string} `'edit'`, or null.
   */
  function readTool(search) {
    if (typeof search !== 'string' || !search) return null;
    var value = new URLSearchParams(search).get(TOOL_PARAM);
    return value && TOOLS.indexOf(value) !== -1 ? value : null;
  }

  /**
   * Read whichever trip parameter a query string carries.
   *
   * @param {string} search A `location.search`, with or without its `?`.
   * @returns {?TripDeepLink} The link, or null when there is none.
   */
  function read(search) {
    if (typeof search !== 'string' || !search) return null;
    var params = new URLSearchParams(search);
    for (var i = 0; i < PARAMS.length; i += 1) {
      var value = params.get(PARAMS[i].param);
      // An empty value is no value: `?trip=` is a malformed link, and
      // fetching `/trips//route.geojson` for it would 404 noisily rather
      // than doing nothing quietly.
      if (value) {
        return {
          param: PARAMS[i].param,
          kind: PARAMS[i].kind,
          value: value,
          observe: PARAMS[i].param === 'trip' && params.get(OBSERVE_PARAM) === '1',
          tool: PARAMS[i].param === 'trip' ? readTool(search) : null,
        };
      }
    }
    return null;
  }

  /**
   * Build the geojson URL for one link from the page's URL templates.
   *
   * The value is percent-encoded into the template rather than
   * concatenated raw. Neither identifier space contains a character that
   * needs it — a uuid is hex and dashes, a token is `token_urlsafe` — but
   * the value arrives from the address bar, so it is attacker-controlled,
   * and a path built from it must not be assemblable into something else.
   *
   * @param {?TripDeepLink} link A `read()` result.
   * @param {?Object<string, ?string>} templates The `{uuid, token, line}` URL
   *   templates, keyed by the identifier space each parameter carries.
   * @returns {?string} The URL to fetch, or null when either is missing.
   */
  function endpointFor(link, templates) {
    if (!link || !templates) return null;
    var template = templates[link.kind];
    var placeholder = PLACEHOLDER[link.kind];
    if (!template || !placeholder) return null;
    if (template.indexOf(placeholder) === -1) return null;
    return template.replace(placeholder, encodeURIComponent(link.value));
  }

  /**
   * Remove EVERY trip parameter, and `observe`, from a query string.
   *
   * Both, not just the one that was read: a URL carrying `?trip` and
   * `?trip_share` together would otherwise keep the unread one, which is
   * the standing instruction this function exists to prevent. `observe`
   * goes with them, as it is about the same arrival (SNOW-1570).
   *
   * @param {string} search A `location.search`, with or without its `?`.
   * @returns {string} The remaining query string, `?`-prefixed, or ''.
   */
  function strip(search) {
    if (typeof search !== 'string' || !search) return '';
    var params = new URLSearchParams(search);
    for (var i = 0; i < PARAMS.length; i += 1) params.delete(PARAMS[i].param);
    params.delete(OBSERVE_PARAM);
    params.delete(TOOL_PARAM);
    var rest = params.toString();
    return rest ? '?' + rest : '';
  }

  /** The owner's route, opened by a trip's "The route" (SNOW-1568). */
  var ROUTE_PARAM = 'route';

  /**
   * Read `?route=<uuid>`.
   *
   * @param {string} search A `location.search`, with or without its `?`.
   * @returns {?string} The uuid, still attacker-controlled, or null when
   *   absent or empty.
   */
  function readRoute(search) {
    if (typeof search !== 'string' || !search) return null;
    var value = new URLSearchParams(search).get(ROUTE_PARAM);
    return value ? value : null;
  }

  /**
   * Remove `?route=` from a query string, for `strip`'s reasons.
   *
   * @param {string} search A `location.search`, with or without its `?`.
   * @returns {string} The remaining query string, `?`-prefixed, or ''.
   */
  function stripRoute(search) {
    if (typeof search !== 'string' || !search) return '';
    var params = new URLSearchParams(search);
    params.delete(ROUTE_PARAM);
    params.delete(TOOL_PARAM);
    var rest = params.toString();
    return rest ? '?' + rest : '';
  }

  self.pwaTripDeepLinkCore = Object.freeze({
    PARAMS: PARAMS,
    ROUTE_PARAM: ROUTE_PARAM,
    OBSERVE_PARAM: OBSERVE_PARAM,
    TOOL_PARAM: TOOL_PARAM,
    read: read,
    endpointFor: endpointFor,
    strip: strip,
    readRoute: readRoute,
    stripRoute: stripRoute,
    readTool: readTool,
  });
})();
