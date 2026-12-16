// SnowdeskWidget.kt — the home screen widget, drawn with Jetpack Glance.
//
// One resizable widget with two layouts (Hugo's mockups, 16 Dec 2026):
//   compact  — name and date, the danger badge with its label and summary,
//              then the Base row;
//   expanded — the same with a row per forecast point (Base, Mid, Top);
//   tall     — the same, then the next 7 days for one point (SNOW-1681).
// Tapping the date refreshes; tapping anywhere else opens the resort page.
package info.snowdesk.widget

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.Preferences
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.LocalGlanceId
import androidx.glance.action.Action
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider

private val Card = Color(0xFFFFFFFF)
private val Ink1 = Color(0xFF0F2A44)
private val Ink2 = Color(0xFF4A6680)
private val Rule = Color(0xFFC9D3DC)
private val SnowBlue = Color(0xFF1F6FB2)
private val TodayWash = Color(0xFFEEF3F8)

/** EAWS badge colours, from src/css/main.css's --color-eaws-* tokens. */
internal fun dangerColours(key: String?): Pair<Color, Color> = when (key) {
    "low" -> Color(0xFFCCFF66) to Color(0xFF1A1916)
    "moderate" -> Color(0xFFFFFF00) to Color(0xFF1A1916)
    "considerable" -> Color(0xFFFF9900) to Color(0xFF1A1916)
    "high" -> Color(0xFFFF0000) to Color(0xFFFFFFFF)
    "very_high" -> Color(0xFF820100) to Color(0xFFFFFFFF)
    else -> Color(0xFFD9DEE3) to Ink1
}

class SnowdeskWidget : GlanceAppWidget() {

    companion object {
        /** A 4x3 cell widget on a Pixel: the Base row only. */
        val COMPACT = DpSize(250.dp, 170.dp)

        /** 4x4 and taller: one row per forecast point. */
        val EXPANDED = DpSize(250.dp, 270.dp)

        /**
         * 4x5 and taller: the expanded layout, then one point's week. A
         * Pixel 9 reports a 4x5 widget as less than 400 dp tall, so 400 never
         * matched; 360 sits between its 4x4 and 4x5 heights.
         */
        val TALL = DpSize(250.dp, 360.dp)
    }

    override val sizeMode = SizeMode.Responsive(setOf(COMPACT, EXPANDED, TALL))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            WidgetBody(
                snapshot,
                prefs[WidgetState.ERROR],
                prefs[WidgetState.SLUG],
                WidgetState.weekRole(context, prefs[WidgetState.WEEK_ROLE]),
            )
        }
    }
}

/**
 * A tap on the date, or on an empty widget: open RefreshActivity for this
 * widget. The fetch runs in that invisible activity because a foreground app
 * always has the network; a fetch from the tap's broadcast, or from a job
 * queued by it, was refused on Hugo's Pixel with "no connection".
 */
@Composable
private fun refreshAction(): Action {
    val context = LocalContext.current
    val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(LocalGlanceId.current)
    return actionStartActivity(RefreshActivity.intent(context, appWidgetId))
}

private fun text(size: Int, colour: Color, bold: Boolean = false, align: TextAlign = TextAlign.Start) =
    TextStyle(
        color = ColorProvider(colour),
        fontSize = size.sp,
        fontWeight = if (bold) FontWeight.Bold else FontWeight.Normal,
        textAlign = align,
    )

