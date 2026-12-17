// Snapshot.kt — the widget's data, parsed from GET /api/widget/resorts/<slug>/.
//
// The wire contract is apps/public/widget_api.py in the Django project. Every
// figure is nullable: a point with no forecast today keeps its height and
// shows a dash. Each point carries its week (SNOW-1681) for the tall size.
package info.snowdesk.widget

import org.json.JSONArray
import org.json.JSONObject
import java.text.NumberFormat
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/** The region's danger for the day, shown as the region's, never the resort's. */
data class Danger(
    val level: Int?,
    val key: String,
    val label: String,
    val regionName: String,
    val summary: String,
)

/** One forecast point — Base, Mid or Top — on the day. */
data class Point(
    val role: String,
    val elevationM: Int?,
    val tempMinC: Int?,
    val tempMaxC: Int?,
    val snowCm: Int?,
    val windKmh: Int?,
    val freezingLevelM: Int?,
    /** The point an uncurated resort's forecast is read from, or null. */
    val borrowedFrom: Lender? = null,
    /** Today and the days after it; empty from a server without SNOW-1681. */
    val week: List<Day> = emptyList(),
    /** Where the wind comes from, in degrees; null from a server without SNOW-1682. */
    val windDirectionDeg: Int? = null,
)

/** One day of a point's week: the weather point page's strip, plus snow. */
data class Day(
    val date: LocalDate,
    /** The site's icon bucket, such as "light_snow" or "partly_cloudy". */
    val icon: String,
    val tempMaxC: Int?,
    val tempMinC: Int?,
    val snowCm: Int?,
)

/** The region's level on one day, for the day-to-day widget (SNOW-1683). */
data class DangerDay(val date: LocalDate, val level: Int?, val key: String?)

/**
 * The resort's 0° level hour by hour today (SNOW-1684): 24 slots, null where
 * missing; the highest point's height; and whether the 0° level is above
 * that point in an hour its own temperature is below zero.
 */
data class FreezingDay(val hours: List<Int?>, val topM: Int?, val warmAloft: Boolean)

/** Where a borrowed forecast comes from: "Le Châble, 1.2 km away". */
data class Lender(val name: String, val distanceKm: Double)

/** Everything one widget draws. */
data class Snapshot(
    val slug: String,
    val name: String,
    val url: String,
    val date: LocalDate,
    val danger: Danger?,
    val points: List<Point>,
    /** The resort's one 0° level, drawn once between the heights (SNOW-1682). */
    val freezingLevelM: Int? = null,
    /** Yesterday, today and tomorrow; empty from a server without SNOW-1683. */
    val dangerDays: List<DangerDay> = emptyList(),
    /** The 0° level hour by hour; null with no hourly data or from a server without SNOW-1684. */
    val freezingDay: FreezingDay? = null,
)

/** A resort the picker offers. */
data class ResortChoice(val slug: String, val name: String, val regionName: String)

private fun JSONObject.intOrNull(name: String): Int? =
    if (isNull(name) || !has(name)) null else optInt(name)

private fun JSONObject.stringOr(name: String, fallback: String = ""): String =
    if (isNull(name) || !has(name)) fallback else optString(name, fallback)

/** Parse the widget endpoint's body. Throws [org.json.JSONException] on a bad body. */
fun parseSnapshot(body: String): Snapshot {
    val root = JSONObject(body)
    val resort = root.getJSONObject("resort")
    val danger = root.optJSONObject("danger")?.let {
        Danger(
            level = it.intOrNull("level"),
            key = it.stringOr("key"),
            label = it.stringOr("label"),
            regionName = it.stringOr("region_name"),
            summary = it.stringOr("summary"),
        )
    }
    val pointsJson = root.optJSONArray("points") ?: JSONArray()
    val points = (0 until pointsJson.length()).map { index ->
        val p = pointsJson.getJSONObject(index)
        Point(
            role = p.stringOr("role"),
            elevationM = p.intOrNull("elevation_m"),
            tempMinC = p.intOrNull("temp_min_c"),
            tempMaxC = p.intOrNull("temp_max_c"),
            snowCm = p.intOrNull("snow_cm"),
            windKmh = p.intOrNull("wind_kmh"),
            freezingLevelM = p.intOrNull("freezing_level_m"),
            borrowedFrom = p.optJSONObject("borrowed_from")?.let {
                Lender(it.stringOr("name"), it.optDouble("distance_km", 0.0))
            },
            week = parseWeek(p.optJSONArray("week")),
            windDirectionDeg = p.intOrNull("wind_direction_deg"),
        )
    }
    return Snapshot(
        slug = resort.stringOr("slug"),
        name = resort.stringOr("name"),
        url = resort.stringOr("url"),
        date = LocalDate.parse(root.getString("date")),
        danger = danger,
        points = points,
        // A server without SNOW-1682 sends the level per point only: take the
        // first point that has one.
        freezingLevelM = root.intOrNull("freezing_level_m")
            ?: points.firstNotNullOfOrNull { it.freezingLevelM },
        dangerDays = parseDangerDays(root.optJSONArray("danger_days")),
        freezingDay = root.optJSONObject("freezing_day")?.let { parseFreezingDay(it) },
    )
}

