/*
 * static/js/globals.d.ts — the `window.pwa*` module channel, declared so the
 * type checker knows it exists (SNOW-899).
 *
 * Snowdesk's browser code is classic scripts sharing one global lexical
 * scope, with `<script>` order as the dependency graph (see map_state.js's
 * header and docs/map-and-api.md). A module publishes its API by assigning
 * to `self.pwaSomething`, and consumers read it back from `window`. That is
 * the project's module system, and TypeScript has no way to infer it — every
 * publish would otherwise be `Property 'pwaX' does not exist on type
 * 'Window'`, thirteen times over, for code that is entirely correct.
 *
 * This file is that contract written down. It is the first place the channel
 * has been enumerated anywhere, which is worth something on its own: adding a
 * module here is now a deliberate step, and `bin/js-globals-lint` (which
 * fails on a READ of a global nothing assigns) has a companion that describes
 * what the assignments are.
 *
 * WHY THE TYPES ARE `any` — FOR NOW
 * ---------------------------------
 * `checkJs` is opt-in per file, and today the opted-in set is the pure
 * `*_core.js` modules. None of them consumes another's published global; they
 * are read by `map.js` and its surfaces, which are NOT yet checked. So a
 * precise type here would be checked against nothing, while `any` costs
 * nothing and keeps this file honest about how far the migration has got.
 *
 * Narrowing one of these is the job of the ticket that opts in its consumers.
 * When `map.js` is checked, `pwaChoroplethCore` being `any` stops being free
 * and starts being the thing to fix — and the error will land there, on the
 * consumer, which is where the value is.
 *
 * Do NOT widen this file to silence an error in an opted-in module. An `any`
 * here is a note that the channel is untyped; an `any` used to paper over a
 * real mistyping is how a type checker becomes decoration.
 */

