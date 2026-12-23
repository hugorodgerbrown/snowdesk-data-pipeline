/*
 * tests/js/test_debug_log_panel.js — Vitest unit tests for
 * static/js/debug_log_panel.js's ways IN (SNOW-812, SNOW-921, SNOW-1415, and
 * the network menu's Debug log switch, 2 Dec 2026).
 *
 * The panel's painting is covered indirectly by the recorder's own tests;
 * what is asserted here is the part SNOW-921 added and the part it changed,
 * because both are silent when broken.
 *
 * The trace has been reachable only from a low-contrast pill in the
 * bottom-left corner of every page — a mark you find by already knowing it
 * is there. SNOW-921 added the network menu's "Debug log" row; SNOW-1415
 * moved it to the /offline/ debug page as an "Open debug log" button
 * (public/offline.html), when the menu became the per-area answer.
 *
 * That button is bound HERE rather than on that page, on the rule that the
 * surface owning a panel owns every way into it. The failure mode it guards is the one a template-only
 * change produces: a row that renders, takes a press and does nothing at
 * all, with every server-side test still green.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const MODULE = '../../static/js/debug_log_panel.js';

/**
 * The markup the reader binds against: includes/_debug_log_panel.html's
 * body, the network menu's Debug log switch and the /offline/ page's
 * "Open debug log" button.
 *
 * Trimmed to the elements this module actually looks up — the filter,
 * Copy and Clear are covered by the recorder's own contract — but the
 * strings <template> is mirrored in full because the module reads it at
 * import time through ``pwaStrings`` and would throw without it.
 */
function buildFixture() {
  document.body.innerHTML = `
    <input id="nav-debug-log" type="checkbox" role="switch">
    <div data-testid="offline-debug-controls">
      <button type="button" data-open-debug-log>Open debug log</button>
    </div>
    <div id="debug-log">
      <div id="debug-log-body" hidden>
        <input id="debug-log-enabled" type="checkbox">
        <select id="debug-log-filter"><option value=""></option></select>
        <span id="debug-log-status"></span>
        <button id="debug-log-close" type="button">×</button>
        <div id="debug-log-resize" role="separator" tabindex="0"></div>
        <ol id="debug-log-list"></ol>
      </div>
      <template id="debug-log-strings-template">
        <span data-string="off">not recording</span>
        <span data-string="empty">Nothing recorded yet.</span>
        <span data-string="copied">copied</span>
        <span data-string="copy-failed">copy failed</span>
      </template>
    </div>
  `;
}

/**
 * A recorder stub carrying the surface this module reads. ``history()``
 * resolves empty so the module's deferred merge is a no-op rather than a
 * source of unhandled rejections.
 */
function stubRecorder() {
  window.pwaDebugLog = {
    entries: () => [],
    history: () => Promise.resolve([]),
    isEnabled: () => false,
    subscribe: () => {},
    clear: () => {},
    format: () => '',
  };
}

/** Re-import the reader fresh against the current fixture. */
async function loadPanel() {
  vi.resetModules();
  await import(MODULE);
  // The module defers its persisted-history merge past a promise.
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
}

/** Whether the trace panel is expanded. */
function panelOpen() {
  return !document.getElementById('debug-log-body').hidden;
}

/** The network menu's Debug log switch. */
function debugSwitch() {
  return document.getElementById('nav-debug-log');
}

/** Flip the switch the way a press does: set it, then fire ``change``. */
function switchOn(on) {
  debugSwitch().checked = on;
  debugSwitch().dispatchEvent(new Event('change'));
}

/** An ``[data-open-debug-log]`` way in: /offline/'s button or the network menu's row. */
function menuRow() {
  return document.querySelector('[data-open-debug-log]');
}

beforeEach(async () => {
  localStorage.clear();
  buildFixture();
  stubRecorder();
  await import('../../static/js/i18n_strings.js');
});

// No teardown that removes ``window.pwaDebugLog``. Every previous test's
// module instance is still subscribed and still schedules repaints on an
// animation frame — ``vi.resetModules()`` gives a fresh module, it does not
// unbind the old one's callbacks — so a torn-down recorder is read by a
// frame that lands after the test that owned it. The stub is reinstalled by
// ``beforeEach`` instead, which is what those stale frames repaint against.

