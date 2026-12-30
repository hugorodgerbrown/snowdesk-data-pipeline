/*
 * tests/js/test_map_intro.js — Vitest unit tests for static/js/map_intro.js:
 * the first-launch intro, what Snowdesk does (SNOW-1729).
 *
 * It replaced "What's the plan?" (map_tour_offer.js). The cases pin:
 *   - when it opens by itself (the installed app on a phone, once, never
 *     over a deep link), ?intro forcing it anywhere and leaving the URL,
 *     and "Where to start" replaying it;
 *   - Get started, Escape and each Show me closing it, writing the seen
 *     key and sending map.intro.chosen, each Show me handing off to its
 *     guide as the old card's rows did;
 *   - map.intro.card sent once a card, for the card the list comes to rest
 *     on ('scrollend', or a pause without it), and the choice naming the
 *     card it was made on (the dots themselves are intro_carousel.js's,
 *     tests/js/test_intro_carousel.js);
 *   - focus moving into it on open and back on close;
 *   - a Show me pressed before the page is ready waiting for it;
 *   - the weather loop playing, and swapped for its still under reduced
 *     motion;
 *   - the overlay registry both ways.
 *
 * The module reads #map-intro at parse time and returns early without it,
 * so the fixture exists before each import; `vi.resetModules()` gives every
 * case a fresh run of the core (whose ARRIVAL is the URL at import) and the
 * module; the document listeners an import adds are removed after each
 * case. Help mode is stood in for by a listener, as map_help_mode.js's
 * enter() would set <html data-map-help-mode>.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const SEEN_KEY = 'snowdesk.map.intro-seen';

function buildFixture({ popular = true } = {}) {
  const rows = popular
    ? '[{"slug": "verbier", "name": "Verbier", "region_id": "CH-4115", "region_name": "Martigny-Verbier"}]'
    : '[]';
  document.body.innerHTML = `
    <div id="map">
      <div id="map-intro" hidden>
        <ul data-intro-cards>
          <li data-intro-card="bulletins">
            <img class="map-intro-card-picture" src="/static/img/intro/bulletins.webp" alt="">
            <button type="button" data-intro-show-me="region">Show me</button>
          </li>
          <li data-intro-card="forecasts">
            <button type="button" data-intro-show-me="resort">Show me</button>
          </li>
          <li data-intro-card="weather-map">
            <video class="map-intro-card-picture" data-intro-loop width="816" height="400"
                   poster="/static/img/intro/weather-map.webp" muted loop playsinline>
              <source src="/static/img/intro/weather.mp4" type="video/mp4">
            </video>
          </li>
          <li data-intro-card="routes">
            <a href="#example" data-intro-show-me="example">Show me</a>
            <button type="button" data-intro-show-me="routes">Show me</button>
          </li>
        </ul>
        <button type="button" data-intro-dot class="map-intro-dot map-intro-dot--on" aria-current="true"></button>
        <button type="button" data-intro-dot class="map-intro-dot"></button>
        <button type="button" data-intro-dot class="map-intro-dot"></button>
        <button type="button" data-intro-dot class="map-intro-dot"></button>
        <button id="map-intro-start" type="button">Get started</button>
      </div>
    </div>
    <button id="outside" type="button">Where to start</button>
    <script type="application/json" id="map-resort-guide-popular">${rows}</script>
  `;
}

/** The device the page runs on, as matchMedia and screen report it. */
let device = { standalone: false, coarse: false, reduced: false, width: 1440, height: 900 };

function installDevice() {
  window.matchMedia = (query) => ({
    matches: (query === '(display-mode: standalone)' && device.standalone)
      || (query === '(pointer: coarse)' && device.coarse)
      || (query === '(prefers-reduced-motion: reduce)' && device.reduced),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
  });
  Object.defineProperty(window.screen, 'width', { value: device.width, configurable: true });
  Object.defineProperty(window.screen, 'height', { value: device.height, configurable: true });
}

