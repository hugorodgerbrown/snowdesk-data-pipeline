"""
apps/explorer — the GPX Explorer at gpx.snowdesk.info (SNOW-1540).

A public page, with no account and no models: a visitor drops a GPX file,
it is analysed in memory and drawn on Snowdesk's Alps basemap with its
elevation profile, and nothing from it is kept. The app answers only on
its own host: ``apps.explorer.middleware.ExplorerHostMiddleware`` swaps in
``apps.explorer.urls`` when the request's host is ``EXPLORER_HOST``
(docs/decisions/the-explorer-is-a-host-routed-app.md).
"""
