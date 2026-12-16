// SnapshotTest.kt — the wire contract and the mockup's number formats, on the JVM.
package info.snowdesk.widget

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate

class SnapshotTest {

    private val body = """
        {"version": 1,
         "resort": {"slug": "verbier", "name": "Verbier", "url": "https://snowdesk.info/resorts/verbier/"},
         "date": "2026-12-16",
         "danger": {"level": 2, "key": "moderate", "label": "Moderate", "region_id": "CH-4115",
                    "region_name": "Martigny-Verbier", "source": "SLF", "summary": "With new snow…"},
         "points": [
           {"role": "base", "label": "Base", "elevation_m": 1500, "temp_min_c": 8, "temp_max_c": 10,
            "snow_cm": 0, "wind_kmh": 6, "freezing_level_m": 3460,
            "week": [
              {"date": "2026-12-16", "icon": "partly_cloudy-day.svg", "temp_max_c": 10, "temp_min_c": 8, "snow_cm": 0},
              {"date": "2026-12-17", "icon": "light_snow.svg", "temp_max_c": 3, "temp_min_c": -1, "snow_cm": 6},
              {"date": "2026-12-18", "icon": "hail.svg", "temp_max_c": null, "temp_min_c": null, "snow_cm": null}
            ]},
           {"role": "top", "label": "Top", "elevation_m": 3292, "temp_min_c": null, "temp_max_c": null,
            "snow_cm": null, "wind_kmh": null, "freezing_level_m": null,
            "borrowed_from": {"name": "Le Châble", "distance_km": 1.24}}
         ],
         "generated_at": "2026-12-16T06:01:00+00:00"}
    """.trimIndent()

    @Test
    fun parsesTheContract() {
        val snapshot = parseSnapshot(body)
        assertEquals("Verbier", snapshot.name)
        assertEquals(LocalDate.of(2026, 12, 16), snapshot.date)
        assertEquals(2, snapshot.danger?.level)
        assertEquals("Martigny-Verbier", snapshot.danger?.regionName)
        assertEquals(2, snapshot.points.size)
        assertEquals(3460, snapshot.points[0].freezingLevelM)
        assertNull(snapshot.points[1].tempMaxC)
        assertNull(snapshot.points[0].borrowedFrom)
        assertEquals("Forecast from Le Châble, 1.2 km away", formatLender(snapshot.points[1].borrowedFrom!!))
    }

    @Test
    fun nullDangerParses() {
        val snapshot = parseSnapshot(body.replace(Regex("\"danger\": \\{[^}]*\\}"), "\"danger\": null"))
        assertNull(snapshot.danger)
    }

    @Test
    fun formatsAsTheMockup() {
        assertEquals("Wed 16 Dec", formatDate(LocalDate.of(2026, 12, 16)))
        assertEquals("8–10°C", formatTempRange(8, 10))
        assertEquals("-4 to -1°C", formatTempRange(-4, -1))
        assertEquals("-2 to 3°C", formatTempRange(-2, 3))
        assertEquals("5°C", formatTempRange(5, 5))
        assertEquals("–", formatTempRange(null, null))
        assertEquals("3,460 m", formatMetres(3460))
        assertEquals("0 cm", formatSnow(0))
        assertEquals("–", formatNumber(null))
    }

    @Test
    fun parsesResortsSortedByName() {
        val geojson = """
            {"type": "FeatureCollection", "features": [
              {"properties": {"id": "zermatt", "name": "Zermatt", "region_name": "Mattertal"}},
              {"properties": {"id": "verbier", "name": "Verbier", "region_name": "Martigny-Verbier"}},
              {"properties": {"id": "", "name": "No slug"}}
            ]}
        """.trimIndent()
        assertEquals(listOf("verbier", "zermatt"), parseResorts(geojson).map { it.slug })
    }