@Composable
private fun WidgetBody(snapshot: Snapshot?, error: String?, slug: String?, weekRole: String) {
    val context = LocalContext.current
    val open = snapshot?.url?.takeIf { it.isNotEmpty() }?.let {
        actionStartActivity(Intent(Intent.ACTION_VIEW, Uri.parse(it)))
    }
    val height = LocalSize.current.height
    val expanded = height >= SnowdeskWidget.EXPANDED.height
    val tall = height >= SnowdeskWidget.TALL.height
    // The tall size budgets its height: about 120 dp for the header and
    // danger, 38 dp per point, 120 dp for the week, inside 360 dp. So it
    // trims the padding, the badge, the summary and the spacing.
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(28.dp)
        .padding(horizontal = 20.dp, vertical = if (tall) 12.dp else 16.dp)
    if (snapshot == null) {
        EmptyBody(shell, error, slug ?: SnowdeskApi.DEFAULT_SLUG)
        return
    }
    val points = if (expanded) snapshot.points else snapshot.points.take(1)
    Column(modifier = if (open != null) shell.clickable(open) else shell) {
        Header(snapshot)
        Spacer(GlanceModifier.height(if (tall) 6.dp else 10.dp))
        DangerRow(snapshot.danger, context.getString(R.string.no_bulletin), compact = tall)
        Spacer(GlanceModifier.height(if (tall) 6.dp else 10.dp))
        Box(GlanceModifier.fillMaxWidth().height(1.dp).background(Rule)) {}
        // Glance draws at most 10 children in one Column and silently drops
        // the rest, so the points and the week each get a Column of their
        // own. Laid out flat, two points filled the ten and the week vanished.
        Column(modifier = GlanceModifier.fillMaxWidth()) {
            points.forEach { point ->
                Spacer(GlanceModifier.height(if (tall) 4.dp else 8.dp))
                PointRow(point, context, compact = tall)
            }
            points.firstNotNullOfOrNull { it.borrowedFrom }?.let { lender ->
                Spacer(GlanceModifier.height(6.dp))
                Text(
                    formatLender(lender),
                    modifier = GlanceModifier.fillMaxWidth(),
                    style = text(11, Ink2, align = TextAlign.Center),
                    maxLines = 1,
                )
            }
        }
        if (tall) {
            WeekSection(weekPoint(snapshot.points, weekRole), context)
        }
    }
}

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

/**
 * The tall size's week: the weather point page's 7-day strip for one point,
 * with each day's new snow under the low and the week's total in the heading.
 */
@Composable
private fun WeekSection(point: Point?, context: Context) = Column(modifier = GlanceModifier.fillMaxWidth()) {
    Spacer(GlanceModifier.height(6.dp))
    Box(GlanceModifier.fillMaxWidth().height(1.dp).background(Rule)) {}
    Spacer(GlanceModifier.height(6.dp))
    if (point == null) {
        Text(
            context.getString(R.string.week_empty),
            modifier = GlanceModifier.fillMaxWidth(),
            style = text(13, Ink2, align = TextAlign.Center),
        )
        return@Column
    }
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            context.getString(R.string.week_heading, formatPointHeading(point)),
            modifier = GlanceModifier.defaultWeight(),
            style = text(12, Ink2),
            maxLines = 1,
        )
        Text("❄ ${formatWeekTotal(point.week)}", style = text(13, SnowBlue, bold = true))
    }
    Spacer(GlanceModifier.height(4.dp))
    Row(modifier = GlanceModifier.fillMaxWidth()) {
        point.week.take(7).forEachIndexed { index, day -> DayColumn(day, today = index == 0) }
    }
}

