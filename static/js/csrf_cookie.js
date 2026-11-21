// @ts-check
/*
 * static/js/csrf_cookie.js — the CSRF token from Django's cookie (SNOW-1541).
 *
 * Seven scripts post with an ``X-CSRFToken`` header and each read Django's
 * ``csrftoken`` cookie by name. SNOW-1541 renamed the cookie — it is
 * ``snowdesk_csrftoken`` in production, shared across snowdesk.info, and
 * staging's is named apart — so the name is the server's to say. Both shells
 * render it as ``<meta name="csrf-cookie-name">`` (the ``csrf_cookie_name``
 * context processor), and this module is the one reader of it.
 *
 *   - ``token()`` — the cookie's value, decoded, or '' when there is none.
 *
 * The meta tag and the cookie are both read at call time, not at load: the
 * token rotates when the reader signs in, and a script may ask before or
 * after that. Without the tag it falls back to Django's ``csrftoken``.
 *
 * Loaded first among the deferred scripts in ``public/base.html`` and
 * ``explorer/base.html``, so it precedes every caller wherever their tags
 * sit. Holds no state and touches nothing but ``document``.
 */
(function () {
  'use strict';

  /** Django's own name, used when the page does not name the cookie. */
  const DEFAULT_NAME = 'csrftoken';

  /**
   * The CSRF cookie's name, as the page's meta tag gives it.
   *
   * @returns {string}
   */
  function cookieName() {
    const meta = document.querySelector('meta[name="csrf-cookie-name"]');
    const name = meta ? (meta.getAttribute('content') || '').trim() : '';
    return name || DEFAULT_NAME;
  }

  /**
   * Decode a cookie value, or return it as it is when it is not encoded.
   *
   * @param {string} value
   * @returns {string}
   */
  function decode(value) {
    try {
      return decodeURIComponent(value);
    } catch (_err) {
      return value;
    }
  }

  /**
   * The CSRF token: the named cookie's value, or '' when it is absent.
   *
   * The cookies are split by hand rather than matched by a pattern built
   * from the name, so no character in a name needs escaping.
   *
   * @returns {string}
   */
  function token() {
    const name = cookieName();
    const pairs = document.cookie ? document.cookie.split(';') : [];
    for (const pair of pairs) {
      const at = pair.indexOf('=');
      if (at < 0) continue;
      if (pair.slice(0, at).trim() === name) return decode(pair.slice(at + 1).trim());
    }
    return '';
  }

  self.pwaCsrf = Object.freeze({ token: token });
})();
