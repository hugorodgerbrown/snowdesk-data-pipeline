/*
 * tests/js/test_csrf_cookie.js — Vitest tests for static/js/csrf_cookie.js
 * (SNOW-1541).
 *
 * The one reader of the CSRF cookie. It reads the cookie the page's
 * <meta name="csrf-cookie-name"> names, falls back to Django's `csrftoken`
 * without one, answers '' when the cookie is absent, and picks the named
 * cookie out of several. The module is imported by tests/js/setup.js for
 * every suite, as both shells load it for every page; it is re-imported here
 * only to make the dependency explicit.
 */

import { afterEach, describe, expect, it } from 'vitest';

import '../../static/js/csrf_cookie.js';

const csrf = window.pwaCsrf;

/** Name the cookie on the page, as the shells' meta tag does. */
function nameCookie(name) {
  const meta = document.createElement('meta');
  meta.setAttribute('name', 'csrf-cookie-name');
  meta.setAttribute('content', name);
  document.head.appendChild(meta);
}

/** Expire every cookie jsdom holds. */
function clearCookies() {
  for (const pair of document.cookie.split(';')) {
    const name = pair.split('=')[0].trim();
    if (name) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT`;
  }
}

afterEach(() => {
  document.querySelectorAll('meta[name="csrf-cookie-name"]').forEach((m) => m.remove());
  clearCookies();
});

describe('token', () => {
  it('reads the cookie the meta tag names', () => {
    nameCookie('snowdesk_csrftoken');
    document.cookie = 'snowdesk_csrftoken=tok-named';

    expect(csrf.token()).toBe('tok-named');
  });

  it("ignores Django's cookie when the page names another", () => {
    nameCookie('snowdesk_csrftoken');
    document.cookie = 'csrftoken=tok-old';

    expect(csrf.token()).toBe('');
  });

  it("falls back to Django's csrftoken with no meta tag", () => {
    document.cookie = 'csrftoken=tok-default';

    expect(csrf.token()).toBe('tok-default');
  });

  it('falls back to csrftoken when the meta tag is empty', () => {
    nameCookie('  ');
    document.cookie = 'csrftoken=tok-default';

    expect(csrf.token()).toBe('tok-default');
  });

  it('is empty when there is no cookie', () => {
    nameCookie('snowdesk_csrftoken');

    expect(csrf.token()).toBe('');
  });

  it('picks the named cookie out of several', () => {
    nameCookie('staging_snowdesk_csrftoken');
    document.cookie = 'snowdesk_csrftoken=prod';
    document.cookie = 'staging_snowdesk_csrftoken=staging';
    document.cookie = 'x_staging_snowdesk_csrftoken=suffix';
    document.cookie = 'theme=dark';

    expect(csrf.token()).toBe('staging');
  });

  it('reads the meta tag at call time, not at load', () => {
    document.cookie = 'csrftoken=before';
    document.cookie = 'snowdesk_csrftoken=after';
    expect(csrf.token()).toBe('before');

    nameCookie('snowdesk_csrftoken');
    expect(csrf.token()).toBe('after');
  });

  it('decodes an encoded value', () => {
    nameCookie('snowdesk_csrftoken');
    document.cookie = 'snowdesk_csrftoken=a%2Bb';

    expect(csrf.token()).toBe('a+b');
  });

  it('is frozen', () => {
    expect(Object.isFrozen(csrf)).toBe(true);
  });
});
