// SnowdeskApi.kt — the two GETs the widget makes, over plain HttpURLConnection.
//
// No auth: both endpoints are public and cacheable. BuildConfig.SNOWDESK_BASE_URL
// is staging in a debug build and production in a release build.
package info.snowdesk.widget

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

object SnowdeskApi {
    private const val TIMEOUT_MS = 15_000

    /** The resort the widget shows until someone picks another. */
    const val DEFAULT_SLUG = "verbier"

    /** Fetch one resort's snapshot body. */
    suspend fun fetchSnapshot(slug: String): String =
        get("/api/widget/resorts/${URLEncoder.encode(slug, "UTF-8")}/")

    /** Fetch the picker's resort list. */
    suspend fun fetchResorts(): List<ResortChoice> = parseResorts(get("/api/resorts.geojson"))

    private suspend fun get(path: String): String = withContext(Dispatchers.IO) {
        val connection = URL(BuildConfig.SNOWDESK_BASE_URL + path).openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("User-Agent", "SnowdeskWidget/${BuildConfig.VERSION_NAME}")
            val code = connection.responseCode
            if (code == HttpURLConnection.HTTP_NOT_FOUND) throw IOException("not on this server yet")
            if (code != HttpURLConnection.HTTP_OK) throw IOException("HTTP $code")
            connection.inputStream.bufferedReader().use { it.readText() }
        } finally {
            connection.disconnect()
        }
    }
}
