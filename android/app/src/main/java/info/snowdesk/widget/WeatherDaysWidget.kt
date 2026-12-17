// WeatherDaysWidget.kt — the weather widget (SNOW-1686): one height of one
// resort, one day per cell, starting today.
//
// One row tall and one to five cells wide; the width is the number of days
// (Hugo, 16 Dec 2026). A header names the resort and the height the week is
// read from ("Verbier · Top 3,292 m"; the height alone at one cell); the
// height (Top, Mid or Base) is the picker's. Each cell is the day's name, its sky, the high and low, and new
// snow when there is any; the snow line is kept, blank, on a dry day so
// every cell's rows line up. Tapping opens the resort page; an empty widget
// retries.
package info.snowdesk.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.DpSize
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
import androidx.glance.layout.Row
import androidx.glance.layout.RowScope
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import java.time.LocalDate

/** A no-break space: holds a dry day's snow line at a snowy day's height. */
private const val BLANK_LINE = "\u00A0"

class WeatherDaysWidget : GlanceAppWidget() {

    companion object {
        /** One size per cell count, 1 to 5: see [cellsForWidth]. */
        val SIZES = (1..MAX_DAY_CELLS).map { DpSize((70 * it - 30).dp, 40.dp) }.toSet()
    }

    override val sizeMode = SizeMode.Responsive(SIZES)

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            WeatherDaysBody(
                snapshot,
                prefs[WidgetState.ERROR],
                prefs[WidgetState.SLUG],
                WidgetState.weekRole(context, prefs[WidgetState.WEEK_ROLE]),
            )
        }
    }
}

/** The launcher's entry point for the weather widget; shares the hourly refresh. */
class WeatherDaysWidgetReceiver : SnowdeskReceiver() {
    override val glanceAppWidget: GlanceAppWidget = WeatherDaysWidget()
}

@Composable
private fun WeatherDaysBody(snapshot: Snapshot?, error: String?, slug: String?, role: String) {
    val context = LocalContext.current
    val count = cellsForWidth(LocalSize.current.width.value)
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(22.dp)
        .padding(horizontal = 4.dp, vertical = 4.dp)
    val point = snapshot?.let { weekPoint(it.points, role) }
    val days = point?.let { weatherDaysShown(it.week, count, LocalDate.now()) }.orEmpty()
    if (snapshot == null || point == null || days.isEmpty()) {
        // No data yet, no forecast for the height, or a week that has run
        // out: the name and a message; a tap retries.
        Column(
            modifier = shell.clickable(refreshAction()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(snapshot?.name ?: titleFromSlug(slug ?: SnowdeskApi.DEFAULT_SLUG), style = text(12, Ink1, bold = true), maxLines = 1)
            Text(
                when {
                    snapshot != null -> context.getString(R.string.week_empty)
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
    val today = LocalDate.now()
    val stacked = stacksHighLow(LocalSize.current.width.value, days.size)
    Column(modifier = shell.clickable(open), horizontalAlignment = Alignment.CenterHorizontally) {
        // The header: which resort, and which of its heights the week is for.
        // The height matters most, so it never gives way to a long name: the
        // two share the width half and half, meeting at the dot, and one cell
        // has room for the height alone.
        val height = weatherHeaderPoint(roleName(point.role, context), point.elevationM, count)
        if (count == 1) {
            Text(height, style = text(11, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
        } else {
            Row(
                modifier = GlanceModifier.fillMaxWidth().padding(horizontal = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    snapshot.name,
                    modifier = GlanceModifier.defaultWeight(),
                    style = text(11, Ink1, bold = true, align = TextAlign.End),
                    maxLines = 1,
                )
                Text(
                    " · $height",
                    modifier = GlanceModifier.defaultWeight(),
                    style = text(11, Ink2, align = TextAlign.Start),
                    maxLines = 1,
                )
            }
        }
        Row(modifier = GlanceModifier.fillMaxWidth().defaultWeight(), verticalAlignment = Alignment.CenterVertically) {
            days.forEach { day -> WeatherCell(day, today = day.date == today, stacked = stacked, context = context) }
        }
    }
}

/**
 * One day: its name, sky, high and low, and new snow when there is any. The
 * snow line is always drawn, blank on a dry day, so a dry day's rows sit
 * level with a snowy day's. A narrow cell ([stacked]) puts the low under the
 * high, since "−10 / −15°" does not fit on one line, and takes a smaller
 * icon to make room for the extra line under the header.
 */
@Composable
private fun RowScope.WeatherCell(day: Day, today: Boolean, stacked: Boolean, context: Context) {
    val base = GlanceModifier.defaultWeight().fillMaxHeight().cornerRadius(14.dp)
    Column(
        modifier = if (today) base.background(TodayWash) else base,
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            if (today) context.getString(R.string.day_today) else formatWeekday(day.date),
            style = text(10, Ink2, bold = today, align = TextAlign.Center),
            maxLines = 1,
        )
        Image(
            provider = ImageProvider(iconDrawable(day.icon)),
            contentDescription = day.icon.replace('_', ' '),
            modifier = GlanceModifier.size(if (stacked) 18.dp else 24.dp),
        )
        if (stacked && day.tempMaxC != null && day.tempMinC != null) {
            Text(formatDegrees(day.tempMaxC), style = text(11, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
            Text(formatDegrees(day.tempMinC), style = text(10, Ink2, align = TextAlign.Center), maxLines = 1)
        } else {
            Text(formatHighLow(day.tempMaxC, day.tempMinC), style = text(11, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
        }
        val snow = day.snowCm
        Text(
            if (snow != null && snow > 0) formatDaySnow(snow) else BLANK_LINE,
            style = text(10, SnowBlue, bold = true, align = TextAlign.Center),
            maxLines = 1,
        )
    }
}
