/*
 * static/js/debug_log_panel.js — the on-page reader for window.pwaDebugLog
 * (SNOW-812).
 *
 * Paints ``#debug-log-list`` (templates/includes/_debug_log_panel.html)
 * from the recorder in static/js/debug_log.js, and owns the controls
 * beside it: Record, the source filter, Copy and Clear, and the top edge
 * that resizes the drawer (drag, or the arrow keys; remembered per device).
 *
 * It also owns every way IN: the network menu's "Debug log" switch
 * (includes/_connection_panel.html), which turns the drawer on and off, and
 * the /offline/ debug page's "Open debug log" button. Since 2 Dec 2026
 * (Hugo) the panel is a drawer docked under the footer, like a browser
 * console, rather than a card floating bottom-left over the map's controls,
 * and it has no handle of its own: Hugo called the corner pill "the most
 * annoying part".
 *
 * Loaded only where that partial is rendered — behind the ``debug_log``
 * waffle flag, i.e. for GRP_DEBUG — so it self-guards on the markup being
 * present and otherwise returns at once.
 *
 * Why a panel and not the console: the whole point is a phone with no
 * devtools attached, usually offline, often mid-download. Copy is
 * therefore not a convenience — it is the only way a trace gets off the
 * device that produced it.
 *
 * Repaint policy
 * --------------
 * The recorder notifies on every line, and a burst emits hundreds. Each
 * notification schedules a repaint on the next animation frame rather
 * than painting inline, so a burst costs one render. Nothing repaints
 * at all while the panel is collapsed — the reader
 * is not looking, and the point of this module is to observe the page's
 * behaviour without changing it.
 */

