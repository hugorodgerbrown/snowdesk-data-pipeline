/*
 * tests/js/test_recording_edit_core.js — Edit recording's pure half
 * (static/js/recording_edit_core.js, SNOW-1741).
 *
 * Pieces group into rows: a lift's pieces are one row, a piece under 50 m
 * of vertical travels with its neighbour, and a join merges two shown rows
 * of one kind. A selection is neighbouring rows. Lift and Run swap, and
 * write `lifts_added` / `lifts_removed`; Combine writes joins; Hide and
 * Show swap and never delete a mark; the trim handles snap to row edges.
 * The foot sums only shown rows, and Save posts the kept windows and the
 * marks, with nothing to save until something changed. Save as line
 * (SNOW-1743, `lineFromSelection`) turns a selection into metre stretches
 * along the original and a label, a lift or hidden row leaving a gap.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/recording_edit_core.js';

const core = self.pwaRecordingEditCore;

const STRINGS = {
  climb: 'Climb %(n)s',
  descent: 'Descent %(n)s',
  lift: 'Lift',
  'runs-one': '1 run',
  'runs-many': '%(n)s runs',
  'legs-one': '1 leg',
  'legs-many': '%(n)s legs',
  'hidden-count': '%(n)s hidden',
  'figure-km': '%(value)skm',
  'figure-m': '%(value)sm',
  'figure-up': '%(value)sm ↑',
  'figure-down': '%(value)sm ↓',
};

/**
 * One piece as the server lists it.
 *
 * @param {string} kind
 * @param {number} fromM
 * @param {number} toM
 * @param {number} vertical Its own vertical.
 * @param {object} [overrides]
 * @returns {object}
 */
function piece(kind, fromM, toM, vertical, overrides = {}) {
  return {
    kind,
    from_m: fromM,
    to_m: toM,
    distance_m: toM - fromM,
    ascent_m: kind === 'descent' ? 0 : vertical,
    descent_m: kind === 'descent' ? vertical : 0,
    vertical_m: vertical,
    start: null,
    kept: true,
    line: [[fromM / 1000, 46], [toM / 1000, 46]],
    lift: null,
    under: [],
    ...overrides,
  };
}

/**
 * A detected lift piece, with the climb it covers under it.
 *
 * @param {number} fromM
 * @param {number} toM
 * @param {object} [overrides]
 * @returns {object}
 */
function liftPiece(fromM, toM, overrides = {}) {
  return piece('lift', fromM, toM, 500, {
    lift: { source: 'detected', from_m: fromM, to_m: toM, kind: 'chair' },
    under: [piece('climb', fromM, toM, 500)],
    ...overrides,
  });
}

const EMPTY = { lifts_added: [], lifts_removed: [], joins: [] };

/**
 * A day: descent, lift, descent, climb, descent.
 *
 * @returns {object}
 */
function day() {
  return {
    pieces: [
      piece('descent', 0, 1000, 400),
      liftPiece(1000, 2000),
      piece('descent', 2000, 3000, 300),
      piece('climb', 3000, 3500, 200),
      piece('descent', 3500, 4500, 250),
    ],
    marks: EMPTY,
  };
}

