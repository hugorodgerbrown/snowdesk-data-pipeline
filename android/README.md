# Snowdesk Android widget (proof of concept)

A home screen widget that shows one resort's avalanche danger and weather
today, from `GET /api/widget/resorts/<slug>/` (`apps/public/widget_api.py`).

| Size | What it shows |
| --- | --- |
| 4×3 (compact) | Resort, date, the region's danger level, label and summary, then the Base row |
| 4×4 (expanded) | The same, with a row for each of Base, Mid and Top |
| 4×5 and taller (tall) | The same, then the next 7 days for one point: icon, high, low and new snow, with the week's total (SNOW-1681) |

Each row: temperature range and the point's height, new snow, wind (km/h)
and freezing level.

- **Tap the date** to refresh now. **Tap anywhere else** to open the resort page.
- It refreshes itself every hour while online (WorkManager).
- A new widget shows **Verbier**. To change it, long-press the widget →
  the pencil (Customise) → pick a resort. Opening the Snowdesk app icon
  changes every placed widget at once.
- The danger level is the **region's** (for Verbier, Martigny-Verbier),
  not the resort's: see `docs/decisions/a-resort-has-no-avalanche-danger.md`.

## Install on a Pixel

1. On GitHub, open **Actions → Android widget**, pick the latest green run
   and download the **snowdesk-widget-debug** artifact. Unzip it to get
   `app-debug.apk`.
2. Get the APK onto the phone: email it to yourself, put it in Google
   Drive, or use `adb install -r app-debug.apk` over USB.
3. Open the APK on the phone. Android asks to allow installs from that app
   (Files, Drive or Gmail): allow it, then tap **Install**. Play Protect may
   warn about an unknown developer: tap **More details → Install anyway**.
4. Long-press an empty spot on the home screen → **Widgets** → **Snowdesk**
   → drag **Snowdesk conditions** onto the screen. Drag its handles to
   resize between compact, expanded and tall. Customise it to change the
   resort, or the point (Top, Mid or Base) the tall size's week is for.

Every CI build is signed with the same committed debug key
(`app/debug.keystore`), so a newer APK installs over the old one.

The debug build has the id `info.snowdesk.widget.debug`
and reads **staging** (`https://staging.snowdesk.info`), which `main`
deploys to. The endpoint must be merged to `main` before the widget shows
data.

## Build locally

Needs JDK 17 and the Android SDK (Android Studio installs both).

```bash
cd android
./gradlew testDebugUnitTest     # JVM tests: parsing and number formats
./gradlew assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gradlew installDebug          # straight onto a phone on USB

# Point at another server, e.g. a local runserver reached over adb reverse:
./gradlew installDebug -PsnowdeskBaseUrl=http://127.0.0.1:8000
```

## Layout

| File | What it does |
| --- | --- |
| `SnowdeskWidget.kt` | The Glance widget: the three sizes, the danger badge, the rows, the week |
| `Snapshot.kt` | Parses the endpoint and formats figures as the mockup does |
| `SnowdeskApi.kt` | The two GETs (snapshot, resort list) |
| `WidgetState.kt` | Each widget's resort, week point and last good body; the refresh |
| `RefreshWorker.kt` | Hourly refresh, and the first one for a new widget |
| `RefreshActivity.kt` | A tap's refresh, from an invisible foreground activity (Android 15+ denies a background fetch) |
| `Diagnostics.kt` | The last 20 fetches with their result and network state; debug builds list them in the picker |
| `SnowdeskWidgetReceiver.kt` | Starts and stops the hourly refresh |
| `ConfigActivity.kt` | The resort and week-point picker |
| `res/drawable-nodpi/wx_*.png` | The site's weather icons (`static/icons/weather/snowdesk/`), rendered at 144 px |
