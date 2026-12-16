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
import android.util.Log
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.lifecycle.lifecycleScope
import java.net.SocketTimeoutException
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
        // A tap on the day-to-day widget also opens the resort page. The
        // fetch still runs here, so the badges match the page once it closes.
        intent?.getStringExtra(EXTRA_OPEN_URL)?.let { url ->
            runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
                .onFailure { Log.w(TAG, "No app opens $url", it) }
        }
        lifecycleScope.launch {
            refresh(appWidgetId)
            finish()
        }
    }

    private suspend fun refresh(appWidgetId: Int) {
        val context = this@RefreshActivity
        val manager = GlanceAppWidgetManager(context)
        val targets = if (appWidgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
            listOf(manager.getGlanceIdBy(appWidgetId))
        } else {
            WidgetState.allIds(context)
        }
        targets.forEach { glanceId ->
            // Say "Loading conditions…" at once, then fetch.
            WidgetState.clearError(context, glanceId)
            WidgetState.redraw(context, glanceId)
            // The client's timeouts are per connect and per read, so a slow
            // answer can run past them; past the limit the tap gives up, and
            // says so on the widget and in the record rather than going quiet.
            withTimeoutOrNull(FETCH_LIMIT_MS) {
                WidgetState.refresh(context, glanceId, Diagnostics.Source.TAP)
            } ?: WidgetState.recordFailure(
                context,
                glanceId,
                Diagnostics.Source.TAP,
                SocketTimeoutException("no answer in ${FETCH_LIMIT_MS / 1000} s"),
            )
        }
    }

    companion object {
        /** Longer than one of the client's own 15 s timeouts. */
        private const val FETCH_LIMIT_MS = 20_000L

        private const val TAG = "RefreshActivity"

        /** A page to open as well as refreshing (the day-to-day widget's tap). */
        private const val EXTRA_OPEN_URL = "info.snowdesk.widget.OPEN_URL"

        /**
         * The intent a widget's tap opens. The data URI is per widget, so two
         * widgets' taps are two pending intents, not one overwriting the other.
         * With [openUrl] the tap also opens that page.
         */
        fun intent(context: Context, appWidgetId: Int, openUrl: String? = null): Intent =
            Intent(context, RefreshActivity::class.java)
                .setData(Uri.parse("snowdesk://refresh/$appWidgetId"))
                .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId)
                .apply { if (openUrl != null) putExtra(EXTRA_OPEN_URL, openUrl) }
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}
