// WidgetStyle.kt — what every widget kind draws with: the palette, the EAWS
// badge colours, text styles, the weather icons, the refresh tap, a title
// before any data and the heights' names. Split out of SnowdeskWidget.kt
// when the all-in-one widget was retired (SNOW-1688).
package info.snowdesk.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.sp
import androidx.glance.LocalContext
import androidx.glance.LocalGlanceId
import androidx.glance.action.Action
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.text.FontWeight
import androidx.glance.text.TextAlign
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider

internal val Card = Color(0xFFFFFFFF)
internal val Ink1 = Color(0xFF0F2A44)
internal val Ink2 = Color(0xFF4A6680)
internal val Rule = Color(0xFFC9D3DC)
internal val SnowBlue = Color(0xFF1F6FB2)
internal val TodayWash = Color(0xFFEEF3F8)

/** EAWS badge colours, from src/css/main.css's --color-eaws-* tokens. */
internal fun dangerColours(key: String?): Pair<Color, Color> = when (key) {
    "low" -> Color(0xFFCCFF66) to Color(0xFF1A1916)
    "moderate" -> Color(0xFFFFFF00) to Color(0xFF1A1916)
    "considerable" -> Color(0xFFFF9900) to Color(0xFF1A1916)
    "high" -> Color(0xFFFF0000) to Color(0xFFFFFFFF)
    "very_high" -> Color(0xFF820100) to Color(0xFFFFFFFF)
    else -> Color(0xFFD9DEE3) to Ink1
}

/**
 * A tap on the date, or on an empty widget: open RefreshActivity for this
 * widget. The fetch runs in that invisible activity because a foreground app
 * always has the network; a fetch from the tap's broadcast, or from a job
 * queued by it, was refused on Hugo's Pixel with "no connection".
 */
@Composable
internal fun refreshAction(): Action {
    val context = LocalContext.current
    val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(LocalGlanceId.current)
    return actionStartActivity(RefreshActivity.intent(context, appWidgetId))
}

internal fun text(size: Int, colour: Color, bold: Boolean = false, align: TextAlign = TextAlign.Start) =
    TextStyle(
        color = ColorProvider(colour),
        fontSize = size.sp,
        fontWeight = if (bold) FontWeight.Bold else FontWeight.Normal,
        textAlign = align,
    )

/** The drawing for a site icon bucket; the day variant where there are two. */
internal fun iconDrawable(bucket: String): Int = when (bucket) {
    "clear" -> R.drawable.wx_clear_day
    "partly_cloudy" -> R.drawable.wx_partly_cloudy_day
    "fog" -> R.drawable.wx_fog
    "drizzle" -> R.drawable.wx_drizzle
    "light_rain" -> R.drawable.wx_light_rain
    "moderate_rain" -> R.drawable.wx_moderate_rain
    "heavy_rain" -> R.drawable.wx_heavy_rain
    "light_snow" -> R.drawable.wx_light_snow
    "moderate_snow" -> R.drawable.wx_moderate_snow
    "heavy_snow" -> R.drawable.wx_heavy_snow
    "thunder" -> R.drawable.wx_thunder
    else -> R.drawable.wx_cloudy
}

/** "verbier" → "Verbier", "les-diablerets" → "Les Diablerets": a title before any data. */
internal fun titleFromSlug(slug: String): String =
    slug.split('-').filter { it.isNotEmpty() }.joinToString(" ") { part ->
        part.replaceFirstChar { it.uppercase() }
    }

/** "top" → "Top", in the app's words; an unknown role as it came, capitalised. */
internal fun roleName(role: String, context: Context): String = when (role) {
    "top" -> context.getString(R.string.role_top)
    "mid" -> context.getString(R.string.role_mid)
    "base" -> context.getString(R.string.role_base)
    else -> role.replaceFirstChar { it.uppercase() }
}