describe('rows', () => {
  it('lists one row per piece, numbered by kind', () => {
    const state = core.initial(day());
    const rows = core.rows(state);
    expect(rows.map((r) => core.rowLabel(r, STRINGS))).toEqual([
      'Descent 1', 'Lift', 'Descent 2', 'Climb 1', 'Descent 3',
    ]);
  });

  it("joins one lift's pieces of one hidden state into one row", () => {
    const answer = day();
    answer.pieces.splice(1, 1, liftPiece(1000, 2000, { to_m: 1500 }), liftPiece(1000, 2000, { from_m: 1500 }));
    const rows = core.rows(core.initial(answer));
    expect(rows).toHaveLength(5);
    expect(rows[1].pieces).toEqual([1, 2]);
  });

  it('lets a short piece travel with the row before it', () => {
    const answer = day();
    answer.pieces.splice(3, 0, piece('climb', 3000, 3050, 20));
    answer.pieces[4] = piece('climb', 3050, 3500, 200);
    answer.pieces.splice(1, 0, piece('climb', 1000, 1000.5, 0));
    answer.pieces[2].from_m = 1000.5;
    const rows = core.rows(core.initial(answer));
    expect(rows[0].pieces).toEqual([0, 1]);
    expect(rows[0].to_m).toBe(1000.5);
    expect(rows[2].pieces).toEqual([3, 4]);
  });

  it('keeps a row in one part along one stretch', () => {
    const rows = core.rows(core.initial(day()));
    expect(rows[0].parts).toEqual([[[0, 46], [1, 46]]]);
  });

  it('starts a new part where a signal gap falls inside a row', () => {
    const answer = day();
    // A short descent after a gap: its line starts away from the row's end.
    answer.pieces.splice(1, 0, piece('descent', 1000, 1000, 10, { line: [[1.2, 46.1], [1.3, 46.1]] }));
    const rows = core.rows(core.initial(answer));
    expect(rows[0].pieces).toEqual([0, 1]);
    expect(rows[0].parts).toEqual([[[0, 46], [1, 46]], [[1.2, 46.1], [1.3, 46.1]]]);
    expect(rows[0].line).toHaveLength(4);
  });

  it('lets a short piece at the start travel with the row after it', () => {
    const answer = day();
    answer.pieces.unshift(piece('climb', -40, 0, 10));
    const rows = core.rows(core.initial(answer));
    expect(rows[0].pieces).toEqual([0, 1]);
    expect(rows[0].kind).toBe('descent');
  });

  it('keeps a short piece alone when neither neighbour will take it', () => {
    const answer = {
      pieces: [liftPiece(0, 1000), piece('descent', 1000, 1020, 10), liftPiece(1020, 2000)],
      marks: EMPTY,
    };
    expect(core.rows(core.initial(answer))).toHaveLength(3);
  });

  it('merges two shown rows of one kind at a join', () => {
    const answer = {
      pieces: [piece('descent', 0, 1000, 400), piece('descent', 1000, 2000, 300)],
      marks: { ...EMPTY, joins: [1000] },
    };
    const rows = core.rows(core.initial(answer));
    expect(rows).toHaveLength(1);
    expect(rows[0].descent_m).toBe(700);
  });

  it('ignores a join between a shown and a hidden row', () => {
    const answer = {
      pieces: [piece('descent', 0, 1000, 400), piece('descent', 1000, 2000, 300, { kept: false })],
      marks: { ...EMPTY, joins: [1000] },
    };
    expect(core.rows(core.initial(answer))).toHaveLength(2);
  });
});

describe('select', () => {
  it('grows next to the selection, shrinks at an end and restarts elsewhere', () => {
    expect(core.select([], 2)).toEqual([2]);
    expect(core.select([2], 3)).toEqual([2, 3]);
    expect(core.select([2, 3], 1)).toEqual([1, 2, 3]);
    expect(core.select([1, 2, 3], 1)).toEqual([2, 3]);
    expect(core.select([2, 3], 3)).toEqual([2]);
    expect(core.select([2], 2)).toEqual([]);
    expect(core.select([2, 3], 0)).toEqual([0]);
  });
});

