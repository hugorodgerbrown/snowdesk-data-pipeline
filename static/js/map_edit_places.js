/*
 * static/js/map_edit_places.js — the map's place review (SNOW-1616).
 *
 * Loaded only when the page is rendered with ?edit=places AND the request
 * user is a superuser (map.html guards both the panel and this <script>
 * tag). The endpoints re-check the same thing — this file is a UI tool,
 * not the trust boundary.
 *
 * Every place candidate still to decide is a dot, coloured by its band,
 * from z9 (the "Places to review" row of "Tune the overlays" moves that);
 * a candidate matched to a resort with a pin has a dashed leader line to
 * it. Tapping a dot opens its object sheet
 * (public/partials/_edit_place_sheet.html): Approve, Rename or Drop, each
 * one click (Rename asks for the name first). A decision takes the dot off
 * the map and shows "… · Undo" in the map's toast for six seconds
 * (MapSheet.toast); Undo puts it back. A refused decision (409) shows the
 * server's reason in the sheet and keeps the dot. The counter in the
 * editors' bar follows every answer.
 *
 * The logic is in map_edit_places_core.js (self.pwaEditPlacesCore); this
 * file is the DOM, the map and fetch. The map comes from
 * window.snowdeskMapState once its regions are ready. A tap on a dot is
 * this file's alone: map.js's click dispatcher asks
 * window.pwaEditPlaces.claims(point) first and stands down, so the region
 * under the dot does not open its own sheet over this one.
 *
 * Every word it writes comes from #edit-place-strings-template through
 * window.pwaStrings.read(), the English below as the fallback.
 *
 * Coordinate-ordering reminder: GeoJSON and the pin are [lng, lat].
 */
