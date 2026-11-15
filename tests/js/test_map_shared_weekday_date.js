/*
 * tests/js/test_map_shared_weekday_date.js — the date row's words behind
 * map_modes: every day by its weekday and date, "Sun 15 Nov", where the row
 * said "Today" on today until 15 Nov 2026 (map_shared.js formatDateWeekday).
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, describe, expect, it } from 'vitest';

const here = path.dirname(fileURLToPath(import.meta.url));
const SOURCE = readFileSync(path.join(here, '../../static/js/map_shared.js'), 'utf8');

/** A fresh copy of map_shared.js's weekday formatter, in its own scope. */
const format = () => new Function(`${SOURCE}\nreturn formatDateWeekday;`)();

afterEach(() => {
  document.documentElement.lang = '';
});

describe('formatDateWeekday', () => {
  it('names today by its weekday and date, with no year', () => {
    document.documentElement.lang = 'en-gb';
    expect(format()('2026-11-15', '2026-11-15')).toBe('Sun 15 Nov');
  });

  it('names another day of this year the same way', () => {
    document.documentElement.lang = 'en-gb';
    expect(format()('2026-04-08', '2026-11-15')).toBe('Wed 8 Apr');
  });

  it('adds the year for a day in another year, so a season over New Year is unambiguous', () => {
    document.documentElement.lang = 'en-gb';
    expect(format()('2025-12-31', '2026-01-02')).toBe('Wed, 31 Dec 2025');
  });

  it('adds the year when today is not known', () => {
    document.documentElement.lang = 'en-gb';
    expect(format()('2026-11-15', undefined)).toBe('Sun, 15 Nov 2026');
  });

  it("speaks the page's language", () => {
    document.documentElement.lang = 'fr';
    expect(format()('2026-11-15', '2026-11-15')).toBe('dim. 15 nov.');
  });
});
