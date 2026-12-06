/*
 * tests/js/test_resort_share.js — the resort page's Share button
 * (static/js/resort_share.js, SNOW-1627), in jsdom against the markup
 * public/resort.html renders.
 *
 *   - a click hands the button's URL, made absolute, and title to
 *     window.pwaShare.shareOrCopy;
 *   - "copied" and "failed" reveal the page's own status line; "shared"
 *     and "cancelled" say nothing;
 *   - a click elsewhere does nothing.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/resort_share.js';

const core = self.pwaResortShareCore;

/** Render the title row's Share button and its hidden status lines. */
function render() {
  document.body.innerHTML = `
    <button type="button" data-resort-share="/resorts/zermatt/" data-share-title="Zermatt">
      <svg></svg>
    </button>
    <p role="status" data-share-status="copied" hidden>Link copied</p>
    <p role="status" data-share-status="failed" hidden>Couldn't share</p>
    <p data-testid="elsewhere">Elsewhere</p>`;
}

/** @param {string} outcome What shareOrCopy resolves with. */
function stubShare(outcome) {
  const shareOrCopy = vi.fn(() => Promise.resolve(outcome));
  Object.defineProperty(window, 'pwaShare', {
    configurable: true,
    value: { shareOrCopy },
  });
  return shareOrCopy;
}

/** @param {Element} el */
function click(el) {
  const event = new MouseEvent('click', { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'target', { value: el });
  return core.handleClick(event, document);
}

describe('resort share', () => {
  beforeEach(() => {
    render();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    delete window.pwaShare;
  });

  it('shares the absolute page URL with its title', async () => {
    const shareOrCopy = stubShare('shared');
    await click(document.querySelector('svg'));
    expect(shareOrCopy).toHaveBeenCalledWith(
      `${window.location.origin}/resorts/zermatt/`,
      'Zermatt',
    );
  });

  it('says "copied" for a while when the clipboard took it', async () => {
    stubShare('copied');
    await click(document.querySelector('button'));
    const line = document.querySelector('[data-share-status="copied"]');
    expect(line.hidden).toBe(false);
    vi.advanceTimersByTime(4000);
    expect(line.hidden).toBe(true);
  });

  it('says nothing when the sheet was used or dismissed', async () => {
    stubShare('cancelled');
    await click(document.querySelector('button'));
    for (const line of document.querySelectorAll('[data-share-status]')) {
      expect(line.hidden).toBe(true);
    }
  });

  it('says "failed" when the share rejects', async () => {
    Object.defineProperty(window, 'pwaShare', {
      configurable: true,
      value: { shareOrCopy: () => Promise.reject(new Error('no')) },
    });
    await click(document.querySelector('button'));
    expect(document.querySelector('[data-share-status="failed"]').hidden).toBe(false);
  });

  it('ignores a click elsewhere', () => {
    const shareOrCopy = stubShare('shared');
    expect(click(document.querySelector('[data-testid="elsewhere"]'))).toBeNull();
    expect(shareOrCopy).not.toHaveBeenCalled();
  });

  it('maps outcomes to status lines', () => {
    expect(core.statusFor('copied')).toBe('copied');
    expect(core.statusFor('failed')).toBe('failed');
    expect(core.statusFor('shared')).toBeNull();
    expect(core.absoluteUrl('/x/', 'https://snowdesk.example')).toBe(
      'https://snowdesk.example/x/',
    );
  });
});