(function mapEditPlacesInit() {
  'use strict';

  const panel = document.getElementById('edit-places-panel');
  const sheetEl = document.getElementById('edit-place-sheet');
  const template = document.getElementById('edit-place-sheet-template');
  const core = self.pwaEditPlacesCore;
  if (!panel || !sheetEl || !(template instanceof HTMLTemplateElement) || !core || !window.MapSheet) return;

  /** The sources and layers: the dots, the leader lines and the resort rings they meet at. */
  const DOTS = 'edit_places_dots';
  const LEADERS = 'edit_places_leaders';
  const RESORTS = 'edit_places_resorts';
  /** The zoom the dots and lines first show at (the tuning panel moves it). */
  const MIN_ZOOM = 9;

  // `var`, not `const`: tests/test_js_strings_are_translatable.py reads the
  // keys of a named fallback object from its `var` declaration.
  var FALLBACKS = {
    none: 'None',
    'no-match': 'No resort matched',
    match: '%(resort)s, score %(score)s',
    counter: '%(to_review)s to review · %(approved)s approved · %(dropped)s dropped',
    approved: '%(name)s approved',
    dropped: '%(name)s dropped',
    undone: '%(name)s is back in the queue',
    undo: 'Undo',
    'name-required': 'Give it a name.',
    failed: "That couldn't be saved. Try again.",
    'queue-failed': "The places to review couldn't be loaded.",
  };
  const STRINGS = self.pwaStrings
    ? self.pwaStrings.read('edit-place-strings-template', FALLBACKS)
    : FALLBACKS;

  const QUEUE_URL = panel.dataset.queueUrl || '';
  const DECIDE_URL_TEMPLATE = panel.dataset.decideUrlTemplate || '';
  const UNDO_URL_TEMPLATE = panel.dataset.undoUrlTemplate || '';
  const LOCALE = document.documentElement.lang || undefined;
  const countEl = document.getElementById('edit-places-count');

  let features = [];
  let selected = null;
  let busy = false;
  let map = null;

  const sheet = window.MapSheet.attach(sheetEl, {
    onTeardown: () => {
      selected = null;
    },
  });

  /** The CSRF token: the panel's own field, else the cookie's. */
  const csrfToken = () => {
    const input = panel.querySelector('input[name="csrfmiddlewaretoken"]');
    if (input && input.value) return input.value;
    return window.pwaCsrf ? window.pwaCsrf.token() : '';
  };

  const showCounts = (counts) => {
    if (countEl && counts) countEl.textContent = core.counterText(STRINGS.counter, counts, LOCALE);
  };

  // ---------------------------------------------------------------------
  // The map
  // ---------------------------------------------------------------------

  /** Hand the queue to the two sources. */
  const paint = () => {
    if (!map) return;
    const dots = map.getSource(DOTS);
    if (dots && typeof dots.setData === 'function') dots.setData(core.dots(features));
    const leaders = map.getSource(LEADERS);
    if (leaders && typeof leaders.setData === 'function') leaders.setData(core.leaders(features));
    const resorts = map.getSource(RESORTS);
    if (resorts && typeof resorts.setData === 'function') resorts.setData(core.resortPins(features));
  };

  /** Add the sources and layers, leader lines under the dots; idempotent. */
  const install = () => {
    if (!map) return;
    try {
      const colours = core.bandColours((token) =>
        window.getComputedStyle(document.documentElement).getPropertyValue(token),
      );
      if (!map.getSource(LEADERS)) map.addSource(LEADERS, { type: 'geojson', data: core.leaders(features) });
      if (!map.getSource(RESORTS)) map.addSource(RESORTS, { type: 'geojson', data: core.resortPins(features) });
      if (!map.getSource(DOTS)) map.addSource(DOTS, { type: 'geojson', data: core.dots(features) });
      if (!map.getLayer(LEADERS)) {
        map.addLayer({
          id: LEADERS,
          type: 'line',
          source: LEADERS,
          minzoom: MIN_ZOOM,
          paint: {
            'line-color': core.dotColour(colours),
            'line-width': 1.5,
            'line-dasharray': [2, 2],
            'line-opacity': 0.8,
          },
        });
      }
      if (!map.getLayer(RESORTS)) {
        // A ring where the leader lines meet: the resort they point at.
        map.addLayer({
          id: RESORTS,
          type: 'circle',
          source: RESORTS,
          minzoom: MIN_ZOOM,
          paint: {
            'circle-radius': 5,
            'circle-color': '#ffffff',
            'circle-stroke-color':
              window.getComputedStyle(document.documentElement).getPropertyValue('--color-text-1').trim() || '#1c1917',
            'circle-stroke-width': 2,
          },
        });
      }
      if (!map.getLayer(DOTS)) {
        map.addLayer({
          id: DOTS,
          type: 'circle',
          source: DOTS,
          minzoom: MIN_ZOOM,
          paint: {
            'circle-radius': 6,
            'circle-color': core.dotColour(colours),
            'circle-stroke-color': '#ffffff',
            'circle-stroke-width': 1.5,
          },
        });
      }
    } catch (_err) {
      // A style mid-swap: the next styledata installs them.
    }
  };

  // ---------------------------------------------------------------------
  // The sheet
  // ---------------------------------------------------------------------

  const field = (name) => sheetEl.querySelector(`[data-place-field="${name}"]`);

  const showError = (message) => {
    const el = sheetEl.querySelector('[data-place-error]');
    if (!el) return;
    el.textContent = message;
    el.hidden = false;
  };

  const clearError = () => {
    const el = sheetEl.querySelector('[data-place-error]');
    if (!el) return;
    el.textContent = '';
    el.hidden = true;
  };

  /** Fill the sheet's hooks from one candidate's queue row. */
  const render = (feature) => {
    const text = core.detail(feature.properties, STRINGS);
    const slot = sheetEl.querySelector('[data-sheet-title-slot]');
    const title = slot && (slot.querySelector('span') || slot);
    if (title) title.textContent = text.name;
    const values = {
      band: text.band,
      settlement: text.settlement,
      region: text.region,
      lift: text.lift,
      'alt-names': text.altNames,
      match: text.match,
    };
    for (const [name, value] of Object.entries(values)) {
      const el = field(name);
      if (el) el.textContent = value;
    }
    const noPin = field('no-pin');
    if (noPin) noPin.hidden = !text.noPin;
  };

  /** Open the sheet on a fresh body for one candidate. */
  const openSheet = (uuid) => {
    const feature = core.findFeature(features, uuid);
    if (!feature) return;
    sheetEl.replaceChildren(template.content.cloneNode(true));
    render(feature);
    if (!sheet.isOpen()) sheet.open();
    selected = feature;
  };

  /** Rename swaps the title for the name field and its Save. */
  const startRename = () => {
    if (!selected) return;
    const row = sheetEl.querySelector('[data-place-rename]');
    const slot = sheetEl.querySelector('[data-sheet-title-slot]');
    const input = sheetEl.querySelector('[data-place-name-input]');
    if (!row || !input) return;
    if (slot) slot.hidden = true;
    row.hidden = false;
    input.value = selected.properties.name || '';
    input.focus();
  };

  // ---------------------------------------------------------------------
  // Requests
  // ---------------------------------------------------------------------

  /**
   * POST a JSON body with the CSRF token.
   *
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  const post = async (url, body) => {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try {
      data = await response.json();
    } catch (_err) {
      data = {};
    }
    return { ok: response.ok, status: response.status, data: data || {} };
  };

  const refusal = (answer) =>
    answer.status === 409 && answer.data && answer.data.reason ? answer.data.reason : STRINGS.failed;

  /** Put a decided candidate back on the map. */
  const undo = async (feature) => {
    const uuid = feature.properties.uuid;
    try {
      const answer = await post(UNDO_URL_TEMPLATE.replace('__UUID__', uuid));
      if (!answer.ok) {
        window.MapSheet.toast(refusal(answer));
        return;
      }
      features = core.withFeature(features, feature);
      paint();
      showCounts(answer.data.counts);
      window.MapSheet.toast(core.fill(STRINGS.undone, { name: feature.properties.name }));
    } catch (_err) {
      window.MapSheet.toast(STRINGS.failed);
    }
  };

  /** Approve, rename or drop the candidate the sheet shows. */
  const decide = async (action, name) => {
    if (!selected || busy) return;
    const feature = selected;
    const uuid = feature.properties.uuid;
    busy = true;
    clearError();
    try {
      const body = action === 'rename' ? { action: action, name: name } : { action: action };
      const answer = await post(DECIDE_URL_TEMPLATE.replace('__UUID__', uuid), body);
      // The operator may have tapped another dot while this was in
      // flight: the sheet is then that candidate's, so leave it alone.
      const stillShown = selected === feature;
      if (!answer.ok) {
        if (stillShown) showError(refusal(answer));
        else window.MapSheet.toast(refusal(answer));
        return;
      }
      features = core.withoutFeature(features, uuid);
      paint();
      showCounts(answer.data.counts);
      if (stillShown) sheet.close();
      const listedAs = (answer.data.result && answer.data.result.name) || feature.properties.name;
      const message = core.fill(action === 'drop' ? STRINGS.dropped : STRINGS.approved, { name: listedAs });
      window.MapSheet.toast(message, { action: { label: STRINGS.undo, onPress: () => undo(feature) } });
    } catch (_err) {
      if (selected === feature) showError(STRINGS.failed);
      else window.MapSheet.toast(STRINGS.failed);
    } finally {
      busy = false;
    }
  };

  const saveName = () => {
    const input = sheetEl.querySelector('[data-place-name-input]');
    const name = input ? input.value.trim() : '';
    if (!name) {
      showError(STRINGS['name-required']);
      return;
    }
    decide('rename', name);
  };

  sheetEl.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target) return;
    switch (target.getAttribute('data-action')) {
      case 'place-approve':
        decide('approve');
        break;
      case 'place-rename':
        startRename();
        break;
      case 'place-drop':
        decide('drop');
        break;
      case 'place-save-name':
        saveName();
        break;
      default:
        break;
    }
  });

  sheetEl.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || !(event.target instanceof HTMLInputElement)) return;
    if (!event.target.matches('[data-place-name-input]')) return;
    event.preventDefault();
    saveName();
  });

  /** Load the queue and its counts. */
  const load = async () => {
    try {
      const response = await fetch(QUEUE_URL, { credentials: 'same-origin' });
      if (!response.ok) throw new Error(`queue ${response.status}`);
      const data = await response.json();
      features = Array.isArray(data.features) ? data.features : [];
      showCounts(data.counts);
      paint();
    } catch (_err) {
      window.MapSheet.toast(STRINGS['queue-failed']);
    }
  };

  /** The browser event of the last tap a dot took, for claims(). */
  let claimed = null;

  const onDotClick = (event) => {
    const hit = event.features && event.features[0];
    const uuid = hit && hit.properties && hit.properties.uuid;
    if (!uuid) return;
    claimed = event.originalEvent || null;
    openSheet(String(uuid));
  };

  /**
   * Whether a tap at this point is on a dot. map.js's click dispatcher asks
   * first and stands down when it is, so the region under the dot does not
   * open its sheet over this one.
   */
  window.pwaEditPlaces = Object.freeze({
    claims: (event) => {
      // The dot's own handler runs first and marks its event: by the time
      // the dispatcher asks, opening the sheet has already reset the
      // source, so the dot is not rendered under the pointer to be found.
      if (event && event.originalEvent && event.originalEvent === claimed) return true;
      if (!map || !map.getLayer(DOTS) || !event || !event.point) return false;
      return map.queryRenderedFeatures(event.point, { layers: [DOTS] }).length > 0;
    },
  });

  const state = window.snowdeskMapState;
  Promise.resolve(state && state.ready).then(() => {
    map = (state && state.map) || window.snowdeskMap || null;
    if (!map || typeof map.on !== 'function') return;
    install();
    // A basemap swap drops every source and layer; put them back.
    map.on('styledata', () => {
      if (!map.getSource(DOTS) || !map.getLayer(DOTS)) install();
    });
    map.on('click', DOTS, onDotClick);
    map.on('mouseenter', DOTS, () => {
      map.getCanvas().style.cursor = 'pointer';
    });
    map.on('mouseleave', DOTS, () => {
      map.getCanvas().style.cursor = '';
    });
    return load();
  });
})();