(function () {
  'use strict';

  const root = document.getElementById('debug-log');
  if (!root || !window.pwaDebugLog) return;

  // The network menu's switch. Absent where nav.html renders no network
  // menu (the GPX Explorer), so every use is optional.
  const toggle = document.getElementById('nav-debug-log');
  const body = document.getElementById('debug-log-body');
  const list = document.getElementById('debug-log-list');
  const statusEl = document.getElementById('debug-log-status');
  const enabledBox = document.getElementById('debug-log-enabled');
  const filterEl = document.getElementById('debug-log-filter');

  // SNOW-620: server-translated copy, English literals as the fallback.
  const STRINGS = self.pwaStrings.read('debug-log-strings-template', {
    off: 'not recording',
    empty: 'Nothing recorded yet.',
    copied: 'copied',
    'copy-failed': 'copy failed',
  });

  // Whether the panel is expanded. Per-device and remembered, so a reload
  // mid-investigation — which is half of what an investigation here
  // consists of — comes back with the panel where it was.
  const OPEN_KEY = 'pwa.debugLog.open';

  let rafToken = null;

  /**
   * Colour a row by outcome, not by source. Reading a trace is scanning
   * for the line that went wrong, and 'miss'/'error'/'found: false' is
   * what that looks like across every producer here.
   *
   * @param {object} row
   * @returns {string} A design-token text class.
   */
  function toneClass(row) {
    const d = row.detail || {};
    const bad =
      d.error === true ||
      d.found === false ||
      d.usable === false ||
      d.result === 'miss' ||
      d.result === 'unclassified' ||
      (typeof d.failed === 'number' && d.failed > 0);
    if (bad) return 'text-status-error-text';
    const good =
      d.result === 'hit' || d.result === 'hit-after-reenumerate' || d.found === true;
    return good ? 'text-status-success-text' : 'text-text-2';
  }

  /**
   * Render one row as a list item: timestamp, source, event, then the
   * detail as `k=v` pairs. Built with textContent throughout — the detail
   * values include URLs and region ids that arrive from a server payload,
   * and this panel is not a reason to hand-roll an escaping bug.
   *
   * @param {object} row
   * @returns {HTMLElement}
   */
  function renderRow(row) {
    const li = document.createElement('li');
    li.className = `whitespace-pre border-b border-border px-2 py-0.5 ${toneClass(row)}`;
    const d = new Date(row.at);
    const pad = (n, w) => String(n).padStart(w || 2, '0');
    const ts = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(
      d.getMilliseconds(),
      3,
    )}`;
    const detail = row.detail
      ? Object.entries(row.detail)
          .map(([k, v]) => `${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`)
          .join(' ')
      : '';
    li.textContent = `${ts} ${String(row.src).padEnd(6)} ${String(row.evt).padEnd(20)} ${detail}`;
    return li;
  }

  /**
   * The rows to show: everything, or one source. `entries()` is already
   * newest-first, which is the order a reader wants on a phone — the line
   * describing what just happened is at the top without scrolling.
   *
   * @returns {Array<object>}
   */
  function visibleRows() {
    const rows = window.pwaDebugLog.entries();
    const want = filterEl ? filterEl.value : '';
    return want ? rows.filter((row) => row.src === want) : rows;
  }

  /**
   * Repaint the list.
   */
  function paint() {
    rafToken = null;
    const rows = visibleRows();
    if (statusEl) {
      statusEl.textContent = window.pwaDebugLog.isEnabled() ? '' : STRINGS.off;
    }
    if (body.hidden) return;
    list.textContent = '';
    if (rows.length === 0) {
      const li = document.createElement('li');
      li.className = 'px-2 py-1 text-text-3';
      li.textContent = STRINGS.empty;
      list.appendChild(li);
      return;
    }
    const frag = document.createDocumentFragment();
    for (const row of rows) frag.appendChild(renderRow(row));
    list.appendChild(frag);
  }

  /**
   * Coalesce repaints onto the next frame — see the module header.
   */
  function schedulePaint() {
    if (rafToken !== null) return;
    rafToken = requestAnimationFrame(paint);
  }

  /**
   * Expand or collapse the panel, remembering the choice.
   *
   * Opening loads the persisted trace from IndexedDB first: the lines
   * that explain a bug are usually the ones from before the reload that
   * made you go looking for the panel.
   *
   * @param {boolean} open
   */
  function setOpen(open) {
    body.hidden = !open;
    if (toggle) toggle.checked = open;
    try {
      localStorage.setItem(OPEN_KEY, open ? '1' : '0');
    } catch (_err) {
      // Storage unavailable — the panel just won't be remembered.
    }
    if (open) schedulePaint();
  }

  toggle?.addEventListener('change', () => setOpen(toggle.checked));

  // Resizing, from the drawer's top edge (Hugo, 2 Dec 2026). Dragging up
  // makes the drawer taller, as a console's edge does. The height lives on
  // the list, which is what scrolls, and is remembered per device. Clamped
  // so the drawer can neither vanish nor push the page off the screen.
  const resizer = document.getElementById('debug-log-resize');
  const HEIGHT_KEY = 'pwa.debugLog.height';
  const MIN_HEIGHT = 80;
  const KEY_STEP = 24;
  // The height the reader chose. Kept apart from the one applied so a
  // viewport that shrinks (a phone turned to landscape) re-clamps the
  // drawer, and one that grows again gives the chosen height back.
  let desiredHeight = 0;

  /**
   * Set the list's height in pixels, clamped to the viewport.
   *
   * @param {number} px
   * @returns {number} the height applied.
   */
  function setHeight(px) {
    const max = Math.max(MIN_HEIGHT, Math.round(window.innerHeight * 0.8));
    const height = Math.round(Math.min(max, Math.max(MIN_HEIGHT, px)));
    list.style.height = `${height}px`;
    return height;
  }

  /** Remember the list's current height on this device. */
  function saveHeight() {
    try {
      localStorage.setItem(HEIGHT_KEY, String(Math.round(desiredHeight)));
    } catch (_err) {
      // Storage unavailable — the height just won't be remembered.
    }
  }

  if (resizer) {
    let startY = 0;
    let startHeight = 0;
    resizer.addEventListener('pointerdown', (event) => {
      startY = event.clientY;
      startHeight = list.getBoundingClientRect().height;
      resizer.setPointerCapture?.(event.pointerId);
      event.preventDefault();
    });
    resizer.addEventListener('pointermove', (event) => {
      if (!resizer.hasPointerCapture?.(event.pointerId)) return;
      desiredHeight = setHeight(startHeight + (startY - event.clientY));
    });
    resizer.addEventListener('pointerup', (event) => {
      resizer.releasePointerCapture?.(event.pointerId);
      saveHeight();
    });
    resizer.addEventListener('keydown', (event) => {
      const step = { ArrowUp: KEY_STEP, ArrowDown: -KEY_STEP }[event.key];
      if (!step) return;
      event.preventDefault();
      desiredHeight = setHeight(list.getBoundingClientRect().height + step);
      saveHeight();
    });
    try {
      const saved = Number(localStorage.getItem(HEIGHT_KEY));
      if (saved > 0) {
        desiredHeight = saved;
        setHeight(saved);
      }
    } catch (_err) {
      // Storage unavailable — keep the template's 35dvh.
    }
    // The drawer is a non-shrinking flex item on the map's 100dvh page, so
    // a height that outgrows a smaller viewport would squeeze the map to
    // nothing. Re-clamp whenever the viewport changes.
    window.addEventListener('resize', () => {
      if (desiredHeight > 0) setHeight(desiredHeight);
    });
  }
  document.getElementById('debug-log-close')?.addEventListener('click', () => setOpen(false));

  // The other way in: the /offline/ debug page's "Open debug log" button
  // (public/offline.html, SNOW-1415).
  //
  // Bound HERE rather than on that page, because the surface that owns a
  // panel owns every way into it — the same rule that keeps the switch
  // and the "×" together. Both are gated on the ``debug_log`` waffle
  // flag, and the module-level ``window.pwaDebugLog`` guard at the top of
  // this file covers a cached page that renders one without the other.
  //
  // Always ``setOpen(true)``, never a toggle: the button is a request to
  // READ the trace, not to flip whatever state it happens to be in.
  document
    .querySelectorAll('[data-open-debug-log]')
    .forEach((button) => button.addEventListener('click', () => setOpen(true)));
  filterEl?.addEventListener('change', schedulePaint);

  enabledBox?.addEventListener('change', () => {
    window.pwaDebugLog.setEnabled(enabledBox.checked);
    schedulePaint();
  });

  document.getElementById('debug-log-clear')?.addEventListener('click', () => {
    window.pwaDebugLog.clear();
    schedulePaint();
  });

  document.getElementById('debug-log-copy')?.addEventListener('click', () => {
    const text = window.pwaDebugLog.format(visibleRows());
    // navigator.clipboard is unavailable on an insecure origin and can
    // reject on a permission refusal. Both are worth saying out loud
    // rather than leaving the button looking like it worked.
    const done = (msg) => {
      if (statusEl) statusEl.textContent = msg;
      setTimeout(schedulePaint, 2000);
    };
    try {
      navigator.clipboard
        .writeText(text)
        .then(() => done(STRINGS.copied))
        .catch(() => done(STRINGS['copy-failed']));
    } catch (_err) {
      done(STRINGS['copy-failed']);
    }
  });

  window.pwaDebugLog.subscribe(schedulePaint);

  // Restore the toggle's own state, then the panel's.
  if (enabledBox) enabledBox.checked = window.pwaDebugLog.isEnabled();
  let open = false;
  try {
    open = localStorage.getItem(OPEN_KEY) === '1';
  } catch (_err) {
    // Storage unavailable — start collapsed.
  }
  setOpen(open);

  // Fold the persisted trace in behind whatever is already in memory, so
  // a reload does not start the reader from a blank panel. Rows recorded
  // this page load are already in the recorder's ring; these are the
  // older ones, and they only need painting, not re-recording.
  window.pwaDebugLog.history().then((rows) => {
    if (rows.length === 0) return;
    // Nothing to merge into — the recorder owns its ring and must not be
    // fed its own history back (that would double every line and break
    // the trim). Persisted rows are shown only when the live ring is
    // empty, which is exactly the just-reloaded case this is for.
    if (window.pwaDebugLog.entries().length > 0) return;
    list.textContent = '';
    const frag = document.createDocumentFragment();
    for (const row of rows) frag.appendChild(renderRow(row));
    if (!body.hidden) list.appendChild(frag);
  });
})();
