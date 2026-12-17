// Diagnostics.kt — a record of the widget's last fetches, kept on the phone.
//
// The widget's "no connection" hid which failure it was and where it ran. Each
// fetch now writes one line: when, what started it, the result (or the
// exception's class and message), and what Android said about the app's
// network at that moment. The resort picker lists the lines, so a screenshot
// of it says what happened.
package info.snowdesk.widget

import android.app.ActivityManager
import android.appwidget.AppWidgetManager
import android.app.usage.UsageStatsManager
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import java.time.LocalTime
import java.time.format.DateTimeFormatter

object Diagnostics {
    private const val PREFS = "snowdesk_diagnostics"
    private const val KEY = "lines"
    private const val MAX_LINES = 20

    /** Who asked for a fetch. */
    enum class Source { TAP, WORKER, PICKER }

    /** Append one fetch's outcome, newest first, keeping the last [MAX_LINES]. */
    fun record(context: Context, source: Source, slug: String, outcome: String) {
        val line = formatLine(LocalTime.now(), source, slug, outcome, environment(context))
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        synchronized(this) {
            val lines = listOf(line) + read(context)
            prefs.edit().putString(KEY, lines.take(MAX_LINES).joinToString("\n")).apply()
        }
    }

    /** The recorded lines, newest first. */
    fun read(context: Context): List<String> =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY, null)
            ?.split("\n")
            ?.filter { it.isNotBlank() }
            ?: emptyList()

    /** "12:50:03 worker verbier → UnknownHostException: … [net=none …]". */
    internal fun formatLine(
        time: LocalTime,
        source: Source,
        slug: String,
        outcome: String,
        environment: String,
    ): String =
        "${time.format(DateTimeFormatter.ofPattern("HH:mm:ss"))} " +
            "${source.name.lowercase()} $slug → $outcome [$environment]"

    /**
     * The size the launcher gives one widget, in dp: "size=373x(416–590)",
     * its width and its height range across orientations. Glance picks the
     * compact, expanded or tall layout from these.
     */
    fun widgetSize(context: Context, appWidgetId: Int): String {
        val options = AppWidgetManager.getInstance(context).getAppWidgetOptions(appWidgetId)
        val minWidth = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH)
        val minHeight = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT)
        val maxHeight = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT)
        return "size=${minWidth}x($minHeight–$maxHeight)"
    }

    /** An exception as the record names it: its class, then its message. */
    internal fun outcome(error: Throwable): String =
        listOfNotNull(error.javaClass.simpleName, error.message).joinToString(": ")

    /**
     * What Android says about this app's network now: whether it has an
     * active network and whether that network is validated, whether Data
     * Saver restricts it, whether the user restricted its background use,
     * and its standby bucket. Each one can deny a background fetch.
     */
    private fun environment(context: Context): String {
        val parts = mutableListOf<String>()
        val connectivity = context.getSystemService(ConnectivityManager::class.java)
        val network = connectivity?.activeNetwork
        val caps = network?.let { connectivity.getNetworkCapabilities(it) }
        parts += when {
            network == null -> "net=none"
            caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true -> "net=ok"
            else -> "net=unvalidated"
        }
        parts += when (connectivity?.restrictBackgroundStatus) {
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED -> "saver=on"
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_WHITELISTED -> "saver=exempt"
            else -> "saver=off"
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val activity = context.getSystemService(ActivityManager::class.java)
            parts += "bgRestricted=${activity?.isBackgroundRestricted}"
            val usage = context.getSystemService(UsageStatsManager::class.java)
            parts += "bucket=${usage?.appStandbyBucket}"
        }
        return parts.joinToString(" ")
    }
}
