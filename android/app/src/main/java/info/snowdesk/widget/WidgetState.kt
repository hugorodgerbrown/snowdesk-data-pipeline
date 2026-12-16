// WidgetState.kt — what each widget keeps between refreshes, in Glance's
// per-widget Preferences: the resort it shows, the point its week is for and
// the last good body.
package info.snowdesk.widget

import android.content.Context
import android.util.Log
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.GlanceId
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.state.getAppWidgetState
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.state.PreferencesGlanceStateDefinition

object WidgetState {
    val SLUG = stringPreferencesKey("slug")
    val BODY = stringPreferencesKey("body")
    val FETCHED_AT = longPreferencesKey("fetched_at")
    val ERROR = stringPreferencesKey("error")

    /** Which point the tall size's week is for: "top", "mid" or "base" (SNOW-1681). */
    val WEEK_ROLE = stringPreferencesKey("week_role")
    const val DEFAULT_WEEK_ROLE = "top"

    private const val TAG = "SnowdeskWidget"
    private const val APP_PREFS = "snowdesk"
    private const val DEFAULT_SLUG_KEY = "default_slug"
    private const val DEFAULT_WEEK_ROLE_KEY = "default_week_role"

    /** The resort a new widget starts on: the last one picked, else Verbier. */
    fun defaultSlug(context: Context): String =
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .getString(DEFAULT_SLUG_KEY, null) ?: SnowdeskApi.DEFAULT_SLUG

    fun setDefaultSlug(context: Context, slug: String) {
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .edit().putString(DEFAULT_SLUG_KEY, slug).apply()
    }

    /** The point a new widget's week is for: the last one picked, else Top. */
    fun defaultWeekRole(context: Context): String =
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .getString(DEFAULT_WEEK_ROLE_KEY, null) ?: DEFAULT_WEEK_ROLE

    fun setDefaultWeekRole(context: Context, role: String) {
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .edit().putString(DEFAULT_WEEK_ROLE_KEY, role).apply()
    }

    /** The week's point for one widget's prefs, falling back to the default. */
    fun weekRole(context: Context, role: String?): String = role ?: defaultWeekRole(context)

    /** Point one widget at a resort and a week, and forget the old resort's body. */
    suspend fun setSlug(context: Context, glanceId: GlanceId, slug: String, weekRole: String) {
        updateAppWidgetState(context, glanceId) { prefs ->
            prefs[SLUG] = slug
            prefs[WEEK_ROLE] = weekRole
            prefs.remove(BODY)
            prefs.remove(ERROR)
        }
    }

    /** Every Snowdesk widget kind. Each placed widget keeps its own state. */
    private val KINDS = listOf(SnowdeskWidget::class.java, DangerDaysWidget::class.java)

    /** Every placed widget, of every kind. */
    suspend fun allIds(context: Context): List<GlanceId> {
        val manager = GlanceAppWidgetManager(context)
        return KINDS.flatMap { manager.getGlanceIds(it) }
    }

    /** Redraw one widget with the composition of its own kind. */
    suspend fun redraw(context: Context, glanceId: GlanceId) {
        val dangerDays = GlanceAppWidgetManager(context).getGlanceIds(DangerDaysWidget::class.java)
        if (glanceId in dangerDays) DangerDaysWidget().update(context, glanceId)
        else SnowdeskWidget().update(context, glanceId)
    }

    /**
     * Fetch every placed widget's resort and redraw it. Failures keep the last
     * body. Returns false when any widget failed, so the worker can retry.
     */
    suspend fun refreshAll(context: Context, source: Diagnostics.Source): Boolean {
        val ids = allIds(context)
        return ids.map { refresh(context, it, source) }.all { it }
    }

    /**
     * The reason the widget shows. A release build says it plainly; a debug
     * build names the exception too, so a screenshot says which failure it was.
     */
    internal fun describe(error: Throwable, verbose: Boolean = BuildConfig.DEBUG): String =
        if (verbose) "${plainReason(error)} (${Diagnostics.outcome(error)})" else plainReason(error)

    private fun plainReason(error: Throwable): String = when (error) {
        is java.net.UnknownHostException,
        is java.net.ConnectException,
        is java.net.SocketTimeoutException,
        is javax.net.ssl.SSLException,
        -> "no connection"
        is org.json.JSONException -> "unexpected reply"
        else -> error.message ?: error.javaClass.simpleName
    }

    /** Show a failure on one widget, and write it to [Diagnostics]. */
    suspend fun recordFailure(
        context: Context,
        glanceId: GlanceId,
        source: Diagnostics.Source,
        error: Throwable,
    ) {
        val prefs = getAppWidgetState(context, PreferencesGlanceStateDefinition, glanceId)
        val slug = prefs[SLUG] ?: defaultSlug(context)
        Log.w(TAG, "Refresh failed for $slug", error)
        updateAppWidgetState(context, glanceId) { it[ERROR] = describe(error) }
        Diagnostics.record(context, source, slug, Diagnostics.outcome(error))
        redraw(context, glanceId)
    }

    /** Forget a widget's last error, so an empty widget reads as loading again. */
    suspend fun clearError(context: Context, glanceId: GlanceId) {
        updateAppWidgetState(context, glanceId) { it.remove(ERROR) }
    }

    /**
     * Fetch one widget's resort and redraw it. Returns whether it succeeded.
     * Call it only while the app may use the network: from RefreshWorker or
     * from a foreground activity (RefreshActivity, ConfigActivity). Every
     * attempt is written to [Diagnostics].
     */
    suspend fun refresh(context: Context, glanceId: GlanceId, source: Diagnostics.Source): Boolean {
        val prefs = getAppWidgetState(context, PreferencesGlanceStateDefinition, glanceId)
        val slug = prefs[SLUG] ?: defaultSlug(context)
        val result = runCatching { SnowdeskApi.fetchSnapshot(slug).also { parseSnapshot(it) } }
        updateAppWidgetState(context, glanceId) { state ->
            state[SLUG] = slug
            result.onSuccess { body ->
                state[BODY] = body
                state[FETCHED_AT] = System.currentTimeMillis()
                state.remove(ERROR)
            }.onFailure { error ->
                Log.w(TAG, "Refresh failed for $slug", error)
                state[ERROR] = describe(error)
            }
        }
        Diagnostics.record(
            context,
            source,
            slug,
            result.fold({ "OK ${it.length} B" }, { Diagnostics.outcome(it) }) + " " +
                Diagnostics.widgetSize(context, GlanceAppWidgetManager(context).getAppWidgetId(glanceId)),
        )
        redraw(context, glanceId)
        return result.isSuccess
    }
}