private fun parseFreezingDay(day: JSONObject): FreezingDay? {
    val hours = day.optJSONArray("hours") ?: return null
    return FreezingDay(
        hours = (0 until hours.length()).map { if (hours.isNull(it)) null else hours.optInt(it) },
        topM = day.intOrNull("top_m"),
        warmAloft = day.optBoolean("warm_aloft", false),
    )
}

/**
 * The day's movement in words (SNOW-1684): "0° 3,480 → 2,950 m" from the
 * first hour to the last, or "0° 3,100 m" when it ends where it began. Null
 * with no hour to read.
 */
fun freezingSummary(hours: List<Int?>): String? {
    val known = hours.filterNotNull()
    if (known.isEmpty()) return null
    val first = known.first()
    val last = known.last()
    return if (first == last) "0° ${grouped(first)} m" else "0° ${grouped(first)} → ${grouped(last)} m"
}

/**
 * The metres the freezing chart spans: the day's levels and the top point,
 * padded and widened to whole hundreds, at least 400 m tall so a flat day
 * does not look like a storm. Null with no hour to draw.
 */
fun freezingRange(hours: List<Int?>, topM: Int?): Pair<Int, Int>? {
    val known = hours.filterNotNull()
    if (known.isEmpty()) return null
    val values = known + listOfNotNull(topM)
    var low = ((values.min() - 100) / 100) * 100
    var high = ((values.max() + 199) / 100) * 100
    if (high - low < 400) {
        val grow = (400 - (high - low) + 1) / 2
        low -= ((grow + 99) / 100) * 100
        high += ((grow + 99) / 100) * 100
    }
    return low to high
}

/**
 * The heights to label on the freezing chart's axis (SNOW-1684): round
 * figures strictly between [low] and [high], so none sits on the chart's
 * floor among the hour labels or on its ceiling, at the finest step of 100,
 * 200, 250, 500, 1,000 or 2,000 m that gives no more than [maxTicks].
 */
fun heightTicks(low: Int, high: Int, maxTicks: Int): List<Int> {
    if (high <= low || maxTicks < 1) return emptyList()
    for (step in listOf(100, 200, 250, 500, 1000, 2000)) {
        val first = Math.floorDiv(low, step) * step + step
        val ticks = generateSequence(first) { it + step }.takeWhile { it < high }.toList()
        if (ticks.size <= maxTicks) return ticks
    }
    return emptyList()
}

/** A height on the freezing chart's axis: "2,500", the unit left to the header. */
fun formatHeightTick(metres: Int): String = grouped(metres)

/**
 * The weather widget's header (SNOW-1686): the resort, then the height its
 * week is read from ("Top 3,292 m"), the height's metres dropped when
 * [cells] is under three, as they would not fit.
 */
fun weatherHeaderPoint(roleName: String, elevationM: Int?, cells: Int): String =
    if (cells >= 3 && elevationM != null) "$roleName ${formatMetres(elevationM)}" else roleName

private fun parseDangerDays(days: JSONArray?): List<DangerDay> {
    if (days == null) return emptyList()
    return (0 until days.length()).map { index ->
        val d = days.getJSONObject(index)
        DangerDay(
            date = LocalDate.parse(d.getString("date")),
            level = d.intOrNull("level"),
            key = d.stringOr("key").takeIf { it.isNotEmpty() },
        )
    }
}