describe('buttons', () => {
  const state = core.initial(day());
  const rows = core.rows(state);

  it('offers Lift and Hide on a descent and a climb, and no Combine across kinds', () => {
    const b = core.buttons(rows, [2, 3]);
    expect(b.lift).toEqual({ label: 'lift', enabled: true });
    expect(b.combine.enabled).toBe(false);
    expect(b.hide).toEqual({ label: 'hide', enabled: true });
  });

  it('turns Lift into Run on one lift, and offers no Combine with a lift', () => {
    expect(core.buttons(rows, [1]).lift).toEqual({ label: 'run', enabled: true });
    expect(core.buttons(rows, [0, 1]).lift.enabled).toBe(false);
    expect(core.buttons(rows, [0, 1]).combine.enabled).toBe(false);
  });

  it('turns Hide into Show when every selected row is hidden', () => {
    const hidden = core.hide(state, rows, [0]);
    expect(core.buttons(core.rows(hidden), [0]).hide.label).toBe('show');
    expect(core.buttons(core.rows(hidden), [0]).lift.enabled).toBe(false);
  });

  it('will not hide every row', () => {
    expect(core.buttons(rows, [0, 1, 2, 3, 4]).hide.enabled).toBe(false);
  });
});

describe('lift and run', () => {
  it('marks the selection as one added lift, its kind unknown', () => {
    const state = core.initial(day());
    const lifted = core.lift(state, core.rows(state), [3]);
    expect(lifted.marks.lifts_added).toEqual([[3000, 3500, null]]);
    const rows = core.rows(lifted);
    expect(rows[3].kind).toBe('lift');
    expect(core.fresh(lifted, rows[3])).toBe(true);
    expect(core.changed(lifted)).toBe(true);
  });

  it('turns an added lift back by dropping its mark', () => {
    const state = core.initial(day());
    const lifted = core.lift(state, core.rows(state), [3]);
    const back = core.run(lifted, core.rows(lifted), [3]);
    expect(back.marks.lifts_added).toEqual([]);
    expect(core.rows(back)[3].kind).toBe('climb');
    expect(core.changed(back)).toBe(false);
  });

  it('removes a detected ride, showing the climb under it, and Lift restores it', () => {
    const state = core.initial(day());
    const ran = core.run(state, core.rows(state), [1]);
    expect(ran.marks.lifts_removed).toEqual([[1000, 2000]]);
    expect(core.rowLabel(core.rows(ran)[1], STRINGS)).toBe('Climb 1');
    const again = core.lift(ran, core.rows(ran), [1]);
    expect(again.marks.lifts_removed).toEqual([]);
    expect(again.marks.lifts_added).toEqual([]);
    expect(core.changed(again)).toBe(false);
  });
});

describe('combine', () => {
  it('writes a join at each boundary inside the selection', () => {
    const answer = {
      pieces: [
        piece('descent', 0, 1000, 400),
        piece('descent', 1000, 2000, 300),
        piece('descent', 2000, 3000, 200),
      ],
      marks: EMPTY,
    };
    const state = core.initial(answer);
    expect(core.buttons(core.rows(state), [0, 1, 2]).combine.enabled).toBe(true);
    const joined = core.combine(state, core.rows(state), [0, 1, 2]);
    expect(joined.marks.joins).toEqual([1000, 2000]);
    expect(core.rows(joined)).toHaveLength(1);
    expect(core.payload(joined).marks.joins).toEqual([1000, 2000]);
  });

  it('keeps a join through Hide and Show', () => {
    const answer = {
      pieces: [piece('descent', 0, 1000, 400), piece('descent', 1000, 2000, 300), piece('climb', 2000, 2500, 300)],
      marks: { ...EMPTY, joins: [1000] },
    };
    const state = core.initial(answer);
    const hidden = core.hide(state, core.rows(state), [0]);
    expect(hidden.marks.joins).toEqual([1000]);
    // Hidden, the join is ignored: the run lists as its two halves.
    expect(core.rows(hidden)).toHaveLength(3);
    const shown = core.show(hidden, core.rows(hidden), [0, 1]);
    expect(core.rows(shown)).toHaveLength(2);
    expect(core.changed(shown)).toBe(false);
  });
});

