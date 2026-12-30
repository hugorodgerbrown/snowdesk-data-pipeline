/*
 * tests/js/_subject_nav.js — stands in for base.html's head script
 * (SNOW-1774): sets <html data-subject-nav>, the one thing that says the
 * five subject panels are in use, by the same rule.
 */

/**
 * @param {boolean} narrow Whether the screen is under 640px.
 * @returns {void}
 */
export function placeSubjectNav(narrow) {
  const root = document.documentElement;
  root.toggleAttribute('data-subject-nav', narrow
    ? root.hasAttribute('data-phone-tabs') && root.hasAttribute('data-app-bar')
    : root.hasAttribute('data-side-nav'));
}

/** Undo it, with the attributes it reads. */
export function clearSubjectNav() {
  for (const name of ['data-subject-nav', 'data-phone-tabs', 'data-app-bar', 'data-side-nav']) {
    document.documentElement.removeAttribute(name);
  }
}