/** Where a shown [DangerDay] sits against today: before it, today or tomorrow. */
enum class DayRole { PAST, TODAY, TOMORROW }

/** The most days a day-based widget draws: one per cell, five cells wide (SNOW-1686, SNOW-1687). */
const val MAX_DAY_CELLS = 5

/**
 * The days the day-to-day widget draws (SNOW-1687, Hugo 16 Dec 2026): one per
 * cell, [count] of them, oldest first, ending at the newest bulletin. That is
 * tomorrow once its bulletin is out ("out" is tomorrow having a level, not a
 * time of day), else today. A wider widget reaches further back. Empty when
 * the server sent no days.
 *
 * Each day is matched to [today] by date, never by position, so a snapshot
 * kept past midnight (a failed refresh keeps the last body) moves along: the
 * old tomorrow becomes today, and a day the snapshot does not hold is a dash
 * rather than an older rating labelled as today's.
 */
fun dangerDaysShown(days: List<DangerDay>, count: Int, today: LocalDate): List<Pair<DayRole, DangerDay>> {
    if (days.isEmpty()) return emptyList()
    val byDate = days.associateBy { it.date }
    fun on(date: LocalDate) = byDate[date] ?: DangerDay(date, level = null, key = null)
    val tomorrow = today.plusDays(1)
    val newest = if (on(tomorrow).level != null) tomorrow else today
    val shown = count.coerceIn(1, MAX_DAY_CELLS)
    return (shown - 1 downTo 0).map { back ->
        val date = newest.minusDays(back.toLong())
        val role = when {
            date == today -> DayRole.TODAY
            date == tomorrow -> DayRole.TOMORROW
            else -> DayRole.PAST
        }
        role to on(date)
    }
}

/**
 * How many whole cells, so how many days, a widget [widthDp] wide holds. The
 * launcher gives a widget n cells about 70n − 30 dp (a Pixel 9's cell is
 * about 73 dp less its padding), so each extra 70 dp is one more day.
 */
fun cellsForWidth(widthDp: Float): Int = (((widthDp + 30f) / 70f).toInt()).coerceIn(1, MAX_DAY_CELLS)

/**
 * The days the weather widget draws (SNOW-1686): one per cell, [count] of
 * them, starting today. Matched by date, so a snapshot kept past midnight
 * drops the day that has gone rather than showing it as today's; fewer than
 * [count] when the week runs out.
 */
fun weatherDaysShown(week: List<Day>, count: Int, today: LocalDate): List<Day> =
    week.filter { !it.date.isBefore(today) }.sortedBy { it.date }.take(count.coerceIn(1, MAX_DAY_CELLS))

private fun parseWeek(days: JSONArray?): List<Day> {
    if (days == null) return emptyList()
    return (0 until days.length()).map { index ->
        val d = days.getJSONObject(index)
        Day(
            date = LocalDate.parse(d.getString("date")),
            icon = iconBucket(d.stringOr("icon")),
            tempMaxC = d.intOrNull("temp_max_c"),
            tempMinC = d.intOrNull("temp_min_c"),
            snowCm = d.intOrNull("snow_cm"),
        )
    }
}

/** The icon buckets the app ships a drawing for (apps/ingest/normalise/weather_icons.py). */
val ICON_BUCKETS = setOf(
    "clear", "partly_cloudy", "cloudy", "fog", "drizzle",
    "light_rain", "moderate_rain", "heavy_rain",
    "light_snow", "moderate_snow", "heavy_snow", "thunder",
)

/**
 * "partly_cloudy-day.svg" → "partly_cloudy". An unknown name falls back to
 * "cloudy", as the site's _DEFAULT_ICON_BUCKET does, so one odd code never
 * leaves a gap in the strip.
 */
fun iconBucket(filename: String): String {
    val bucket = filename.removeSuffix(".svg").removeSuffix("-day").removeSuffix("-night")
    return if (bucket in ICON_BUCKETS) bucket else "cloudy"
}

/**
 * The point shown where there is room for one height (SNOW-1682): the chosen
 * role when the resort has it, else its highest point.
 */