describe('hide, show and the totals', () => {
  it('leaves a hidden row in the list and out of the totals', () => {
    const state = core.initial(day());
    const hidden = core.hide(state, core.rows(state), [0]);
    const rows = core.rows(hidden);
    expect(rows).toHaveLength(5);
    expect(rows[0].kept).toBe(false);
    const sum = core.totals(rows);
    expect(sum).toEqual({ runs: 2, legs: 4, hidden: 1, descentM: 550, distanceM: 3500 });
    expect(core.countLine(sum, STRINGS)).toBe('2 runs · 4 legs · 1 hidden');
    expect(core.figuresLine(sum, STRINGS)).toBe('550m ↓ · 3.5km');
    expect(core.payload(hidden).kept).toEqual([[1000, 4500]]);
  });

  it('writes figures for a run and a lift', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.rowFigures(rows[0], STRINGS)).toBe('400m · 1.0km');
    expect(core.rowFigures(rows[1], STRINGS)).toBe('500m ↑ · 1.0km');
    expect(core.countLine({ runs: 1, legs: 1, hidden: 0 }, STRINGS)).toBe('1 run · 1 leg');
  });
});

describe('trim', () => {
  it('stands its handles on the first and last shown rows', () => {
    expect(core.handles(core.rows(core.initial(day())))).toEqual({ start: 0, end: 4 });
  });

  it('hides the rows a handle passes and shows those it is drawn back over', () => {
    const state = core.initial(day());
    const cut = core.trim(state, core.rows(state), 'start', 2);
    expect(core.payload(cut).kept).toEqual([[2000, 4500]]);
    const back = core.trim(cut, core.rows(cut), 'start', 1);
    expect(core.payload(back).kept).toEqual([[1000, 4500]]);
    const end = core.trim(back, core.rows(back), 'end', 3);
    expect(core.payload(end).kept).toEqual([[1000, 3500]]);
  });

  it('will not pass the other handle', () => {
    const state = core.initial(day());
    const cut = core.trim(state, core.rows(state), 'end', 1);
    expect(core.trim(cut, core.rows(cut), 'start', 3)).toBe(cut);
  });

  it("snaps to the nearest row's edge", () => {
    const rows = core.rows(core.initial(day()));
    const project = (p) => ({ x: p[0] * 1000, y: 0 });
    expect(core.snapIndex(rows, 'start', { x: 2100, y: 0 }, project)).toBe(2);
    expect(core.snapIndex(rows, 'end', { x: 3400, y: 0 }, project)).toBe(3);
    expect(core.snapIndex([], 'end', { x: 0, y: 0 }, project)).toBe(-1);
  });
});

describe('payload and saving', () => {
  it('posts the whole line and no marks before anything changes', () => {
    const state = core.initial(day());
    expect(core.payload(state)).toEqual({ kept: [[0, 4500]], marks: EMPTY });
    expect(core.changed(state)).toBe(false);
    expect(core.savable(state)).toBe(false);
  });

  it('drops a join that is no piece boundary', () => {
    const state = core.initial({ ...day(), marks: { ...EMPTY, joins: [1234] } });
    expect(core.payload(state).marks.joins).toEqual([]);
  });

  it('keeps a join at a boundary under a lift', () => {
    const answer = day();
    answer.pieces[1].under = [piece('climb', 1000, 1500, 250), piece('climb', 1500, 2000, 250)];
    const state = core.initial({ ...answer, marks: { ...EMPTY, joins: [1500] } });
    expect(core.payload(state).marks.joins).toEqual([1500]);
  });

  it('builds the fallback arrival for a route or a trip', () => {
    expect(core.arrivalUrl('/map/', { tool: 'edit', route: 'r1' })).toBe('/map/?route=r1&tool=edit');
    expect(core.arrivalUrl('/map/', { tool: 'edit', trip: 't1' })).toBe('/map/?trip=t1&tool=edit');
  });
});