const PHONE = { standalone: true, coarse: true, reduced: false, width: 390, height: 844 };

/** The events the module sends to the guides, in order. */
let sent = [];
const record = (event) => sent.push({ type: event.type, detail: event.detail });
const WATCHED = [
  'snowdesk:map-help-mode-requested',
  'snowdesk:region-open',
  'snowdesk:resort-guide-requested',
];
const enterHelpMode = () => document.documentElement.setAttribute('data-map-help-mode', '');

/**
 * The document listeners each import adds, taken off after every case: a
 * module run by an earlier case would otherwise still answer
 * "Where to start" and Escape, against its own (detached) intro.
 */
let added = [];
const nativeAdd = document.addEventListener.bind(document);
document.addEventListener = (type, listener, options) => {
  added.push([type, listener, options]);
  nativeAdd(type, listener, options);
};

async function loadModules() {
  installDevice();
  vi.resetModules();
  delete window.pwaMapOverlays;
  delete window.pwaMapIntroCore;
  delete window.pwaIntroCarousel;
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/map_intro_core.js');
  await import('../../static/js/intro_carousel.js');
  await import('../../static/js/map_intro.js');
}

const intro = () => document.getElementById('map-intro');
const isShown = () => !intro().hidden;
const emitted = (name) => window.pwaTelemetry.emit.mock.calls
  .filter(([event]) => event === name)
  .map(([, props]) => props);
const onDots = () => Array.from(document.querySelectorAll('[data-intro-dot]'))
  .map((dot) => dot.classList.contains('map-intro-dot--on'));
const currentDots = () => Array.from(document.querySelectorAll('[data-intro-dot]'))
  .map((dot) => dot.getAttribute('aria-current') === 'true');

beforeEach(() => {
  localStorage.clear();
  history.replaceState(null, '', '/map/');
  document.documentElement.removeAttribute('data-map-help-mode');
  // map.js has booted and answers 'snowdesk:region-open', unless a case
  // says otherwise.
  document.documentElement.dataset.mapReady = '';
  device = { standalone: false, coarse: false, reduced: false, width: 1440, height: 900 };
  sent = [];
  WATCHED.forEach((name) => document.addEventListener(name, record));
  document.addEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  window.pwaTelemetry = { emit: vi.fn() };
  HTMLMediaElement.prototype.play = vi.fn(() => Promise.resolve());
  HTMLMediaElement.prototype.pause = vi.fn();
  buildFixture();
});

afterEach(() => {
  added.forEach(([type, listener, options]) => document.removeEventListener(type, listener, options));
  added = [];
  WATCHED.forEach((name) => document.removeEventListener(name, record));
  document.removeEventListener('snowdesk:map-help-mode-requested', enterHelpMode);
  history.replaceState(null, '', '/');
  delete window.pwaTelemetry;
  delete document.documentElement.dataset.mapReady;
  delete document.readyState;
  vi.useRealTimers();
});