@Composable
private fun androidx.glance.layout.RowScope.DayColumn(day: Day, today: Boolean) {
    val base = GlanceModifier.defaultWeight().padding(vertical = 3.dp).cornerRadius(10.dp)
    Column(
        modifier = if (today) base.background(TodayWash) else base,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(formatWeekday(day.date), style = text(11, Ink2, align = TextAlign.Center), maxLines = 1)
        Image(
            provider = ImageProvider(iconDrawable(day.icon)),
            contentDescription = day.icon.replace('_', ' '),
            modifier = GlanceModifier.size(22.dp),
        )
        Text(formatDegrees(day.tempMaxC), style = text(14, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
        Text(formatDegrees(day.tempMinC), style = text(12, Ink2, align = TextAlign.Center), maxLines = 1)
        val snow = formatDaySnow(day.snowCm)
        Text(
            snow,
            style = text(11, if (snow == "–") Rule else SnowBlue, bold = true, align = TextAlign.Center),
            maxLines = 1,
        )
    }
}

/** "verbier" → "Verbier", "les-diablerets" → "Les Diablerets": a title before any data. */
internal fun titleFromSlug(slug: String): String =
    slug.split('-').filter { it.isNotEmpty() }.joinToString(" ") { part ->
        part.replaceFirstChar { it.uppercase() }
    }

/**
 * No data yet: the resort's name where it will be, then a message in the
 * space the figures will take, filling any size. Never a spinner with no
 * end: before the first answer it says it is loading, after a failed one it
 * says why. The whole card retries.
 */
@Composable
private fun EmptyBody(shell: GlanceModifier, error: String?, slug: String) {
    val context = LocalContext.current
    Column(modifier = shell.clickable(refreshAction())) {
        Text(titleFromSlug(slug), style = text(18, Ink1, bold = true), maxLines = 1)
        Spacer(GlanceModifier.height(10.dp))
        Box(GlanceModifier.fillMaxWidth().height(1.dp).background(Rule)) {}
        Box(
            modifier = GlanceModifier.fillMaxWidth().defaultWeight(),
            contentAlignment = Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(
                    if (error == null) {
                        context.getString(R.string.loading)
                    } else {
                        context.getString(R.string.load_failed, error)
                    },
                    style = text(15, Ink2, align = TextAlign.Center),
                )
                if (error != null) {
                    Spacer(GlanceModifier.height(6.dp))
                    Text(
                        context.getString(R.string.tap_to_retry),
                        style = text(14, Ink1, bold = true, align = TextAlign.Center),
                    )
                }
            }
        }
    }
}

@Composable
private fun Header(snapshot: Snapshot) {
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            snapshot.name,
            modifier = GlanceModifier.defaultWeight(),
            style = text(18, Ink1, bold = true),
            maxLines = 1,
        )
        if (BuildConfig.DEBUG) {
            // Debug builds: the size bucket Glance drew, so a screenshot says
            // which of compact, expanded and tall the launcher chose.
            val size = LocalSize.current
            Text(
                "${size.width.value.toInt()}×${size.height.value.toInt()}  ",
                style = text(10, Rule),
            )
        }
        Text(
            formatDate(snapshot.date),
            modifier = GlanceModifier.clickable(refreshAction()),
            style = text(13, Ink2),
        )
    }
}

@Composable
private fun DangerRow(danger: Danger?, noBulletin: String, compact: Boolean = false) {
    val (fill, ink) = dangerColours(danger?.key)
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(
            modifier = GlanceModifier.size(if (compact) 48.dp else 56.dp).background(fill).cornerRadius(14.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(danger?.level?.toString() ?: "–", style = text(if (compact) 26 else 30, ink, bold = true))
        }
        Spacer(GlanceModifier.width(12.dp))
        Column(modifier = GlanceModifier.defaultWeight()) {
            // The level is the region's, so the region is named beside it
            // (docs/decisions/a-resort-has-no-avalanche-danger.md).
            Row(verticalAlignment = Alignment.Bottom) {
                Text(danger?.label ?: noBulletin, style = text(17, Ink1, bold = true), maxLines = 1)
                if (danger != null && danger.regionName.isNotEmpty()) {
                    Text("  ${danger.regionName}", style = text(13, Ink2), maxLines = 1)
                }
            }
            if (danger != null && danger.summary.isNotEmpty()) {
                Text(danger.summary, style = text(14, Ink2), maxLines = if (compact) 1 else 2)
            }
        }
    }
}

@Composable
private fun PointRow(point: Point, context: Context, compact: Boolean = false) {
    Row(modifier = GlanceModifier.fillMaxWidth()) {
        Figure(formatTempRange(point.tempMinC, point.tempMaxC), formatMetres(point.elevationM), compact)
        Figure(formatSnow(point.snowCm), context.getString(R.string.unit_snow), compact)
        Figure(formatNumber(point.windKmh), context.getString(R.string.unit_wind), compact)
        Figure(formatMetres(point.freezingLevelM), context.getString(R.string.unit_freezing), compact)
    }
}

@Composable
private fun androidx.glance.layout.RowScope.Figure(value: String, caption: String, compact: Boolean) {
    Column(
        modifier = GlanceModifier.defaultWeight(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(value, style = text(if (compact) 14 else 15, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
        Text(caption, style = text(if (compact) 11 else 12, Ink2, align = TextAlign.Center), maxLines = 1)
    }
}