describe('the /offline/ entry point (SNOW-921, moved by SNOW-1415)', () => {
  it('opens the trace panel', async () => {
    await loadPanel();
    expect(panelOpen()).toBe(false);

    menuRow().click();

    expect(panelOpen()).toBe(true);
  });

  it('opens rather than toggles, however the panel was left', async () => {
    // The button is a request to READ the trace — not to flip whatever state it happens to
    // be in. A toggle here would close the panel of anyone who left it open
    // and then went looking for it in the menu, which is exactly the user
    // this entry point was added for.
    await loadPanel();
    menuRow().click();
    expect(panelOpen()).toBe(true);

    menuRow().click();

    expect(panelOpen()).toBe(true);
  });

  it('binds nothing when the recorder is absent', async () => {
    // Both the row and this script are gated on the ``debug_log`` waffle
    // flag, but a shell cached across a flag change can still render one
    // without the other. The module's ``window.pwaDebugLog`` guard is what
    // stops the row becoming a control that throws.
    //
    // Let the stale frames already queued run first: on a loaded machine one
    // landed inside the gap below and read the missing recorder.
    await new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(resolve)); });
    delete window.pwaDebugLog;
    await loadPanel();
    // Put it back for the stale frames described above; the instance under
    // test already took its early return at import time, so restoring the
    // global cannot bind it after the fact.
    stubRecorder();

    expect(() => menuRow().click()).not.toThrow();
    expect(panelOpen()).toBe(false);
  });

  it('is a no-op on a page with no button', async () => {
    // Every page renders the trace panel when the flag is on; the button is
    // on /offline/ only, so every other page has the panel and no button.
    menuRow().remove();
    await loadPanel();

    expect(panelOpen()).toBe(false);
    switchOn(true);
    expect(panelOpen()).toBe(true);
  });
});

describe("the network menu's Debug log switch (Hugo, 2 Dec 2026)", () => {
  it('turns the drawer on and off', async () => {
    // The drawer has no handle of its own: Hugo called the corner pill
    // "the most annoying part". The switch is its on/off.
    await loadPanel();

    switchOn(true);
    expect(panelOpen()).toBe(true);

    switchOn(false);
    expect(panelOpen()).toBe(false);
  });

  it('follows the drawer when another way in or out moves it', async () => {
    // The ×, and /offline/'s button, change the drawer without touching the
    // switch; a switch left on over a closed drawer would lie.
    await loadPanel();

    menuRow().click();
    expect(debugSwitch().checked).toBe(true);

    document.getElementById('debug-log-close').click();
    expect(debugSwitch().checked).toBe(false);
  });

  it('starts on when the drawer was left open', async () => {
    localStorage.setItem('pwa.debugLog.open', '1');
    await loadPanel();

    expect(panelOpen()).toBe(true);
    expect(debugSwitch().checked).toBe(true);
  });

  it('is optional, for a page with no network menu', async () => {
    debugSwitch().remove();
    await loadPanel();

    menuRow().click();
    expect(panelOpen()).toBe(true);
  });
});

describe('the resize edge (Hugo, 2 Dec 2026)', () => {
  /** Press ``key`` on the drawer's top edge. */
  function press(key) {
    document
      .getElementById('debug-log-resize')
      .dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
  }

  /** The list's inline height, which is what the edge sets. */
  function listHeight() {
    return document.getElementById('debug-log-list').style.height;
  }

  it('restores the height this device chose', async () => {
    localStorage.setItem('pwa.debugLog.height', '300');
    await loadPanel();

    expect(listHeight()).toBe('300px');
  });

  it('clamps a remembered height to the viewport', async () => {
    // A height saved on a tall screen must not push the page off a short one.
    localStorage.setItem('pwa.debugLog.height', '99999');
    await loadPanel();

    expect(listHeight()).toBe(`${Math.round(window.innerHeight * 0.8)}px`);
  });

  it('grows with the up arrow, never below the floor, and remembers', async () => {
    // jsdom lays nothing out, so the list measures 0 and one step lands on
    // the 80px floor: the drawer can be made small but never vanish.
    await loadPanel();

    press('ArrowUp');

    expect(listHeight()).toBe('80px');
    expect(localStorage.getItem('pwa.debugLog.height')).not.toBeNull();
  });

  it('re-clamps when the viewport shrinks, and gives it back', async () => {
    // Codex on #1821: a height chosen in portrait must not swallow the map
    // once the phone turns to landscape.
    localStorage.setItem('pwa.debugLog.height', '500');
    await loadPanel();
    expect(listHeight()).toBe('500px');
    const tall = window.innerHeight;

    window.innerHeight = 400;
    window.dispatchEvent(new Event('resize'));
    expect(listHeight()).toBe('320px');

    window.innerHeight = tall;
    window.dispatchEvent(new Event('resize'));
    expect(listHeight()).toBe('500px');
  });

  it('ignores other keys', async () => {
    await loadPanel();

    press('Enter');

    expect(listHeight()).toBe('');
  });
});
