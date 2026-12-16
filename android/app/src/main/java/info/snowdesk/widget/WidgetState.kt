// WidgetState.kt — what each widget keeps between refreshes, in Glance's
// per-widget Preferences: the resort it shows and the last good body.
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

    private const val TAG = "SnowdeskWidget"
    private const val APP_PREFS = "snowdesk"
    private const val DEFAULT_SLUG_KEY = "default_slug"

    /** The resort a new widget starts on: the last one picked, else Verbier. */
    fun defaultSlug(context: Context): String =
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .getString(DEFAULT_SLUG_KEY, null) ?: SnowdeskApi.DEFAULT_SLUG

    fun setDefaultSlug(context: Context, slug: String) {
        context.getSharedPreferences(APP_PREFS, Context.MODE_PRIVATE)
            .edit().putString(DEFAULT_SLUG_KEY, slug).apply()
    }

    /** Point one widget at a resort and forget the old resort's body. */
    suspend fun setSlug(context: Context, glanceId: GlanceId, slug: String) {
        updateAppWidgetState(context, glanceId) { prefs ->
            prefs[SLUG] = slug
            prefs.remove(BODY)
            prefs.remove(ERROR)
        }
    }

    /** Fetch every placed widget's resort and redraw it. Failures keep the last body. */
    suspend fun refreshAll(context: Context) {
        val ids = GlanceAppWidgetManager(context).getGlanceIds(SnowdeskWidget::class.java)
        ids.forEach { refresh(context, it) }
    }

    /** Fetch one widget's resort and redraw it. */
    suspend fun refresh(context: Context, glanceId: GlanceId) {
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
                state[ERROR] = error.message ?: error.javaClass.simpleName
            }
        }
        SnowdeskWidget().update(context, glanceId)
    }
}
