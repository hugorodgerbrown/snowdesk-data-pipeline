// SnowdeskWidgetReceiver.kt — the launcher's entry point for the all-in-one
// widget. The refresh schedule is SnowdeskReceiver's, shared by every kind.
package info.snowdesk.widget

import androidx.glance.appwidget.GlanceAppWidget

class SnowdeskWidgetReceiver : SnowdeskReceiver() {
    override val glanceAppWidget: GlanceAppWidget = SnowdeskWidget()
}