interface Window {
  // ---- pure logic extracted from map.js, unit-tested without a map -------
  /** static/js/choropleth_core.js — the danger-rating paint routine. */
  pwaChoroplethCore: any;
  /** static/js/calendar_core.js — the date picker's month grid maths. */
  pwaCalendarCore: any;
  /** static/js/day_nav_core.js — the date row's day steps and empty-day lookup (SNOW-1195). */
  pwaDayNavCore: any;
  /** static/js/map_hold_core.js — the hold-to-place detector (SNOW-1485). */
  pwaMapHoldCore: {
    HOLD_MS: number;
    TOLERANCE_PX: number;
    SYNTHETIC_MS: number;
    CLICK_GRACE_MS: number;
    createDetector(options: {
      onHold(point: { x: number; y: number }, source: 'touch' | 'mouse'): void;
      delayMs?: number;
      tolerancePx?: number;
      setTimer?(fn: () => void, ms: number): any;
      clearTimer?(handle: any): void;
      now?(): number;
    }): {
      touchStart(points: Array<{ x: number; y: number }>): void;
      touchMove(points: Array<{ x: number; y: number }>): void;
      touchEnd(): void;
      cancel(): void;
      contextMenu(point: { x: number; y: number }): boolean;
      takeClick(): boolean;
      dispose(): void;
    };
  };
  pwaStaleDayCore: any;
  /** static/js/map_3d_core.js — the 3D map's pure parts (terrain), the probe's frameStats and /map/'s frame watchdog (frameWindowFails, createFrameWatch; SNOW-1455). */
  pwaMap3dCore: any;
  /** static/js/sheet_playback_core.js — an object sheet pauses while the timeline plays (SNOW-1239). */
  pwaSheetPlayback: {
    createGuard(): {
      begin(): { signal: AbortSignal | undefined; isCurrent(): boolean };
      invalidate(): void;
    };
    shouldReload(source: unknown, playing: boolean): boolean;
    isPlaying(): boolean;
    isAbort(err: unknown): boolean;
    markPaused(sheetEl: HTMLElement | null, on: boolean): void;
  };
  /** static/js/today_core.js — whether the map's "Today" control has anywhere to go (SNOW-1165). */
  pwaTodayCore: {
    canGoToToday(date: string | null | undefined, today: string | null | undefined): boolean;
  };
  /** static/js/csrf_cookie.js — the CSRF token from the cookie the page names (SNOW-1541). */
  pwaCsrf: {
    token(): string;
  };
  /** static/js/cached_stamp_core.js — the cached-copy stamp and download freshness (SNOW-1139). */
  pwaCachedStampCore: {
    isBeforeToday(value: unknown, now?: Date): boolean;
    formatDay(value: unknown, options?: { locale?: string }): string;
    formatStamp(value: unknown, options?: { now?: Date; locale?: string }): string;
  };
  /** static/js/offline_autosync_core.js — what a sync fetches, and which areas a background sync refreshes (SNOW-1416). */
  pwaOfflineAutosyncCore: {
    CONTENT_FRESH_MS: number;
    isStale(record: { contentAt?: string; contentIncomplete?: boolean } | null | undefined, now: Date, freshMs?: number): boolean;
    contentDelta(
      urls: string[],
      held: Set<string>,
      permanent: Set<string>,
      record: { contentAt?: string; contentIncomplete?: boolean } | null | undefined,
      now: Date,
      freshMs?: number,
    ): string[];
    dueAreas(
      areas: Array<{ id: string; record: object | null | undefined }> | null | undefined,
      attempts: Record<string, string> | null | undefined,
      now: Date,
      freshMs?: number,
    ): string[];
  };
  /** static/js/offline_ready_core.js — "Get ready for offline": drain, then every area in turn (SNOW-1141). */
  pwaOfflineReadyCore: {
    DEFAULT_DRAIN_TIMEOUT_MS: number;
    run(deps: {
      drain(): unknown;
      waiting(): Promise<number> | number;
      areas: string[];
      /** SNOW-1487: a stage's counts ride as the second argument; `terrain` joined the stages. */
      syncOne(
        id: string,
        onStage: (
          name: 'map' | 'terrain' | 'bulletins' | 'weather' | 'things',
          counts?: { done: number; total: number },
        ) => void,
      ): Promise<'ready' | 'partial' | 'absent'> | 'ready' | 'partial' | 'absent';
      onStep?(step: any): void;
      drainTimeoutMs?: number;
      wait?(ms: number): Promise<void>;
      /** SNOW-1487: once aborted, no further area starts. */
      signal?: AbortSignal;
    }): Promise<{
      total: number;
      ready: number;
      waiting: number;
      outcomes: Array<{ id: string; outcome: 'ready' | 'partial' | 'absent' }>;
      skipped: string[];
    }>;
    areaOutcome(result: { tiles?: string; content?: boolean } | null | undefined): 'ready' | 'partial' | 'absent';
    waitingCount(rows: unknown): number;
    describe(
      result: { total: number; ready: number; waiting: number },
      strings: Record<string, string>,
    ): { summary: string; queue: string };
    progressText(step: any, strings: Record<string, string>): string;
    STAGES: string[];
  };
  /** static/js/map_downloads_sync_all.js — each Downloads row's offline answer (SNOW-1420; Sync all removed 19 Nov 2026). */
  pwaDownloadsSyncAll: {
    records(): Promise<Map<string, Object>>;
    /** SNOW-1583: the dot from the record's outcome; `reason` is always ''. */
    verdict(
      record: Object | undefined,
      now?: Date,
      probes?: { depsMissing?: boolean; partsMissing?: boolean },
    ): { verdict: 'ready' | 'refresh' | 'open-map' | 'unknown'; reason: '' };
    /** SNOW-1416: the area a background sync is on, '' when none is. */
    state(): { current: string };
  };
  /** static/js/downloads_restore_queue_core.js — the "Download all" queue's order and stop rules (SNOW-1140). */
  pwaDownloadsRestoreQueueCore: {
    DEFAULT_TIMEOUT_MS: number;
    DEFAULT_POLL_MS: number;
    waitForIdle(deps: any, options?: { timeoutMs?: number; pollMs?: number }): Promise<boolean>;
    runQueue(
      items: Array<{ areaId: string }>,
      deps: any,
      options?: { timeoutMs?: number; pollMs?: number },
    ): Promise<{ started: number; skipped: number; stopped: string | null; silent: boolean; item?: any }>;
  };
  /** static/js/scrubber_core.js — season-scrubber position and snapping. */
  pwaScrubberCore: any;
  /** static/js/search_core.js — diacritic-insensitive region/resort match. */
  pwaSearchCore: any;
  /** static/js/search_result_tile_core.js — a search row's leading tile (SNOW-1521). */
  pwaSearchResultTileCore: {
    resultTile(
      row: { type: string; hut?: boolean },
      templates?: {
        resort?: HTMLTemplateElement | null;
        region?: HTMLTemplateElement | null;
        pin?: HTMLTemplateElement | null;
      },
    ): HTMLSpanElement;
  };
  /** static/js/layer_visibility_core.js — overlay visibility derivation. */
  pwaLayerVisibilityCore: any;
  /** static/js/sheet_detents_core.js — where a phone map sheet settles (SNOW-1097). */
  pwaSheetDetentsCore: any;
  /** static/js/map_region_panel.js — the loaded pinned-region ids search lists when empty. */
  pwaPinnedRegions: { ids(): string[]; ready(): Promise<void> };
  /**
   * static/js/map_overlay_exclusivity.js — the map's one-overlay-at-a-time
   * registry. Read by map_help_mode.js (SNOW-1119), which closes them all.
   */
  pwaMapOverlays?: {
    register(name: string, handlers: { close(): void; isOpen?(): boolean; objectSheet?: boolean; roundelPanel?: boolean }): void;
    opening(name: string): void;
    closeAll(): void;
    openNames(): string[];
    names(): string[];
    displacing(): boolean;
  };
  /** static/js/hatch_core.js — the downloaded-areas hatch image. */
  pwaHatchCore: any;
  /** static/js/dot_core.js — the sub-level dot tile (SNOW-1529). */
  pwaDotCore: any;
  /** static/js/map_viewport_core.js — stored-camera restore and clamping. */
  pwaViewportCore: any;
  /** static/js/slope_classes_core.js — the 30/35/40/45/50+ slope-class ramp. */
  pwaSlopeClassesCore: any;
  /** static/js/terrain_coverage.js — where the class tiles reach, as frozen rings: OUTLINE, OUTLINE_BBOX (SNOW-1459). */
  pwaTerrainCoverage: any;
  /** static/js/terrain_filter_core.js — class-tile decode and filter paint. */
  pwaTerrainFilterCore: any;
  /** static/js/terrain_sync_core.js — the terrain filter set by the bulletin (SNOW-1749). */
  pwaTerrainSyncCore: any;
  /** static/js/terrain_msa_core.js — the steepest ground within 40 m, decoded (SNOW-1728). */
  pwaTerrainMsaCore: any;
  /** static/js/slabs_core.js — the SLABS avalanche-risk model (SNOW-1720). */
  pwaSlabsCore: any;
  /** static/js/bulletin_terrain_core.js — the problem-terrain layer's rules, states and clipping (SNOW-979, SNOW-1194). */
  pwaBulletinTerrainCore: any;
  /** static/js/community_reports_core.js — the "On the ground" layer's live / recent / day states (SNOW-1290). */
  pwaCommunityReportsCore: any;
  /** static/js/map_weather_core.js — WMO code to icon, cluster collapse. */
  pwaWeatherCore: any;
  /** map.js — the weather payload's forecast window, for map_weather_window.js (SNOW-1196). */
  pwaWeatherWindow: any;
  /** static/js/elevation_profile_core.js — route elevation profile maths. */
  pwaElevationProfileCore: any;
  /** static/js/route_markers_core.js — start/end marker placement. */
  pwaRouteMarkersCore: any;
  /** static/js/route_slope_core.js — slope class buckets and segment split. */
  pwaRouteSlopeCore: any;
  /** static/js/route_risk_core.js — a route's stretches over elevated or high-risk ground (SNOW-1723). */
  pwaRouteRiskCore: any;
  /** static/js/route_legs_core.js — a saved route's leg lines and transitions. */
  pwaRouteLegsCore: any;
  /** static/js/route_lifts_core.js — a recorded route's lift rides (SNOW-994). */
  pwaRouteLiftsCore: any;
  /** static/js/route_drawing_core.js — the route layers every map draws. */
  pwaRouteDrawingCore: any;
  /** static/js/map_lines_core.js — every line on one map, at rest and selected (SNOW-1731). */
  pwaMapLinesCore: any;
  /** static/js/basemap_style_core.js — which basemap a reader gets, and whether it drew anything. */
  pwaBasemapStyleCore: {
    STORAGE_KEY: string;
    resolveBasemap(
      storedKey: string | null,
      catalogue: Record<string, string> | null,
      defaultKey: string | null,
    ): { key: string; url: string } | null;
    resolveStyle(key: string, url: string): string | Promise<object>;
    drewNothing(features: Array<any> | null, ourSourceIds: string[] | null): boolean;
  };
  /** static/js/trip_map.js — the trip page's map; the members a checked file reads (SNOW-1717). */
  pwaTripMapCore: {
    fitBoundsFor(bounds: unknown): [[number, number], [number, number]] | null;
    routeSourceData(payload: any): { type: string; features: any[] };
    readBasemaps(doc?: Document): Record<string, string> | null;
    resolveBasemapFor(container: Element, doc?: Document): { key: string; url: string } | null;
  };
  /** static/js/suunto_older_route_core.js — "Import old trips"' one open map (SNOW-1717). */
  pwaSuuntoOlderRouteCore: {
    OPEN_EVENT: string;
    create(options: {
      strings: { routeLoading: string; routeFailed: string; mapFailed: string };
      defaultBasemapKey: string;
    }): {
      toggle(button: HTMLElement): void;
      accepts(slot: unknown): boolean;
      swapped(slot: unknown): Promise<void>;
      failed(button: unknown): void;
    };
  };
  /** static/js/meeting_place_core.js — a meeting point placed against its route. */
  pwaMeetingPlaceCore: any;
  /** static/js/alerts_optin_core.js — can this device take a bulletin alert (SNOW-1325). */
  pwaAlertsOptinCore: any;
  pwaPaceStepperCore: any;
  /** SNOW-1513: static/js/alerts_optin.js — the Turn on operation, for the first-launch card. */
  pwaAlertsOptin: { enable(): Promise<boolean> };
  /** SNOW-1513: static/js/pwa_install_core.js — when Snowdesk may ask to be installed. */
  pwaInstallCore: any;
  /** SNOW-1513/1589: static/js/pwa_install.js — open the install card at a moment. */
  pwaInstall: {
    offer(moment: 'alerts' | 'download' | 'saved' | 'visit' | 'menu'): boolean;
    /** True in a phone browser, where a new area download needs the installed app. */
    downloadsNeedApp(): boolean;
  };
  /** static/js/route_profile.js — the route profile, on the map and the trip pages. */
  pwaRouteProfile: any;
  /** static/js/trip_form.js — the Plan form's day tiles and read-back. */
  pwaTripForm: any;
  /** static/js/trip_route_profile.js — the trip pages' profile and its scrub. */
  pwaTripRouteProfile: any;
  /** static/js/example_guide_core.js — the example route walkthrough's steps and tests (SNOW-1230). */
  pwaExampleGuideCore: any;
  pwaResortGuideCore: any;
  /**
   * static/js/map.js — opens a route's sheet by its uuid or a pending
   * share's token (SNOW-1230); `whenReady(uuid)` → Promise<boolean>
   * waits for the routes read a write started, without opening the route
   * (SNOW-1743, Save as line's View).
   */
  pwaRouteOpener: any;
  /** static/js/route_cursor_core.js — the cursor shared by the map and rails. */
  pwaRouteCursorCore: any;
  /** static/js/route_cursor_map_core.js — the route cursor placed on the map. */
  pwaRouteCursorMapCore: any;
  /** SNOW-1540: static/js/explorer_core.js — the GPX Explorer's drawing and cursor glue. */
  pwaExplorerCore: any;
  /** static/js/day_strips_core.js — the block under a point on the day strips. */
  pwaDayStripsCore: any;
  /** static/js/route_leader_core.js — the leader line's path. */
  pwaRouteLeaderCore: any;
  /** SNOW-1256: route_draw_core.js — the pure half of drawing a route. */
  pwaRouteDrawCore: any;
  /** SNOW-1277: static/js/ski_snap_core.js — snapping and routing on the ski network. */
  pwaSkiSnapCore: any;
  /** SNOW-1256: route_draw.js — isActive, start; SNOW-1262: edit(key), discard(key) for a refused offline save. */
  pwaRouteDraw: any;
  /** SNOW-1616: map_edit_places.js — claims(event), true when a map click is on a place-review dot. */
  pwaEditPlaces: any;
  /** map.js: the ski-touring layer's switches — tours, summits, show, isShown, isPartShown (SNOW-1285). */
  pwaSkiRoutes: any;
  /** map_placement_focus.js: overlays step aside for a placement mode — enter, exit, isActive. */
  PlacementFocus: any;
  /** SNOW-1278: static/js/ski_tours_core.js — what a tap on the tours means, URLs. */
  pwaSkiToursCore: any;
  /** SNOW-1278: static/js/ski_tours.js — tap(point), find(). */
  pwaSkiTours: any;
  /** SNOW-1384: static/js/rest_zones_core.js — the rest zones' load box, URL, paint and tap pick. */
  pwaRestZonesCore: any;
  /** Design rule 8: which pins and weather symbols dim (map_point_selection_core.js). */
  pwaMapPointSelectionCore: any;
  pwaMapAddressCore: any;
  /** static/js/map_legend_core.js — the legend's first tier: legendState(view), shortSources(list). */
  pwaMapLegendCore: any;
  /** static/js/map_legend.js — open() the (i) card, for the phone app's Help menu. */
  pwaMapLegend?: { open(): void };
  /** SNOW-1771: static/js/map_help.js — open(trigger) the tour from step 1 (the phone's walkthrough in the gate); false when no step could show. */
  pwaMapHelp?: { open(trigger?: 'auto' | 'menu' | 'replay'): boolean; isOpen(): boolean };
  /** static/js/map_help_menu.js — the "?" menu, which the phone app's Help tab opens. */
  pwaMapHelpMenu?: { open(): void; close(): void; isOpen(): boolean };
  /** SNOW-1384: static/js/rest_zones.js — tap(point), show(), hide(), isEnabled(). */
  pwaRestZones: any;
  /** SNOW-1278: map.js — open(feature, {claim, frame}), openUuid(): the SAC tour in the route panel. */
  pwaSkiTourRoute: any;
  /** map.js: reveal an overlay and frame a row's coordinates (SNOW-886). */
  pwaRowFocus: any;
  /** map.js: the routes overlay's bridge, for pwaRowFocus.reveal. */
  pwaRoutesOverlay: any;
  /** static/js/map.js — Your recordings, the reader's recordings on the date
   *  row's day: show, hide, isVisible, isEnabled, setSuppressed (SNOW-1742). */
  pwaYourSeasonLayer: any;
  /** static/js/route_rail_core.js — rail one's ticks, figures and leg fills. */
  pwaRouteRailCore: any;
  /** static/js/route_edit_core.js — the route edit's cut, snap and figures (SNOW-1536). */
  pwaRouteEditCore: any;
  /** static/js/recording_edit_core.js — Edit recording's rows, actions and Save body (SNOW-1741). */
  pwaRecordingEditCore: any;
  /** static/js/aspect_wheel_core.js — the aspect wheel's state and SVG. */
  pwaAspectWheelCore: any;
  /** static/js/route_point_card_core.js — the point card's words and gradient. */
  pwaRoutePointCardCore: any;
  /** static/js/trip_deeplink_core.js — ?trip= / ?trip_share= resolution. */
  pwaTripDeepLinkCore: any;
  /** static/js/route_upload_core.js — ?route_upload=1 and a pending upload's Save (SNOW-1542). */
  pwaRouteUploadCore: any;
  /** static/js/basemap_download_core.js — tile-range and byte arithmetic. */
  pwaBasemapDownloadCore: any;
  /** static/js/offline_audit_core.js — the offline-content report model. */
  pwaOfflineAuditCore: any;
  /** static/js/download_run_log_core.js — one download's log: its shape and rules (SNOW-1582). */
  pwaDownloadRunLogCore: any;
  /** static/js/download_run_log.js — each download's log, held and written to IndexedDB (SNOW-1582). */
  pwaDownloadRunLog: any;
  /** SNOW-1308: static/js/offline_journey_core.js — one /offline/ panel per downloaded area: stages and verdict. */
  pwaOfflineJourneyCore: any;
  /** static/js/zoom_control_core.js — the zoom scale, ticks and bounds. */
  pwaZoomControlCore: any;

