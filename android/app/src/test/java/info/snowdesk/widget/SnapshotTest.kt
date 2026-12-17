// SnapshotTest.kt — the wire contract and the design sheet's formats, on the JVM.
package info.snowdesk.widget

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class SnapshotTest {

    private val body = """
        {"version": 1,
         "resort": {"slug": "verbier", "name": "Verbier", "url": "https://snowdesk.info/resorts/verbier/"},
         "date": "2026-12-16",
         "freezing_level_m": 2100,
         "freezing_day": {"hours": [3480, 3380, null, 3230, 3220, 3180, 3150, 3100, 3100, 3100, 3100, 3100,
                                    3100, 3100, 3100, 3100, 3100, 3100, 3100, 3100, 3100, 3100, 3000, 2950],
                          "top_m": 3292, "warm_aloft": true},
         "danger_days": [
           {"date": "2026-12-15", "level": 1, "key": "low"},
           {"date": "2026-12-16", "level": 2, "key": "moderate"},
           {"date": "2026-12-17", "level": null, "key": null}
         ],
         "danger": {"level": 2, "key": "moderate", "label": "Moderate", "region_id": "CH-4115",
                    "region_name": "Martigny-Verbier", "source": "SLF", "summary": "With new snow…"},
         "points": [
           {"role": "base", "label": "Base", "elevation_m": 1500, "temp_min_c": 8, "temp_max_c": 10,
            "snow_cm": 0, "wind_kmh": 6, "wind_direction_deg": 270, "freezing_level_m": 3460,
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
        assertEquals(270, snapshot.points[0].windDirectionDeg)
        assertNull(snapshot.points[1].windDirectionDeg)
        assertEquals(2100, snapshot.freezingLevelM)
    }

    @Test
    fun anOlderServerTakesThe0LevelFromAPoint() {
        val snapshot = parseSnapshot(body.replace("\"freezing_level_m\": 2100,", ""))
        assertEquals(3460, snapshot.freezingLevelM)
    }

    @Test
    fun nullDangerParses() {
        val snapshot = parseSnapshot(body.replace(Regex("\"danger\": \\{[^}]*\\}"), "\"danger\": null"))
        assertNull(snapshot.danger)
    }

    @Test
    fun formatsAsTheDesignSheet() {
        assertEquals("−1 / −4°", formatHighLow(-1, -4))
        assertEquals("6 / 1°", formatHighLow(6, 1))
        assertEquals("3 / −1°", formatHighLow(3, -1))
        assertEquals("5°", formatHighLow(5, null))
        assertEquals("–", formatHighLow(null, null))
        assertEquals("3,460 m", formatMetres(3460))
    }

    @Test
    fun pointsStandHighestFirst() {
        fun point(role: String, height: Int?) = Point(role, height, null, null, null, null, null)
        val rows = pointsTopDown(listOf(point("base", 1500), point("top", 3292), point("mid", 2177)))
        assertEquals(listOf("top", "mid", "base"), rows.map { it.role })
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
        assertEquals("–", formatDaySnow(0))
        assertEquals("–", formatDaySnow(null))
        assertEquals("6 cm", formatDaySnow(6))
        assertEquals("Wed", formatWeekday(LocalDate.of(2026, 12, 16)))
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
        // The one-height sizes show the chosen point even with no week.
        assertEquals("top", chosenPoint(points, "top")?.role)
        assertEquals("mid", chosenPoint(points.take(2), "top")?.role)
    }

    @Test
    fun parsesTheDangerDays() {
        val days = parseSnapshot(body).dangerDays
        assertEquals(listOf(1, 2, null), days.map { it.level })
        assertEquals("low", days[0].key)
        assertNull(days[2].key)
        assertEquals(LocalDate.of(2026, 12, 17), days[2].date)
    }

    @Test
    fun oneDayPerCellEndingTodayUntilTomorrowIsOut() {
        val days = parseSnapshot(body).dangerDays
        assertEquals(listOf(DayRole.TODAY), dangerDaysShown(days, count = 1, today = DEC_16).map { it.first })
        val two = dangerDaysShown(days, count = 2, today = DEC_16)
        assertEquals(listOf(DayRole.PAST, DayRole.TODAY), two.map { it.first })
        assertEquals(listOf(1, 2), two.map { it.second.level })
    }

    @Test
    fun theStripEndsOnTomorrowOnceItIsOut() {
        val published = parseSnapshot(body).dangerDays.take(2) + DangerDay(LocalDate.of(2026, 12, 17), 3, "considerable")
        val shown = dangerDaysShown(published, count = 3, today = DEC_16)
        assertEquals(listOf(DayRole.PAST, DayRole.TODAY, DayRole.TOMORROW), shown.map { it.first })
        assertEquals(listOf(1, 2, 3), shown.map { it.second.level })
    }

    @Test
    fun widerReachesBackWithDashesForDaysItDoesNotHold() {
        val shown = dangerDaysShown(parseSnapshot(body).dangerDays, count = 5, today = DEC_16)
        assertEquals(
            listOf(LocalDate.of(2026, 12, 12), LocalDate.of(2026, 12, 13), LocalDate.of(2026, 12, 14), LocalDate.of(2026, 12, 15), DEC_16),
            shown.map { it.second.date },
        )
        assertEquals(listOf(null, null, null, 1, 2), shown.map { it.second.level })
        // More cells than five still draws five days.
        assertEquals(5, dangerDaysShown(parseSnapshot(body).dangerDays, count = 9, today = DEC_16).size)
    }

    @Test
    fun aServerWithoutDangerDaysShowsNone() {
        val older = body.replace(Regex("\"danger_days\": \\[[^\\]]*\\],"), "")
        assertEquals(emptyList<DangerDay>(), parseSnapshot(older).dangerDays)
        assertEquals(emptyList<Pair<DayRole, DangerDay>>(), dangerDaysShown(emptyList(), count = 3, today = DEC_16))
    }

    @Test
    fun aSnapshotKeptPastMidnightMovesAlongByDate() {
        // A failed refresh keeps the 16 Dec body. On the 17th its tomorrow is
        // today, and the 18th it does not hold is never shown as today's.
        val days = parseSnapshot(body).dangerDays.take(2) + DangerDay(LocalDate.of(2026, 12, 17), 3, "considerable")
        val shown = dangerDaysShown(days, count = 3, today = DEC_16.plusDays(1))
        assertEquals(listOf(LocalDate.of(2026, 12, 15), LocalDate.of(2026, 12, 16), LocalDate.of(2026, 12, 17)), shown.map { it.second.date })
        assertEquals(listOf(DayRole.PAST, DayRole.PAST, DayRole.TODAY), shown.map { it.first })
        // Days later nothing it holds is shown under today's name.
        val stale = dangerDaysShown(days, count = 3, today = DEC_16.plusDays(5))
        assertEquals(listOf<Int?>(null, null, null), stale.map { it.second.level })
    }

    @Test
    fun weatherStartsTodayOneDayPerCell() {
        val week = parseSnapshot(body).points[0].week
        assertEquals(listOf(DEC_16), weatherDaysShown(week, count = 1, today = DEC_16).map { it.date })
        assertEquals(3, weatherDaysShown(week, count = 5, today = DEC_16).size)
    }

    @Test
    fun weatherKeptPastMidnightDropsTheDayThatHasGone() {
        val week = parseSnapshot(body).points[0].week
        val shown = weatherDaysShown(week, count = 2, today = DEC_16.plusDays(1))
        assertEquals(listOf(LocalDate.of(2026, 12, 17), LocalDate.of(2026, 12, 18)), shown.map { it.date })
        assertEquals(emptyList<Day>(), weatherDaysShown(week, count = 3, today = DEC_16.plusDays(5)))
    }

    @Test
    fun parsesTheFreezingDay() {
        val day = parseSnapshot(body).freezingDay!!
        assertEquals(24, day.hours.size)
        assertEquals(3480, day.hours[0])
        assertNull(day.hours[2])
        assertEquals(3292, day.topM)
        assertEquals(true, day.warmAloft)
    }

    @Test
    fun aServerWithoutTheFreezingDayHasNone() {
        val older = body.replace(Regex("\"freezing_day\": \\{[^}]*\\},"), "")
        assertNull(parseSnapshot(older).freezingDay)
    }

    @Test
    fun theFreezingSummaryRunsFirstToLast() {
        assertEquals("0° 3,480 → 2,950 m", freezingSummary(parseSnapshot(body).freezingDay!!.hours))
        assertEquals("0° 3,100 m", freezingSummary(listOf(null, 3100, 3100)))
        assertNull(freezingSummary(listOf(null, null)))
    }

    @Test
    fun theFreezingRangeHoldsTheDayAndTheTop() {
        assertEquals(2800 to 3600, freezingRange(listOf(2950, 3480), 3292))
        // A flat day still spans 400 m.
        val (low, high) = freezingRange(listOf(3100, 3100), null)!!
        assertEquals(true, high - low >= 400 && low <= 3100 && high >= 3100)
        assertNull(freezingRange(listOf(null), 3292))
    }

    @Test
    fun heightTicksAreRoundAndInsideTheRange() {
        // Verbier on 17 Dec: 2,200 to 3,400 m holds two at 500 m.
        assertEquals(listOf(2500, 3000), heightTicks(2200, 3400, maxTicks = 4))
        assertEquals(listOf(2900, 3000, 3100, 3200), heightTicks(2800, 3300, maxTicks = 4))
        // Neither the floor nor the ceiling is labelled.
        assertEquals(listOf(3000), heightTicks(2500, 3500, maxTicks = 1))
        assertEquals(emptyList<Int>(), heightTicks(3000, 3000, maxTicks = 4))
        assertEquals(emptyList<Int>(), heightTicks(2200, 3400, maxTicks = 0))
        assertEquals("2,500", formatHeightTick(2500))
    }

    @Test
    fun weatherHeaderNamesTheHeightAndItsMetresWhenWide() {
        assertEquals("Top 3,292 m", weatherHeaderPoint("Top", 3292, cells = 5))
        assertEquals("Top 3,292 m", weatherHeaderPoint("Top", 3292, cells = 3))
        assertEquals("Top", weatherHeaderPoint("Top", 3292, cells = 2))
        assertEquals("Mid", weatherHeaderPoint("Mid", null, cells = 5))
    }

    @Test
    fun cellsFollowTheWidth() {
        assertEquals(1, cellsForWidth(40f))
        assertEquals(2, cellsForWidth(110f))
        assertEquals(3, cellsForWidth(180f))
        assertEquals(5, cellsForWidth(320f))
        assertEquals(5, cellsForWidth(500f))
    }

    @Test
    fun theTemperatureTableSplitsHighFromLow() {
        assertEquals("−4", formatHigh(-4))
        assertEquals("–", formatHigh(null))
        assertEquals("/ −8°", formatLowAfterHigh(-8))
        assertEquals("", formatLowAfterHigh(null))
    }

    @Test
    fun windPointsTheWayTheAirMoves() {
        assertEquals("↓", windArrow(0))
        assertEquals("↙", windArrow(45))
        assertEquals("←", windArrow(90))
        assertEquals("↓", windArrow(355))
        assertEquals("", windArrow(null))
        assertEquals("↙ 45", formatWindCell(45, 45))
        assertEquals("12", formatWindCell(null, 12))
        assertEquals("–", formatWindCell(45, null))
    }

    @Test
    fun narrowCellsStackTheLowUnderTheHigh() {
        assertTrue(stacksHighLow(40f, 1))
        assertTrue(stacksHighLow(110f, 2))
        assertFalse(stacksHighLow(190f, 3))
        assertFalse(stacksHighLow(330f, 5))
    }

    private companion object {
        val DEC_16: LocalDate = LocalDate.of(2026, 12, 16)
    }
}
