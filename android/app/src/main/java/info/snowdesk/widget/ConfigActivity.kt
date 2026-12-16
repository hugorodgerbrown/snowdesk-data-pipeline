// ConfigActivity.kt — the resort picker.
//
// Opened by the launcher when a widget is reconfigured (long-press → settings
// on a Pixel), or from the app icon. From a widget it sets that widget's
// resort; from the app icon it sets every placed widget's and the default
// for new ones. A widget placed without picking shows Verbier. Above the list,
// Top / Mid / Base picks the point the tall size's week is for (SNOW-1681).
package info.snowdesk.widget

import android.appwidget.AppWidgetManager
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.state.getAppWidgetState
import androidx.glance.state.PreferencesGlanceStateDefinition
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import java.util.Locale

class ConfigActivity : ComponentActivity() {

    private var appWidgetId = AppWidgetManager.INVALID_APPWIDGET_ID

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        appWidgetId = intent?.extras?.getInt(
            AppWidgetManager.EXTRA_APPWIDGET_ID,
            AppWidgetManager.INVALID_APPWIDGET_ID,
        ) ?: AppWidgetManager.INVALID_APPWIDGET_ID
        // Backing out of the picker leaves a widget as it was.
        setResult(RESULT_CANCELED, resultIntent())
        // Reconfiguring one widget starts from that widget's own week point;
        // a new widget, or the app-wide picker, from the last one picked.
        lifecycleScope.launch {
            val role = if (appWidgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
                val glanceId = GlanceAppWidgetManager(this@ConfigActivity).getGlanceIdBy(appWidgetId)
                val prefs = getAppWidgetState(this@ConfigActivity, PreferencesGlanceStateDefinition, glanceId)
                prefs[WidgetState.WEEK_ROLE]
            } else {
                null
            }
            val initial = WidgetState.weekRole(this@ConfigActivity, role)
            // The day-to-day danger widget shows no height, so its picker
            // asks only for the place (SNOW-1683).
            val showRole = AppWidgetManager.getInstance(this@ConfigActivity)
                .getAppWidgetInfo(appWidgetId)?.provider?.className != DangerDaysWidgetReceiver::class.java.name
            setContent { MaterialTheme { Picker(initialRole = initial, showRole = showRole, onPick = ::pick) } }
        }
    }

    private fun resultIntent() = Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId)

    private fun pick(slug: String, weekRole: String) {
        lifecycleScope.launch {
            WidgetState.setDefaultSlug(this@ConfigActivity, slug)
            WidgetState.setDefaultWeekRole(this@ConfigActivity, weekRole)
            val manager = GlanceAppWidgetManager(this@ConfigActivity)
            val targets = if (appWidgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
                listOf(manager.getGlanceIdBy(appWidgetId))
            } else {
                WidgetState.allIds(this@ConfigActivity)
            }
            targets.forEach { WidgetState.setSlug(this@ConfigActivity, it, slug, weekRole) }
            // Fetch while this activity is still in front, so the network is
            // ours; a failure keeps the widget's retry, and the hourly job.
            targets.forEach { WidgetState.refresh(this@ConfigActivity, it, Diagnostics.Source.PICKER) }
            setResult(RESULT_OK, resultIntent())
            finish()
        }
    }
}

private sealed interface Load {
    data object Loading : Load
    data object Failed : Load
    data class Ready(val resorts: List<ResortChoice>) : Load
}

/** The points a week can be for, in the order the row shows them. */
private val WEEK_ROLES = listOf("top" to R.string.role_top, "mid" to R.string.role_mid, "base" to R.string.role_base)

@Composable
private fun Picker(initialRole: String, showRole: Boolean, onPick: (String, String) -> Unit) {
    var load by remember { mutableStateOf<Load>(Load.Loading) }
    var role by remember { mutableStateOf(initialRole) }
    var query by remember { mutableStateOf("") }
    var attempt by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(attempt) {
        load = Load.Loading
        load = runCatching { SnowdeskApi.fetchResorts() }
            .fold({ Load.Ready(it) }, { Load.Failed })
    }

    Column(
        modifier = Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.picker_title), style = MaterialTheme.typography.headlineSmall)
        if (showRole) {
            Text(stringResource(R.string.picker_week_point), style = MaterialTheme.typography.labelLarge)
            WeekRoleRow(role) { role = it }
        }
        if (BuildConfig.DEBUG) RecentRefreshes()
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            label = { Text(stringResource(R.string.picker_search)) },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        when (val state = load) {
            Load.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            Load.Failed -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.picker_error))
                Button(onClick = { scope.launch { attempt += 1 } }) {
                    Text(stringResource(R.string.picker_retry))
                }
                Button(onClick = { onPick(SnowdeskApi.DEFAULT_SLUG, role) }) {
                    Text(stringResource(R.string.picker_default))
                }
            }
            is Load.Ready -> ResortList(filter(state.resorts, query)) { onPick(it, role) }
        }
    }
}

/**
 * Debug builds only: the last few fetches, newest first, from [Diagnostics],
 * so a screenshot of the picker says why a widget failed.
 */
@Composable
private fun RecentRefreshes() {
    val context = LocalContext.current
    val lines = remember { Diagnostics.read(context).take(6) }
    Text(stringResource(R.string.picker_recent), style = MaterialTheme.typography.labelLarge)
    // Bounded and scrolling, so a long history never pushes the resort list
    // off the screen.
    Column(modifier = Modifier.fillMaxWidth().heightIn(max = 120.dp).verticalScroll(rememberScrollState())) {
        if (lines.isEmpty()) {
            Text(stringResource(R.string.picker_recent_none), style = MaterialTheme.typography.bodySmall)
        }
        lines.forEach { line ->
            Text(line, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WeekRoleRow(selected: String, onSelect: (String) -> Unit) {
    SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
        WEEK_ROLES.forEachIndexed { index, (role, label) ->
            SegmentedButton(
                selected = role == selected,
                onClick = { onSelect(role) },
                shape = SegmentedButtonDefaults.itemShape(index, WEEK_ROLES.size),
            ) { Text(stringResource(label)) }
        }
    }
}

/** Names containing the query, accents and case ignored; Verbier first when no query. */
internal fun filter(resorts: List<ResortChoice>, query: String): List<ResortChoice> {
    val needle = fold(query.trim())
    if (needle.isEmpty()) {
        val (first, rest) = resorts.partition { it.slug == SnowdeskApi.DEFAULT_SLUG }
        return first + rest
    }
    return resorts.filter { fold(it.name).contains(needle) || fold(it.regionName).contains(needle) }
}

private fun fold(value: String): String =
    java.text.Normalizer.normalize(value, java.text.Normalizer.Form.NFD)
        .replace(Regex("\\p{M}+"), "")
        .lowercase(Locale.ROOT)

@Composable
private fun ResortList(resorts: List<ResortChoice>, onPick: (String) -> Unit) {
    LazyColumn(modifier = Modifier.fillMaxSize()) {
        items(resorts, key = { it.slug }) { resort ->
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onPick(resort.slug) }
                    .padding(vertical = 12.dp),
            ) {
                Text(resort.name, fontWeight = FontWeight.SemiBold)
                if (resort.regionName.isNotEmpty()) {
                    Text(
                        resort.regionName,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            HorizontalDivider()
        }
    }
}