fun chosenPoint(points: List<Point>, role: String): Point? =
    points.firstOrNull { it.role == role } ?: points.maxByOrNull { it.elevationM ?: Int.MIN_VALUE }

/** The points as they stand on the mountain: highest first. */
fun pointsTopDown(points: List<Point>): List<Point> =
    points.sortedByDescending { it.elevationM ?: Int.MIN_VALUE }

/**
 * The point the week is for: [chosenPoint], or null when that point has no
 * week, so the widget says there is no forecast rather than quietly showing
 * another point's. A resort with no point in the chosen role (staging's
 * Verbier has no Top) uses its highest point instead.
 */
fun weekPoint(points: List<Point>, role: String): Point? =
    chosenPoint(points, role)?.takeIf { it.week.isNotEmpty() }

/** Parse /api/resorts.geojson into picker rows, sorted by name. */
fun parseResorts(body: String): List<ResortChoice> {
    val features = JSONObject(body).optJSONArray("features") ?: JSONArray()
    return (0 until features.length())
        .mapNotNull { index ->
            val props = features.getJSONObject(index).optJSONObject("properties")
                ?: return@mapNotNull null
            val slug = props.stringOr("id")
            if (slug.isEmpty()) null
            else ResortChoice(slug, props.stringOr("name", slug), props.stringOr("region_name"))
        }
        .sortedBy { it.name.lowercase(Locale.ROOT) }
}

// ---------------------------------------------------------------------------
// Formatting, as the design sheet writes it: "−1 / −4°", "↙ 18 km/h", "3,460 m".
// ---------------------------------------------------------------------------

private const val DASH = "–"

private fun grouped(value: Int): String = NumberFormat.getIntegerInstance(Locale.UK).format(value)


private const val MINUS = "−"

/** A whole number with a true minus sign: "−4". */
private fun signed(value: Int): String = if (value < 0) "$MINUS${-value}" else "$value"

/** The day's high then low, as Hugo reads them: "−1 / −4°". */
fun formatHighLow(max: Int?, min: Int?): String = when {
    max == null && min == null -> DASH
    min == null -> "${signed(max!!)}°"
    max == null -> "${signed(min)}°"
    else -> "${signed(max)} / ${signed(min)}°"
}

/** The high on its own, for the temperature table's right-aligned column: "−4", or a dash. */
fun formatHigh(max: Int?): String = max?.let { signed(it) } ?: DASH

/** The low after the high, for the table's next column: "/ −8°", or nothing. */
fun formatLowAfterHigh(min: Int?): String = min?.let { "/ ${signed(it)}°" } ?: ""

/**
 * The arrow for a wind that comes from [degrees]: it points the way the air
 * moves, as a weather map's does, so a north wind is "↓".
 */
fun windArrow(degrees: Int?): String {
    if (degrees == null) return ""
    val arrows = listOf("↓", "↙", "←", "↖", "↑", "↗", "→", "↘")
    return arrows[Math.floorMod(Math.round(degrees / 45.0).toInt(), 8)]
}

/** The day's max wind in a table cell, its unit in the header: "↙ 45", or a dash. */
fun formatWindCell(degrees: Int?, kmh: Int?): String {
    if (kmh == null) return DASH
    val arrow = windArrow(degrees)
    return if (arrow.isEmpty()) "$kmh" else "$arrow $kmh"
}


/** A height in metres with a thousands separator, or a dash. */
fun formatMetres(value: Int?): String = value?.let { "${grouped(it)} m" } ?: DASH

/** A day's new snow: "6 cm", or a dash for none. */
fun formatDaySnow(value: Int?): String = if (value == null || value <= 0) DASH else "$value cm"

/** A whole-degree temperature: "−4°", or a dash. */
fun formatDegrees(value: Int?): String = value?.let { "${signed(it)}°" } ?: DASH

/**
 * Whether each of [cells] day cells in a widget [widthDp] wide is too narrow
 * for "−10 / −15°" on one line (about 60 dp), so the low goes under the high.
 */
fun stacksHighLow(widthDp: Float, cells: Int): Boolean = widthDp / cells.coerceAtLeast(1) < 60f

/** "Wed". */
fun formatWeekday(date: LocalDate): String =
    date.format(DateTimeFormatter.ofPattern("EEE", Locale.UK))

