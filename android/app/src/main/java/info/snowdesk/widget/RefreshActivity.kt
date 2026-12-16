// RefreshActivity.kt — an invisible activity a widget tap opens to refresh it.
//
// Android 15 and later refuse the network to an app outside a valid
// lifecycle. On Hugo's Pixel that refused both a fetch from the tap's
// broadcast and one from the job the tap queued ("no connection", while
// Chrome loaded the site). A foreground activity always has the network, so a
// tap opens this one: it shows nothing, lets touches through to the home
// screen, fetches that widget's resort and finishes.
package info.snowdesk.widget

import android.appwidget.AppWidgetManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

class RefreshActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Invisible and untouchable: the home screen stays usable meanwhile.
        window.addFlags(WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE)
        window.attributes = window.attributes.apply { alpha = 0f }
        val appWidgetId = intent?.getIntExtra(
            AppWidgetManager.EXTRA_APPWIDGET_ID,
            AppWidgetManager.INVALID_APPWIDGET_ID,
        ) ?: AppWidgetManager.INVALID_APPWIDGET_ID
        lifecycleScope.launch {
            withTimeoutOrNull(FETCH_LIMIT_MS) { refresh(appWidgetId) }
            finish()
        }
    }

    private suspend fun refresh(appWidgetId: Int) {
        val context = this@RefreshActivity
        val manager = GlanceAppWidgetManager(context)
        val targets = if (appWidgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
            listOf(manager.getGlanceIdBy(appWidgetId))
        } else {
            manager.getGlanceIds(SnowdeskWidget::class.java)
        }
        targets.forEach { glanceId ->
            // Say "Loading conditions…" at once, then fetch.
            WidgetState.clearError(context, glanceId)
            SnowdeskWidget().update(context, glanceId)
            WidgetState.refresh(context, glanceId, Diagnostics.Source.TAP)
        }
    }

    companion object {
        /** Longer than the client's own 15 s timeout, so it always reports. */
        private const val FETCH_LIMIT_MS = 20_000L

        /**
         * The intent a widget's tap opens. The data URI is per widget, so two
         * widgets' taps are two pending intents, not one overwriting the other.
         */
        fun intent(context: Context, appWidgetId: Int): Intent =
            Intent(context, RefreshActivity::class.java)
                .setData(Uri.parse("snowdesk://refresh/$appWidgetId"))
                .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}
