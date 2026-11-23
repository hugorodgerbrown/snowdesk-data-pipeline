// @ts-check
/*
 * static/js/account_time_zone.js — the account's time zone from the browser
 * (SNOW-1551).
 *
 * Two jobs, both keyed off the zone the browser reports
 * (``Intl.DateTimeFormat().resolvedOptions().timeZone``):
 *
 *   1. Sign-up. Every ``input[data-browser-time-zone]`` (RegisterForm's
 *      hidden ``time_zone``, accounts/register.html) gets the browser's zone,
 *      so a new account is saved with it and nothing is asked of the person.
 *
 *   2. The once-per-sign-in notice
 *      (accounts/partials/_time_zone_notice.html, which public/base.html
 *      includes on the first page of a session and which loads this file).
 *      The notice carries the saved zone and the declined zone:
 *        - no saved zone: post ``auto`` and show nothing, so an existing
 *          account is filled as at sign-up;
 *        - the browser's zone differs from both: reveal the notice, its
 *          words filled with the browser zone's friendly name;
 *        - "Update" posts ``set``; "Keep …" posts ``decline``.
 *      Once answered, the zone is noted in sessionStorage, so a copy of the
 *      page served from a cache cannot offer the same switch twice in one
 *      session.
 *
 * Posts go to the notice's ``data-url`` (accounts:time_zone) with the
 * ``X-Requested-With: fetch`` header, which selects the view's 204/400
 * contract, and the CSRF token from static/js/csrf_cookie.js. Fire and
 * forget: a failed post means the notice is offered again next sign-in.
 *
 * The friendly name is the IANA city segment with underscores as spaces —
 * the rule ``apps.accounts.services.time_zone.zone_label`` applies on the
 * server, so "Keep Zurich time" and "London time" read alike.
 *
 * Every visible string comes from #account-time-zone-strings-template via
 * window.pwaStrings.read(), with the English as the fallback.
 *
 * Markup contract (_time_zone_notice.html):
 *   #account-time-zone                    the wrapper; data-url,
 *                                         data-saved-zone, data-declined-zone
 *   #account-time-zone-notice             the notice (hidden until offered)
 *   #account-time-zone-notice-title       its first line
 *   #account-time-zone-notice-body        its second line
 *   #account-time-zone-update             the Update button
 *   [data-action="dismiss"] (in notice)   the Keep button
 */

(function () {
  'use strict';

  var ROOT_ID = 'account-time-zone';
  var NOTICE_ID = 'account-time-zone-notice';
  // The zone this tab's session has already answered the notice for.
  var ANSWERED_KEY = 'snowdesk.timeZone.answered';

  /** @returns {string} the browser's IANA zone, or '' when it gives none. */
  function browserZone() {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch (_err) {
      return '';
    }
  }

  /**
   * The friendly name of a zone: its last segment, underscores as spaces.
   *
   * @param {string} zone
   * @returns {string}
   */
  function zoneLabel(zone) {
    var parts = String(zone || '').split('/');
    return (parts[parts.length - 1] || '').replace(/_/g, ' ');
  }

  /** @returns {string} the CSRF token, or '' without csrf_cookie.js. */
  function csrfToken() {
    return self.pwaCsrf ? self.pwaCsrf.token() : '';
  }

  /**
   * @param {string} key
   * @returns {string}
   */
  function readSession(key) {
    try {
      return window.sessionStorage.getItem(key) || '';
    } catch (_err) {
      return '';
    }
  }

  /**
   * @param {string} key
   * @param {string} value
   */
  function writeSession(key, value) {
    try {
      window.sessionStorage.setItem(key, value);
    } catch (_err) {
      // Private mode or storage disabled: the server's session flag still
      // keeps the notice to once per sign-in.
    }
  }

  /**
   * Post one action to the time-zone view.
   *
   * @param {string} url
   * @param {string} action ``set``, ``auto`` or ``decline``
   * @param {string} zone
   */
  function post(url, action, zone) {
    var body = new URLSearchParams();
    body.set('action', action);
    body.set('time_zone', zone);
    try {
      fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-Requested-With': 'fetch',
          'X-CSRFToken': csrfToken(),
          'Content-Type': 'application/x-www-form-urlencoded',
        },
        body: body.toString(),
      }).catch(function () {
        // Offline or refused: offered again at the next sign-in.
      });
    } catch (_err) {
      // No fetch at all; nothing better to do.
    }
  }

  /** Fill the sign-up form's hidden zone input(s). */
  function fillInputs() {
    var zone = browserZone();
    if (!zone) return;
    document
      .querySelectorAll('input[data-browser-time-zone]')
      .forEach(function (input) {
        if (input instanceof HTMLInputElement) input.value = zone;
      });
  }

  /**
   * The note an answer leaves in sessionStorage: the signed-in account and
   * the zone it answered, so one account's answer never silences another's
   * offer after a sign-out and sign-in in the same tab.
   *
   * @param {string} zone The browser zone answered.
   * @returns {string} The token stored under ANSWERED_KEY.
   */
  function answeredToken(zone) {
    var meta = document.querySelector('meta[name="pwa-user-id"]');
    var user = (meta && meta.getAttribute('content')) || '';
    return user + '|' + zone;
  }

  /** Offer, fill or stay silent, as the notice's data says. */
  function runNotice() {
    var root = document.getElementById(ROOT_ID);
    var notice = document.getElementById(NOTICE_ID);
    if (!root || !notice) return;
    var zone = browserZone();
    var url = root.dataset.url || '';
    if (!zone || !url) return;
    var saved = root.dataset.savedZone || '';
    var declined = root.dataset.declinedZone || '';

    if (!saved) {
      post(url, 'auto', zone);
      return;
    }
    if (zone === saved || zone === declined) return;
    var answered = answeredToken(zone);
    if (readSession(ANSWERED_KEY) === answered) return;

    var strings = self.pwaStrings.read('account-time-zone-strings-template', {
      title: 'Your device is on %(zone)s time.',
      body: 'Use %(zone)s time for Snowdesk emails?',
    });
    var values = { zone: zoneLabel(zone) };
    var interpolate = self.pwaStrings.interpolate;
    var title = document.getElementById(NOTICE_ID + '-title');
    var bodyEl = document.getElementById(NOTICE_ID + '-body');
    if (title) title.textContent = interpolate(strings.title, values);
    if (bodyEl) bodyEl.textContent = interpolate(strings.body, values);

    /**
     * @param {string} action
     */
    function answer(action) {
      writeSession(ANSWERED_KEY, answered);
      if (notice) notice.classList.add('hidden');
      post(url, action, zone);
    }

    var update = document.getElementById('account-time-zone-update');
    if (update) {
      update.addEventListener('click', function () {
        answer('set');
      });
    }
    var keep = notice.querySelector('[data-action="dismiss"]');
    if (keep) {
      keep.addEventListener('click', function () {
        answer('decline');
      });
    }
    notice.classList.remove('hidden');
  }

  fillInputs();
  runNotice();
})();