    @Test
    fun pickerPutsVerbierFirstAndIgnoresAccents() {
        val resorts = listOf(
            ResortChoice("anzere", "Anzère", "Wildhorn"),
            ResortChoice("verbier", "Verbier", "Martigny-Verbier"),
        )
        assertEquals("verbier", filter(resorts, "").first().slug)
        assertEquals(listOf("anzere"), filter(resorts, "anzere").map { it.slug })
        assertEquals(listOf("verbier"), filter(resorts, "martigny").map { it.slug })
    }

    @Test
    fun titlesASlugBeforeAnyData() {
        assertEquals("Verbier", titleFromSlug("verbier"))
        assertEquals("Les Diablerets", titleFromSlug("les-diablerets"))
    }

    @Test
    fun describesNetworkFailuresPlainly() {
        assertEquals(
            "no connection",
            WidgetState.describe(java.net.UnknownHostException("staging.snowdesk.info"), verbose = false),
        )
        assertEquals("HTTP 500", WidgetState.describe(java.io.IOException("HTTP 500"), verbose = false))
    }

    @Test
    fun debugBuildsNameTheException() {
        assertEquals(
            "no connection (UnknownHostException: staging.snowdesk.info)",
            WidgetState.describe(java.net.UnknownHostException("staging.snowdesk.info"), verbose = true),
        )
        assertEquals("SocketTimeoutException", Diagnostics.outcome(java.net.SocketTimeoutException()))
    }

    @Test
    fun diagnosticLineReadsInOrder() {
        assertEquals(
            "12:50:03 tap verbier → OK 1223 B [net=ok saver=off]",
            Diagnostics.formatLine(
                java.time.LocalTime.of(12, 50, 3),
                Diagnostics.Source.TAP,
                "verbier",
                "OK 1223 B",
                "net=ok saver=off",
            ),
        )
    }

    @Test
    fun parsesTheWeek() {
        val week = parseSnapshot(body).points[0].week
        assertEquals(3, week.size)
        assertEquals(LocalDate.of(2026, 12, 17), week[1].date)
        assertEquals("partly_cloudy", week[0].icon)
        assertEquals("light_snow", week[1].icon)
        assertEquals(6, week[1].snowCm)
        assertNull(week[2].tempMaxC)
    }

    @Test
    fun aServerWithoutTheWeekParses() {
        assertEquals(emptyList<Day>(), parseSnapshot(body).points[1].week)
    }

    @Test
    fun unknownIconFallsBackToCloudy() {
        assertEquals("cloudy", iconBucket("hail.svg"))
        assertEquals("clear", iconBucket("clear-night.svg"))
        assertEquals("heavy_snow", iconBucket("heavy_snow.svg"))
    }

    @Test
    fun formatsTheWeek() {
        val week = parseSnapshot(body).points[0].week
        assertEquals("6 cm", formatWeekTotal(week))
        assertEquals("–", formatDaySnow(0))
        assertEquals("–", formatDaySnow(null))
        assertEquals("6 cm", formatDaySnow(6))
        assertEquals("-4°", formatDegrees(-4))
        assertEquals("WED", formatWeekday(LocalDate.of(2026, 12, 16)))
        assertEquals("Base · 1,500 m", formatPointHeading(parseSnapshot(body).points[0]))
    }

    @Test
    fun weekPointIsTheChosenRoleOnly() {
        val day = Day(LocalDate.of(2026, 12, 16), "cloudy", 1, -1, 0)
        fun point(role: String, height: Int, days: List<Day>) =
            Point(role, height, null, null, null, null, null, week = days)
        val points = listOf(
            point("base", 1500, listOf(day)),
            point("mid", 2200, listOf(day)),
            point("top", 3292, emptyList()),
        )
        assertEquals("base", weekPoint(points, "base")?.role)
        // Top has no week: the widget shows its empty state, not Mid's week.
        assertNull(weekPoint(points, "top"))
        // A resort with no Mid at all uses its highest point.
        assertEquals("base", weekPoint(points.take(1), "mid")?.role)
        assertEquals("mid", weekPoint(points.take(2), "top")?.role)
    }
}
