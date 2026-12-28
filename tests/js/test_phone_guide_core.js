/*
 * tests/js/test_phone_guide_core.js — whether the walkthrough of the phone's
 * menus opens by itself (SNOW-1756, SNOW-1771): static/js/phone_guide_core.js,
 * a pure module.
 */

import { beforeAll, describe, expect, it } from 'vitest';

let core;
beforeAll(async () => {
  await import('../../static/js/phone_guide_core.js');
  core = self.pwaPhoneGuideCore;
});

const at = (over = {}) => ({
  inGate: true, installed: true, state: null, introSeen: false, introOpen: false, linked: false, busy: false, ...over,
});

describe('isNew', () => {
  it('is a reader whose first intro is up, on a phone with the bar', () => {
    expect(core.isNew(at({ introOpen: true }))).toBe(true);
  });

  it.each([
    ['the bar is not drawn', { inGate: false }],
    ['the intro is not up', { introOpen: false }],
    ['the intro was seen before and asked for again', { introSeen: true }],
    ['a card is already owed', { state: 'due' }],
    ['a card was shown', { state: 'shown' }],
  ])('is not one where %s', (_label, over) => {
    expect(core.isNew(at({ introOpen: true, ...over }))).toBe(false);
  });
});

describe('cardFor', () => {
  it.each([
    ['the walkthrough to a new reader', { state: 'due', introSeen: true }, 'tour'],
    ['the walkthrough where the intro was not recorded', { state: 'due' }, 'tour'],
    ['the walkthrough to one who knew the first bar (SNOW-1771)', { introSeen: true }, 'tour'],
    ['nothing before the intro has been seen', {}, null],
    ['nothing once a card was shown', { state: 'shown', introSeen: true }, null],
  ])('opens %s', (_label, over, card) => {
    expect(core.cardFor(at(over))).toBe(card);
  });

  it.each([
    ['came straight to the map', {}, 'tour'],
    ['saw the intro on the homepage', { introSeen: true }, 'tour'],
    ['is owed it', { state: 'due' }, 'tour'],
    ['was shown a card', { state: 'shown', introSeen: true }, null],
  ])('in a browser, one who %s (SNOW-1768)', (_label, over, card) => {
    expect(core.cardFor(at({ installed: false, ...over }))).toBe(card);
  });

  it.each([
    ['outside the gate', { inGate: false }],
    ['over the intro', { introOpen: true }],
    ['over a link that opened something', { linked: true }],
    ['over anything on the map', { busy: true }],
  ])('opens nothing %s', (_label, over) => {
    expect(core.cardFor(at({ state: 'due', introSeen: true, ...over }))).toBeNull();
    expect(core.cardFor(at({ introSeen: true, ...over }))).toBeNull();
  });
});
