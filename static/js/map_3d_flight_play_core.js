// @ts-check
/*
 * static/js/map_3d_flight_play_core.js — the clock a live 3D flight plays
 * on (SNOW-1549).
 *
 * The recorder steps a fly-past frame by frame (map_3d_flight.js's
 * frame(t)); a live flight plays it in real time, so something has to turn
 * animation-frame timestamps into the flight's `t`, 0 to 1. That is this
 * clock, kept pure (no map, no DOM, no requestAnimationFrame of its own) so
 * Vitest can pin it.
 *
 * createClock({seconds, maxDeltaMs}) returns a clock that is fed each
 * frame's timestamp, in milliseconds as requestAnimationFrame gives it:
 *
 *   tick(now) — the flight's t after this frame, 0..1. The first tick
 *     starts the clock and answers 0. Each later tick adds the time since
 *     the one before, but never more than maxDeltaMs, so a stall (a long
 *     task, a hidden tab, a tile decode) resumes where it was rather than
 *     jumping ahead. t reaches 1 at `seconds` of play and stays there.
 *   pause() / resume() — a paused clock ignores ticks and answers the t it
 *     paused at; the first tick after resume() only takes its timestamp,
 *     so the pause adds no time.
 *   t() / done() / paused() — the clock's state now.
 *
 * Exposes window.pwaMap3dFlightPlayCore:
 *   DEFAULT_MAX_DELTA_MS / createClock(options)
 */
(function () {
  'use strict';

  /**
   * The most one frame may move the clock, in milliseconds: three frames at
   * 60 Hz. A frame that took longer than this was a stall, not play.
   */
  const DEFAULT_MAX_DELTA_MS = 50;

  /**
   * @typedef {{
   *   tick: (now: number) => number,
   *   pause: () => void,
   *   resume: () => void,
   *   t: () => number,
   *   done: () => boolean,
   *   paused: () => boolean,
   * }} Clock
   */

  /**
   * A clock that turns animation-frame timestamps into the flight's t.
   *
   * @param {{seconds: number, maxDeltaMs?: number}} options
   * @returns {Clock}
   */
  function createClock(options) {
    const seconds = options && options.seconds > 0 ? options.seconds : 0;
    if (!seconds) throw new Error('createClock needs seconds > 0');
    const maxDeltaMs = options.maxDeltaMs && options.maxDeltaMs > 0 ? options.maxDeltaMs : DEFAULT_MAX_DELTA_MS;
    const lengthMs = seconds * 1000;
    let playedMs = 0;
    /** The timestamp of the last tick counted, or null before the first. */
    let last = /** @type {?number} */ (null);
    let isPaused = false;

    const t = () => Math.min(1, playedMs / lengthMs);

    /**
     * @param {number} now
     * @returns {number}
     */
    const tick = (now) => {
      if (isPaused || !Number.isFinite(now)) return t();
      if (last !== null) {
        const delta = now - last;
        if (delta > 0) playedMs += Math.min(delta, maxDeltaMs);
      }
      last = now;
      return t();
    };

    const pause = () => {
      isPaused = true;
    };

    const resume = () => {
      if (!isPaused) return;
      isPaused = false;
      last = null;
    };

    return Object.freeze({
      tick,
      pause,
      resume,
      t,
      done: () => playedMs >= lengthMs,
      paused: () => isPaused,
    });
  }

  self.pwaMap3dFlightPlayCore = Object.freeze({ DEFAULT_MAX_DELTA_MS, createClock });
})();
