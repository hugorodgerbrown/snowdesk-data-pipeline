// SnowdeskWidget.kt — the home screen widget, drawn with Jetpack Glance.
//
// A snapshot that opens the site, in four sizes (SNOW-1682, Hugo's design
// sheet of 16 Dec 2026). Each adds one thing to the one before:
//   strip — 1 row: the danger and the weather at the chosen height;
//   today — 2 rows: the name and date, the danger with its summary, then
//           one row for the chosen height;
//   all   — 3 rows: a row for each of Top, Mid and Base;
//   week  — 4 rows: the three rows, then the chosen height's week.
// The widget info locks it to 4–5 cells wide and 1–4 rows tall. The 0°
// level is drawn once, as a dashed line between the rows at its height.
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
import androidx.glance.layout.ContentScale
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

/** The four layouts, smallest first. */
internal enum class Layout { STRIP, TODAY, ALL, WEEK }

/**
 * The layout for a height Glance drew. The thresholds are what each layout's
 * content needs, so a phone with tall cells shows a fuller layout a row
 * sooner rather than leaving space empty.
 */
internal fun layoutFor(heightDp: Float): Layout = when {
    heightDp >= SnowdeskWidget.WEEK.height.value -> Layout.WEEK
    heightDp >= SnowdeskWidget.ALL.height.value -> Layout.ALL
    heightDp >= SnowdeskWidget.TODAY.height.value -> Layout.TODAY
    else -> Layout.STRIP
}

class SnowdeskWidget : GlanceAppWidget() {

    companion object {
        /** One row: the danger and the chosen height's weather. */
        val STRIP = DpSize(250.dp, 48.dp)

        /** About two rows on a Pixel 9: adds the summary and one height row. */
        val TODAY = DpSize(250.dp, 145.dp)

        /** About three rows: a row for each height. */
        val ALL = DpSize(250.dp, 205.dp)

        /** About four rows: the heights, then the week. */
        val WEEK = DpSize(250.dp, 280.dp)
    }

