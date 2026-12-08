package com.jarvis.assistant.routine

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/**
 * Part 14: time rules.
 *  kind "silent"  : between start and end the phone goes Silent / Vibrate / Do-not-disturb on the chosen days (school, office, sleep, class ...)
 *  kind "reminder": a notification at start; with every > 0 it repeats every N minutes until "until" (water, medicine, stretch ...)
 */
data class Routine(
    val id: String,
    val kind: String,
    val name: String,
    val days: Set<Int>,          // java.util.Calendar.SUNDAY (1) .. SATURDAY (7)
    val start: Int,              // minutes after midnight
    val end: Int,                // silent: end minute; reminder: "until" minute (ignored when every == 0)
    val mode: String,            // silent: "silent" | "vibrate" | "dnd"
    val message: String,         // reminder text
    val everyMin: Int,           // reminder repeat interval, 0 = once a day
    val enabled: Boolean
)

object RoutineStore {
    private const val PREFS = "jarvis_routines"
    val ALL_DAYS = setOf(1, 2, 3, 4, 5, 6, 7)

    private fun p(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    @Synchronized
    fun load(c: Context): List<Routine> {
        val out = ArrayList<Routine>()
        try {
            val a = JSONArray(p(c).getString("list", "[]"))
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                val days = HashSet<Int>()
                val da = o.optJSONArray("days") ?: JSONArray()
                for (j in 0 until da.length()) days.add(da.getInt(j))
                out.add(Routine(o.getString("id"), o.optString("kind", "reminder"), o.optString("name"), days,
                    o.optInt("start"), o.optInt("end"), o.optString("mode", "silent"), o.optString("msg"), o.optInt("every"), o.optBoolean("on", true)))
            }
        } catch (e: Exception) { }
        return out
    }

    @Synchronized
    private fun save(c: Context, list: List<Routine>) {
        val a = JSONArray()
        for (r in list) a.put(JSONObject().put("id", r.id).put("kind", r.kind).put("name", r.name).put("days", JSONArray(r.days.toList()))
            .put("start", r.start).put("end", r.end).put("mode", r.mode).put("msg", r.message).put("every", r.everyMin).put("on", r.enabled))
        p(c).edit().putString("list", a.toString()).apply()
    }

    fun put(c: Context, r: Routine) {
        save(c, load(c).filter { it.id != r.id } + r)
        RoutineScheduler.rescheduleAll(c)
    }

    fun remove(c: Context, id: String) {
        RoutineScheduler.cancel(c, id)
        save(c, load(c).filter { it.id != id })
        RoutineScheduler.rescheduleAll(c)
    }

    fun newId(): String = UUID.randomUUID().toString().take(8)

    fun fmt(min: Int): String = "%02d:%02d".format(min / 60, min % 60)

    val DAY_NAMES = mapOf(1 to "Sun", 2 to "Mon", 3 to "Tue", 4 to "Wed", 5 to "Thu", 6 to "Fri", 7 to "Sat")
    fun daysText(d: Set<Int>): String = when {
        d.size == 7 -> "every day"
        d.isEmpty() -> "no day"
        else -> (1..7).filter { it in d }.joinToString(" ") { DAY_NAMES[it]!! }
    }

    // ---- ready-made examples (Bangladesh week: Sun-Thu school / office)
    private val SUN_THU = setOf(1, 2, 3, 4, 5)
    fun presets(): List<Routine> = listOf(
        Routine("", "silent", "School", SUN_THU, 8 * 60, 14 * 60, "silent", "", 0, true),
        Routine("", "silent", "Office", SUN_THU, 9 * 60, 17 * 60, "vibrate", "", 0, true),
        Routine("", "silent", "Sleep", ALL_DAYS, 23 * 60, 6 * 60, "dnd", "", 0, true),
        Routine("", "silent", "Class / Study", SUN_THU, 16 * 60, 18 * 60, "silent", "", 0, true),
        Routine("", "reminder", "Breakfast", ALL_DAYS, 8 * 60, 0, "", "Time for breakfast", 0, true),
        Routine("", "reminder", "Lunch", ALL_DAYS, 13 * 60, 0, "", "Time for lunch", 0, true),
        Routine("", "reminder", "Dinner", ALL_DAYS, 20 * 60, 0, "", "Time for dinner", 0, true),
        Routine("", "reminder", "Drink water", ALL_DAYS, 8 * 60, 22 * 60, "", "Drink a glass of water", 120, true),
        Routine("", "reminder", "Medicine", ALL_DAYS, 21 * 60, 0, "", "Take your medicine", 0, true),
        Routine("", "reminder", "Exercise", ALL_DAYS, 17 * 60, 0, "", "Time to exercise", 0, true),
        Routine("", "reminder", "Go to sleep", ALL_DAYS, 22 * 60 + 30, 0, "", "Time to go to sleep", 0, true)
    )
}
