/**
 * static/js/map_help.js — the walkthrough of the map's menus (SNOW-457,
 * SNOW-1771).
 *
 * Drives the #map-help-overlay coachmark tour: a highlight ring plus a card
 * that walks a visitor through the five panels and the controls on the map.
 * Step definitions are server-rendered as hidden <li data-help-target> nodes
 * inside #map-help-steps-phone (all copy is translatable via {% trans %} in
 * the template) — this script only sequences and positions them. The map
 * tour and help mode it once stood beside went with SNOW-1779.
 *
 * Behaviour:
 *   - It opens through window.pwaMapHelp.open(trigger): static/js/
 *     phone_guide.js opens it by itself once per device and after "Where to
 *     start", and the "?" menu's Walkthrough on request. A
 *     'snowdesk:map-help-requested' CustomEvent opens it too.
 *   - A step whose target is not on screen when it opens is dropped. A step
 *     can point at nothing (no ring, the card at the foot of the screen), at
 *     several controls at once (one ring round them together), or at
 *     whichever of several alternatives is on screen ("#a | #b"). The
 *     progress bar draws a segment per step under its chapter's name, from
 *     data-help-chapter and the #map-help-chapters labels (SNOW-1118).
 *   - Its "show-panel" action (ACTIONS below) opens the Avalanche panel
 *     through window.pwaPhoneTabs.select, as its tab does, and closes it the
 *     same way; consecutive steps that carry the same action keep what it
 *     opened, turned back to its front if the reader turned it to its help.
 *     The panel closed by anything but the tour (the phone's Back button)
 *     closes the tour. Nothing here moves the map's camera.
 *   - Opening it records the device's phone_guide_core.js KEY as shown,
 *     whatever opened it, and it sends map.phone_guide.shown {card: 'tour',
 *     trigger} and map.phone_guide.chosen {choice: done | close, step}.
 *   - Back / Next control the sequence; Next becomes "Done" on the final
 *     step. The "×" close button, Escape and Done all close it.
 *   - a11y: Escape closes; Left/Right arrow move between steps;
 *     Tab/Shift+Tab are trapped within the card's buttons while open;
 *     focus returns to #map-help-toggle (or whatever had focus before
 *     opening) on close.
 *   - prefers-reduced-motion disables the ring's pulse animation and the
 *     position transitions via a 'map-help--no-motion' class.
 *   - SNOW-658: it is a map overlay, so it registers with
 *     window.pwaMapOverlays (static/js/map_overlay_exclusivity.js) — opening
 *     it closes every other map overlay, and opening any of them closes it.
 *     It opens its own panel, and ignores the registry's close as it does.
 */

