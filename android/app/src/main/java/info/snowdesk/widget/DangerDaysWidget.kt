// DangerDaysWidget.kt — the day-to-day danger widget (SNOW-1683): how the
// region's avalanche danger moves from yesterday to today to tomorrow, as
// EAWS-coloured badges joined by arrows, under the place's name.
//
// Two sizes, both one row tall (the widget info locks it to 2–3 cells wide):
//   narrow — two days: yesterday → today until tomorrow's bulletin is out,
//            then today → tomorrow;
//   wide   — yesterday → today → tomorrow, tomorrow a dash until it is out.
// Today's badge is larger and yesterday's is faded. Tapping opens the resort
// page; an empty widget retries.
package info.snowdesk.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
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
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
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
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import java.time.LocalDate

private val DashFill = Color(0xFFEEF3F8)

/** A faded badge colour: yesterday's, half way to the card's white. */
internal fun faded(colour: Color): Color = lerp(colour, Color.White, 0.5f)

class DangerDaysWidget : GlanceAppWidget() {

    companion object {
        /** Two cells: two days. */
        val NARROW = DpSize(100.dp, 40.dp)

        /** Three cells (about 200 dp on a Pixel 9): three days. */
        val WIDE = DpSize(185.dp, 40.dp)
    }

    override val sizeMode = SizeMode.Responsive(setOf(NARROW, WIDE))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val prefs = currentState<Preferences>()
            val snapshot = prefs[WidgetState.BODY]?.let { runCatching { parseSnapshot(it) }.getOrNull() }
            DangerDaysBody(snapshot, prefs[WidgetState.ERROR], prefs[WidgetState.SLUG])
        }
    }
}

/** The launcher's entry point for the day-to-day widget; shares the hourly refresh. */
class DangerDaysWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = DangerDaysWidget()

    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        RefreshWorker.schedule(context)
    }

    override fun onUpdate(
        context: Context,
        appWidgetManager: android.appwidget.AppWidgetManager,
        appWidgetIds: IntArray,
    ) {
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        RefreshWorker.schedule(context)
        RefreshWorker.runNow(context)
    }

    override fun onDisabled(context: Context) {
        super.onDisabled(context)
        RefreshWorker.cancelIfNoneLeft(context)
    }
}

@Composable
private fun DangerDaysBody(snapshot: Snapshot?, error: String?, slug: String?) {
    val context = LocalContext.current
    val wide = LocalSize.current.width >= DangerDaysWidget.WIDE.width
    val shell = GlanceModifier
        .fillMaxSize()
        .appWidgetBackground()
        .background(Card)
        .cornerRadius(22.dp)
        .padding(horizontal = 6.dp, vertical = 6.dp)
    val days = snapshot?.let { dangerDaysShown(it.dangerDays, wide, LocalDate.now()) }.orEmpty()
    if (snapshot == null || days.isEmpty()) {
        // No data yet, or a server without SNOW-1683: the name and a message;
        // a tap retries.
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
    // A tap opens the resort page and refreshes the widget behind it, both
    // from the foreground RefreshActivity (the only place a fetch gets out).
    val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(LocalGlanceId.current)
    val open = actionStartActivity(
        RefreshActivity.intent(context, appWidgetId, openUrl = snapshot.url.takeIf { it.isNotEmpty() }),
    )
    Column(
        modifier = shell.clickable(open),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(snapshot.name, style = text(11, Ink1, bold = true), maxLines = 1)
        Spacer(GlanceModifier.height(2.dp))
        Row(modifier = GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalAlignment = Alignment.CenterHorizontally) {
            days.forEachIndexed { index, (role, day) ->
                if (index > 0) {
                    Text("→", style = text(13, Ink2, bold = true), modifier = GlanceModifier.padding(horizontal = if (wide) 6.dp else 4.dp))
                }
                DayBadge(role, day, context)
            }
        }
    }
}

/** One day: its badge (larger for today, faded for yesterday) over its name. */
@Composable
private fun DayBadge(role: DayRole, day: DangerDay, context: Context) {
    val size = if (role == DayRole.TODAY) 38 else 30
    val (fill, ink) = if (day.level == null) DashFill to Rule else dangerColours(day.key)
    val yesterday = role == DayRole.YESTERDAY
    val label = context.getString(
        when (role) {
            DayRole.YESTERDAY -> R.string.day_yesterday
            DayRole.TODAY -> R.string.day_today
            DayRole.TOMORROW -> R.string.day_tomorrow
        },
    )
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            modifier = GlanceModifier
                .size(size.dp)
                .background(if (yesterday) faded(fill) else fill)
                .cornerRadius((size * 0.26f).dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                day.level?.toString() ?: "–",
                style = text((size * 0.56f).toInt(), if (yesterday) faded(ink) else ink, bold = true),
            )
        }
        Spacer(GlanceModifier.height(2.dp))
        Text(
            label,
            style = text(10, if (yesterday) faded(Ink2) else Ink2, bold = role == DayRole.TODAY),
            maxLines = 1,
        )
    }
}
