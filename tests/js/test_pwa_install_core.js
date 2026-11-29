/*
 * tests/js/test_pwa_install_core.js — when Snowdesk may ask to be installed
 * (SNOW-1513): the visit history, the eligibility gate, each moment's own
 * rule and the pitch by platform, in static/js/pwa_install_core.js.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/pwa_install_core.js';

const core = self.pwaInstallCore;

const DAY_MS = 24 * 60 * 60 * 1000;
const NOW = Date.UTC(2026, 10, 17, 12);

/** A signed-in phone reader on their second visit, otherwise clear. */
const SECOND_VISIT = {
  signedIn: true,
  phone: true,
  standalone: false,
  online: true,
  midTask: false,
  promptedThisVisit: false,
  visits: 2,
  now: NOW,
};

describe('recordVisit', () => {
  it('counts three sessions on three days as three visits', () => {
    let history = [];
    history = core.recordVisit(history, NOW - 2 * DAY_MS, false);
    history = core.recordVisit(history, NOW - DAY_MS, false);
    history = core.recordVisit(history, NOW, false);
    expect(history).toHaveLength(3);
  });

  it('counts two page loads in one session once', () => {
    let history = core.recordVisit([], NOW, false);
    history = core.recordVisit(history, NOW + 60_000, true);
    expect(history).toEqual([NOW]);
  });

  it('prunes visits older than 14 days', () => {
    const history = core.recordVisit([NOW - 15 * DAY_MS, NOW - 13 * DAY_MS], NOW, false);
    expect(history).toEqual([NOW - 13 * DAY_MS, NOW]);
  });

  it('reads a corrupt history as none', () => {
    expect(core.recordVisit('garbage', NOW, false)).toEqual([NOW]);
    expect(core.recordVisit([null, 'x', NOW - DAY_MS], NOW, true)).toEqual([NOW - DAY_MS]);
  });
});

describe('eligible', () => {
  it('is true on the second visit otherwise', () => {
    expect(core.eligible(SECOND_VISIT)).toBe(true);
  });

  it.each([
    ['signed out', { signedIn: false }],
    ['desktop or tablet width', { phone: false }],
    ['standalone', { standalone: true }],
    ['offline, by radio or forced mode', { online: false }],
    ['mid-task', { midTask: true }],
    ['already prompted this visit', { promptedThisVisit: true }],
    ['the first visit', { visits: 1 }],
  ])('is false when %s', (_label, change) => {
    expect(core.eligible({ ...SECOND_VISIT, ...change })).toBe(false);
  });
});

describe('momentAllowed', () => {
  it('refuses every moment but menu and download on the first visit', () => {
    const first = { ...SECOND_VISIT, visits: 1 };
    for (const moment of ['alerts', 'saved', 'visit']) {
      expect(core.momentAllowed(moment, first)).toBe(false);
    }
    expect(core.momentAllowed('menu', first)).toBe(true);
    expect(core.momentAllowed('download', first)).toBe(true);
  });

  it('allows alerts and saved from the second visit', () => {
    for (const moment of ['alerts', 'saved']) {
      expect(core.momentAllowed(moment, SECOND_VISIT)).toBe(true);
    }
  });

  it('needs three visits for the visit moment', () => {
    expect(core.momentAllowed('visit', SECOND_VISIT)).toBe(false);
    expect(core.momentAllowed('visit', { ...SECOND_VISIT, visits: 3 })).toBe(true);
  });

  it('holds the visit moment back for 30 days after a dismissal', () => {
    const third = { ...SECOND_VISIT, visits: 3 };
    expect(core.momentAllowed('visit', { ...third, dismissedAt: NOW - 29 * DAY_MS })).toBe(false);
    expect(core.momentAllowed('visit', { ...third, dismissedAt: NOW - 31 * DAY_MS })).toBe(true);
  });

  it('does not hold the other moments back after a dismissal', () => {
    expect(core.momentAllowed('saved', { ...SECOND_VISIT, dismissedAt: NOW })).toBe(true);
  });

  it('lets menu through the cool-off and the once-per-visit key', () => {
    const env = { ...SECOND_VISIT, dismissedAt: NOW, promptedThisVisit: true, midTask: true };
    expect(core.momentAllowed('menu', env)).toBe(true);
  });

  it.each([
    ['signed out', { signedIn: false }],
    ['desktop', { phone: false }],
    ['standalone', { standalone: true }],
  ])('refuses menu when %s', (_label, change) => {
    expect(core.momentAllowed('menu', { ...SECOND_VISIT, ...change })).toBe(false);
  });

  it('refuses a moment it does not know', () => {
    expect(core.momentAllowed('splash', SECOND_VISIT)).toBe(false);
  });
});

describe('inCoolOff', () => {
  it('treats a missing or corrupt timestamp as no dismissal', () => {
    expect(core.inCoolOff(undefined, NOW)).toBe(false);
    expect(core.inCoolOff(Number.NaN, NOW)).toBe(false);
    expect(core.inCoolOff(0, NOW)).toBe(false);
  });
});

describe('the download moment (SNOW-1589)', () => {
  it('is the reader asking: signed out, first visit, mid-task, prompted, dismissed', () => {
    const env = {
      ...SECOND_VISIT,
      signedIn: false,
      visits: 1,
      midTask: true,
      promptedThisVisit: true,
      dismissedAt: NOW,
      online: false,
    };
    expect(core.momentAllowed('download', env)).toBe(true);
  });

  it.each([
    ['desktop', { phone: false }],
    ['standalone', { standalone: true }],
  ])('is refused when %s', (_label, change) => {
    expect(core.momentAllowed('download', { ...SECOND_VISIT, ...change })).toBe(false);
  });
});

describe('downloadsNeedApp', () => {
  it.each([
    ['a phone browser', { phone: true, standalone: false }, true],
    ['the installed app', { phone: true, standalone: true }, false],
    ['desktop', { phone: false, standalone: false }, false],
  ])('in %s is %s', (_label, env, expected) => {
    expect(core.downloadsNeedApp(env)).toBe(expected);
  });
});
