/*
 * static/js/recording_edit_core.js — Edit recording's pure half (SNOW-1741):
 * a recorded day's rows, what a selection may do, and what Save posts.
 *
 * The server lists the day's PIECES (routes:legs / trips:legs,
 * apps/routes/services/edits.py `recording_legs`): stretches of the
 * ORIGINAL that are each one climb, descent or lift, wholly kept or
 * hidden, in metres along it. A lift piece carries the climbs and descents
 * under it (`under`), so Run is shown before anything is saved. This
 * module groups the pieces into the panel's ROWS, applies the owner's
 * actions to its state and builds the body Save posts. No DOM, no globals
 * read at parse time, so every rule is covered in
 * tests/js/test_recording_edit_core.js. static/js/recording_edit.js is the
 * DOM half.
 *
 * ## Rows
 *
 * One row per piece, except:
 *
 *   * a lift's pieces of one hidden state are one row (a ride split by a
 *     kept window's edge is two);
 *   * a piece under MIN_ROW_VERTICAL_M (50 m) of its own vertical gets no
 *     row of its own: it travels with the row before it, or else the row
 *     after it, when that row is no lift and of the same hidden state.
 *     Only with neither does it stand alone, so every metre can be hidden;
 *   * a JOIN (`marks.joins`, a position) takes away the boundary between
 *     the two rows that meet there when both are shown and of one kind,
 *     both climbs or both descents. Otherwise it is ignored but kept:
 *     Hide, Show and trim never delete one. Save drops a join only when
 *     its position is no piece boundary at all.
 *
 * A row's kind is its biggest piece's; its figures are its pieces' summed,
 * so totals are summed point by point. Climbs and descents are numbered
 * apart, hidden ones included ("Descent 5"); a lift is "Lift".
 *
 * ## Selection and actions
 *
 * A selection is neighbouring rows: a tap next to it grows it, a tap on
 * its end shrinks it, a tap elsewhere starts again (`select`). Then:
 *
 *   Lift    — the selection becomes one lift (`lifts_added`, or the
 *             removal of a detected ride it exactly covers is undone).
 *             Offered with no lift and no hidden row selected.
 *   Run     — in Lift's place when one lift is selected: it is turned
 *             back into its climbs and descents (`lifts_removed` for a
 *             detected ride, or its own `lifts_added` entry dropped).
 *   Combine — joins at every boundary inside the selection. Needs two or
 *             more shown rows, all climbs or all descents.
 *   Hide    — the rows leave the map and the totals; in the list they
 *             stay, faint. Not offered when it would hide every row.
 *   Show    — in Hide's place when every selected row is hidden.
 *
 * Trim (`trim`): the map's two handles snap to row edges (`snapIndex`);
 * dragging one hides the rows it passes and shows again those it is drawn
 * back over.
 *
 * Save as line (SNOW-1743, `lineFromSelection`): the selection as a line
 * of its own, from the rows as the panel shows them now, unsaved Lift and
 * Combine changes included, without touching them. Its `stretches` are
 * metres along the original, one per run of shown non-lift rows: a lift
 * or a hidden row inside the selection ends one and starts the next, so
 * the line has a gap there. Its `label` names the first and last rows the
 * line holds, "Descent 6" or "Climb 4 – Descent 6".
 *
 * ## Exports (frozen `self.pwaRecordingEditCore`)
 *
 *   MIN_ROW_VERTICAL_M            — 50
 *   initial(answer)               → state from the legs answer
 *   rows(state)                   → the panel's rows
 *   fresh(state, row)             → whether a shown row is new since opening
 *   select(selection, index)      → the next selection, sorted indexes
 *   buttons(rows, selection)      → {lift, combine, hide} each {label, enabled}
 *   lift / run / combine / hide / show (state, rows, selection) → state
 *   trim(state, rows, side, index)→ state
 *   handles(rows)                 → {start, end} row indexes, or null
 *   snapIndex(rows, side, point, project) → the nearest row's index
 *   totals(rows)                  → {runs, legs, hidden, descentM, distanceM}
 *   countLine / figuresLine(sum, strings) → the foot's two lines
 *   rowLabel / rowFigures(row, strings)   → a row's text
 *   payload(state)                → {kept, marks} for Save
 *   changed(state)                → whether Save would change anything
 *   savable(state)                → changed, and something shown
 *   lineFromSelection(rows, selection, strings?)
 *                                 → {stretches, label} for Save as line,
 *                                   or null
 *   arrivalUrl(path, spec)        → "/map/?route=<uuid>&tool=edit"
 */