describe('when it opens by itself', () => {
  it('stays hidden in a desktop browser', async () => {
    await loadModules();
    expect(isShown()).toBe(false);
    expect(emitted('map.intro.shown')).toEqual([]);
  });

  it('opens on the installed app\'s first launch on a phone', async () => {
    device = PHONE;
    await loadModules();
    expect(isShown()).toBe(true);
    expect(emitted('map.intro.shown')).toEqual([{ trigger: 'auto' }]);
    expect(emitted('map.intro.card')).toEqual([{ index: 1, key: 'bulletins' }]);
    expect(document.activeElement).toBe(document.getElementById('map-intro-start'));
  });

  it('opens on a tablet in landscape', async () => {
    device = { ...PHONE, width: 1180, height: 820 };
    await loadModules();
    expect(isShown()).toBe(true);
  });

  it('stays hidden in the installed app on a desktop', async () => {
    device = { ...PHONE, coarse: false, width: 2560, height: 1440 };
    await loadModules();
    expect(isShown()).toBe(false);
  });

  it('stays hidden once seen', async () => {
    device = PHONE;
    localStorage.setItem(SEEN_KEY, '2026-12-01T00:00:00Z');
    await loadModules();
    expect(isShown()).toBe(false);
  });

  it('stays hidden over a link that opens something', async () => {
    device = PHONE;
    history.replaceState(null, '', '/map/?route_share=abc');
    await loadModules();
    expect(isShown()).toBe(false);
  });

  it('stays hidden over a link even once another script has stripped it', async () => {
    device = PHONE;
    history.replaceState(null, '', '/map/#CH-4115');
    installDevice();
    vi.resetModules();
    delete window.pwaMapOverlays;
    delete window.pwaMapIntroCore;
    await import('../../static/js/map_overlay_exclusivity.js');
    await import('../../static/js/map_intro_core.js');
    history.replaceState(null, '', '/map/');
    await import('../../static/js/map_intro.js');
    expect(isShown()).toBe(false);
  });
});

describe('?intro', () => {
  it('opens it on any device and leaves the address bar', async () => {
    localStorage.setItem(SEEN_KEY, 'seen');
    history.replaceState(null, '', '/map/?intro&d=2026-12-23#x');
    await loadModules();
    expect(isShown()).toBe(true);
    expect(emitted('map.intro.shown')).toEqual([{ trigger: 'link' }]);
    expect(location.search).toBe('?d=2026-12-23');
    expect(location.hash).toBe('#x');
  });
});

describe('closing it', () => {
  beforeEach(() => {
    device = PHONE;
  });

  it('Get started closes it, writes seen and says so', async () => {
    await loadModules();
    document.getElementById('map-intro-start').click();
    expect(isShown()).toBe(false);
    expect(localStorage.getItem(SEEN_KEY)).not.toBeNull();
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'start', index: 1 }]);
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
  });

  it('Escape closes it as "close"', async () => {
    await loadModules();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(isShown()).toBe(false);
    expect(localStorage.getItem(SEEN_KEY)).not.toBeNull();
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'close', index: 1 }]);
  });

  it('Escape does nothing while it is shut', async () => {
    device = { ...PHONE, standalone: false };
    await loadModules();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(emitted('map.intro.chosen')).toEqual([]);
    expect(localStorage.getItem(SEEN_KEY)).toBeNull();
  });
});

