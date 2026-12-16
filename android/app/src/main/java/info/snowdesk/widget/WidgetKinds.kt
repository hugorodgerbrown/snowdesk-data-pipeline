// WidgetKinds.kt — every Snowdesk widget kind in one place, and the receiver
// they share.
//
// Each kind is its own launcher entry with its own size range, but all read
// the same endpoint, picker and hourly refresh. Adding a kind means one line
// in KINDS and a receiver extending SnowdeskReceiver (SNOW-1686).
package info.snowdesk.widget

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import androidx.glance.GlanceId
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver

/** One widget kind: its Glance class, a way to make one, its receiver, and whether its picker asks for a height. */
internal class WidgetKind(
    val widget: Class<out GlanceAppWidget>,
    val make: () -> GlanceAppWidget,
    val receiver: Class<out GlanceAppWidgetReceiver>,
    val asksForHeight: Boolean,
)

internal object WidgetKinds {
    val KINDS = listOf(
        WidgetKind(SnowdeskWidget::class.java, ::SnowdeskWidget, SnowdeskWidgetReceiver::class.java, asksForHeight = false),
        WidgetKind(DangerDaysWidget::class.java, ::DangerDaysWidget, DangerDaysWidgetReceiver::class.java, asksForHeight = false),
        WidgetKind(WeatherDaysWidget::class.java, ::WeatherDaysWidget, WeatherDaysWidgetReceiver::class.java, asksForHeight = true),
        WidgetKind(TemperatureWidget::class.java, ::TemperatureWidget, TemperatureWidgetReceiver::class.java, asksForHeight = false),
        WidgetKind(FreezingLevelWidget::class.java, ::FreezingLevelWidget, FreezingLevelWidgetReceiver::class.java, asksForHeight = false),
    )

    /** The kind a placed widget is, or null for an id no kind holds. */
    suspend fun kindOf(context: Context, glanceId: GlanceId): WidgetKind? {
        val manager = GlanceAppWidgetManager(context)
        return KINDS.firstOrNull { glanceId in manager.getGlanceIds(it.widget) }
    }

    /** Whether the picker for [appWidgetId] asks for a height; true for the app-wide picker. */
    fun asksForHeight(context: Context, appWidgetId: Int): Boolean {
        val provider = AppWidgetManager.getInstance(context).getAppWidgetInfo(appWidgetId)?.provider?.className
            ?: return true
        return KINDS.firstOrNull { it.receiver.name == provider }?.asksForHeight ?: true
    }

    /** How many widgets of every kind are placed. */
    fun placedCount(context: Context): Int {
        val manager = AppWidgetManager.getInstance(context)
        return KINDS.sumOf { manager.getAppWidgetIds(ComponentName(context, it.receiver)).size }
    }
}

/**
 * The receiver every kind shares: schedule the hourly refresh while any
 * widget is placed, fetch on every update, and stop once the last widget of
 * any kind is gone.
 */
abstract class SnowdeskReceiver : GlanceAppWidgetReceiver() {
    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        RefreshWorker.schedule(context)
    }

    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        RefreshWorker.schedule(context)
        RefreshWorker.runNow(context)
    }

    override fun onDisabled(context: Context) {
        super.onDisabled(context)
        RefreshWorker.cancelIfNoneLeft(context)
    }
}