(function mapHelpInit() {
  'use strict';

  const overlay = document.getElementById('map-help-overlay');
  if (!overlay) return;

  const stepsList = document.getElementById('map-help-steps-phone');
  const chaptersList = document.getElementById('map-help-chapters');
  const ring = document.getElementById('map-help-ring');
  const progressEl = document.getElementById('map-help-progress');
  const tooltip = document.getElementById('map-help-tooltip');
  const titleEl = document.getElementById('map-help-tooltip-title');
  const bodyEl = document.getElementById('map-help-tooltip-body');
  const stepCountEl = document.getElementById('map-help-step-count');
  const stepTemplateEl = document.getElementById('map-help-step-template');
  const backBtn = document.getElementById('map-help-back');
  const nextBtn = document.getElementById('map-help-next');
  const closeBtn = document.getElementById('map-help-close');
  const toggleBtn = document.getElementById('map-help-toggle');

  if (
    !stepsList || !ring || !tooltip || !titleEl || !bodyEl ||
    !stepCountEl || !backBtn || !nextBtn || !closeBtn
  ) {
    // Malformed/partial markup — nothing sensible to drive. Fail silently
    // rather than throwing.
    // (closeBtn is guarded for markup completeness only — its click is
    // handled by the shared overlays.js dismiss handler, not bound here;
    // see the Control bindings note below.)
    return;
  }

  // SNOW-658: this surface's name in the shared map-overlay registry — the
  // element's own id, so a failing exclusivity assertion names something
  // greppable.
  const OVERLAY_NAME = 'map-help-overlay';
  const RING_PADDING = 4;
  const TOOLTIP_MARGIN = 12;
  // How long an action step waits for what it opened (the panel's
  // slide up) before measuring it again.
  const ACTION_SETTLE_MS = 400;
  // The panel the phone's walkthrough opens (SNOW-1771).
  const SHOWN_PANEL = 'avalanche';

  // What each data-help-action does (SNOW-1525): what runs as the step is
  // reached, and what lets it go as the step is left. "show-panel"
  // (SNOW-1771) opens the Avalanche panel as its tab does, and closes it as a
  // second press of the tab does — never moving the map.
  const ACTIONS = Object.freeze({
    'show-panel': {
      show: () => {
        const tabs = window.pwaPhoneTabs;
        if (tabs && tabs.openTab() !== SHOWN_PANEL) tabs.select(SHOWN_PANEL);
      },
      release: () => {
        const tabs = window.pwaPhoneTabs;
        if (tabs && tabs.openTab() === SHOWN_PANEL) tabs.select(SHOWN_PANEL);
      },
      // Each step it holds is about the panel's front: a reader who tapped
      // the ringed "?" on the step about it has the panel on its back.
      hold: () => {
        window.pwaPanelHelp?.turnToFront({ atOnce: true });
      },
    },
  });

  // Respect prefers-reduced-motion: skip the ring pulse and the position
  // transitions.
  const prefersReducedMotion = window.matchMedia(
    '(prefers-reduced-motion: reduce)',
  ).matches;
  if (prefersReducedMotion) {
    overlay.classList.add('map-help--no-motion');
  }

  const stepTemplate = stepTemplateEl
    ? stepTemplateEl.textContent.trim()
    : 'Step {n} of {total}';
  const nextLabel = nextBtn.dataset.labelNext || nextBtn.textContent.trim();
  const doneLabel = nextBtn.dataset.labelDone || nextLabel;

  /**
   * Whether CSS is drawing an element.
   *
   * SNOW-794: the season scrubber is ``display: none`` in two states — below
   * 640px, and whenever the shown day is outside the season — and in neither
   * is it a control at all; existence alone would have kept its step and
   * pointed the ring at a zero box.
   *
   * ``checkVisibility()`` is the right question: it is false for
   * ``display: none`` on the element OR any ancestor, and TRUE for something
   * merely clipped — which mattered while a collapsible control group shrank
   * to height 0 rather than hiding (until SNOW-1520), and still keeps a
   * clipped target's step. Where it is missing (older browsers,
   * and jsdom, which has no layout at all) the fallback reads the element's
   * computed ``display`` of the element and of every ancestor (SNOW-1525,
   * Codex review).
   *
   * @param {Element} el
   * @returns {boolean}
   */
  const isDrawn = (el) => {
    if (el.hasAttribute('hidden')) return false;
    if (typeof el.checkVisibility === 'function') return el.checkVisibility();
    for (let node = /** @type {Element|null} */ (el); node; node = node.parentElement) {
      if (node.hasAttribute('hidden') || getComputedStyle(node).display === 'none') return false;
    }
    return true;
  };

  /**
   * The elements a target spec names that are on screen now (SNOW-1118).
   *
   * ``"#a, #b"`` is every one of them (one ring round them all); ``"#a | #b"`` is the
   * first alternative that is drawn; ``""`` is none — a step about the map
   * itself.
   *
   * @param {string} spec
   * @returns {Element[]}
   */
  const resolveTargets = (spec) => {
    if (!spec) return [];
    if (spec.includes('|')) {
      for (const alt of spec.split('|')) {
        const el = document.querySelector(alt.trim());
        if (el && isDrawn(el)) return [el];
      }
      return [];
    }
    return spec
      .split(',')
      .map((sel) => document.querySelector(sel.trim()))
      .filter((el) => el && isDrawn(el));
  };

  /**
   * Build the active step list from the server-rendered <li> nodes,
   * dropping any whose target is not on screen — either because the
   * selector matches nothing or
   * because it matches an element CSS is not drawing. Two kinds of step are
   * kept regardless: one with no target, which is about the map itself,
   * and one with an action, whose target appears only once the action runs
   * (the panel the tour opens).
   *
   * @returns {Array<{target: string, title: string, body: string,
   *   chapter: string, action: string}>}
   */
  const buildSteps = () => {
    const nodes = Array.from(stepsList.querySelectorAll(':scope > li'));
    return nodes
      .map((li) => {
        const bodyNode = li.querySelector('[data-help-body]');
        return {
          target: (li.getAttribute('data-help-target') || '').trim(),
          title: li.getAttribute('data-help-title') || '',
          body: (bodyNode || li).textContent.replace(/\s+/g, ' ').trim(),
          chapter: li.getAttribute('data-help-chapter') || '',
          action: li.getAttribute('data-help-action') || '',
        };
      })
      .filter((step) => {
        if (!step.target || step.action) return true;
        return resolveTargets(step.target).length > 0;
      });
  };

  /**
   * The chapter labels, keyed by chapter, in their template order.
   *
   * @returns {Map<string, string>}
   */
  const readChapters = () => {
    const labels = new Map();
    if (!chaptersList) return labels;
    chaptersList.querySelectorAll('li[data-chapter]').forEach((li) => {
      labels.set(li.getAttribute('data-chapter'), li.textContent.trim());
    });
    return labels;
  };
  const chapterLabels = readChapters();

  // Re-derived on every open (see ``open`` below), because what is on screen
  // is not fixed at parse time.
  let steps = buildSteps();

  let currentIndex = 0;
  let lastFocused = null;
  // The direction of the last move, so a step whose target has gone is
  // skipped the way the visitor was going rather than always forwards.
  let direction = 1;
  // True while the tour itself opens something (an action step): the
  // registry's close is the opened surface announcing itself, not another
  // overlay taking the screen.
  let acting = false;
  // The step index whose action has run and not yet been released, and
  // that action's ACTIONS entry.
  let actedIndex = -1;
  let actedAction = null;
  let settleTimer = null;

  const isOpen = () => !overlay.hasAttribute('hidden');

  /**
   * The box round every target together: one ring for a control made of
   * several (the date and its two arrows), not a ring for each, which
   * crossed where they join (Hugo, 30 Dec 2026).
   *
   * @param {Element[]} targets At least one.
   * @returns {{top: number, right: number, bottom: number, left: number,
   *   width: number, height: number}}
   */
  const boxAround = (targets) => {
    const rects = targets.map((el) => el.getBoundingClientRect());
    const top = Math.min(...rects.map((r) => r.top));
    const left = Math.min(...rects.map((r) => r.left));
    const right = Math.max(...rects.map((r) => r.right));
    const bottom = Math.max(...rects.map((r) => r.bottom));
    return { top, right, bottom, left, width: right - left, height: bottom - top };
  };

  /**
   * The ring's corner radius: the targets' own corners (the roundest, so a
   * pill cut into parts is ringed as the pill), grown by the padding the
   * ring stands off them, so the ring follows the shape it surrounds. A
   * target round at the ends (a roundel, the search pill) gets a pill.
   * Until 18 Nov 2026 any target less than three times as wide as it was
   * tall got a pill, which drew a tall panel (the region sheet) as an oval
   * that cut across its corners and spilled off its sides.
   *
   * @param {Element[]} targets
   * @param {{width: number, height: number}} box The targets' box.
   * @param {number} width The ring's width.
   * @param {number} height The ring's height.
   * @returns {string}
   */
  const ringRadius = (targets, box, width, height) => {
    // The longhand where the browser resolves it; jsdom leaves it '0' and
    // keeps only the shorthand.
    const own = Math.max(...targets.map((el) => {
      const style = window.getComputedStyle(el);
      return Math.max(parseFloat(style.borderTopLeftRadius) || 0, parseFloat(style.borderRadius) || 0);
    }));
    if (own > 0 && own * 2 >= Math.min(box.width, box.height) - 1) return '999px';
    const radius = own > 0 ? own + RING_PADDING : 8;
    return `${Math.min(radius, Math.min(width, height) / 2)}px`;
  };

  /**
   * Draw the ring round the targets together. No target hides it.
   *
   * @param {Element[]} targets
   */
  const positionRing = (targets) => {
    ring.hidden = targets.length === 0;
    if (!targets.length) return;
    const box = boxAround(targets);
    // Kept on screen: a target flush with an edge (the phone's tab
    // bar spans the width and sits on the bottom) would otherwise have
    // its ring drawn off-screen on three sides.
    const edge = RING_PADDING / 2;
    const top = Math.max(edge, box.top - RING_PADDING);
    const left = Math.max(edge, box.left - RING_PADDING);
    const width = Math.min(window.innerWidth - edge, box.right + RING_PADDING) - left;
    const height = Math.min(window.innerHeight - edge, box.bottom + RING_PADDING) - top;
    ring.style.top = `${top}px`;
    ring.style.left = `${left}px`;
    ring.style.width = `${width}px`;
    ring.style.height = `${height}px`;
    ring.style.borderRadius = ringRadius(targets, box, width, height);
  };

  /**
   * Place the card for a step with no target: across the foot of the
   * screen, clear of its edge, where it leaves the map it talks about in
   * view.
   */
  const positionTooltipFree = () => {
    const ttRect = tooltip.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    tooltip.style.left = `${Math.max(TOOLTIP_MARGIN, (vw - ttRect.width) / 2)}px`;
    tooltip.style.top = `${Math.max(TOOLTIP_MARGIN, vh - ttRect.height - TOOLTIP_MARGIN * 2)}px`;
    tooltip.dataset.side = 'none';
  };

  /**
   * Position the tooltip card beside the target, flipping side (top,
   * bottom, left, right) when the preferred side has no room, then
   * clamping the result to stay fully on-screen.
   *
   * @param {Element} targetEl
   */
  const positionTooltip = (targetEl) => {
    const rect = targetEl.getBoundingClientRect();
    const ttRect = tooltip.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    const fits = {
      top: rect.top - ttRect.height - TOOLTIP_MARGIN >= 0,
      bottom: rect.bottom + ttRect.height + TOOLTIP_MARGIN <= vh,
      left: rect.left - ttRect.width - TOOLTIP_MARGIN >= 0,
      right: rect.right + ttRect.width + TOOLTIP_MARGIN <= vw,
    };

    let side = 'bottom';
    // SNOW-1775: on a wide screen the walkthrough's card stands beside the
    // sidebar or the panel, not over what it is about. On a phone there is
    // no room there.
    const beside = targetEl.closest('[data-phone-tabbar], #side-nav-help, [data-overlay]');
    if (beside && fits.right) side = 'right';
    else if (fits.top) side = 'top';
    else if (fits.bottom) side = 'bottom';
    else if (fits.left) side = 'left';
    else if (fits.right) side = 'right';

    let top;
    let left;
    if (side === 'top') {
      top = rect.top - ttRect.height - TOOLTIP_MARGIN;
      left = rect.left + rect.width / 2 - ttRect.width / 2;
    } else if (side === 'bottom') {
      top = rect.bottom + TOOLTIP_MARGIN;
      left = rect.left + rect.width / 2 - ttRect.width / 2;
    } else if (side === 'left') {
      top = rect.top + rect.height / 2 - ttRect.height / 2;
      left = rect.left - ttRect.width - TOOLTIP_MARGIN;
    } else {
      top = rect.top + rect.height / 2 - ttRect.height / 2;
      left = rect.right + TOOLTIP_MARGIN;
    }

    // Clamp within the viewport so an edge-anchored control (e.g. the
    // zoom indicator, bottom-right) never pushes the card off-screen.
    left = Math.max(TOOLTIP_MARGIN, Math.min(left, vw - ttRect.width - TOOLTIP_MARGIN));
    top = Math.max(TOOLTIP_MARGIN, Math.min(top, vh - ttRect.height - TOOLTIP_MARGIN));

    tooltip.style.top = `${top}px`;
    tooltip.style.left = `${left}px`;
    tooltip.dataset.side = side;
  };

  /**
   * Draw the progress bar: a segment per step, grouped under its chapter's
   * name, the steps before this one filled. Hidden, and the plain step
   * count shown instead, when the steps carry no chapters.
   */
  const renderProgress = () => {
    const chaptered = progressEl && steps.every((step) => chapterLabels.has(step.chapter));
    stepCountEl.classList.toggle('map-help-visually-hidden', !!chaptered);
    if (!progressEl) return;
    progressEl.hidden = !chaptered;
    if (!chaptered) return;
    const current = steps[currentIndex].chapter;
    progressEl.replaceChildren();
    chapterLabels.forEach((label, chapter) => {
      const indices = steps
        .map((step, i) => (step.chapter === chapter ? i : -1))
        .filter((i) => i !== -1);
      if (indices.length === 0) return;
      const group = document.createElement('div');
      group.className = 'map-help-progress-chapter';
      group.style.flexGrow = String(indices.length);
      group.dataset.state = chapter === current ? 'current' : 'other';
      const bar = document.createElement('div');
      bar.className = 'map-help-progress-segments';
      indices.forEach((i) => {
        const seg = document.createElement('span');
        seg.className = 'map-help-progress-segment';
        seg.dataset.state = i <= currentIndex ? 'done' : 'todo';
        bar.append(seg);
      });
      const name = document.createElement('span');
      name.className = 'map-help-progress-label';
      name.textContent = label;
      group.append(bar, name);
      progressEl.append(group);
    });
  };

  /** Let go of the panel an action step opened. */
  const releaseAction = () => {
    if (actedIndex === -1) return;
    const acted = actedAction;
    actedIndex = -1;
    actedAction = null;
    clearTimeout(settleTimer);
    if (acted) acted.release();
    if (isOpen()) {
      acting = true;
      try {
        window.pwaMapOverlays?.opening(OVERLAY_NAME);
      } finally {
        acting = false;
      }
    }
  };

  /**
   * Run the current step's action once, when the step is reached. An
   * action the table does not name is ignored.
   */
  const runAction = (step) => {
    const action = Object.prototype.hasOwnProperty.call(ACTIONS, step.action)
      ? ACTIONS[step.action]
      : null;
    if (!action || actedIndex === currentIndex) return;
    actedIndex = currentIndex;
    actedAction = action;
    // The sheet takes focus as it opens; hand it back to the card, so a
    // keyboard user's next Enter is still the tour's Next.
    const focused = document.activeElement;
    acting = true;
    try {
      action.show();
    } finally {
      acting = false;
    }
    if (focused && tooltip.contains(focused)) focused.focus();
    // What it opened moves (the panel slides up); measure
    // it again as it does and once it has.
    clearTimeout(settleTimer);
    const settle = (delay) => {
      settleTimer = setTimeout(() => {
        reposition();
        if (delay < ACTION_SETTLE_MS) settle(delay * 2);
      }, delay);
    };
    settle(ACTION_SETTLE_MS / 4);
  };

  /**
   * Keep what the current step's action opened as the step needs it, on
   * every step that carries it (SNOW-1771: the panel back on its front).
   * The keyboard stays on the card.
   */
  const holdAction = () => {
    if (actedIndex !== currentIndex || !actedAction || !actedAction.hold) return;
    const focused = document.activeElement;
    actedAction.hold();
    if (focused && tooltip.contains(focused) && document.activeElement !== focused) focused.focus();
  };

  /**
   * Re-render the current step: tooltip copy, step counter, progress,
   * control state, and the ring/tooltip position.
   */
  const render = () => {
    const step = steps[currentIndex];
    if (actedIndex !== -1 && actedIndex !== currentIndex) {
      // SNOW-1771: the next step carries the same action, so what it opened
      // stays (the panel across its switches, its "?" and Display settings).
      if (actedAction && actedAction === ACTIONS[step.action]) actedIndex = currentIndex;
      else releaseAction();
    }
    runAction(step);
    holdAction();
    const targets = resolveTargets(step.target);
    if (step.target && targets.length === 0) {
      // Target vanished between build and render (or the action found
      // nothing to open) — skip on rather than pointing the ring at nothing.
      advance(direction);
      return;
    }

    titleEl.textContent = step.title;
    bodyEl.textContent = step.body;
    stepCountEl.textContent = stepTemplate
      .replace('{n}', String(currentIndex + 1))
      .replace('{total}', String(steps.length));
    renderProgress();

    backBtn.disabled = currentIndex === 0;
    const isLast = currentIndex === steps.length - 1;
    nextBtn.textContent = isLast ? doneLabel : nextLabel;

    place(targets);
    if (targets.length) {
      targets[0].scrollIntoView({
        block: 'nearest',
        behavior: prefersReducedMotion ? 'auto' : 'smooth',
      });
    }
  };

  /**
   * Ring the targets and set the card beside the first, or at the foot of
   * the screen for a step with none.
   *
   * @param {Element[]} targets
   */
  const place = (targets) => {
    positionRing(targets);
    if (targets.length) positionTooltip(targets[0]);
    else positionTooltipFree();
  };

  /** Recompute the ring/tooltip position for the current step, if open. */
  const reposition = () => {
    if (!isOpen()) return;
    const step = steps[currentIndex];
    const targets = resolveTargets(step.target);
    if (step.target && targets.length === 0) return;
    place(targets);
  };

  /**
   * Move by `delta` steps, clamped to the sequence. Stepping past the
   * last step closes it (this is how the last step's "Done" button
   * behaves — it's the same Next button).
   *
   * @param {number} delta
   */
  const advance = (delta) => {
    direction = delta < 0 ? -1 : 1;
    const next = currentIndex + delta;
    if (next < 0) {
      // Back from the first step found nothing to show: stay put, or close
      // if this step cannot be shown either.
      if (resolveTargets(steps[currentIndex].target).length || !steps[currentIndex].target) return;
      close();
      return;
    }
    if (next >= steps.length) {
      report('done');
      close();
      return;
    }
    currentIndex = next;
    render();
  };

  /**
   * SNOW-1771: say how the walkthrough ended — Done, or the × and
   * Escape (`close`) — and on which step.
   *
   * @param {'done'|'close'} choice
   */
  const report = (choice) => {
    if (!isOpen()) return;
    window.pwaTelemetry?.emit('map.phone_guide.chosen', { choice: choice, step: currentIndex + 1 });
  };

  /**
   * Open the overlay and render the current (or first) step.
   *
   * @param {boolean} fromStart - Reset to step 0 before rendering.
   * @param {'auto'|'menu'|'replay'} [trigger] What opened it, which
   *   is reported (SNOW-1771).
   * @returns {boolean} Whether there was a step to show.
   */
  const open = (fromStart, trigger = 'menu') => {
    if (fromStart) currentIndex = 0;
    direction = 1;
    lastFocused = document.activeElement;
    // SNOW-658: only one overlay is open over the map at a time. Announced
    // before the tour is revealed, so the surface it replaces is gone by the
    // time the ring and tooltip are on screen.
    window.pwaMapOverlays?.opening(OVERLAY_NAME);
    // Rebuild on open, not at parse time, so buildSteps measures what the
    // visitor will actually see.
    steps = buildSteps();
    if (steps.length === 0) return false;
    // Clamp rather than reset: `fromStart` above owns whether the tour
    // resumes where it left off, and the list can be SHORTER than it was on
    // the previous open (a resize across the breakpoint), which would leave
    // currentIndex past the end.
    currentIndex = Math.min(currentIndex, steps.length - 1);
    overlay.removeAttribute('hidden');
    overlay.setAttribute('aria-hidden', 'false');
    render();
    tooltip.focus();
    recordShown();
    window.pwaTelemetry?.emit('map.phone_guide.shown', { card: 'tour', trigger: trigger });
    return true;
  };

  /**
   * SNOW-1771: the walkthrough has been shown, whatever opened it
   * (by itself, after "Where to start", the "?" menu's Walkthrough), so it
   * never opens by itself again (static/js/phone_guide_core.js's KEY).
   */
  const recordShown = () => {
    const guide = self.pwaPhoneGuideCore;
    if (!guide) return;
    try {
      localStorage.setItem(guide.KEY, guide.SHOWN);
    } catch (_) {
      // Nowhere to keep it; phone_guide.js reads such storage as shown.
    }
  };

  /**
   * Close the overlay.
   *
   * @param {boolean} [restoreFocus=true] Return focus to whatever held it
   *   when the tour opened. False when another overlay displaced the tour:
   *   focus belongs to the surface the user just opened, not to the control
   *   the tour borrowed it from.
   */
  const close = (restoreFocus = true) => {
    releaseAction();
    overlay.setAttribute('hidden', '');
    overlay.setAttribute('aria-hidden', 'true');
    if (!restoreFocus) return;
    if (lastFocused && typeof lastFocused.focus === 'function') {
      lastFocused.focus();
    } else if (toggleBtn) {
      toggleBtn.focus();
    }
  };

  // ---- Control bindings ----

  backBtn.addEventListener('click', () => advance(-1));
  nextBtn.addEventListener('click', () => advance(1));
  // SNOW-486: closeBtn (#map-help-close) carries data-action="dismiss"
  // inside the [data-overlay] #map-help-overlay, so the click itself —
  // the hide (attribute idiom, unchanged) — is handled by
  // static/js/overlays.js's shared delegated handler below. No direct
  // click binding needed here.

  document.addEventListener('overlay:dismissed', (event) => {
    const dismissed = event.detail && event.detail.overlay;
    if (dismissed !== overlay) return;
    // overlays.js has hidden it already: report() reads it as open.
    window.pwaTelemetry?.emit('map.phone_guide.chosen', { choice: 'close', step: currentIndex + 1 });
    releaseAction();
    overlay.setAttribute('aria-hidden', 'true');
    if (lastFocused && typeof lastFocused.focus === 'function') {
      lastFocused.focus();
    } else if (toggleBtn) {
      toggleBtn.focus();
    }
  });

  // SNOW-658: the tour closes whenever any other map overlay opens, and
  // closes every other one when it opens. It is non-modal by design (the
  // overlay is `pointer-events: none` so the map stays usable underneath),
  // which is precisely why it needed this: nothing stopped a user tapping a
  // roundel mid-tour and ending up with a panel and a floating tooltip card
  // fighting over the same corner.
  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: () => {
      if (acting) return;
      close(false);
    },
  });

  // SNOW-1771: the panel the walkthrough holds open, closed by anything but
  // the tour's own release — the phone's Back button, a second press of its
  // tab — takes the steps about it with it, so the tour closes rather than
  // skipping them. The tour's own release has let go (actedIndex -1) before
  // this runs.
  const shownPanelSheet = document.getElementById(`subject-${SHOWN_PANEL}-sheet`);
  if (shownPanelSheet && typeof MutationObserver === 'function') {
    new MutationObserver(() => {
      if (!isOpen() || actedIndex === -1 || actedAction !== ACTIONS['show-panel']) return;
      if (window.pwaPhoneTabs?.openTab() === SHOWN_PANEL) return;
      close();
    }).observe(shownPanelSheet, { attributes: true, attributeFilter: ['hidden'] });
  }

  document.addEventListener('snowdesk:map-help-requested', () => {
    open(true);
  });

  // SNOW-1771: the way in for phone_guide.js (by itself, and after "Where to
  // start") and the "?" menu's Walkthrough. From step 1; says whether it
  // opened.
  window.pwaMapHelp = Object.freeze({
    open: (trigger) => open(true, trigger),
    isOpen: isOpen,
  });

  window.addEventListener('resize', reposition);
  window.addEventListener('scroll', reposition, true);

  // ---- Keyboard ----

  document.addEventListener('keydown', (e) => {
    if (!isOpen()) return;
    if (e.key === 'Escape') {
      report('close');
      close();
      return;
    }
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      advance(1);
      return;
    }
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      advance(-1);
      return;
    }
    if (e.key === 'Tab') {
      // Focus trap: cycle within the tooltip's enabled buttons only. Focus
      // starts on the tooltip container itself (it's the tabindex="-1"
      // element .focus()'d on open, before any button has been touched), so
      // Shift+Tab must also wrap from there — otherwise a keyboard user who
      // presses Shift+Tab first escapes the trap backward before ever
      // reaching a button.
      const focusable = Array.from(
        tooltip.querySelectorAll('button:not([disabled])'),
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || active === tooltip)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    }
  });
})();
