# Snowdesk Android widgets (proof of concept)

Four home screen widgets, each showing one thing for one resort from
`GET /api/widget/resorts/<slug>/` (`apps/public/widget_api.py`). The user
composes them on the home screen: avalanche danger, weather, temperature
and the freezing level.

### The all-in-one widget, retired (SNOW-1682, SNOW-1688)

The first widget showed danger and weather together in four sizes. It is
retired: the picker no longer offers it (`hide_from_picker`), and a copy
already on a home screen shows one line asking the user to replace it with
the single-purpose widgets. Its receiver stays so that those copies keep
rendering the note instead of a broken tile.

### Danger, day to day (SNOW-1683, SNOW-1687)

A second widget, one row tall and 1 to 5 cells wide, one day per cell: the
place's name over the region's danger as badges. The strip ends at the
newest bulletin, tomorrow once it is out, else today; a wider widget reaches
further back. Today's badge is larger and days before it are faded, named by
weekday.

| Width | What it shows (tomorrow not yet out) | Once tomorrow is out |
| --- | --- | --- |
| 1 cell | Today | Tomorrow |
| 3 cells | Mon, Tue, Today | Tue, Today, Tomorrow |
| 5 cells | Four days before today, then today | Three days before, today, tomorrow |

"Out" is the API's `danger_days` carrying a level for tomorrow (SLF's
evening issue, usually 5 pm), not a fixed time. It shares the picker
(place only) and the hourly refresh; tapping opens the resort page and
refreshes the widget. Days are matched to the phone's date, so a snapshot kept
past midnight moves along and a day it does not hold shows a dash.

### Weather, day by day (SNOW-1686)

A third widget, one row tall and 1 to 5 cells wide, one day per cell from
today: the day's name, its sky, the high and low, and new snow when there is
any. A dry day keeps a blank snow line, so every cell's rows sit level. It
shows one height (Top, Mid or Base), chosen in the picker, named in a header
with the resort ("Verbier · Top 3,292 m"; the metres from 3 cells wide, the
height alone at one cell), and
says so plainly when that height has no forecast.

### Temperature (SNOW-1685)

A fourth widget, one row tall and 3 to 5 cells wide, sized to its content:
today at Top, Mid and Base, highest first, as a table under the resort's
name. Five aligned columns: the height, its metres, the high, the low and
the day's max wind (km/h) with an arrow pointing the way it blows. Three
cells drop the metres. Spare width goes to the wind column, never between
a height and its temperatures. A resort without a Top or Mid shows only the
points it has. The picker asks for the place only.

### Freezing level (SNOW-1684)

A fifth widget, 3 to 5 cells wide and 2 to 3 rows tall: today's 0° level
hour by hour against the resort's highest point, so the freeze-thaw cycle
shows. The day's movement in words ("0° 3,480 → 2,950 m") over a chart from
00 to 24: the 0° level dashed blue, the top point dotted grey, the hours the
0° level is above the top shaded, the lift hours tinted, and round heights
("2,500") up the left edge with faint grid lines. When the 0° level
is above the top while the top reads below zero, a note says "Warm air
aloft, summit still freezing": the freezing level is the model's free-air
figure, the top's temperature is 2 m air over snow, and under an inversion
they part. Glance has no canvas, so the chart is a bitmap
(`drawFreezingChart`). The data is the API's `freezing_day`.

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
   resize from 1 to 4 rows. Customise it to change the resort, or the
   height (Top, Mid or Base) the strip, the today row and the week show.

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
| `SnowdeskWidget.kt` | The retired all-in-one widget: a note asking the user to replace it |
| `WidgetStyle.kt` | The colours, danger palette, text style and tap action the widgets share |
| `Snapshot.kt` | Parses the endpoint and formats figures as the mockup does |
| `SnowdeskApi.kt` | The two GETs (snapshot, resort list) |
| `DangerDaysWidget.kt` | The day-to-day danger widget and its receiver |
| `WeatherDaysWidget.kt` | The weather widget, one day per cell, and its receiver |
| `TemperatureWidget.kt` | The temperature widget and its receiver |
| `FreezingLevelWidget.kt` | The freezing level widget, its chart bitmap and its receiver |
| `WidgetKinds.kt` | Every widget kind, and the receiver they share |
| `WidgetState.kt` | Each widget's resort, chosen height and last good body; the refresh |
| `RefreshWorker.kt` | Hourly refresh, and the first one for a new widget |
| `RefreshActivity.kt` | A tap's refresh, from an invisible foreground activity (Android 15+ denies a background fetch); it can open a page too |
| `Diagnostics.kt` | The last 20 fetches with their result and network state; debug builds list them in the picker |
| `SnowdeskWidgetReceiver.kt` | Starts and stops the hourly refresh |
| `ConfigActivity.kt` | The resort and height picker |
| `res/drawable-nodpi/wx_*.png` | The site's weather icons (`static/icons/weather/snowdesk/`), rendered at 144 px |
