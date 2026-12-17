// FreezingLevelWidget.kt — the freezing level widget (SNOW-1684): today's 0°
// level hour by hour against the resort's highest point, so the freeze-thaw
// cycle shows at a glance.
//
// Three to five cells wide and two rows tall. The day's movement in words
// ("0° 3,480 → 2,950 m") over a chart from 00 to 24: the 0° level as a
// dashed blue line, the top point as a dotted grey one, the hours the 0°
// level is above the top shaded, and the lift hours tinted. Round heights
// ("2,500") label the left edge, each with a faint grid line. When the 0°
// level is above the top while the top is below zero, a note says so
// ("Warm air aloft, summit still freezing"). Glance has no canvas, so the
// chart is a bitmap drawn here. Tapping opens the resort page.
package info.snowdesk.widget

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.unit.dp
import androidx.datastore.preferences.core.Preferences
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalGlanceId
import androidx.glance.LocalSize
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import androidx.compose.ui.graphics.Color

/** The hours the lifts run, tinted on the chart: 08:30 to 16:30. */
private const val LIFTS_OPEN = 8.5f
private const val LIFTS_CLOSE = 16.5f

private val AboveTop = Color(0x332F6FDE)
private val LiftTint = Color(0x1FFACC15)
private val TopLine = Color(0xFF6B7280)
private val NoteWash = Color(0xFFEEF3FD)
private val GridLine = Color(0x80C9D3DC)

class FreezingLevelWidget : GlanceAppWidget() {


    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            FreezingBody(snapshot, prefs[WidgetState.ERROR], prefs[WidgetState.SLUG])
        }
    }
}

/** The launcher's entry point for the freezing level widget; shares the hourly refresh. */
class FreezingLevelWidgetReceiver : SnowdeskReceiver() {
    override val glanceAppWidget: GlanceAppWidget = FreezingLevelWidget()
}

@Composable
private fun FreezingBody(snapshot: Snapshot?, error: String?, slug: String?) {
    val context = LocalContext.current
    val size = LocalSize.current
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(22.dp)
        .padding(horizontal = 12.dp, vertical = 8.dp)
    val day = snapshot?.freezingDay
    val summary = day?.let { freezingSummary(it.hours) }
    if (snapshot == null || day == null || summary == null) {
        Column(
            modifier = shell.clickable(refreshAction()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(snapshot?.name ?: titleFromSlug(slug ?: SnowdeskApi.DEFAULT_SLUG), style = text(12, Ink1, bold = true), maxLines = 1)
            Text(
                when {
                    snapshot != null -> context.getString(R.string.freezing_empty)
                    error == null -> context.getString(R.string.loading)
                    else -> context.getString(R.string.tap_to_retry)
                },
                style = text(11, Ink2, align = TextAlign.Center),
                maxLines = 2,
            )
        }
        return
    }
    val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(LocalGlanceId.current)
    val open = actionStartActivity(
        RefreshActivity.intent(context, appWidgetId, openUrl = snapshot.url.takeIf { it.isNotEmpty() }),
    )
    val note = day.warmAloft
    // The chart takes what the words and the note leave.
    val chartWidthDp = (size.width.value - 24f).coerceAtLeast(60f)
    val chartHeightDp = (size.height.value - 16f - 20f - (if (note) 22f else 0f)).coerceAtLeast(30f)
    val density = context.resources.displayMetrics.density
    Column(modifier = shell.clickable(open)) {
        Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(snapshot.name, modifier = GlanceModifier.defaultWeight(), style = text(13, Ink1, bold = true), maxLines = 1)
            Text(summary, style = text(13, SnowBlue, bold = true, align = TextAlign.End), maxLines = 1)
        }
        Spacer(GlanceModifier.height(2.dp))
        Image(
            provider = ImageProvider(drawFreezingChart(day, chartWidthDp, chartHeightDp, density, context)),
            contentDescription = context.getString(R.string.freezing_chart_description, summary),
            contentScale = ContentScale.FillBounds,
            modifier = GlanceModifier.fillMaxWidth().defaultWeight(),
        )
        if (note) {
            Spacer(GlanceModifier.height(2.dp))
            Text(
                context.getString(R.string.freezing_warm_aloft),
                modifier = GlanceModifier.background(NoteWash).cornerRadius(10.dp).padding(horizontal = 8.dp, vertical = 2.dp),
                style = text(11, SnowBlue, bold = true),
                maxLines = 1,
            )
        }
    }
}

