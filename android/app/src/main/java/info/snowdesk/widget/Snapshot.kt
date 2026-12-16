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
        )
    }
    return Snapshot(
        slug = resort.stringOr("slug"),
        name = resort.stringOr("name"),
        url = resort.stringOr("url"),
        date = LocalDate.parse(root.getString("date")),
        danger = danger,
        points = points,
    )
}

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
 * The point the week is for. The chosen role when the resort has it: null
 * when that point has no week, so the widget says there is no forecast rather
 * than quietly showing another point's. A resort with no point in that role
 * (staging's Verbier has no Top) uses its highest point instead, which the
 * section's heading names.
 */
fun weekPoint(points: List<Point>, role: String): Point? {
    val chosen = points.firstOrNull { it.role == role }
    val point = chosen ?: points.maxByOrNull { it.elevationM ?: Int.MIN_VALUE }
    return point?.takeIf { it.week.isNotEmpty() }
}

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
// Formatting, as the mockup writes it: "8–10°C", "-4 to -1°C", "3,460 m".
// ---------------------------------------------------------------------------

private const val DASH = "–"

private fun grouped(value: Int): String = NumberFormat.getIntegerInstance(Locale.UK).format(value)

/** "Wed 16 Dec". */
fun formatDate(date: LocalDate): String =
    date.format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.UK))

/** A temperature range; " to " when a sign would sit against the dash. */
fun formatTempRange(min: Int?, max: Int?): String = when {
    min == null && max == null -> DASH
    min == null -> "$max°C"
    max == null -> "$min°C"
    min == max -> "$min°C"
    min < 0 || max < 0 -> "$min to $max°C"
    else -> "$min$DASH$max°C"
}

/** A height in metres with a thousands separator, or a dash. */
fun formatMetres(value: Int?): String = value?.let { "${grouped(it)} m" } ?: DASH

/** New snow in centimetres, or a dash. */
fun formatSnow(value: Int?): String = value?.let { "$it cm" } ?: DASH

/** "Forecast from Le Châble, 1.2 km away". */
fun formatLender(lender: Lender): String =
    "Forecast from ${lender.name}, ${String.format(Locale.UK, "%.1f", lender.distanceKm)} km away"

/** A day's new snow: "6 cm", or a dash for none. */
fun formatDaySnow(value: Int?): String = if (value == null || value <= 0) DASH else "$value cm"

/** The week's new snow, summed over the days that have a figure: "50 cm". */
fun formatWeekTotal(week: List<Day>): String = "${week.sumOf { it.snowCm ?: 0 }} cm"

/** A whole-degree temperature: "-4°", or a dash. */
fun formatDegrees(value: Int?): String = value?.let { "$it°" } ?: DASH

/** "WED". */
fun formatWeekday(date: LocalDate): String =
    date.format(DateTimeFormatter.ofPattern("EEE", Locale.UK)).uppercase(Locale.UK)

/** "Top · 3,292 m". */
fun formatPointHeading(point: Point): String {
    val role = point.role.replaceFirstChar { it.uppercase() }
    return point.elevationM?.let { "$role · ${grouped(it)} m" } ?: role
}

/** A bare number, or a dash. */
fun formatNumber(value: Int?): String = value?.toString() ?: DASH