describe('Show me', () => {
  beforeEach(() => {
    device = PHONE;
  });

  it('bulletins turns help mode on, then opens the sample region', async () => {
    await loadModules();
    document.querySelector('[data-intro-show-me="region"]').click();
    expect(isShown()).toBe(false);
    expect(sent.map((e) => e.type)).toEqual([
      'snowdesk:map-help-mode-requested',
      'snowdesk:region-open',
    ]);
    expect(sent[1].detail).toEqual({ region_id: 'CH-4115' });
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'region', index: 1 }]);
    expect(localStorage.getItem(SEEN_KEY)).not.toBeNull();
  });

  it('with no sample resort, bulletins opens nothing', async () => {
    buildFixture({ popular: false });
    await loadModules();
    document.querySelector('[data-intro-show-me="region"]').click();
    expect(sent).toEqual([]);
  });

  it('forecasts starts the resort walkthrough', async () => {
    await loadModules();
    document.querySelector('[data-intro-show-me="resort"]').click();
    expect(sent.map((e) => e.type)).toEqual(['snowdesk:resort-guide-requested']);
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'resort', index: 1 }]);
  });

  it('bulletins pressed before map.js listens opens the region once it does', async () => {
    delete document.documentElement.dataset.mapReady;
    await loadModules();
    document.querySelector('[data-intro-show-me="region"]').click();
    expect(isShown()).toBe(false);
    expect(sent.map((e) => e.type)).toEqual(['snowdesk:map-help-mode-requested']);
    document.documentElement.dataset.mapReady = '';
    document.dispatchEvent(new CustomEvent('snowdesk:map-ready'));
    expect(sent.map((e) => e.type)).toEqual([
      'snowdesk:map-help-mode-requested',
      'snowdesk:region-open',
    ]);
    expect(sent[1].detail).toEqual({ region_id: 'CH-4115' });
  });

  it('a Show me pressed while the page still loads waits for DOMContentLoaded', async () => {
    Object.defineProperty(document, 'readyState', { value: 'loading', configurable: true });
    await loadModules();
    document.querySelector('[data-intro-show-me="resort"]').click();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.querySelector('[data-intro-show-me="region"]').click();
    expect(sent).toEqual([]);
    document.dispatchEvent(new Event('DOMContentLoaded'));
    expect(sent.map((e) => e.type)).toEqual([
      'snowdesk:resort-guide-requested',
      'snowdesk:map-help-mode-requested',
      'snowdesk:region-open',
    ]);
  });

  it('routes is a link: the choice is recorded and it navigates', async () => {
    await loadModules();
    const link = document.querySelector('[data-intro-show-me="example"]');
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    link.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'example', index: 1 }]);
    expect(isShown()).toBe(false);
  });

  // SNOW-1756.
  it('with the bar by subject, bulletins opens the region and no help mode', async () => {
    window.pwaPhoneTabsCore = { inGate: () => true, onPhone: () => true };
    await loadModules();
    document.querySelector('[data-intro-show-me="region"]').click();
    expect(sent).toEqual([{ type: 'snowdesk:region-open', detail: { region_id: 'CH-4115' } }]);
    delete window.pwaPhoneTabsCore;
  });

  it('with the bar by subject, routes opens the Routes panel', async () => {
    window.pwaPhoneTabs = { select: vi.fn() };
    await loadModules();
    document.querySelector('[data-intro-show-me="routes"]').click();
    expect(isShown()).toBe(false);
    expect(window.pwaPhoneTabs.select).toHaveBeenCalledWith('routes');
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'routes', index: 1 }]);
    delete window.pwaPhoneTabs;
  });

  it('says how it was answered, once it has closed', async () => {
    const heard = [];
    const hear = (event) => heard.push([event.detail.choice, isShown()]);
    document.addEventListener('snowdesk:map-intro-closed', hear);
    await loadModules();
    document.getElementById('map-intro-start').click();
    expect(heard).toEqual([['start', false]]);
    document.removeEventListener('snowdesk:map-intro-closed', hear);
  });

  // SNOW-1771.
  it('says what opened it: by itself, "Where to start" or a link', async () => {
    const heard = [];
    const hear = (event) => heard.push(event.detail);
    document.addEventListener('snowdesk:map-intro-closed', hear);
    await loadModules();
    document.getElementById('map-intro-start').click();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    history.replaceState(null, '', '/map/?intro');
    localStorage.clear();
    buildFixture();
    await loadModules();
    document.querySelector('[data-intro-show-me="resort"]').click();
    expect(heard).toEqual([
      { choice: 'start', trigger: 'auto' },
      { choice: 'close', trigger: 'replay' },
      { choice: 'resort', trigger: 'link' },
    ]);
    document.removeEventListener('snowdesk:map-intro-closed', hear);
  });
});