  // ---- the shared map state channel --------------------------------------
  /** static/js/map_state.js — the frozen accessor surface over map state. */
  snowdeskMapState: any;

  // ---- shell services the cores may reach ---------------------------------
  /** static/js/i18n_strings.js — reads a strings <template> back. */
  pwaStrings: any;
  /** static/js/telemetry.js — the first-party event buffer. */
  pwaTelemetry: any;
  /** static/js/offline_audit.js — the collector and DOM half of the report; SNOW-1308 adds latest/refresh/syncArea/syncAll. */
  pwaOfflineAudit: any;
  /** SNOW-1308: static/js/basemap_area_removal.js — available(), evict(areaIds, {onBucketDeleted}): the one removal of a downloaded area. */
  pwaBasemapAreaRemoval: any;
  /** static/js/basemap_downloaded_areas.js — the one reader of what this device has downloaded. */
  pwaBasemapAreas: any;
  /** static/js/sw_register.js — asks the worker to warm a URL list. */
  pwaWarmCache: any;
  /** static/js/db.js — the IndexedDB layer (schema version, upgrades). */
  pwaDb: any;
  /** static/js/pwa_network_mode.js — reads and sets the network mode. */
  pwaNetworkMode: any;
  /** static/js/map_weather_detail.js — the weather sheet; open/close/point. */
  pwaWeatherDetail: any;
  /** SNOW-1507: the map's Today card (static/js/today_panel.js). open()
   *  moves the date row to the alert's day; followMap (the back pill)
   *  keeps the map's day. */
  pwaTodayPanel: { open(options?: { followMap?: boolean }): void; close(): void; isOpen(): boolean };
  /** SNOW-1507: static/js/today_seen.js — when this device last opened
   *  Today, and marking its alerts seen now. */
  pwaTodaySeen?: { KEY: string; read(): string; markSeen(): void };
  /** SNOW-1476: the favourites, routes and report sheets' controllers.
   *  SNOW-1481: the favourites sheet always lists Places.
   *  SNOW-1485: createAt opens it on the create form at a held point. */
  pwaFavouritesSheet: {
    open(): void;
    close(): void;
    isOpen(): boolean;
    createAt(lat: number, lon: number): void;
  };
  /** SNOW-1570: the trip page's Rename and status line (static/js/trip_page.js). */
  pwaTripPage: {
    openEdit(doc?: Document): boolean;
    announce(message: string, doc?: Document): void;
    messageFor(kind: string, status: number): string;
  };
  /** SNOW-1479: the Saved tab's Trips sheet (static/js/trips_panel.js). */
  pwaTripsSheet: { open(): void; close(): void; isOpen(): boolean };
  pwaRoutesSheet: { open(): void; close(): void; isOpen(): boolean; upload(): void };
  /** SNOW-1485: reportAt opens the report form at a held point. */
  pwaReportSheet: {
    open(): void;
    /** SNOW-1563: start a report, perhaps filed for a trip: the placing
     *  step (framed on ``frame`` first), then the form. */
    openForm(options?: {
      trip?: string | null;
      frame?: number[] | null;
      onCancel?: () => void;
    }): void;
    close(): void;
    isOpen(): boolean;
    reportAt(lat: number, lon: number): void;
  };
  /** static/js/map_hold.js — the placing step (Place pin, Cancel) a panel's
   *  + starts with: place({onPlaced, onCancel, frame}). */
  pwaMapHold?: {
    place(options: {
      onPlaced: (lat: number, lon: number) => void;
      onCancel?: () => void;
      frame?: number[] | null;
    }): boolean;
    isActive(): boolean;
  };
  /** SNOW-1563: the Trip notes sheet (static/js/trips_panel.js). */
  pwaTripNotes: { open(url: string, uuid: string): void; close(): void; isOpen(): boolean };
  /** map.js: draw a trip on the map, framed, and open its panel, as a
   *  Trips row in Saved asks. Absent until the map's style has loaded.
   *  Resolves whether it was drawn. SNOW-1742: revealRecordedDay moves the
   *  date row to a recording's day from the trip lines held. */
  pwaTripOpener?: {
    open(uuid: string, options?: { moveDate?: boolean, frame?: boolean }): Promise<boolean>;
    revealRecordedDay?(uuid: string): Promise<boolean>;
  };
  /** map.js: the field observations overlay's bridge, for pwaRowFocus.reveal. */
  pwaCommunityReportsOverlay: any;
  /** static/js/map_downloads_manager.js — the downloads sheet's operations,
   *  for map_basemap_downloads.js, map_region_download.js and the frame
   *  roundel (SNOW-1518: open and toggle go through Saved › Downloads). */
  pwaDownloadsManager: {
    open(): void;
    toggle(): void;
    refresh(): void;
    sync(areaId: string): Promise<void>;
    // SNOW-1583: the background sync's stage and counts, for a red row's bar.
    progress(areaId: string, name: string | null, counts?: { done?: number; total?: number } | null): void;
  };
  /** SNOW-1518: Saved › Downloads' sheet controller, for saved_panel.js. */
  pwaDownloadsSheet: { open(): void; close(): void; isOpen(): boolean };
  /** SNOW-1481: Saved, the five sheets as one panel (static/js/saved_panel.js;
   *  Downloads the fifth since SNOW-1518). */
  pwaSavedPanel: {
    open(options?: { rise?: boolean }): void;
    close(): void;
    isOpen(): boolean;
    toggle(): void;
    switchTo(choice: 'places' | 'routes' | 'trips' | 'observations' | 'downloads'): void;
    openAt(choice: 'places' | 'routes' | 'trips' | 'observations' | 'downloads'): void;
  };
  /** static/js/signin_cta.js — the map sheets' one sign-in prompt. */
  snowdeskSigninCta?: {
    build(signinUrl: string, promptText: string, ctaText: string): HTMLElement;
    withNext(url: string): string;
    bindNext(link: HTMLAnchorElement, url: string): void;
  };
  /** SNOW-1476: the installed phone app's tab bar (static/js/app_tabbar.js). */
  pwaAppTabbar: { select(tab: 'map' | 'today' | 'saved' | 'help'): void; light(): void };
  /** SNOW-1754: where the phone's bar by subject is drawn (static/js/phone_tabs_core.js). */
  pwaPhoneTabsCore: any;
  /** SNOW-1754: the bar itself, on the map (static/js/phone_tabs.js). */
  pwaPhoneTabs?: {
    select(tab: 'avalanche' | 'weather' | 'terrain' | 'routes' | 'saved', options?: { today?: boolean; back?: boolean }): void;
    openTab(): 'avalanche' | 'weather' | 'terrain' | 'routes' | 'saved' | null;
    openToday(): void;
    openSaved(): void;
    rest(detent: string): void;
  };
  /** SNOW-1757: a subject panel's help side (static/js/panel_help.js). */
  pwaPanelHelp?: { turnToFront(options?: { atOnce?: boolean }): boolean };
  /** static/js/phone_guide.js — how to use the map with the phone's bar by subject (SNOW-1756): the controls card. */
  pwaPhoneGuide?: { open(card: 'controls', trigger?: 'auto' | 'menu'): boolean; isOpen(): boolean };
  /** static/js/map_place_sheet.js — the map's place sheet (SNOW-1100). */
  pwaPlaceSheet?: {
    open(place: { kind: string; id?: string; name?: string; lngLat?: number[] | null }): boolean;
    close(): void;
    point(): number[] | null;
    current(): { kind: string; id: string; name?: string; lngLat?: number[] } | null;
    isOpen(): boolean;
    detent(name: string): void;
  };
  /** static/js/map_basemap_picker.js — open the Layers menu at one layer's options (SNOW-1754). */
  pwaLayersMenu?: { openAt(page: string, back: () => void): void };
  /** static/js/map_overlay_offline_cache.js — the overlays' last responses. */
  pwaMapOverlayCache?: any;
  /** static/js/map_sheet.js — the sheet controller; attach/bindDetents/handOff/toast. */
  MapSheet: any;
  /** device_saves_core.js, device_saves.js and forget_account.js (SNOW-1760). */
  pwaDeviceSavesCore: any;
  pwaSavedPlaces: any;
  /** device_store.js, device_routes_core.js and device_routes.js (SNOW-1761). */
  pwaDeviceStore: {
    ready(): boolean;
    loaded(): Promise<void>;
    inTurn<T>(work: () => Promise<T>): Promise<T>;
    orOffline(asking: Promise<Response>): Promise<Response | null>;
    csrfToken(): string;
    refused(line: string): void;
    mover(options: {
      store: string;
      send(row: any, account: string): Promise<Response>;
      outcome(response: Response): Promise<string> | string;
      settled(result: { moved: number; full: boolean }): void;
    }): () => Promise<void>;
  };
  pwaDeviceRoutesCore: any;
  pwaSavedRoutes: any;
  pwaForgetAccount: ((principal: string) => Promise<void>) | undefined;
  pwaMutationQueue: any;
  /** static/js/route_rail.js — rail one below the map; open/close/cursor. */
  pwaRouteRail: any;
  /** static/js/route_point_card.js — the point card on the map; attach/detach. */
  pwaRoutePointCard: any;
  /** static/js/route_edit.js — remove a route's start or its end (SNOW-1536). */
  pwaRouteEdit: {
    start(context: { feature: any; index?: number | null }): boolean;
    cancel(): void;
    active(): boolean;
    moveCutToIndex(index: number): void;
    restore(uuid: string): void;
  };
  /** static/js/recording_edit.js — Edit recording (SNOW-1741). */
  pwaRecordingEdit: {
    start(context: { feature: any }): boolean;
    cancel(): void;
    active(): boolean;
    claims(event: { point: { x: number; y: number } }): boolean;
    openTool(spec: { tool: string; route?: string | null; trip?: string | null }): Promise<boolean>;
    handleToolClick(event: Event, close?: () => void): boolean;
  };
  /** static/js/route_leader.js — the leader line from the map to the rails. */
  pwaRouteLeader: any;
  /** static/js/map.js — the route cursor's screen point on the map. */
  pwaRouteCursorMap: any;
  /** static/js/map.js — the terrain filter's state: show/hide, get/setFilter. */
  pwaTerrainFilter: any;
  /** static/js/map.js — the region sheet's problem-terrain switch (SNOW-979, SNOW-1194): isEnabled, setEnabled(on, regionId?), availability. */
  pwaBulletinTerrain: any;
  /** static/js/map.js — the day's risk class per segment of a saved route (SNOW-1723): classesFor(uuid) → Array<'elevated' | 'high' | null>. */
  pwaRouteRisk: any;
  pwaRiskSlope: any;
  /** static/js/terrain_filter_sheet.js — opens the terrain filter sheet. */
  pwaTerrainFilterSheet: any;
  /** static/js/map.js — the zoom-gated layers: list() → [{key, zoom, active}]. */
  pwaZoomGates: any;
  /** static/js/map.js — the painted day's level for a region: forRegion(id) → "low" … "very_high" | null. */
  pwaRegionLevel: any;
  /** static/js/map_region_sheet.js — reopen() → whether the sheet reopened for the region still selected. */
  pwaRegionSheet: any;
  /** static/js/map_slopes_notice_core.js — when the "Now showing the bulletin's slopes" card shows: eligible, hasBeenSeen, claim (SNOW-1378). */
  pwaSlopesNoticeCore: any;
  /** static/js/map_intro_core.js — when the first-launch intro opens by itself: ARRIVAL, DEEP_LINK_PARAMS, isForced, isDeepLink, shouldAutoOpen (SNOW-1729). */
  pwaMapIntroCore: any;
  /** static/js/phone_guide_core.js — which card about the phone's bar opens by itself: KEY, DUE, SHOWN, isNew(input), cardFor(input) (SNOW-1756). */
  pwaPhoneGuideCore: any;
  /** static/js/intro_carousel.js — the intro's cards and dots, shared by the map's intro and the phone homepage: SETTLE_MS, snappedIndex, attach(root, options) (SNOW-1730). */
  pwaIntroCarousel: any;
  /** static/js/map_mode_core.js — the Conditions (Dated) / Terrain mode's pure rules: ONLY_IN, readMode, withMode, withDate, modeOf, isSuppressed, suppressedIn, effective, problemTerrainShown (SNOW-1394, SNOW-1421). */
  pwaMapModeCore: any;
  /** static/js/map.js — the keys the map mode holds off the map, for the modules that draw their own layers: isSuppressed(key) / hold(key, active) (SNOW-1421). */
  pwaMapModeState: { isSuppressed: (key: string) => boolean; hold: (key: string, active: boolean) => void };
  /**
   * static/js/map_mode.js — the Conditions switch (SNOW-1394, SNOW-1586).
   * Absent off the map_modes flag. toConditionsToday() switches Conditions
   * on, on today (SNOW-1422); the calendar's Today calls it.
   */
  pwaMapMode?: {
    get: () => string;
    set: (mode: string) => void;
    isTerrain: () => boolean;
    toConditionsToday: () => void;
  };
  /** static/js/map_view_core.js — the flat / 3D view's pure rules: VIEWS, MIN_ZOOM, BASEMAP_KEY, REASONS, readView, withView, covers, availability, deviceGate, basemapFor, bootCamera, readCamera (SNOW-1449, SNOW-1455; both modes since SNOW-1452; ?at= since SNOW-1450). */
  pwaMapViewCore: any;
  /** static/js/map_3d_terrain.js — MapLibre terrain on a map: registerDemProtocol, installTerrain, removeTerrain, hasTerrain, createPrefetcher (SNOW-1449). */
  pwaMap3dTerrain: any;
  /**
   * static/js/map_view_3d.js — /map/'s 3-D view (SNOW-1449). Absent outside
   * the map_3d and map_modes flags. get() is the live view, `flat` or `3d`.
   * SNOW-1456: the 3D test's hooks (static/js/map_3d_test.js) — canTest()
   * says whether it may run here, beginTest() enters 3-D with the watchdog
   * resting, endTest({verdict}) puts the view and camera back.
   * SNOW-1549: endTest({keepCamera: true}) leaves both where they are.
   */
  pwaMapView?: {
    get: () => string;
    enter: () => boolean;
    exit: () => void;
    canTest: () => { ok: boolean; reason: string | null };
    beginTest: () => boolean;
    endTest: (result?: { verdict?: string; keepCamera?: boolean }) => void;
    /** SNOW-1460: the coverage 3-D opens over, the Alpine ring from map_beyond_switzerland.js. */
    setCoverage: (coverage: ReadonlyArray<number> | ReadonlyArray<ReadonlyArray<number>> | null) => void;
  };
  /** static/js/map_compass.js — attach(map, button) binds a compass to one map and returns its detach; /map/ attaches at parse time, the GPX Explorer per map (SNOW-1449, SNOW-1543). */
  pwaMapCompass?: {
    attach: (map: any, button: HTMLElement) => () => void;
  };
  /** static/js/map_full_map_core.js — full map's rules: KEY, ATTRIBUTE, read(storage), write(storage, on), next(on), isRotated(bearing) (SNOW-1597). */
  pwaMapFullMapCore?: {
    KEY: string;
    ATTRIBUTE: string;
    ROTATED_DEGREES: number;
    read: (storage: Storage | null) => boolean;
    write: (storage: Storage | null, on: boolean) => boolean;
    next: (on: boolean) => boolean;
    isRotated: (bearing: number) => boolean;
    /** SNOW-1605: whether full map's corner credits show after an event. */
    creditsOpen: (
      event: 'enter' | 'tap' | 'move' | 'exit',
      open: boolean,
      detail?: { user?: boolean },
    ) => boolean;
  };
  /** static/js/map_full_map.js — full map on /map/: isOn() and set(on) (SNOW-1597). */
  pwaMapFullMap?: {
    isOn: () => boolean;
    set: (on: boolean) => void;
  };
  /** static/js/map_boot_watchdog_core.js — the map boot watchdog's rules: deadlines, the reload guard and the stall envelope (SNOW-1624). */
  pwaMapBootWatchdogCore?: {
    STALL_MS: number;
    RELOAD_MS: number;
    ATTRIBUTE: string;
    EVENT: string;
    PULSE_CLASS: string;
    isStalled: (elapsedMs: number, started: boolean) => boolean;
    autoReloadDue: (state: {
      elapsedMs: number;
      started: boolean;
      tapped: boolean;
      marked: boolean;
    }) => boolean;
    roundelState: (state: {
      stalled: boolean;
      started: boolean;
      always: boolean;
    }) => { hidden: boolean; pulsing: boolean };
    markKey: (path: string) => string;
    hasMark: (storage: Storage | null, path: string) => boolean;
    setMark: (storage: Storage | null, path: string) => boolean;
    clearMark: (storage: Storage | null, path: string) => void;
    telemetryEnabled: (content: string | null) => boolean;
    buildEnvelope: (input: {
      path: string;
      elapsedMs: number;
      clientVersion: string;
      now: Date;
    }) => object;
  };
  /** static/js/map_boot_watchdog.js — the map boot watchdog on /map/: reload(), its one way to reload (SNOW-1624). */
  pwaMapBootWatchdog?: {
    reload: () => void;
  };
  /** static/js/explorer_3d.js — the GPX Explorer's 3D view: attach(map, options) binds the 3D | 2D switch to one map and returns its detach (SNOW-1543). */
  pwaExplorer3d?: {
    attach: (map: any, options: {
      toggle: HTMLElement;
      toast?: HTMLElement | null;
      strings?: Record<string, string>;
      demTileUrl?: string;
      maplibre?: any;
      routePrefix?: string;
      resume3d?: boolean;
    }) => () => void;
  };
  /** static/js/swisstopo_extent.js — the swisstopo extent and the detailed-relief outline as frozen rings: EXTENT, EXTENT_BBOX, DETAILED_RELIEF, DETAILED_RELIEF_BBOX (SNOW-1460; in the map bundle since SNOW-1478). */
  pwaSwisstopoExtent: any;
  /** static/js/map_offline_basemap_core.js — when the map shows Swisstopo offline in place of the reader's map: offlineDecision, swapGuard, covers, SWISSTOPO_KEY (SNOW-1478). */
  pwaOfflineBasemapCore: any;
  /** static/js/map_sprite_notice.js — the map's error handler; a failed sprite keeps the map (SNOW-1531). */
  pwaMapSpriteNotice: {
    isSpriteLoadError(error: unknown, sprite: unknown): boolean;
    show(online: boolean): void;
    attach(map: any, deps: { installFallback: () => void; isOnline?: () => boolean }): void;
  };
  /** static/js/map_offline_basemap.js — the offline switch to Swisstopo inside a downloaded area on /map/ (SNOW-1478). */
  pwaOfflineBasemap?: {
    switched: () => boolean;
    evaluate: () => void;
    refresh: () => Promise<void>;
  };
  /** static/js/beyond_switzerland_core.js — the winter style's splice past the border: plan, fixLayer, isWinterStyle, isSpliced, osmSource, reliefSource, ALPINE_GATE (SNOW-1460). */
  pwaBeyondSwitzerlandCore: any;
  /** static/js/osm_clip_core.js — OSM tile geometry clipped to outside the swisstopo extent: classifyTile, clipPolygon, cutLine, clipFeature, clipLayers (SNOW-1460). */
  pwaOsmClipCore: any;
  /** static/js/alpine_relief_core.js — our relief from the DEM tiles: terrarium, slopeAspect, hillshadePixel, rockPixel, eraseMask, paint, TUNING_DEFAULTS, normaliseTuning, tuningKey (SNOW-1460). */
  pwaAlpineReliefCore: any;
  /** static/js/map_layer_tuning_core.js — the staff overlay tuning's maths: FIELDS, TUNING_DEFAULTS, TARGETS, scale, normaliseTuning, reconcile, fadeAnchor, fadeOpacity. Loaded for staff only. */
  pwaMapLayerTuningCore: any;
  /** static/js/map_edit_places_core.js — the map's place review: dots, leader lines, band colours, the sheet's text and the counter (SNOW-1616). Loaded on ?edit=places only. */
  pwaEditPlacesCore: any;
  /** static/js/contour_core.js — contour lines traced from the DEM tiles past the border: parseUrl, demTile, interval, heights, stitch, isolines, labels, layers (SNOW-1533). Imported by contour_worker.js only. */
  pwaContourCore: any;
  /** static/js/map_beyond_switzerland.js — the winter map past the border on /map/: splice(), and the relief's tune(values) / tuning() for the staff tuning panel (SNOW-1460). Absent off the flag. */
  pwaBeyondSwitzerland?: {
    splice: () => boolean;
    tune: (values: unknown) => Readonly<Record<string, number>>;
    tuning: () => Readonly<Record<string, number>>;
    TUNING_STORAGE_KEY: string;
  };
  /** static/js/map_beyond_switzerland.js — the same splice for a map drawn after it runs: attach(map, el) returns the splice/tune API, or null when el is off the flag. The GPX Explorer calls it on each map (SNOW-1540). */
  pwaBeyondSwitzerlandAttach?: (map: any, el: HTMLElement | null) => Window['pwaBeyondSwitzerland'] | null;
  /** static/js/vector_tile_kit.min.js — generated by bin/build-vector-tile-kit: Pbf, VectorTile, vtpbf, polygonClipping (SNOW-1460). */
  VectorTileKit: any;
  /** static/js/map_3d_flight_core.js — a 3D fly-past's camera path: buildFlight / flightFrame (SNOW-1466). */
  pwaMap3dFlightCore: any;
  /** static/js/map_3d_flight_play_core.js — a live flight's clock: createClock({seconds, maxDeltaMs}) turns animation-frame timestamps into t, 0..1, and secondsFromLength(m) sets how long a route flies (SNOW-1549). */
  pwaMap3dFlightPlayCore: {
    DEFAULT_MAX_DELTA_MS: number;
    FULL_DAY_M: number;
    MIN_SECONDS: number;
    MAX_SECONDS: number;
    secondsFromLength: (metres: number) => number;
    createClock: (options: { seconds: number; maxDeltaMs?: number }) => {
      tick: (now: number) => number;
      pause: () => void;
      resume: () => void;
      t: () => number;
      done: () => boolean;
      paused: () => boolean;
    };
  };
  /**
   * static/js/map_3d_flight.js — a 3D fly-past on /map/ (SNOW-1466), driven
   * by bin/record-3d-flyby: load(geojson, options) / frame(t) / unload().
   * SNOW-1549: play({seconds, preload}) / stop({reason}) / stats() play it
   * live and measure it, for /map/?fly=verbier.
   */
  pwaMap3dFlight?: {
    load: (geojson: any, options?: { chrome?: boolean; flight?: any; capMs?: number }) => { length: number; phases: readonly string[] };
    frame: (t: number) => Promise<{ phase: string }>;
    unload: () => void;
    play: (options?: { seconds?: number; preload?: boolean }) => Promise<any>;
    stop: (options?: { reason?: string }) => any;
    stats: () => any;
    FRAME_CAP_MS: number;
    QUIET_MS: number;
    LINE_EVERY_N: number;
  };
  /** static/js/map.js — the weather symbols' Terrain-mode hook: setSuppressed(reason, active) / isSuppressed() (SNOW-1394). */
  pwaWeatherLayer: any;
  /** static/js/map.js — the Bulletins layer: setSuppressed(reason, active) / isVisible(). */
  pwaBulletinsLayer: any;
  /** static/js/map_region_download.js — the region download bridge: start(regionId, options), estimate(regionId), refreshState(). */
  pwaRegionDownload: any;
  /** static/js/share.js — mint a share link and hand it to the platform (SNOW-887). */
  pwaShare: {
    shareOrCopy(value: string, title?: string, kind?: string): Promise<string>;
    createShare(url: string, csrfToken: string): Promise<string>;
  };
  /** SNOW-1627: static/js/resort_map.js — the resort page's still map card. */
  pwaResortMapCore: any;
  /** SNOW-1627: static/js/resort_share.js — the resort page's Share button. */
  pwaResortShareCore: any;
  /** SNOW-1665: static/js/storm_map.js — the storm page's map on the winter basemap. */
  pwaStormMapCore: any;
  /** SNOW-1665: the storm page's MapLibre map, for the browser test and the console. */
  pwaStormMap?: any;
  /** SNOW-1693: static/js/storm_days.js — show(day, {push}) shows a day, as a day tab does. */
  pwaStormDays: {
    SHOWN_EVENT: string;
    show(day: string, options?: { push?: boolean }): boolean;
  };
  /** SNOW-1693: static/js/storm_timeline.js — the weather map's hour-by-hour timeline. */
  pwaStormTimeline: any;
  /** static/js/storm_panels.js — the weather map's roundel panels. */
  pwaStormPanels: {
    init(doc: Document): void;
    open(doc: Document, toggle: Element): void;
    closeAll(doc: Document, refocus: boolean): void;
    syncReadouts(doc: Document, root: ParentNode): void;
    /** SNOW-1713: clear the saved Layers choices, then call reload. */
    reset(reload: () => void): void;
  };
  /** static/js/storm_phone_tabs.js — the weather page's Map / Forecast tabs on a phone. */
  pwaStormPhoneTabs: {
    init(doc: Document): boolean;
    showMap(doc: Document): void;
  };
  /** SNOW-1695: static/js/storm_wind.js — the weather map's wind as moving particles. */
  pwaStormWind: any;
  /** SNOW-1708: static/js/storm_air.js — the weather map's air-change wash. */
  pwaStormAir: any;
  /** SNOW-1709: static/js/storm_point.js — the weather map's point sheet. */
  pwaStormPoint: {
    point(): number[] | null;
    close(): void;
    [name: string]: any;
  };
  /** static/js/row_rename_commit.js — commit a panel row's inline rename. */
  pwaRowRenameCommit: {
    handleClick(event: Event, options: {
      uuidAttribute: string;
      urlTemplate: string;
      csrfToken: () => string;
      onCommitted?: (response: Response, row: HTMLElement) => void;
      onFailed?: () => void;
    }): boolean;
    /** SNOW-1734: the POST alone, for a name field that is no list row. */
    commit(uuid: string, name: string, options: {
      urlTemplate: string;
      csrfToken?: () => string;
      onCommitted?: (response: Response) => void | Promise<void>;
      onFailed?: () => void;
    }): Promise<void>;
  };
  /** static/js/row_removed.js — re-read a list once one of its rows was removed over HTMX. */
  pwaRowRemoved: {
    watch(listSelector: string, handler: () => void, actionSelector?: string): void;
  };
}

/**
 * htmx (static/js/htmx.min.js), a classic script loaded before the modules
 * that use it; read as a bare global, always behind `typeof htmx`.
 */
declare const htmx: {
  ajax(method: string, url: string, options: { target: Element; swap?: string }): Promise<void>;
  process(element: Element): void;
  swap(target: Element | string, content: string, swapSpec: { swapStyle: string; ignoreTitle?: boolean }): void;
};

/** MapLibre GL (static/js/maplibre-gl.min.js), a classic script; untyped here. */
declare const maplibregl: any;

/**
 * The service worker and several modules publish via `self` rather than
 * `window`. In a classic script at top level the two are the same object, so
 * this alias keeps `self.pwaX = …` checking against the same declarations.
 */
declare const self: Window & typeof globalThis;