    override val sizeMode = SizeMode.Responsive(setOf(STRIP, TODAY, ALL, WEEK))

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

@Composable
private fun Divider() {
    Box(GlanceModifier.fillMaxWidth().height(1.dp).background(Rule)) {}
}

/**
 * Glance draws at most 10 children in one Column, Row or Box and silently
 * drops the rest (PR 1969), so each section below is a Column of its own.
 */
@Composable
private fun WidgetBody(snapshot: Snapshot?, error: String?, slug: String?, role: String) {
    val context = LocalContext.current
    val layout = layoutFor(LocalSize.current.height.value)
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(28.dp)
    if (snapshot == null) {
        EmptyBody(shell.padding(horizontal = 18.dp, vertical = 12.dp), error, slug ?: SnowdeskApi.DEFAULT_SLUG, layout)
        return
    }
    val open = snapshot.url.takeIf { it.isNotEmpty() }?.let {
        actionStartActivity(Intent(Intent.ACTION_VIEW, Uri.parse(it)))
    }
    val card = if (open != null) shell.clickable(open) else shell
    val noBulletin = context.getString(R.string.no_bulletin)
    if (layout == Layout.STRIP) {
        StripBody(card, snapshot, chosenPoint(snapshot.points, role), noBulletin)
        return
    }
    Column(modifier = card.padding(horizontal = 14.dp, vertical = 12.dp)) {
        Header(snapshot)
        Spacer(GlanceModifier.height(6.dp))
        DangerRow(snapshot.danger, noBulletin, summaryLines = if (layout == Layout.WEEK) 0 else 2)
        Spacer(GlanceModifier.height(6.dp))
        Divider()
        when (layout) {
            // One height, with the 0° line above or below it, as the taller
            // sizes draw it among all three.
            Layout.TODAY -> chosenPoint(snapshot.points, role)?.let { point ->
                HeightRows(listOf(point), snapshot.freezingLevelM, lender = false)
            }
            else -> Heights(snapshot, lender = layout == Layout.ALL)
        }
        if (layout == Layout.WEEK) {
            WeekSection(weekPoint(snapshot.points, role), context)
        }
    }
}

/** One row: the badge, the name and the word, then the chosen height's weather. */
@Composable
private fun StripBody(card: GlanceModifier, snapshot: Snapshot, point: Point?, noBulletin: String) {
    val danger = snapshot.danger
    Row(
        modifier = card.padding(horizontal = 16.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Badge(danger, 44)
        Spacer(GlanceModifier.width(12.dp))
        Column(modifier = GlanceModifier.defaultWeight()) {
            Text(snapshot.name, style = text(16, Ink1, bold = true), maxLines = 1)
            // The level is the region's, so the region is named beside it
            // here too (docs/decisions/a-resort-has-no-avalanche-danger.md).
            Row(verticalAlignment = Alignment.Bottom) {
                Text(danger?.label ?: noBulletin, style = text(14, Ink1, bold = true), maxLines = 1)
                if (danger != null && danger.regionName.isNotEmpty()) {
                    Text(" · ${danger.regionName}", style = text(11, Ink2), maxLines = 1)
                }
            }
        }
        if (point != null) {
            point.week.firstOrNull()?.let { day ->
                Image(
                    provider = ImageProvider(iconDrawable(day.icon)),
                    contentDescription = day.icon.replace('_', ' '),
                    modifier = GlanceModifier.size(30.dp),
                )
                Spacer(GlanceModifier.width(6.dp))
            }
            Column(horizontalAlignment = Alignment.End) {
                Text(formatHighLow(point.tempMaxC, point.tempMinC), style = text(16, Ink1, bold = true), maxLines = 1)
                Text(
                    "${roleLabel(point.role)} · ${formatSnow(point.snowCm)}",
                    style = text(11, Ink2),
                    maxLines = 1,
                )
            }
        }
    }
}

/** "top" → "Top". */
private fun roleLabel(role: String): String = role.replaceFirstChar { it.uppercase() }

@Composable
private fun Badge(danger: Danger?, size: Int) {
    val (fill, ink) = dangerColours(danger?.key)
    Box(
        modifier = GlanceModifier.size(size.dp).background(fill).cornerRadius((size * 0.26f).dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(danger?.level?.toString() ?: "–", style = text((size * 0.56f).toInt(), ink, bold = true))
    }
}

/**
 * Every height, highest first, with the 0° line drawn once among them at its
 * height. An uncurated resort's borrowed forecast is named under them where
 * there is room ([lender]).
 */
@Composable
private fun Heights(snapshot: Snapshot, lender: Boolean) {
    HeightRows(pointsTopDown(snapshot.points), snapshot.freezingLevelM, lender)
}

/** [rows] (highest first) with the 0° line among them at its height. */
@Composable
private fun HeightRows(rows: List<Point>, freezingLevelM: Int?, lender: Boolean) {
    val zeroAt = zeroLineIndex(rows, freezingLevelM)
    Column(modifier = GlanceModifier.fillMaxWidth()) {
        rows.forEachIndexed { index, point ->
            if (index == zeroAt) ZeroLine(freezingLevelM!!)
            PointRow(point)
        }
        if (zeroAt == rows.size) ZeroLine(freezingLevelM!!)
        if (lender) {
            rows.firstNotNullOfOrNull { it.borrowedFrom }?.let {
                Text(
                    formatLender(it),
                    modifier = GlanceModifier.fillMaxWidth(),
                    style = text(10, Ink2, align = TextAlign.Center),
                    maxLines = 1,
                )
            }
        }
    }
}

/** The 0° level: a dashed blue line with its height at the right. */
@Composable
private fun ZeroLine(metres: Int) {
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Image(
            provider = ImageProvider(R.drawable.zero_line),
            contentDescription = null,
            contentScale = ContentScale.FillBounds,
            modifier = GlanceModifier.defaultWeight().height(3.dp),
        )
        Text("  ${formatZeroLine(metres)}", style = text(10, SnowBlue, bold = true), maxLines = 1)
    }
}

/** One height: its icon and name, then high / low, new snow and wind. */
@Composable
private fun PointRow(point: Point) {
    Row(
        modifier = GlanceModifier.fillMaxWidth().padding(vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Image(
            provider = ImageProvider(iconDrawable(point.week.firstOrNull()?.icon ?: "cloudy")),
            contentDescription = point.week.firstOrNull()?.icon?.replace('_', ' '),
            modifier = GlanceModifier.size(20.dp),
        )
        Spacer(GlanceModifier.width(4.dp))
        // Fixed columns take 164 dp, so at the narrowest width allowed
        // (250 dp less 28 dp of padding) the high / low keeps about 58 dp,
        // enough for "−1 / −4°" at 13 sp.
        Text(roleLabel(point.role), modifier = GlanceModifier.width(36.dp), style = text(13, Ink1, bold = true), maxLines = 1)
        Text(
            formatHighLow(point.tempMaxC, point.tempMinC),
            modifier = GlanceModifier.defaultWeight(),
            style = text(13, Ink1, bold = true),
            maxLines = 1,
        )
        Text(
            formatSnow(point.snowCm),
            modifier = GlanceModifier.width(42.dp),
            style = text(13, SnowBlue, bold = true, align = TextAlign.End),
            maxLines = 1,
        )
        Text(
            formatWind(point.windDirectionDeg, point.windKmh),
            modifier = GlanceModifier.width(62.dp),
            style = text(12, Ink1, align = TextAlign.End),
            maxLines = 1,
        )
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

/** The chosen height's week: each day's name, icon, high and new snow. */
@Composable
private fun WeekSection(point: Point?, context: Context) = Column(modifier = GlanceModifier.fillMaxWidth()) {
    Spacer(GlanceModifier.height(4.dp))
    Divider()
    Spacer(GlanceModifier.height(4.dp))
    if (point == null) {
        Text(
            context.getString(R.string.week_empty),
            modifier = GlanceModifier.fillMaxWidth(),
            style = text(13, Ink2, align = TextAlign.Center),
        )
        return@Column
    }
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
            modifier = GlanceModifier.size(26.dp),
        )
        Text(formatDegrees(day.tempMaxC), style = text(14, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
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
 * says why. The whole card retries. The strip has room for the name and the
 * message only.
 */
@Composable
private fun EmptyBody(shell: GlanceModifier, error: String?, slug: String, layout: Layout) {
    val context = LocalContext.current
    val message = if (error == null) {
        context.getString(R.string.loading)
    } else {
        context.getString(R.string.load_failed, error)
    }
    if (layout == Layout.STRIP) {
        Column(modifier = shell.clickable(refreshAction()), verticalAlignment = Alignment.CenterVertically) {
            Text(titleFromSlug(slug), style = text(16, Ink1, bold = true), maxLines = 1)
            Text(message, style = text(12, Ink2), maxLines = 2)
        }
        return
    }
    Column(modifier = shell.clickable(refreshAction())) {
        Text(titleFromSlug(slug), style = text(18, Ink1, bold = true), maxLines = 1)
        Spacer(GlanceModifier.height(8.dp))
        Divider()
        Box(
            modifier = GlanceModifier.fillMaxWidth().defaultWeight(),
            contentAlignment = Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(message, style = text(15, Ink2, align = TextAlign.Center))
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
            style = text(17, Ink1, bold = true),
            maxLines = 1,
        )
        if (BuildConfig.DEBUG) {
            // Debug builds: the size bucket Glance drew, so a screenshot says
            // which layout the launcher chose.
            val size = LocalSize.current
            Text(
                "${size.width.value.toInt()}×${size.height.value.toInt()}  ",
                style = text(10, Rule),
            )
        }
        Text(
            formatDate(snapshot.date),
            modifier = GlanceModifier.clickable(refreshAction()),
            style = text(12, Ink2),
        )
    }
}

/**
 * The badge, the level's word and the region beside it, and the summary under
 * them ([summaryLines] lines; none on the week size). The level is the
 * region's, so the region is named (docs/decisions/a-resort-has-no-avalanche-danger.md).
 */
@Composable
private fun DangerRow(danger: Danger?, noBulletin: String, summaryLines: Int) {
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Badge(danger, if (summaryLines > 0) 48 else 44)
        Spacer(GlanceModifier.width(12.dp))
        Column(modifier = GlanceModifier.defaultWeight()) {
            Row(verticalAlignment = Alignment.Bottom) {
                Text(danger?.label ?: noBulletin, style = text(16, Ink1, bold = true), maxLines = 1)
                if (danger != null && danger.regionName.isNotEmpty()) {
                    Text(" · ${danger.regionName}", style = text(12, Ink2), maxLines = 1)
                }
            }
            if (summaryLines > 0 && danger != null && danger.summary.isNotEmpty()) {
                Text(danger.summary, style = text(13, Ink2), maxLines = summaryLines)
            }
        }
    }
}