describe('the phone\'s walkthrough after the intro (SNOW-1771)', () => {
  const KEY = 'snowdesk.phone-tabs.introduced';

  /**
   * The intro and phone_guide.js, as the map page runs them with the phone's
   * bar, map_help.js stood in for by window.pwaMapHelp.
   */
  async function loadWithGuide() {
    document.body.insertAdjacentHTML('beforeend', '<div id="phone-guide-sheet" hidden></div>');
    window.pwaPhoneTabsCore = { inGate: () => true, onPhone: () => true, installed: () => true, onGateChange: () => {}, onLeavePhone: () => {} };
    window.MapSheet = { attach: () => ({ isOpen: () => false, open: () => {}, close: () => {} }) };
    window.pwaMapHelp = { open: vi.fn(() => true), isOpen: () => false };
    await loadModules();
    delete window.pwaPhoneGuideCore;
    await import('../../static/js/phone_guide_core.js');
    await import('../../static/js/phone_guide.js');
  }
  const settle = () => new Promise((resolve) => { setTimeout(resolve, 0); });

  beforeEach(() => {
    device = PHONE;
  });

  afterEach(() => {
    ['pwaPhoneTabsCore', 'MapSheet', 'pwaMapHelp', 'pwaPhoneGuide', 'pwaPhoneGuideCore'].forEach((key) => {
      delete window[key];
    });
  });

  it('follows the first launch\'s Get started, once', async () => {
    await loadWithGuide();
    expect(isShown()).toBe(true);
    document.getElementById('map-intro-start').click();
    await settle();
    expect(window.pwaMapHelp.open.mock.calls).toEqual([['auto']]);
    expect(localStorage.getItem(KEY)).toBe('shown');
  });

  it('follows Get started after "Where to start", seen before or not', async () => {
    localStorage.setItem(SEEN_KEY, 'seen');
    localStorage.setItem(KEY, 'shown');
    await loadWithGuide();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.getElementById('map-intro-start').click();
    await settle();
    expect(window.pwaMapHelp.open.mock.calls).toEqual([['replay']]);
  });

  it('does not follow a Show me after "Where to start"', async () => {
    localStorage.setItem(SEEN_KEY, 'seen');
    localStorage.setItem(KEY, 'shown');
    await loadWithGuide();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.querySelector('[data-intro-show-me="resort"]').click();
    await settle();
    expect(window.pwaMapHelp.open).not.toHaveBeenCalled();
  });
});

describe('the carousel', () => {
  /** Lay the cards out 300px apart in a 340px list, then scroll to `left`. */
  function scrollTo(left) {
    const list = document.querySelector('[data-intro-cards]');
    document.querySelectorAll('[data-intro-card]').forEach((card, i) => {
      Object.defineProperty(card, 'offsetLeft', { value: 24 + i * 300, configurable: true });
    });
    Object.defineProperty(list, 'clientWidth', { value: 340, configurable: true });
    Object.defineProperty(list, 'scrollWidth', { value: 1260, configurable: true });
    list.scrollLeft = left;
    list.dispatchEvent(new Event('scroll'));
  }

  it('moves the dots with the list, and reports the card it rests on once', async () => {
    device = PHONE;
    await loadModules();
    scrollTo(310);
    expect(onDots()).toEqual([false, true, false, false]);
    expect(currentDots()).toEqual([false, true, false, false]);
    const list = document.querySelector('[data-intro-cards]');
    list.dispatchEvent(new Event('scrollend'));
    scrollTo(290);
    list.dispatchEvent(new Event('scrollend'));
    expect(emitted('map.intro.card')).toEqual([
      { index: 1, key: 'bulletins' },
      { index: 2, key: 'forecasts' },
    ]);
  });

  it('reports only the card a fling ends on, not those it passes', async () => {
    device = PHONE;
    await loadModules();
    scrollTo(300);
    scrollTo(600);
    scrollTo(920);
    expect(onDots()).toEqual([false, false, false, true]);
    expect(emitted('map.intro.card')).toEqual([{ index: 1, key: 'bulletins' }]);
    document.querySelector('[data-intro-cards]').dispatchEvent(new Event('scrollend'));
    expect(emitted('map.intro.card')).toEqual([
      { index: 1, key: 'bulletins' },
      { index: 4, key: 'routes' },
    ]);
  });

  it('with no scrollend, reports the card once the list has been still a moment', async () => {
    // A browser without scrollend (older Safari): the module reads
    // its absence at parse time.
    const scrollEnd = Object.getOwnPropertyDescriptor(window, 'onscrollend');
    delete window.onscrollend;
    vi.useFakeTimers();
    device = PHONE;
    try {
      await loadModules();
    } finally {
      if (scrollEnd) Object.defineProperty(window, 'onscrollend', scrollEnd);
    }
    scrollTo(300);
    vi.advanceTimersByTime(50);
    scrollTo(600);
    vi.advanceTimersByTime(100);
    expect(emitted('map.intro.card')).toEqual([{ index: 1, key: 'bulletins' }]);
    vi.advanceTimersByTime(100);
    expect(emitted('map.intro.card')).toEqual([
      { index: 1, key: 'bulletins' },
      { index: 3, key: 'weather-map' },
    ]);
  });

  it('the choice names the card it was made on', async () => {
    device = PHONE;
    await loadModules();
    scrollTo(600);
    document.getElementById('map-intro-start').click();
    expect(emitted('map.intro.chosen')).toEqual([{ choice: 'start', index: 3 }]);
  });
});

