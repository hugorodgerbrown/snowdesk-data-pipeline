// TemperatureWidget.kt — the temperature widget (SNOW-1685): today's high and
// low at a resort's Top, Mid and Base, each with its height, and nothing else.
//
// Two to five cells wide. One row tall shows the heights alone; two rows add
// the resort's name and the date above them. A resort without a Top or Mid
// shows only the points it has. Tapping opens the resort page; an empty
// widget retries.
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
        /** One row: the heights alone. */
        val ROWS = DpSize(110.dp, 40.dp)

        /** Two rows: the name and date, then the heights. */
        val TITLED = DpSize(110.dp, 130.dp)

        /** From three cells wide each height also gives its altitude. */
        val WIDE_WIDTH = 180.dp
    }

    override val sizeMode = SizeMode.Responsive(
        setOf(ROWS, TITLED, DpSize(WIDE_WIDTH, ROWS.height), DpSize(WIDE_WIDTH, TITLED.height)),
    )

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

@Composable
private fun TemperatureBody(snapshot: Snapshot?, error: String?, slug: String?) {
    val context = LocalContext.current
    val titled = LocalSize.current.height >= TemperatureWidget.TITLED.height
    val wide = LocalSize.current.width >= TemperatureWidget.WIDE_WIDTH
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(22.dp)
        .padding(horizontal = 12.dp, vertical = if (titled) 8.dp else 4.dp)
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
        if (titled) {
            Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
                Text(snapshot.name, modifier = GlanceModifier.defaultWeight(), style = text(15, Ink1, bold = true), maxLines = 1)
                Text(formatDate(snapshot.date), style = text(11, Ink2), maxLines = 1)
            }
            Spacer(GlanceModifier.height(4.dp))
        }
        rows.forEach { point -> TemperatureRow(point, wide, context) }
    }
}

/**
 * One height: its name, then the day's high / low, then, when the widget is
 * [wide] enough, its height in metres. Two cells (86 dp inside the padding)
 * hold the name and a tight "−10/−15°" but not the altitude too.
 */
@Composable
private fun TemperatureRow(point: Point, wide: Boolean, context: Context) {
    Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(roleName(point.role, context), modifier = GlanceModifier.width(if (wide) 40.dp else 32.dp), style = text(if (wide) 12 else 11, Ink1, bold = true), maxLines = 1)
        Text(
            if (wide) formatHighLow(point.tempMaxC, point.tempMinC) else formatHighLowTight(point.tempMaxC, point.tempMinC),
            modifier = GlanceModifier.defaultWeight(),
            style = text(if (wide) 13 else 12, Ink1, bold = true),
            maxLines = 1,
        )
        if (wide) Text(formatMetres(point.elevationM), style = text(11, Ink2, align = TextAlign.End), maxLines = 1)
    }
}

/** "top" → "Top", in the app's words; an unknown role as it came, capitalised. */
private fun roleName(role: String, context: Context): String = when (role) {
    "top" -> context.getString(R.string.role_top)
    "mid" -> context.getString(R.string.role_mid)
    "base" -> context.getString(R.string.role_base)
    else -> role.replaceFirstChar { it.uppercase() }
}