/**
 * The day's chart as a bitmap [widthDp] by [heightDp]: hour labels along the
 * foot, round heights up the left with faint grid lines, the lift hours
 * tinted, the top point's height dotted, the hours the 0° level is above it
 * shaded, and the 0° level dashed. Missing hours break the line rather than
 * bridging it.
 */
private fun drawFreezingChart(day: FreezingDay, widthDp: Float, heightDp: Float, density: Float, context: Context): Bitmap {
    val w = (widthDp * density).toInt().coerceAtLeast(1)
    val h = (heightDp * density).toInt().coerceAtLeast(1)
    val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
    val canvas = Canvas(bitmap)
    val (low, high) = freezingRange(day.hours, day.topM) ?: return bitmap
    val labelSize = 10f * density
    val plotH = h - labelSize - 4f * density
    // Height labels up the left, as many as fit two label-heights apart; the
    // plot starts right of the widest.
    val axis = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Ink2.toArgb()
        textSize = labelSize
        textAlign = Paint.Align.RIGHT
    }
    val heights = heightTicks(low, high, (plotH / (labelSize * 2f)).toInt().coerceIn(1, 4))
    val gutter = (heights.maxOfOrNull { axis.measureText(formatHeightTick(it)) } ?: 0f).let {
        if (it > 0f) it + 4f * density else 0f
    }
    // A true 24-hour axis: slot 23 is 23:00, an hour short of the right edge.
    fun x(hour: Float) = gutter + hour / 24f * (w - gutter)
    fun y(metres: Int) = plotH - (metres - low).toFloat() / (high - low) * plotH

    val grid = Paint().apply {
        style = Paint.Style.STROKE
        strokeWidth = 1f
        color = GridLine.toArgb()
    }
    heights.forEach { metres ->
        val gy = y(metres)
        canvas.drawLine(gutter, gy, w.toFloat(), gy, grid)
        // Kept clear of the top edge.
        canvas.drawText(formatHeightTick(metres), gutter - 4f * density, maxOf(gy + labelSize * 0.35f, labelSize * 0.9f), axis)
    }

    val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    fill.color = LiftTint.toArgb()
    canvas.drawRect(x(LIFTS_OPEN), 0f, x(LIFTS_CLOSE), plotH, fill)

    val top = day.topM
    if (top != null) {
        val topY = y(top)
        // Shade, hour by hour, where the 0° level is above the top.
        fill.color = AboveTop.toArgb()
        for (hour in 0 until 23) {
            val a = day.hours[hour]
            val b = day.hours[hour + 1]
            if (a == null || b == null || (a <= top && b <= top)) continue
            val path = Path().apply {
                moveTo(x(hour.toFloat()), topY)
                lineTo(x(hour.toFloat()), minOf(y(a), topY))
                lineTo(x(hour + 1f), minOf(y(b), topY))
                lineTo(x(hour + 1f), topY)
                close()
            }
            canvas.drawPath(path, fill)
        }
        val dotted = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1f * density
            color = TopLine.toArgb()
            pathEffect = DashPathEffect(floatArrayOf(2f * density, 3f * density), 0f)
        }
        canvas.drawLine(gutter, topY, w.toFloat(), topY, dotted)
        val label = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = TopLine.toArgb()
            textSize = labelSize
            textAlign = Paint.Align.RIGHT
        }
        canvas.drawText(context.getString(R.string.freezing_top_label, formatMetres(top)), w - 2f * density, topY - 3f * density, label)
    }

    val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 2.5f * density
        color = SnowBlue.toArgb()
        strokeCap = Paint.Cap.ROUND
        pathEffect = DashPathEffect(floatArrayOf(7f * density, 4f * density), 0f)
    }
    var path: Path? = null
    day.hours.forEachIndexed { hour, metres ->
        if (metres == null) {
            path?.let { canvas.drawPath(it, line) }
            path = null
        } else if (path == null) {
            path = Path().apply { moveTo(x(hour.toFloat()), y(metres)) }
        } else {
            path!!.lineTo(x(hour.toFloat()), y(metres))
        }
    }
    path?.let { canvas.drawPath(it, line) }

    val ticks = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Ink2.toArgb()
        textSize = labelSize
    }
    listOf(0 to "00", 6 to "06", 12 to "12", 18 to "18", 24 to "24").forEach { (hour, text) ->
        ticks.textAlign = when (hour) {
            0 -> Paint.Align.LEFT
            24 -> Paint.Align.RIGHT
            else -> Paint.Align.CENTER
        }
        canvas.drawText(text, x(hour.toFloat()), h - 1f * density, ticks)
    }
    return bitmap
}
