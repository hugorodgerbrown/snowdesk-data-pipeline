// SnowdeskWidget.kt — the retired all-in-one widget (SNOW-1688).
//
// Its danger, heights, 0° line and week are now four widgets of their own:
// danger day to day, weather, temperature and freezing level (SNOW-1684 to
// SNOW-1687). The widget info hides it from the picker; one already on a home
// screen shows the resort's name and a note naming the new widgets, rather
// than a broken tile, and a tap still opens the resort page.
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
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.text.Text
import androidx.glance.text.TextAlign

class SnowdeskWidget : GlanceAppWidget() {

    companion object {
        /** One row: the short note alone. */
        val STRIP = DpSize(250.dp, 40.dp)

        /** Two rows and up: the resort's name over the full note. */
        val FULL = DpSize(250.dp, 110.dp)
    }

    override val sizeMode = SizeMode.Responsive(setOf(STRIP, FULL))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            RetiredBody(snapshot?.name ?: titleFromSlug(prefs[WidgetState.SLUG] ?: SnowdeskApi.DEFAULT_SLUG), snapshot?.url)
        }
    }
}

/**
 * The resort's name, then a note naming the widgets that replace this one. A
 * one-row strip has room only for a two-line note, so it drops the name.
 */
@Composable
private fun RetiredBody(name: String, url: String?) {
    val context = LocalContext.current
    val strip = LocalSize.current.height < SnowdeskWidget.FULL.height
    val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(LocalGlanceId.current)
    val open = actionStartActivity(RefreshActivity.intent(context, appWidgetId, openUrl = url?.takeIf { it.isNotEmpty() }))
    Column(
        modifier = GlanceModifier
            .fillMaxSize()
            .appWidgetBackground()
            .background(Card)
            .cornerRadius(28.dp)
            .padding(horizontal = 14.dp, vertical = if (strip) 4.dp else 10.dp)
            .clickable(open),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (strip) {
            Text(context.getString(R.string.widget_retired_short), style = text(11, Ink1, align = TextAlign.Center), maxLines = 2)
        } else {
            Text(name, style = text(15, Ink1, bold = true, align = TextAlign.Center), maxLines = 1)
            Spacer(GlanceModifier.height(4.dp))
            Text(context.getString(R.string.widget_retired), style = text(12, Ink2, align = TextAlign.Center), maxLines = 4)
        }
    }
}