// @ts-check

(function () {
  'use strict';

  /** A row needs this much of its own vertical, in metres (Hugo, 2026-12-23). */
  var MIN_ROW_VERTICAL_M = 50;

  /** Two positions this near, in metres, are one (marks are 0.1 m). */
  var SAME_M = 0.05;

  /**
   * One piece, as the server lists it.
   *
   * @typedef {Object} Piece
   * @property {string} kind 'climb', 'descent' or 'lift'.
   * @property {number} from_m
   * @property {number} to_m
   * @property {number} distance_m
   * @property {number} ascent_m
   * @property {number} descent_m
   * @property {number} vertical_m
   * @property {?string} start "HH:MM", or null untimed.
   * @property {boolean} kept
   * @property {Array<Array<number>>} line
   * @property {?{source: string, from_m: number, to_m: number, kind: ?string}} lift
   * @property {Array<Piece>} under
   */

  /**
   * @typedef {Object} Marks
   * @property {Array<Array<any>>} lifts_added [from_m, to_m, kind]
   * @property {Array<Array<number>>} lifts_removed [from_m, to_m]
   * @property {Array<number>} joins
   */

  /**
   * @typedef {Object} State
   * @property {Array<Piece>} pieces
   * @property {Marks} marks
   * @property {string} start The payload it opened with, as JSON.
   * @property {Array<string>} seen The rows it opened with (`signature`).
   */

  /**
   * One row of the panel.
   *
   * @typedef {Object} Row
   * @property {string} kind
   * @property {Array<number>} pieces Indexes into the state's pieces.
   * @property {number} from_m
   * @property {number} to_m
   * @property {boolean} kept
   * @property {?{source: string, from_m: number, to_m: number, kind: ?string}} lift
   * @property {number} ascent_m
   * @property {number} descent_m
   * @property {number} distance_m
   * @property {number} vertical_m
   * @property {?string} start
   * @property {number} number Its place among its kind, from 1; 0 for a lift.
   * @property {Array<Array<number>>} line
   * @property {Array<Array<Array<number>>>} parts Its line, split where a
   *   signal gap falls between its pieces, to draw without bridging the gap.
   */

  /**
   * Interpolate `%(name)s` placeholders.
   *
   * @param {string} template
   * @param {Object<string, string|number>} values
   * @returns {string}
   */
  function fill(template, values) {
    return String(template).replace(/%\((\w+)\)s/g, function (_m, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : '';
    });
  }

  /**
   * @param {number} a
   * @param {number} b
   * @returns {boolean} Whether two positions are one.
   */
  function same(a, b) {
    return Math.abs(a - b) <= SAME_M;
  }

  /**
   * @param {Marks} marks
   * @returns {Marks} A deep copy.
   */
  function copyMarks(marks) {
    return {
      lifts_added: (marks.lifts_added || []).map(function (e) { return e.slice(); }),
      lifts_removed: (marks.lifts_removed || []).map(function (e) { return e.slice(); }),
      joins: (marks.joins || []).slice(),
    };
  }

  /**
   * @param {State} state
   * @param {Array<Piece>} pieces
   * @param {Marks} marks
   * @returns {State}
   */
  function next(state, pieces, marks) {
    return { pieces: pieces, marks: marks, start: state.start, seen: state.seen };
  }

  /**
   * The state the panel opens on.
   *
   * @param {{pieces?: Array<Piece>, marks?: Marks}} answer The legs answer.
   * @returns {State}
   */
  function initial(answer) {
    /** @type {Array<Piece>} */
    var pieces = answer && Array.isArray(answer.pieces) ? answer.pieces : [];
    var marks = copyMarks((answer && answer.marks) || { lifts_added: [], lifts_removed: [], joins: [] });
    /** @type {State} */
    var state = { pieces: pieces, marks: marks, start: '', seen: [] };
    state.start = JSON.stringify(payload(state));
    state.seen = rows(state).map(signature);
    return state;
  }

  /**
   * @param {Piece} piece
   * @returns {number} Its own vertical.
   */
  function verticalOf(piece) {
    return piece.kind === 'descent' ? piece.descent_m || 0 : piece.ascent_m || 0;
  }

  /**
   * @param {?{source: string, from_m: number, to_m: number}} a
   * @param {?{source: string, from_m: number, to_m: number}} b
   * @returns {boolean} Whether two pieces lie in one lift.
   */
  function sameLift(a, b) {
    return !!a && !!b && a.source === b.source && same(a.from_m, b.from_m) && same(a.to_m, b.to_m);
  }

  /**
   * A row from some of the state's pieces.
   *
   * @param {Array<Piece>} all
   * @param {Array<number>} indexes
   * @returns {Row}
   */
  function rowOf(all, indexes) {
    var members = indexes.map(function (i) { return all[i]; });
    var biggest = members[0];
    members.forEach(function (piece) {
      if (piece.kind === 'lift' && biggest.kind !== 'lift') biggest = piece;
      else if (biggest.kind !== 'lift' && verticalOf(piece) > verticalOf(biggest)) biggest = piece;
    });
    var row = {
      kind: biggest.kind,
      pieces: indexes.slice(),
      from_m: members[0].from_m,
      to_m: members[members.length - 1].to_m,
      kept: members[0].kept,
      lift: biggest.kind === 'lift' ? biggest.lift : null,
      ascent_m: 0,
      descent_m: 0,
      distance_m: 0,
      vertical_m: 0,
      start: members[0].start,
      number: 0,
      line: /** @type {Array<Array<number>>} */ ([]),
      parts: /** @type {Array<Array<Array<number>>>} */ ([]),
    };
    members.forEach(function (piece) {
      row.ascent_m += piece.ascent_m || 0;
      row.descent_m += piece.descent_m || 0;
      row.distance_m += piece.distance_m || 0;
      var points = piece.line || [];
      if (!points.length) return;
      var last = row.line[row.line.length - 1];
      // Pieces along one stretch meet at a shared point; a piece that starts
      // elsewhere follows a signal gap, so it begins a new drawn part rather
      // than drawing ground the recording never crossed.
      var joined = last && last[0] === points[0][0] && last[1] === points[0][1];
      if (!joined) row.parts.push([]);
      var part = row.parts[row.parts.length - 1];
      points.forEach(function (point) {
        var end = row.line[row.line.length - 1];
        if (!end || end[0] !== point[0] || end[1] !== point[1]) row.line.push(point);
        var tail = part[part.length - 1];
        if (!tail || tail[0] !== point[0] || tail[1] !== point[1]) part.push(point);
      });
    });
    row.vertical_m = row.kind === 'descent' ? row.descent_m : row.ascent_m;
    return row;
  }

  /**
   * The panel's rows, in order along the day.
   *
   * @param {State} state
   * @returns {Array<Row>}
   */
  function rows(state) {
    var pieces = state.pieces;
    /** @type {Array<Array<number>>} */
    var groups = [];
    // A lift's pieces of one hidden state are one row.
    pieces.forEach(function (piece, index) {
      var last = groups[groups.length - 1];
      var prev = last ? pieces[last[last.length - 1]] : null;
      if (piece.kind === 'lift' && prev && prev.kind === 'lift'
        && sameLift(prev.lift, piece.lift) && prev.kept === piece.kept) {
        last.push(index);
      } else {
        groups.push([index]);
      }
    });
    /** @param {Array<number>} group @returns {boolean} */
    function short(group) {
      return group.every(function (i) {
        return pieces[i].kind !== 'lift' && verticalOf(pieces[i]) < MIN_ROW_VERTICAL_M;
      });
    }
    /** @param {Array<number>} a @param {Array<number>} b @returns {boolean} */
    function travels(a, b) {
      var x = pieces[a[0]];
      var y = pieces[b[0]];
      return x.kind !== 'lift' && y.kind !== 'lift' && x.kept === y.kept;
    }
    // A short piece travels with the row before it…
    /** @type {Array<Array<number>>} */
    var merged = [];
    groups.forEach(function (group) {
      var last = merged[merged.length - 1];
      if (last && short(group) && travels(last, group)) last.push.apply(last, group);
      else merged.push(group);
    });
    // …or else the row after it.
    /** @type {Array<Array<number>>} */
    var settled = [];
    for (var i = 0; i < merged.length; i += 1) {
      var group = merged[i];
      var after = merged[i + 1];
      if (short(group) && after && !short(after) && travels(group, after)) {
        merged[i + 1] = group.concat(after);
      } else {
        settled.push(group);
      }
    }
    var built = settled.map(function (group) { return rowOf(pieces, group); });
    // A join takes away the boundary between two shown rows of one kind.
    var joins = state.marks.joins || [];
    /** @type {Array<Row>} */
    var joined = [];
    built.forEach(function (row) {
      var last = joined[joined.length - 1];
      var meets = last && joins.some(function (at) { return same(at, row.from_m); });
      if (meets && last.kept && row.kept && last.kind === row.kind && row.kind !== 'lift') {
        joined[joined.length - 1] = rowOf(pieces, last.pieces.concat(row.pieces));
      } else {
        joined.push(row);
      }
    });
    /** @type {Object<string, number>} */
    var counts = {};
    joined.forEach(function (row) {
      if (row.kind === 'lift') return;
      counts[row.kind] = (counts[row.kind] || 0) + 1;
      row.number = counts[row.kind];
    });
    return joined;
  }

  /**
   * @param {Row} row
   * @returns {string} What a row is, to tell whether it is new.
   */
  function signature(row) {
    return [row.kind, row.from_m.toFixed(1), row.to_m.toFixed(1), row.kept].join('|');
  }

  /**
   * Whether a shown row was made since the panel opened: a new lift, a
   * combined run, a leg shown again. The list tints it until Save.
   *
   * @param {State} state
   * @param {Row} row
   * @returns {boolean}
   */
  function fresh(state, row) {
    return row.kept && state.seen.indexOf(signature(row)) < 0;
  }

  /**
   * The selection after a tap on one row.
   *
   * @param {Array<number>} selection Sorted, neighbouring indexes.
   * @param {number} index The row tapped.
   * @returns {Array<number>}
   */
  function select(selection, index) {
    if (!selection.length) return [index];
    var low = selection[0];
    var high = selection[selection.length - 1];
    if (index === low - 1) return [index].concat(selection);
    if (index === high + 1) return selection.concat([index]);
    if (index === low && selection.length > 1) return selection.slice(1);
    if (index === high) return selection.slice(0, -1);
    return [index];
  }

  /**
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {Array<Row>}
   */
  function picked(all, selection) {
    return selection.map(function (i) { return all[i]; }).filter(Boolean);
  }

  /**
   * Which actions the bar offers for a selection.
   *
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {{lift: {label: string, enabled: boolean}, combine: {label: string, enabled: boolean},
   *   hide: {label: string, enabled: boolean}}}
   */
  function buttons(all, selection) {
    var chosen = picked(all, selection);
    var oneLift = chosen.length === 1 && chosen[0].kind === 'lift';
    var anyLift = chosen.some(function (row) { return row.kind === 'lift'; });
    var anyHidden = chosen.some(function (row) { return !row.kept; });
    var allHidden = chosen.length > 0 && !chosen.some(function (row) { return row.kept; });
    var kinds = chosen.map(function (row) { return row.kind; });
    var shownLeft = all.filter(function (row, i) {
      return row.kept && selection.indexOf(i) < 0;
    }).length;
    return {
      lift: {
        label: oneLift ? 'run' : 'lift',
        enabled: oneLift ? chosen[0].kept : chosen.length > 0 && !anyLift && !anyHidden,
      },
      combine: {
        label: 'combine',
        enabled: chosen.length > 1 && !anyHidden && !anyLift
          && kinds.every(function (kind) { return kind === kinds[0]; }),
      },
      hide: {
        label: allHidden ? 'show' : 'hide',
        enabled: chosen.length > 0 && (allHidden || shownLeft > 0),
      },
    };
  }

  /**
   * @param {Array<Array<any>>} list
   * @returns {Array<Array<any>>} Sorted by start.
   */
  function byStart(list) {
    return list.slice().sort(function (a, b) { return a[0] - b[0]; });
  }

  /**
   * The selection becomes one lift.
   *
   * @param {State} state
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {State}
   */
  function lift(state, all, selection) {
    var chosen = picked(all, selection);
    if (!buttons(all, selection).lift.enabled || chosen[0].kind === 'lift') return state;
    /** @type {Array<number>} */
    var indexes = [];
    chosen.forEach(function (row) { indexes.push.apply(indexes, row.pieces); });
    var under = indexes.map(function (i) { return state.pieces[i]; });
    var fromM = under[0].from_m;
    var toM = under[under.length - 1].to_m;
    var marks = copyMarks(state.marks);
    var restored = marks.lifts_removed.filter(function (entry) {
      return same(entry[0], fromM) && same(entry[1], toM);
    });
    var liftRef;
    if (restored.length) {
      marks.lifts_removed = marks.lifts_removed.filter(function (entry) { return restored.indexOf(entry) < 0; });
      liftRef = { source: 'detected', from_m: restored[0][0], to_m: restored[0][1], kind: null };
    } else {
      marks.lifts_added = byStart(marks.lifts_added.concat([[fromM, toM, null]]));
      liftRef = { source: 'added', from_m: fromM, to_m: toM, kind: null };
    }
    var row = rowOf(state.pieces, indexes);
    /** @type {Piece} */
    var piece = {
      kind: 'lift',
      from_m: fromM,
      to_m: toM,
      distance_m: row.distance_m,
      ascent_m: row.ascent_m,
      descent_m: row.descent_m,
      vertical_m: row.ascent_m,
      start: row.start,
      kept: true,
      line: row.line,
      lift: liftRef,
      under: under.map(function (p) { return Object.assign({}, p, { lift: null, under: [] }); }),
    };
    var pieces = state.pieces.slice(0, indexes[0])
      .concat([piece], state.pieces.slice(indexes[indexes.length - 1] + 1));
    return next(state, pieces, marks);
  }

  /**
   * One lift turned back into its climbs and descents.
   *
   * @param {State} state
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {State}
   */
  function run(state, all, selection) {
    var chosen = picked(all, selection);
    if (chosen.length !== 1 || chosen[0].kind !== 'lift' || !chosen[0].lift) return state;
    var ref = chosen[0].lift;
    var marks = copyMarks(state.marks);
    if (ref.source === 'added') {
      marks.lifts_added = marks.lifts_added.filter(function (entry) {
        return !(same(entry[0], ref.from_m) && same(entry[1], ref.to_m));
      });
    } else {
      marks.lifts_removed = byStart(marks.lifts_removed.concat([[ref.from_m, ref.to_m]]));
    }
    /** @type {Array<Piece>} */
    var pieces = [];
    state.pieces.forEach(function (piece) {
      if (piece.kind === 'lift' && sameLift(piece.lift, ref)) {
        (piece.under || []).forEach(function (u) {
          pieces.push(Object.assign({}, u, { kept: piece.kept, lift: null, under: [] }));
        });
      } else {
        pieces.push(piece);
      }
    });
    return next(state, pieces, marks);
  }

  /**
   * Joins at every boundary inside the selection.
   *
   * @param {State} state
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {State}
   */
  function combine(state, all, selection) {
    if (!buttons(all, selection).combine.enabled) return state;
    var chosen = picked(all, selection);
    var marks = copyMarks(state.marks);
    chosen.slice(1).forEach(function (row) {
      if (!marks.joins.some(function (at) { return same(at, row.from_m); })) {
        marks.joins.push(row.from_m);
      }
    });
    marks.joins.sort(function (a, b) { return a - b; });
    return next(state, state.pieces, marks);
  }

  /**
   * Set some rows' hidden state.
   *
   * @param {State} state
   * @param {Array<Row>} chosen
   * @param {boolean} kept
   * @returns {State}
   */
  function setKept(state, chosen, kept) {
    /** @type {Object<number, boolean>} */
    var hit = {};
    chosen.forEach(function (row) { row.pieces.forEach(function (i) { hit[i] = true; }); });
    var pieces = state.pieces.map(function (piece, i) {
      return hit[i] && piece.kept !== kept ? Object.assign({}, piece, { kept: kept }) : piece;
    });
    return next(state, pieces, state.marks);
  }

  /**
   * @param {State} state
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {State} The selected rows hidden.
   */
  function hide(state, all, selection) {
    if (!buttons(all, selection).hide.enabled) return state;
    return setKept(state, picked(all, selection), false);
  }

  /**
   * @param {State} state
   * @param {Array<Row>} all
   * @param {Array<number>} selection
   * @returns {State} The selected rows shown.
   */
  function show(state, all, selection) {
    return setKept(state, picked(all, selection), true);
  }

  /**
   * The first and last shown rows: where the map's two handles stand.
   *
   * @param {Array<Row>} all
   * @returns {?{start: number, end: number}}
   */
  function handles(all) {
    var start = -1;
    var end = -1;
    all.forEach(function (row, i) {
      if (!row.kept) return;
      if (start < 0) start = i;
      end = i;
    });
    return start < 0 ? null : { start: start, end: end };
  }

  /**
   * A handle dragged to a row edge: the rows it passed are hidden, and
   * those it was drawn back over are shown.
   *
   * @param {State} state
   * @param {Array<Row>} all
   * @param {string} side 'start' or 'end'.
   * @param {number} index The row the handle now stands at.
   * @returns {State}
   */
  function trim(state, all, side, index) {
    var ends = handles(all);
    if (!ends || index < 0 || index >= all.length) return state;
    var hidden = [];
    var shown = [];
    for (var i = 0; i < all.length; i += 1) {
      if (side === 'start') {
        if (i < index && all[i].kept) hidden.push(all[i]);
        if (i >= index && i < ends.start) shown.push(all[i]);
      } else {
        if (i > index && all[i].kept) hidden.push(all[i]);
        if (i <= index && i > ends.end) shown.push(all[i]);
      }
    }
    if (side === 'start' ? index > ends.end : index < ends.start) return state;
    return setKept(setKept(state, hidden, false), shown, true);
  }

  /**
   * The row whose start (or end) lies nearest a point on the screen.
   *
   * @param {Array<Row>} all
   * @param {string} side 'start' or 'end'.
   * @param {{x: number, y: number}} point
   * @param {(point: Array<number>) => {x: number, y: number}} project
   * @returns {number} Its index, or -1 with no rows.
   */
  function snapIndex(all, side, point, project) {
    var best = -1;
    var bestD = Infinity;
    all.forEach(function (row, i) {
      if (!row.line.length) return;
      var at = project(side === 'start' ? row.line[0] : row.line[row.line.length - 1]);
      var d = Math.hypot(at.x - point.x, at.y - point.y);
      if (d < bestD) {
        bestD = d;
        best = i;
      }
    });
    return best;
  }

  /**
   * The foot's totals, over the shown rows.
   *
   * @param {Array<Row>} all
   * @returns {{runs: number, legs: number, hidden: number, descentM: number, distanceM: number}}
   */
  function totals(all) {
    var sum = { runs: 0, legs: 0, hidden: 0, descentM: 0, distanceM: 0 };
    all.forEach(function (row) {
      if (!row.kept) {
        sum.hidden += 1;
        return;
      }
      sum.legs += 1;
      sum.distanceM += row.distance_m || 0;
      if (row.kind === 'lift') return;
      if (row.kind === 'descent') sum.runs += 1;
      sum.descentM += row.descent_m || 0;
    });
    return sum;
  }

  /**
   * @param {number} value
   * @returns {string} Whole metres, grouped: "2,931".
   */
  function grouped(value) {
    return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  /**
   * @param {number} metres
   * @param {Object<string, string>} strings
   * @returns {string} "6.1km"
   */
  function km(metres, strings) {
    return fill(strings['figure-km'], { value: (metres / 1000).toFixed(1) });
  }

  /**
   * The foot's count: "8 runs · 14 legs", and " · 1 hidden" with any.
   *
   * @param {{runs: number, legs: number, hidden: number}} sum
   * @param {Object<string, string>} strings
   * @returns {string}
   */
  function countLine(sum, strings) {
    var parts = [
      fill(strings[sum.runs === 1 ? 'runs-one' : 'runs-many'], { n: sum.runs }),
      fill(strings[sum.legs === 1 ? 'legs-one' : 'legs-many'], { n: sum.legs }),
    ];
    if (sum.hidden) parts.push(fill(strings['hidden-count'], { n: sum.hidden }));
    return parts.join(' · ');
  }

  /**
   * The foot's figures: "2,931m ↓ · 18.3km".
   *
   * @param {{descentM: number, distanceM: number}} sum
   * @param {Object<string, string>} strings
   * @returns {string}
   */
  function figuresLine(sum, strings) {
    return [
      fill(strings['figure-down'], { value: grouped(sum.descentM) }),
      km(sum.distanceM, strings),
    ].join(' · ');
  }

  /**
   * @param {Row} row
   * @param {Object<string, string>} strings
   * @returns {string} "Descent 3", "Climb 1" or "Lift".
   */
  function rowLabel(row, strings) {
    if (row.kind === 'lift') return strings.lift;
    return fill(strings[row.kind === 'climb' ? 'climb' : 'descent'], { n: row.number });
  }

  /**
   * A row's figures: a lift's rise ("529m ↑ · 1.5km"), a run's own
   * vertical ("71m · 0.4km").
   *
   * @param {Row} row
   * @param {Object<string, string>} strings
   * @returns {string}
   */
  function rowFigures(row, strings) {
    var vertical = row.kind === 'lift'
      ? fill(strings['figure-up'], { value: grouped(row.ascent_m) })
      : fill(strings['figure-m'], { value: grouped(row.vertical_m) });
    return vertical + ' · ' + km(row.distance_m, strings);
  }

  /**
   * What Save posts: the kept windows and the marks.
   *
   * @param {State} state
   * @returns {{kept: Array<Array<number>>, marks: Marks}}
   */
  function payload(state) {
    /** @type {Array<Array<number>>} */
    var kept = [];
    state.pieces.forEach(function (piece) {
      if (!piece.kept) return;
      var last = kept[kept.length - 1];
      if (last && same(last[1], piece.from_m)) last[1] = piece.to_m;
      else kept.push([piece.from_m, piece.to_m]);
    });
    var boundaries = state.pieces.slice(1).map(function (piece) { return piece.from_m; });
    state.pieces.forEach(function (piece) {
      (piece.under || []).slice(1).forEach(function (u) { boundaries.push(u.from_m); });
    });
    var marks = copyMarks(state.marks);
    // A join stays while its position is a boundary at all.
    marks.joins = marks.joins.filter(function (at) {
      return boundaries.some(function (b) { return same(b, at); });
    });
    return { kept: kept, marks: marks };
  }

  /**
   * @param {State} state
   * @returns {boolean} Whether Save would change anything.
   */
  function changed(state) {
    return JSON.stringify(payload(state)) !== state.start;
  }

  /**
   * @param {State} state
   * @returns {boolean} Whether Save is offered: a change, and a line left.
   */
  function savable(state) {
    return changed(state) && payload(state).kept.length > 0;
  }

  /**
   * @param {number} metres
   * @returns {number} Rounded to 0.1 m, the scale of `kept` and the marks.
   */
  function tenth(metres) {
    return Math.round(metres * 10) / 10;
  }

  /** The English names Save as line falls back to (SNOW-1743). */
  var LINE_STRINGS = Object.freeze({
    climb: 'Climb %(n)s',
    descent: 'Descent %(n)s',
    'line-range': '%(first)s – %(last)s',
  });

  /**
   * The selection as a line of its own, for Save as line (SNOW-1743).
   *
   * @param {Array<Row>} all The rows as the panel shows them now.
   * @param {Array<number>} selection Sorted indexes.
   * @param {Object<string, string>} [strings] `climb`, `descent` and
   *   `line-range`; English when not given.
   * @returns {?{stretches: Array<Array<number>>, label: string}} Null when
   *   the selection is not neighbouring rows, or holds no shown non-lift
   *   row.
   */
  function lineFromSelection(all, selection, strings) {
    var t = Object.assign({}, LINE_STRINGS, strings || {});
    if (!Array.isArray(selection) || !selection.length) return null;
    for (var i = 0; i < selection.length; i += 1) {
      if (selection[i] !== selection[0] + i || !all[selection[i]]) return null;
    }
    /** @type {Array<Array<number>>} */
    var stretches = [];
    /** @type {Array<Row>} */
    var held = [];
    var open = false;
    picked(all, selection).forEach(function (row) {
      if (!row.kept || row.kind === 'lift') {
        // A gap: the next row the line holds starts a new stretch.
        open = false;
        return;
      }
      held.push(row);
      var last = stretches[stretches.length - 1];
      if (open && last) last[1] = tenth(row.to_m);
      else stretches.push([tenth(row.from_m), tenth(row.to_m)]);
      open = true;
    });
    if (!held.length) return null;
    var first = rowLabel(held[0], t);
    var label = held.length === 1
      ? first
      : fill(t['line-range'], { first: first, last: rowLabel(held[held.length - 1], t) });
    return { stretches: stretches, label: label };
  }

  /**
   * The map arrival that opens a tool on a line: where an entry point
   * falls back to when the line is not on this map yet.
   *
   * @param {string} path The map's path.
   * @param {{tool: string, route?: ?string, trip?: ?string}} spec
   * @returns {string}
   */
  function arrivalUrl(path, spec) {
    var params = new URLSearchParams();
    if (spec.trip) params.set('trip', spec.trip);
    else if (spec.route) params.set('route', spec.route);
    params.set('tool', spec.tool);
    return path + '?' + params.toString();
  }

  self.pwaRecordingEditCore = Object.freeze({
    MIN_ROW_VERTICAL_M: MIN_ROW_VERTICAL_M,
    initial: initial,
    rows: rows,
    fresh: fresh,
    select: select,
    buttons: buttons,
    lift: lift,
    run: run,
    combine: combine,
    hide: hide,
    show: show,
    trim: trim,
    handles: handles,
    snapIndex: snapIndex,
    totals: totals,
    countLine: countLine,
    figuresLine: figuresLine,
    rowLabel: rowLabel,
    rowFigures: rowFigures,
    payload: payload,
    changed: changed,
    savable: savable,
    lineFromSelection: lineFromSelection,
    arrivalUrl: arrivalUrl,
  });
})();
