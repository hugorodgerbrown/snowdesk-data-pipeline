// Snapshot.kt — the widget's data, parsed from GET /api/widget/resorts/<slug>/.
//
// The wire contract is apps/public/widget_api.py in the Django project. Every
// figure is nullable: a point with no forecast today keeps its height and
// shows a dash.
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

/** A bare number, or a dash. */
fun formatNumber(value: Int?): String = value?.toString() ?: DASH