describe('the weather loop', () => {
  it('plays while the intro is up', async () => {
    device = PHONE;
    await loadModules();
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    expect(document.querySelector('[data-intro-loop]').muted).toBe(true);
  });

  it('is swapped for its still under reduced motion', async () => {
    device = { ...PHONE, reduced: true };
    await loadModules();
    expect(document.querySelector('[data-intro-loop]')).toBeNull();
    const still = document.querySelector('[data-intro-card="weather-map"] img[data-intro-still]');
    expect(still).not.toBeNull();
    expect(still.getAttribute('src')).toBe('/static/img/intro/weather-map.webp');
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
  });
});

describe('"Where to start"', () => {
  it('replays it, seen or not, on any device', async () => {
    localStorage.setItem(SEEN_KEY, 'seen');
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(isShown()).toBe(true);
    expect(emitted('map.intro.shown')).toEqual([{ trigger: 'replay' }]);
  });

  it('reports the cards afresh on each showing', async () => {
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    document.getElementById('map-intro-start').click();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(emitted('map.intro.card')).toEqual([
      { index: 1, key: 'bulletins' },
      { index: 1, key: 'bulletins' },
    ]);
  });
});

describe('focus', () => {
  it('moves into the intro on open and back where it was on close', async () => {
    await loadModules();
    const outside = document.getElementById('outside');
    outside.focus();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(document.activeElement).toBe(document.getElementById('map-intro-start'));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(document.activeElement).toBe(outside);
  });

  it('focuses the dialog itself when it has no Get started', async () => {
    document.getElementById('map-intro-start').remove();
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(document.activeElement).toBe(intro());
    expect(intro().getAttribute('tabindex')).toBe('-1');
  });

  it('leaves focus alone when another overlay has taken it', async () => {
    await loadModules();
    document.getElementById('outside').focus();
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    const other = document.createElement('button');
    document.body.appendChild(other);
    other.focus();
    window.pwaMapOverlays.register('other', { isOpen: () => false, close: () => {} });
    window.pwaMapOverlays.opening('other');
    expect(isShown()).toBe(false);
    expect(document.activeElement).toBe(other);
  });
});

describe('the overlay registry', () => {
  it('another overlay opening closes it and writes seen', async () => {
    device = PHONE;
    await loadModules();
    window.pwaMapOverlays.register('other', { isOpen: () => false, close: () => {} });
    window.pwaMapOverlays.opening('other');
    expect(isShown()).toBe(false);
    expect(localStorage.getItem(SEEN_KEY)).not.toBeNull();
  });

  it('opening it closes whatever else is open', async () => {
    await loadModules();
    const close = vi.fn();
    window.pwaMapOverlays.register('other', { isOpen: () => true, close: close });
    document.dispatchEvent(new CustomEvent('snowdesk:map-welcome-requested'));
    expect(close).toHaveBeenCalled();
  });
});
