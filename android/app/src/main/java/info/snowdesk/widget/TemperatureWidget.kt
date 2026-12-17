// TemperatureWidget.kt — the temperature widget (SNOW-1685): today at a
// resort's Top, Mid and Base, as a small table.
//
// One row tall and three to five cells wide, sized to its content (Hugo,
// 17 Dec 2026). A line names the resort over five aligned columns: the
// height, its metres, the high, the low and the day's max wind with an
// arrow for the way it blows. Three cells drop the metres. Spare width goes
// to the wind column, never between a height and its temperatures. A resort
// without a Top or Mid shows only the points it has. Tapping opens the
// resort page; an empty widget retries.
package info.snowdesk.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.datastore.preferences.core.Preferences
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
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
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.text.Text
import androidx.glance.text.TextAlign

class TemperatureWidget : GlanceAppWidget() {

    companion object {
        /** Three cells: height, high, low and wind. */
        val NARROW = DpSize(180.dp, 40.dp)

        /** From four cells each height also gives its metres. */
        val WIDE = DpSize(250.dp, 40.dp)
    }

    override val sizeMode = SizeMode.Responsive(setOf(NARROW, WIDE))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            TemperatureBody(snapshot, prefs[WidgetState.ERROR], prefs[WidgetState.SLUG])
        }
    }
}

/** The launcher's entry point for the temperature widget; shares the hourly refresh. */
class TemperatureWidgetReceiver : SnowdeskReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TemperatureWidget()
}

/** The table's fixed columns, in dp; the wind takes what is left. */
private const val COL_ROLE = 38
private const val COL_METRES = 44
private const val COL_HIGH = 28
private const val COL_LOW = 50

@Composable
private fun TemperatureBody(snapshot: Snapshot?, error: String?, slug: String?) {
    val context = LocalContext.current
    val wide = LocalSize.current.width >= TemperatureWidget.WIDE.width
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(22.dp)
        .padding(horizontal = 14.dp, vertical = 8.dp)
    val rows = snapshot?.let { pointsTopDown(it.points) }.orEmpty()
    if (snapshot == null || rows.isEmpty()) {
        Column(
            modifier = shell.clickable(refreshAction()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(snapshot?.name ?: titleFromSlug(slug ?: SnowdeskApi.DEFAULT_SLUG), style = text(12, Ink1, bold = true), maxLines = 1)
            Text(
                if (error == null) context.getString(R.string.loading) else context.getString(R.string.tap_to_retry),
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
    Column(modifier = shell.clickable(open), verticalAlignment = Alignment.CenterVertically) {
        Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(snapshot.name, modifier = GlanceModifier.defaultWeight(), style = text(11, Ink1, bold = true), maxLines = 1)
            Text(
                context.getString(if (wide) R.string.temperature_header_wide else R.string.temperature_header),
                style = text(11, Ink2, align = TextAlign.End),
                maxLines = 1,
            )
        }
        Spacer(GlanceModifier.height(2.dp))
        rows.forEach { point -> TemperatureRow(point, wide, context) }
    }
}

/**
 * One height as a table row: its name, its metres when the widget is [wide],
 * the high (right-aligned, so the digits line up), the low, and the day's
 * max wind pushed to the right edge.
 */
@Composable
private fun TemperatureRow(point: Point, wide: Boolean, context: Context) {
    Row(modifier = GlanceModifier.fillMaxWidth().padding(vertical = 1.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(roleName(point.role, context), modifier = GlanceModifier.width(COL_ROLE.dp), style = text(13, Ink1, bold = true), maxLines = 1)
        if (wide) {
            Text(
                point.elevationM?.let { formatHeightTick(it) } ?: "",
                modifier = GlanceModifier.width(COL_METRES.dp),
                style = text(10, Ink2),
                maxLines = 1,
            )
        }
        Text(formatHigh(point.tempMaxC), modifier = GlanceModifier.width(COL_HIGH.dp), style = text(13, Ink1, bold = true, align = TextAlign.End), maxLines = 1)
        Text(" " + formatLowAfterHigh(point.tempMinC), modifier = GlanceModifier.width(COL_LOW.dp), style = text(13, Ink2), maxLines = 1)
        Text(
            formatWindCell(point.windDirectionDeg, point.windKmh),
            modifier = GlanceModifier.defaultWeight(),
            style = text(13, SnowBlue, bold = true, align = TextAlign.End),
            maxLines = 1,
        )
    }
}
