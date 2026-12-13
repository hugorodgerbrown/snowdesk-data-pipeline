/*
 * tests/js/test_suunto_older.js — "Import old trips"' count and button
 * (SNOW-1670), run in jsdom against the markup suunto/older.html renders.
 *
 *   - at load nothing is ticked: the count is hidden, the button reads
 *     "Import" and is disabled;
 *   - ticking two shows "2 chosen" and "Import 2", enabled;
 *   - unticking back to 0 disables it again;
 *   - a disabled ("In Snowdesk") box never counts;
 *   - a row swapped in later ("Show older") counts when ticked;
 *   - the words come from the strings <template>.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

/** Render the page's form and strings template. */
function renderPage() {
  document.body.innerHTML = `
    <form data-testid="suunto-older-form">
      <div id="months">
        <input type="checkbox" name="workout" value="a">
        <input type="checkbox" name="workout" value="b">
        <input type="checkbox" name="workout" value="c">
        <input type="checkbox" name="workout" value="in" checked disabled>
      </div>
      <span data-suunto-older-count hidden></span>
      <button type="submit" id="suunto-older-import">Import</button>
    </form>
    <template id="suunto-older-strings-template">
      <span data-string="chosen">%(count)s ausgewählt</span>
      <span data-string="importN">%(count)s importieren</span>
      <span data-string="import">Importieren</span>
    </template>`;
}

/** Load the module afresh against the rendered page. */
async function load() {
  vi.resetModules();
  await import('../../static/js/suunto_older.js');
}

/**
 * Tick or untick one box, as a click would.
 *
 * @param {string} value
 * @param {boolean} checked
 */
function tick(value, checked = true) {
  const box = /** @type {HTMLInputElement} */ (
    document.querySelector(`input[value="${value}"]`)
  );
  box.checked = checked;
  box.dispatchEvent(new Event('change', { bubbles: true }));
}

/** @returns {HTMLButtonElement} */
function button() {
  return /** @type {HTMLButtonElement} */ (
    document.getElementById('suunto-older-import')
  );
}

/** @returns {HTMLElement} */
function count() {
  return /** @type {HTMLElement} */ (
    document.querySelector('[data-suunto-older-count]')
  );
}

describe('suunto_older', () => {
  beforeEach(async () => {
    renderPage();
    await load();
  });

  it('starts with nothing chosen: no count, button disabled', () => {
    expect(count().hidden).toBe(true);
    expect(button().textContent).toBe('Importieren');
    expect(button().disabled).toBe(true);
  });

  it('follows the ticks, and ignores a disabled box', () => {
    tick('a');
    tick('b');

    expect(count().hidden).toBe(false);
    expect(count().textContent).toBe('2 ausgewählt');
    expect(button().textContent).toBe('2 importieren');
    expect(button().disabled).toBe(false);
  });

  it('is disabled again at 0', () => {
    tick('a');
    tick('a', false);

    expect(count().hidden).toBe(true);
    expect(button().textContent).toBe('Importieren');
    expect(button().disabled).toBe(true);
  });

  it('counts a row swapped in later', () => {
    const later = document.createElement('input');
    later.type = 'checkbox';
    later.name = 'workout';
    later.value = 'later';
    document.getElementById('months')?.appendChild(later);

    tick('later');

    expect(button().textContent).toBe('1 importieren');
  });
});
