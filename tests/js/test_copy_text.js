/*
 * tests/js/test_copy_text.js — the /claude/ page's Copy button
 * (static/js/copy_text.js, SNOW-1606), run in jsdom against the markup
 * public/claude/_connector_address.html renders.
 *
 *   - with a clipboard, the hidden button is revealed;
 *   - a click writes data-copy-value, says "Copied" from the strings
 *     <template> on the button and in its status, and puts the label
 *     back after two seconds;
 *   - a refused write leaves the label alone;
 *   - with no navigator.clipboard the button stays hidden and a click
 *     does nothing.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const ADDRESS = 'https://snowdesk.example/api/mcp/';

/** Render the address, its hidden button and the strings template. */
function render() {
  document.body.innerHTML = `
    <code data-testid="claude-address">${ADDRESS}</code>
    <div>
      <button type="button" data-action="copy-text"
              data-copy-value="${ADDRESS}" hidden>Copy</button>
      <span role="status" data-copy-status></span>
    </div>
    <template id="copy-text-strings-template">
      <span data-string="copied">Kopiert</span>
    </template>`;
}

/**
 * Stub the clipboard (or remove it), then load the module.
 *
 * @param {((text: string) => Promise<void>) | null} writeText
 */
async function load(writeText) {
  Object.defineProperty(window.navigator, 'clipboard', {
    configurable: true,
    value: writeText ? { writeText: vi.fn(writeText) } : undefined,
  });
  vi.resetModules();
  await import('../../static/js/copy_text.js');
}

/** @returns {HTMLButtonElement} the copy button */
function button() {
  return /** @type {HTMLButtonElement} */ (document.querySelector('[data-action="copy-text"]'));
}

/** @returns {HTMLElement} the visually hidden status beside the button */
function status() {
  return /** @type {HTMLElement} */ (document.querySelector('[data-copy-status]'));
}

/** Let the clipboard promise settle. */
async function settle() {
  await Promise.resolve();
  await Promise.resolve();
}

describe('copy_text', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    render();
  });

  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('reveals the button where the clipboard can be written', async () => {
    await load(() => Promise.resolve());
    expect(button().hidden).toBe(false);
  });

  it('writes the value, says Copied, then restores the label', async () => {
    await load(() => Promise.resolve());
    button().click();
    await settle();

    expect(window.navigator.clipboard.writeText).toHaveBeenCalledWith(ADDRESS);
    expect(button().textContent).toBe('Kopiert');
    expect(status().textContent).toBe('Kopiert');

    vi.advanceTimersByTime(2000);
    expect(button().textContent).toBe('Copy');
    expect(status().textContent).toBe('');
  });

  it('leaves the label alone when the write is refused', async () => {
    await load(() => Promise.reject(new Error('denied')));
    button().click();
    await settle();

    expect(button().textContent).toBe('Copy');
  });

  it('keeps the button hidden with no clipboard', async () => {
    await load(null);
    expect(button().hidden).toBe(true);
    button().click();
    await settle();
    expect(button().textContent).toBe('Copy');
  });
});