describe('lineFromSelection (SNOW-1743)', () => {
  const LINE = { ...STRINGS, 'line-range': '%(first)s – %(last)s' };

  it('makes one row a line of one stretch, in metres', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.lineFromSelection(rows, [0], LINE)).toEqual({
      stretches: [[0, 1000]],
      label: 'Descent 1',
    });
  });

  it('runs several rows into one stretch, named first to last', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.lineFromSelection(rows, [2, 3, 4], LINE)).toEqual({
      stretches: [[2000, 4500]],
      label: 'Descent 2 – Descent 3',
    });
  });

  it('rounds to a tenth of a metre', () => {
    const answer = { pieces: [piece('descent', 10.04, 999.96, 400)], marks: EMPTY };
    const rows = core.rows(core.initial(answer));
    expect(core.lineFromSelection(rows, [0], LINE).stretches).toEqual([[10, 1000]]);
  });

  it('splits the stretches at a lift inside the selection', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.lineFromSelection(rows, [0, 1, 2], LINE)).toEqual({
      stretches: [[0, 1000], [2000, 3000]],
      label: 'Descent 1 – Descent 2',
    });
  });

  it('splits the stretches at a hidden row inside the selection', () => {
    const state = core.initial(day());
    const hidden = core.hide(state, core.rows(state), [3]);
    const rows = core.rows(hidden);
    expect(core.lineFromSelection(rows, [2, 3, 4], LINE).stretches).toEqual([
      [2000, 3000],
      [3500, 4500],
    ]);
  });

  it('never names the line after a lift or a hidden row at its edge', () => {
    const state = core.initial(day());
    const rows = core.rows(state);
    // A lift at the start: the line is Descent 2 alone.
    expect(core.lineFromSelection(rows, [1, 2], LINE)).toEqual({
      stretches: [[2000, 3000]],
      label: 'Descent 2',
    });
    // A hidden row at the end: still one leg left, named alone.
    const hidden = core.rows(core.hide(state, rows, [3]));
    expect(core.lineFromSelection(hidden, [2, 3], LINE)).toEqual({
      stretches: [[2000, 3000]],
      label: 'Descent 2',
    });
    // At both ends.
    expect(core.lineFromSelection(hidden, [1, 2, 3], LINE).label).toBe('Descent 2');
  });

  it('honours an unsaved Combine, and leaves the state alone', () => {
    const answer = {
      pieces: [
        piece('descent', 0, 1000, 400),
        piece('descent', 1000, 2000, 300),
        piece('climb', 2000, 2500, 300),
      ],
      marks: EMPTY,
    };
    const state = core.initial(answer);
    const joined = core.combine(state, core.rows(state), [0, 1]);
    const before = JSON.stringify(joined);
    const rows = core.rows(joined);
    expect(core.lineFromSelection(rows, [0], LINE)).toEqual({
      stretches: [[0, 2000]],
      label: 'Descent 1',
    });
    expect(JSON.stringify(joined)).toBe(before);
    expect(core.changed(joined)).toBe(true);
  });

  it('honours an unsaved Lift: its rows leave the line as a gap', () => {
    const answer = {
      pieces: [
        piece('descent', 0, 1000, 400),
        piece('climb', 1000, 2000, 300),
        piece('descent', 2000, 3000, 300),
      ],
      marks: EMPTY,
    };
    const state = core.initial(answer);
    const lifted = core.lift(state, core.rows(state), [1]);
    const rows = core.rows(lifted);
    expect(core.lineFromSelection(rows, [0, 1, 2], LINE)).toEqual({
      stretches: [[0, 1000], [2000, 3000]],
      label: 'Descent 1 – Descent 2',
    });
  });

  it('is null for rows that are not neighbours, or lifts alone', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.lineFromSelection(rows, [0, 2], LINE)).toBeNull();
    expect(core.lineFromSelection(rows, [1], LINE)).toBeNull();
    expect(core.lineFromSelection(rows, [], LINE)).toBeNull();
    expect(core.lineFromSelection(rows, [9], LINE)).toBeNull();
  });

  it('falls back to English names', () => {
    const rows = core.rows(core.initial(day()));
    expect(core.lineFromSelection(rows, [3, 4]).label).toBe('Climb 1 – Descent 3');
  });
});
