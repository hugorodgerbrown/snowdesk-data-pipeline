/*
 * static/js/home_intro.js — the phone homepage's intro (SNOW-1730).
 *
 * Below 48rem (768px, Tailwind's md) the homepage is the map's intro and
 * nothing else: #home-intro, public/partials/_map_intro.html in page mode. Its
 * links are plain links (Get started to the map, each Show me to a page),
 * so this module only binds the carousel (static/js/intro_carousel.js,
 * loaded before it) and reports what the reader does, on the same events
 * the map's intro sends (apps/analytics/schema.py):
 *
 *   'map.intro.shown'  {trigger: 'home'}, once as the page loads, and only
 *                      on a screen under 48rem, where the intro is shown;
 *   'map.intro.chosen' {choice: start | region | resort | example, index},
 *                      on Get started or a Show me, with the 1-based card
 *                      it was pressed on. The navigation goes ahead.
 *
 * It does none of what static/js/map_intro.js does over the map: nothing
 * opens or closes, no seen key is written, no overlay registers. The
 * weather map's card shows its still; the loop plays only over the map.
 *
 * telemetry.js is one of base.html's shell scripts, before extra_js in
 * document order, so it has run by the time this one does.
 */

(function homeIntroInit() {
  'use strict';

  const intro = document.getElementById('home-intro');
  const carouselModule = self.pwaIntroCarousel;
  if (!intro || !carouselModule) return;

  // Tailwind's md: home.html shows the intro below it, the long page from it.
  const MD_QUERY = '(min-width: 48rem)';

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const carousel = carouselModule.attach(intro, { reducedMotion: reducedMotion });

  /**
   * Send one event, if telemetry is on the page.
   *
   * @param {string} name
   * @param {object} props
   */
  const emit = (name, props) => {
    window.pwaTelemetry?.emit(name, props);
  };

  if (!window.matchMedia(MD_QUERY).matches) {
    emit('map.intro.shown', { trigger: 'home' });
  }

  intro.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    let choice = '';
    if (target.closest('#home-intro-start')) {
      choice = 'start';
    } else {
      const showMe = target.closest('[data-intro-show-me]');
      if (showMe) choice = showMe.getAttribute('data-intro-show-me') || '';
    }
    if (!choice) return;
    emit('map.intro.chosen', { choice: choice, index: carousel.current() + 1 });
  });
})();
